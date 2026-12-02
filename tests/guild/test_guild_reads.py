# SPDX-License-Identifier: Apache-2.0
"""Offline guild menu prerequisites preserve membership, rewards and saved state."""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from guardian_tales.modes.guild import guild_menu, guild_requests
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import Packet, PacketError, encode_packet
from tests.account.test_snapshots import synthetic_snapshot

ROUTE = "/guild/red-dot"
RAID_PREPARATION = "/guild-raid2/reset"
OWN_GUILD = "/guild/get-my-guild"
ATTENDANCE_MOCK = "/guild/claim-guild-daily-attendance"
CASTLE_ENTER = "/guild-castle/enter"
CASTLE_LEAVE = "/guild-castle/leave"
SCARECROW_INDIVIDUAL = "/guild-castle/get-scarecrow-individual-rankings"
SCARECROW_GUILD = "/guild-castle/get-scarecrow-guild-rankings"


class GuildReadTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.store = GuestStore(self.db)
        self.session = BootstrapSession(self.store)

    def tearDown(self):
        self.db.close()

    def call(self, body=None, route=ROUTE, native_empty=False):
        request = parse_packet(
            encode_packet(
                Packet(
                    0,
                    b"" if native_empty else json.dumps(body).encode(),
                    body_type=0 if native_empty else 1,
                    api=route,
                    sequence_id=29,
                )
            )
        )
        response = self.session.handle(request)
        self.assertEqual(response.sequence_id, 29)
        self.assertEqual(response.api, "")
        self.assertEqual(response.body_type, 1)
        return json.loads(response.body)

    def login(self, reconnect=False):
        self.call(
            {"AuthKind": 0, "AccessToken": "synthetic-only", "Reconnect": reconnect},
            "/auth/sign-in",
        )

    def test_signed_guild_name_card_and_presence_use_saved_local_membership(self):
        with self.assertRaises(PacketError):
            self.call(route=guild_menu.GUILD_ONLINE)
        self.login()
        self.assertEqual(self.call(route=guild_menu.GUILD_ONLINE), {"OnlineUserIds": []})
        profile = synthetic_snapshot()["profile"]
        profile["GuildMember"] = {"GuildId": 7, "UserId": profile["User"]["Id"]}
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))

        self.db.execute("PRAGMA query_only=ON")
        before = self.db.total_changes
        own = self.call(route=OWN_GUILD)["Guild"]
        self.assertEqual(
            self.call({"GuildId": 7}, guild_menu.GUILD_NAME), {"GuildName": own["Name"]}
        )
        card = self.call({"GuildId": 7}, guild_menu.GUILD_CARD)["GuildProfileCard"]
        self.assertEqual(card["Guild"], own)
        self.assertIsNone(card["GuildRaidRankRecord"])
        self.assertEqual(
            self.call(route=guild_menu.GUILD_ONLINE, native_empty=True),
            {"OnlineUserIds": [profile["User"]["Id"]]},
        )
        for bad in ({"GuildId": 8}, {"GuildId": True}, None):
            for route in (guild_menu.GUILD_NAME, guild_menu.GUILD_CARD):
                with self.subTest(route=route, bad=bad), self.assertRaises(PacketError):
                    self.call(bad, route)
        self.assertEqual(self.db.total_changes, before)

    def test_evolution_stone_request_persists_with_catalog_limits_and_cooldown(self):
        create, listing = guild_requests.ROUTES
        body = {"itemId": 80001, "amount": 10}
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tables = {
            "items": [
                {"Id": 80001, "Type": "evolve_stone", "Rarity": 1},
                {"Id": 90000, "Type": "weapon", "Rarity": 1},
            ],
            "guilditemrequest": {
                "EvolveStone": [{"Rarity": 1, "LimitTotal": 10}],
                "Constants": {"RequestCreateMinute": 720, "RequestAliveMinute": 360},
            },
        }
        records = []
        for key, table in tables.items():
            data = json.dumps(table)
            records.append(f"{key}\n{data}\n1\n{digest(data.encode())}\n")
        (root / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        account = self.store.account
        account.references.directory = root
        with self.assertRaises(PacketError):
            self.call(body, create)
        self.login()
        with self.assertRaises(PacketError):
            self.call(body, create)
        profile = synthetic_snapshot()["profile"]
        profile["GuildMember"] = {"GuildId": 7, "UserId": profile["User"]["Id"]}
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        for invalid in (dict(body, amount=True), dict(body, amount=11), dict(body, itemId=90000)):
            with self.subTest(invalid=invalid), self.assertRaises(PacketError):
                self.call(invalid, create)
        self.assertEqual(self.call(route=listing, native_empty=True)["Requests"], [])
        entry = self.call(body, create)["GuildItemRequest"]
        self.assertEqual((entry["ItemId"], entry["Requested"], entry["Received"]), (80001, 10, 0))
        self.assertEqual(self.call(body, create)["GuildItemRequest"], entry)
        with self.assertRaises(PacketError):
            self.call(dict(body, amount=1), create)
        self.session = BootstrapSession(self.store)
        self.login(reconnect=True)
        listed = self.call(route=listing, native_empty=True)
        self.assertEqual(listed["Requests"], [entry])
        self.assertEqual(listed["ItemsSent"]["Sent"], [])
        self.assertEqual(listed["LastRequestedTime"], entry["DateCreated"])
        start = datetime.fromisoformat(entry["DateCreated"])
        expired = guild_requests.handle(account, listing, None, now=start + timedelta(hours=6))
        self.assertEqual(expired["Requests"], [])
        with self.assertRaises(ValueError):
            guild_requests.handle(account, create, body, "second", start + timedelta(minutes=719))
        next_entry = guild_requests.handle(
            account, create, body, "second", start + timedelta(hours=12)
        )
        self.assertGreater(next_entry["GuildItemRequest"]["Id"], entry["Id"])
        self.assertEqual(account.profile()["User"]["Assets"], profile["User"]["Assets"])

    def test_castle_entry_exit_and_reconnect_use_only_the_saved_local_player(self):
        snapshot = synthetic_snapshot()
        profile = snapshot["profile"]
        profile["User"].update(Id=37, Name="Castle guest")
        profile["GuildMember"] = {"UserId": 37, "GuildId": 8, "Name": "Old name"}
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
            self.db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                ("0" * 64, "synthetic", json.dumps(snapshot["startup_reads"]), "{}"),
            )
        for reconnect in (False, True):
            self.session = BootstrapSession(self.store)
            self.login(reconnect)
            self.db.execute("PRAGMA query_only=ON")
            before = self.db.total_changes
            for body, native in ((None, True), ({}, False)):
                with self.subTest(reconnect=reconnect, native=native):
                    reply = self.call(body, CASTLE_ENTER, native_empty=native)
                    (visitor,) = reply["CastleUsers"]
                    self.assertEqual(reply["HostUserId"], visitor["Id"])
                    self.assertEqual((visitor["Id"], visitor["Name"]), (37, "Castle guest"))
                    self.assertEqual(visitor["Characters"], profile["User"]["Characters"])
                    self.assertEqual(visitor["ItemWeapons"], profile["User"]["ItemWeapons"])
                    self.assertEqual(
                        visitor["RepresentativeCharacterId"], visitor["Characters"][0]["Id"]
                    )
                    self.assertEqual(self.call(body, CASTLE_LEAVE, native_empty=native), {})
            self.assertEqual(self.db.total_changes, before)
            self.db.execute("PRAGMA query_only=OFF")

    def test_castle_requires_sign_in_and_rejects_injected_participants_and_nonmembers(self):
        for route in (CASTLE_ENTER, CASTLE_LEAVE, SCARECROW_INDIVIDUAL, SCARECROW_GUILD):
            with self.subTest(route=route), self.assertRaises(PacketError):
                self.call(route=route, native_empty=True)
        self.login()
        profile = self.store.account.profile()
        for member in (
            None,
            {"UserId": profile["User"]["Id"], "GuildId": 0},
            {"UserId": 999, "GuildId": 7},
        ):
            profile["GuildMember"] = member
            with self.db:
                self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
            for route in (CASTLE_ENTER, SCARECROW_INDIVIDUAL, SCARECROW_GUILD):
                with self.subTest(member=member, route=route), self.assertRaises(PacketError):
                    self.call(route=route, native_empty=True)
        profile["GuildMember"] = {"UserId": profile["User"]["Id"], "GuildId": 7}
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        self.db.execute("PRAGMA query_only=ON")
        for route in (CASTLE_ENTER, CASTLE_LEAVE, SCARECROW_INDIVIDUAL, SCARECROW_GUILD):
            for body in ([], False, {"HostUserId": 42}, {"CastleUsers": []}):
                with self.subTest(route=route, body=body), self.assertRaises(PacketError):
                    self.call(body, route)

    def test_castle_spawns_the_selected_hero_with_equipped_skins_or_falls_back_to_the_party_leader(
        self,
    ):
        self.login()
        profile = synthetic_snapshot()["profile"]
        user = profile["User"]
        leader = user["Characters"][0]
        selected = dict(
            leader,
            Id=42,
            CharacterId=55,
            Weapon1=91,
            Weapon2=None,
            Costume=92,
            EquipCostumes={"1": 93},
        )
        user["Characters"].append(selected)
        user["ItemWeapons"].append(dict(user["ItemWeapons"][0], Id=91))
        user["ItemMiscs"] = [{"Id": 92}, {"Id": 93}, {"Id": 94}]
        profile["GuildMember"] = {"UserId": user["Id"], "GuildId": 7}
        for preference, hero in ((42, selected), (0, leader), (None, leader)):
            user["RepresentativeCharacterId"] = preference
            with self.db:
                self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
            self.db.execute("PRAGMA query_only=ON")
            (visitor,) = self.call(route=CASTLE_ENTER, native_empty=True)["CastleUsers"]
            self.assertEqual(visitor["Characters"], [hero])
            self.assertEqual(visitor["RepresentativeCharacterId"], hero["Id"])
            self.assertEqual(visitor["Party"]["Characters"], [hero["Id"]])
            self.assertEqual(
                [x["Id"] for x in visitor["ItemMiscs"]], [92, 93] if preference else []
            )
            self.assertEqual(
                [x["Id"] for x in visitor["ItemWeapons"]], [91] if preference else [1, 2]
            )
            self.assertNotIn("Assets", visitor)
            self.assertEqual(self.store.account.profile(), profile)
            self.db.execute("PRAGMA query_only=OFF")

    def test_scarecrow_boards_return_all_six_elements_and_preserve_personal_bests(self):
        profile = synthetic_snapshot()["profile"]
        member = {"UserId": profile["User"]["Id"], "GuildId": 8}
        profile["GuildMember"] = member
        self.login()
        empty = {
            "Rankings": [[], [], [], [], [], []],
            "MyRanking": [None] * 6,
            "MyScore": [None] * 6,
        }
        for records, expected in (
            ({}, [None] * 6),
            (
                {
                    "ScarecrowDark": 2**40,
                    "ScarecrowEarth": 44,
                    "ScarecrowBasic": 0,
                    "ScarecrowFire": 22,
                    "ScarecrowIce": 33,
                    "ScarecrowLight": 55,
                },
                [0, 22, 33, 44, 55, 2**40],
            ),
            ({"ScarecrowLight": 8}, [None, None, None, None, 8, None]),
        ):
            member["UserRecords"] = records
            with self.db:
                self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
            self.db.execute("PRAGMA query_only=ON")
            self.call(route=CASTLE_ENTER, native_empty=True)
            for native in (True, False):
                self.assertEqual(
                    self.call({}, SCARECROW_INDIVIDUAL, native), dict(empty, MyScore=expected)
                )
                self.assertEqual(self.call({}, SCARECROW_GUILD, native), empty)
            self.assertEqual(self.store.account.profile(), profile)
            self.db.execute("PRAGMA query_only=OFF")

    def test_attendance_mock_empty_rewards_preserve_fresh_and_imported_state_on_retry_and_reconnect(
        self,
    ):
        for imported in (False, True):
            with self.subTest(imported=imported):
                if imported:
                    snapshot = synthetic_snapshot()
                    profile = snapshot["profile"]
                    profile["GuildMember"] = {
                        "UserId": profile["User"]["Id"],
                        "GuildId": 7,
                        "Cas": 23,
                        "AttendanceCount": 11,
                        "LastAttendanceAt": "2026-11-17T00:00:00+00:00",
                    }
                    profile["UserClaimedReward"]["SyntheticGuildReward"] = {"Pending": [3, 4]}
                    with self.db:
                        self.db.execute(
                            "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                            ("0" * 64, "synthetic", json.dumps(snapshot["startup_reads"]), "{}"),
                        )
                        self.db.execute(
                            "UPDATE local_account SET profile=?", (json.dumps(profile),)
                        )
                profile = self.store.account.profile()
                for reconnect in (False, True):
                    self.store = GuestStore(self.db)
                    self.session = BootstrapSession(self.store)
                    self.login(reconnect)
                    self.db.execute("PRAGMA query_only=ON")
                    before = list(self.db.iterdump())
                    changes = self.db.total_changes
                    for body, native in ((None, True), (None, False), ({}, False), (None, True)):
                        reply = self.call(body, ATTENDANCE_MOCK, native_empty=native)
                        self.assertEqual(reply, {"AddedItems": []})
                    self.assertEqual(self.store.account.profile(), profile)
                    self.assertEqual(list(self.db.iterdump()), before)
                    self.assertEqual(self.db.total_changes, changes)
                    self.db.execute("PRAGMA query_only=OFF")

    def test_attendance_mock_requires_authentication_and_rejects_parameters_without_writes(self):
        before = list(self.db.iterdump())
        changes = self.db.total_changes
        with self.assertRaises(PacketError):
            self.call(route=ATTENDANCE_MOCK, native_empty=True)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)
        self.login()
        self.db.execute("PRAGMA query_only=ON")
        before = list(self.db.iterdump())
        changes = self.db.total_changes
        for body in ([], False, 0, "", {"GuildId": 7}, {"Day": 1}, {"Claim": True}):
            with self.subTest(body=body), self.assertRaises(PacketError):
                self.call(body, ATTENDANCE_MOCK)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)

    def test_authentication_and_exact_parameterless_schema_reject_without_writes(self):
        before = list(self.db.iterdump())
        changes = self.db.total_changes
        with self.assertRaises(PacketError):
            self.call(native_empty=True)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)
        self.login()
        before = list(self.db.iterdump())
        changes = self.db.total_changes
        for body in ([], False, 0, "", {"GuildId": 1}, {"Claim": True}, {"Raid": True}):
            with self.subTest(body=body), self.assertRaises(PacketError):
                self.call(body)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)

    def test_fresh_and_imported_reconnect_reads_hide_notices_without_clearing_saved_rewards(self):
        for imported in (False, True):
            with self.subTest(imported=imported):
                if imported:
                    snapshot = synthetic_snapshot()
                    profile = snapshot["profile"]
                    profile["GuildMember"] = {"GuildId": 7, "SyntheticPendingReward": 23}
                    profile["UserClaimedReward"]["SyntheticGuildReward"] = {"Pending": [3, 4]}
                    with self.db:
                        self.db.execute(
                            "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                            ("0" * 64, "synthetic", json.dumps(snapshot["startup_reads"]), "{}"),
                        )
                        self.db.execute(
                            "UPDATE local_account SET profile=?", (json.dumps(profile),)
                        )
                profile = self.store.account.profile()
                for reconnect in (False, True):
                    self.session = BootstrapSession(self.store)
                    self.login(reconnect)
                    self.db.execute("PRAGMA query_only=ON")
                    before = list(self.db.iterdump())
                    changes = self.db.total_changes
                    for body, native in ((None, True), (None, False), ({}, False)):
                        reply = self.call(body, native_empty=native)
                        self.assertEqual(set(reply), {"Raid", "Meteor", "PunchKing", "GuildWar"})
                        self.assertTrue(all(value is False for value in reply.values()))
                    self.assertEqual(self.store.account.profile(), profile)
                    self.assertEqual(list(self.db.iterdump()), before)
                    self.assertEqual(self.db.total_changes, changes)
                    self.db.execute("PRAGMA query_only=OFF")

    def test_raid_preparation_requires_sign_in_and_exact_boolean_cache_hint(self):
        before = list(self.db.iterdump())
        changes = self.db.total_changes
        with self.assertRaises(PacketError):
            self.call({"IsPartial": False}, RAID_PREPARATION)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)
        self.login()
        before = list(self.db.iterdump())
        changes = self.db.total_changes
        for body in (
            None,
            {},
            [],
            False,
            {"IsPartial": 0},
            {"IsPartial": "false"},
            {"IsPartial": None},
            {"isPartial": False},
            {"IsPartial": False, "Claim": True},
            {"IsPartial": True, "Reset": True},
        ):
            with self.subTest(body=body), self.assertRaises(PacketError):
                self.call(body, RAID_PREPARATION)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)

    def test_raid_preparation_reconnects_skip_claim_without_resetting_any_saved_resource(self):
        for imported in (False, True):
            with self.subTest(imported=imported):
                if imported:
                    snapshot = synthetic_snapshot()
                    with self.db:
                        self.db.execute(
                            "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                            ("0" * 64, "synthetic", json.dumps(snapshot["startup_reads"]), "{}"),
                        )
                        self.db.execute(
                            "UPDATE local_account SET profile=?",
                            (json.dumps(snapshot["profile"]),),
                        )
                profile = self.store.account.profile()
                profile["GuildMember"] = {"GuildId": 7, "SyntheticPendingReward": 23}
                profile["UserRaid"] = {
                    "Raid": {"SyntheticPendingSeasonReward": 12},
                    "SeasonClaimed": False,
                    "PunchKingCoins": 456,
                    "PickAxeCount": 42,
                }
                with self.db:
                    self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
                for reconnect in (False, True):
                    self.session = BootstrapSession(self.store)
                    self.login(reconnect)
                    self.db.execute("PRAGMA query_only=ON")
                    before = list(self.db.iterdump())
                    changes = self.db.total_changes
                    for partial in (False, True, False):
                        reply = self.call({"IsPartial": partial}, RAID_PREPARATION)
                        self.assertEqual(reply, {"ClaimRaidSeasonReward": False})
                        self.assertNotIn("UserRaid", reply)
                        self.assertNotIn("AddedItems", reply)
                    self.assertEqual(self.store.account.profile(), profile)
                    self.assertEqual(list(self.db.iterdump()), before)
                    self.assertEqual(self.db.total_changes, changes)
                    self.db.execute("PRAGMA query_only=OFF")
                before = list(self.db.iterdump())
                for route in (
                    "/guild-raid2/claim-season-rewards",
                    "/guild-raid2/abandon-stage",
                ):
                    with self.subTest(route=route), self.assertRaises(PacketError):
                        self.call({}, route)
                self.assertEqual(list(self.db.iterdump()), before)

    def test_own_guild_view_preserves_member_and_exposes_only_a_named_local_placeholder(self):
        self.login()
        self.assertEqual(
            self.call(None, OWN_GUILD),
            {"Hash": 0, "Guild": None, "GuildMember": None, "GuildMembers": []},
        )
        profile = self.store.account.profile()
        member = {
            "UserId": profile["User"]["Id"],
            "GuildId": 7,
            "Name": "Saved member",
            "Cas": 9,
            "Achievement": {"Id": 1, "Points": 30, "Rewarded": [2]},
        }
        profile["GuildMember"] = member
        snapshot = synthetic_snapshot()
        with self.db:
            self.db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                ("0" * 64, "synthetic", json.dumps(snapshot["startup_reads"]), "{}"),
            )
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        self.db.execute("PRAGMA query_only=ON")
        before = list(self.db.iterdump())
        changes = self.db.total_changes
        reply = self.call({"Hash": 0}, OWN_GUILD)
        self.assertEqual(reply["Guild"]["Id"], 7)
        self.assertEqual(reply["Guild"]["Name"], "Local guild")
        self.assertEqual(reply["Guild"]["MemberCount"], 1)
        self.assertEqual(reply["Guild"]["Achievement"], {"Id": 1, "Points": 30})
        self.assertEqual(reply["Guild"]["Notices"], {"Notice": [], "RepresentativeNotice": 0})
        self.assertEqual(reply["GuildMember"], member)
        self.assertEqual(reply["GuildMembers"], [member])
        self.assertEqual(reply["Applicants"], [])
        self.assertEqual(reply["DismissedMasterName"], "")
        self.assertGreater(reply["Hash"], 0)
        self.assertEqual(self.call({"Hash": reply["Hash"]}, OWN_GUILD), reply)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)
        self.db.execute("PRAGMA query_only=OFF")
        member.update(Name="Updated member", Cas=10)
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        before = list(self.db.iterdump())
        changed = self.call({"Hash": reply["Hash"]}, OWN_GUILD)
        self.assertNotEqual(changed["Hash"], reply["Hash"])
        self.assertEqual(changed["GuildMembers"], [member])
        self.assertEqual(list(self.db.iterdump()), before)

    def test_own_guild_cache_hint_and_saved_membership_validation_never_repair_or_write(self):
        self.login()
        before = list(self.db.iterdump())
        for body in (
            [],
            False,
            0,
            {"Hash": True},
            {"Hash": "0"},
            {"Hash": 0x80000000},
            {"Claim": True},
        ):
            with self.subTest(body=body), self.assertRaises(PacketError):
                self.call(body, OWN_GUILD)
        self.assertEqual(list(self.db.iterdump()), before)
        for cache_hint in (None, {}, {"Hash": None}, {"Hash": -1}, {"Hash": 0x7FFFFFFF}):
            self.assertIsNone(self.call(cache_hint, OWN_GUILD)["Guild"])
        profile = self.store.account.profile()
        for invalid in (
            [],
            {"UserId": 2, "GuildId": 7},
            {"UserId": True, "GuildId": 7},
            {"UserId": 1, "GuildId": True},
            {"UserId": 1, "GuildId": -1},
            {"UserId": 1, "GuildId": 7, "Achievement": []},
            {"UserId": 1, "GuildId": 7, "Achievement": {"Id": 1, "Points": False}},
        ):
            with self.subTest(member=invalid):
                profile["GuildMember"] = invalid
                with self.db:
                    self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
                before = list(self.db.iterdump())
                changes = self.db.total_changes
                with self.assertRaises(PacketError):
                    self.call({"Hash": None}, OWN_GUILD)
                self.assertEqual(list(self.db.iterdump()), before)
                self.assertEqual(self.db.total_changes, changes)
