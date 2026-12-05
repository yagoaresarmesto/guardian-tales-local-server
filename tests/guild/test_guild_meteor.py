# SPDX-License-Identifier: Apache-2.0
"""Guild meteor protocol, pickaxe economy and season isolation."""

import copy
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from guardian_tales.accounts.snapshots import CLIENT
from guardian_tales.modes.guild import guild_meteor as meteor
from guardian_tales.modes.guild import meteor_calendar
from guardian_tales.modes.guild.guild_meteor import CATALOG, ROUTE
from guardian_tales.modes.guild.raid_static import compress, digest, source_tables
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import PacketError, encode_packet
from tests.account.test_snapshots import request, synthetic_snapshot


class GuildMeteorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.catalog = {
            "client": CLIENT,
            "fresh_local": True,
            "seasons": [
                {"id": 7, "from": "2026-10-01T00:00:00Z"},
                {"id": 8, "from": "2026-11-19T00:00:00Z"},
            ],
        }
        self.write_catalog()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = GuestStore(self.db, self.root)
        self.session = BootstrapSession(self.store)
        self.now = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)
        clock = patch(
            "guardian_tales.modes.guild.guild_meteor.utc_now", side_effect=lambda: self.now
        )
        clock.start()
        self.addCleanup(clock.stop)

    def write_catalog(self):
        (self.root / CATALOG).write_text(json.dumps(self.catalog))

    def test_calendar_keeps_selected_season_and_bootstrap_checksum_in_sync(self):
        periods = [
            {
                "Id": i + 100,
                "From": {"KakaoGlobal": "2026-11-17 0:00:00"},
                "To": {"KakaoGlobal": "2026-11-25 23:59:59"},
                "forTest": i,
            }
            for i in (7, 8)
        ]
        rows = {
            "guildmeteor": {"Seasons": [{"Id": i, "SeasonId": i + 100} for i in (7, 8)]},
            "seasondate": {"EventPeriod": periods},
            "__checksum__": "original",
        }
        rendered = [
            f"{name}\n{text}\n1\n{digest(text.encode())}\n"
            for name, value in rows.items()
            for text in [value if isinstance(value, str) else json.dumps(value)]
        ]
        source = compress("".join(rendered).encode())
        (self.root / "static_data_get.bin").write_bytes(source)
        refs = self.store.references
        start = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)
        with patch.object(meteor_calendar, "datetime", wraps=datetime) as clock:
            clock.now.return_value = start
            meteor_calendar.apply(refs, {"season": 8, "revision": 0})
        self.assertEqual(meteor.current_season(refs, start), 8)
        self.assertEqual(meteor.current_season(refs, self.now.replace(day=17)), 7)
        with self.assertRaises(meteor_calendar.MeteorChanged):
            meteor_calendar.apply(refs, {"season": 7, "revision": 0})

        def parent(refs, name, request):
            self.assertEqual(name, "static_data_get.bin")
            return source

        updated = meteor_calendar.bootstrap_seed(refs, "static_data_get.bin", {}, parent)
        table = source_tables(updated)
        calendar = json.loads(table["seasondate"][1])["EventPeriod"]
        self.assertEqual(calendar[0]["From"]["KakaoGlobal"], "2000-01-01T00:00:00+00:00")
        self.assertEqual(calendar[1]["From"]["KakaoGlobal"], start.isoformat())
        checksum = table["__checksum__"][1]
        response = meteor_calendar.bootstrap_seed(
            refs, "static_data_check.bin", {"Checksum": checksum}, parent
        )
        self.assertTrue(json.loads(response)["UpToDate"])

    def install(self, imported=True):
        profile = synthetic_snapshot()["profile"]
        profile["GuildMember"] = {"UserId": profile["User"]["Id"], "GuildId": 7}
        profile["UserRaid"] = {"Raid": None, "PickAxeCount": 17, "PunchKingCoins": 99}
        with self.db:
            if imported:
                self.db.execute(
                    "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                    ("0" * 64, "synthetic", "{}", "{}"),
                )
            else:
                self.db.execute("INSERT INTO prologue_selection VALUES(1,'synthetic','{}')")
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        self.session.handle(
            request(
                "/auth/sign-in", {"AuthKind": 0, "AccessToken": "synthetic", "Reconnect": False}
            )
        )
        return profile

    def call(self, value, route=ROUTE):
        return read_json_body(
            parse_packet(encode_packet(self.session.handle(request(route, value))))
        )

    def install_actions(self, axes=0):
        profile = self.install()
        profile["UserRaid"]["PickAxeCount"] = axes
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        meteor.create_tables(self.db)
        content = {
            "Seasons": [{"Id": i, "Meteors": [1, 2], "MeteorMissions": [501, 502]} for i in (7, 8)],
            "Missions": [
                {"Id": i, "GroupId": i, "Type": typ, "ResetType": "Daily", "PickAxe": 1, "Value": 1}
                for i, typ in [(501, "GuildAttendance"), (502, "ReceiveGift")]
            ],
            "Meteors": [{"Id": 1, "Durability": 150}, {"Id": 2, "Durability": 100}],
            "PowerGauge": [{"GaugePoint": 120}],
            "Constants": {"BasePowerGauge": 100, "MaxPickAxeCount": 3},
            "PickRewards": [{"Rewards": [{"ItemId": 70001, "Amount": 7}]}],
        }
        parts = []
        for name, value in (("guildmeteor", content), ("items", [{"Id": 70001, "Type": "goods"}])):
            value = json.dumps(value)
            parts.extend((name, value, "1", digest(value.encode())))
        (self.root / "static_data_get.bin").write_bytes(
            compress(("\n".join(parts) + "\n").encode())
        )
        return self.store.account

    def test_attendance_claim_and_excavation_survive_retries_and_refresh(self):
        account = self.install_actions()

        def claim(key):
            return meteor.handle(account, meteor.CLAIM, {"missionIds": [501]}, key)

        mission = meteor.attendance(account)["UserMission"]
        self.assertEqual(mission["Event"]["501"]["Value"], 1)
        self.assertEqual(meteor.attendance(account)["UserMission"], mission)
        self.assertEqual(claim("pick")["UserRaid"]["PickAxeCount"], 1)
        self.assertEqual(claim("pick")["UserRaid"]["PickAxeCount"], 1)
        self.assertTrue(meteor.attendance(account)["UserMission"]["Event"]["501"]["Rewarded"])
        self.assertEqual(claim("pick-again")["UserRaid"]["PickAxeCount"], 1)
        before = account.profile()["User"]["Assets"][0]["Amount"]
        body = {"MeteorId": 1, "Power": 120}
        hit = meteor.handle(account, meteor.EXCAVATE, body, "swing")
        self.assertEqual(hit["UserRaid"]["PickAxeCount"], 0)
        self.assertEqual(hit["GuildRaid"]["MeteorStatus"][0]["RemainGauge"], 30)
        self.assertEqual(hit["AddedItems"][0]["Amount"], 7)
        self.assertEqual(meteor.handle(account, meteor.EXCAVATE, body, "swing"), hit)
        self.assertEqual(account.profile()["User"]["Assets"][0]["Amount"], before + 7)
        reopened = GuestStore(self.db, self.root).account
        for hint in (None, 1):
            self.assertEqual(
                meteor.handle(reopened, meteor.REFRESH, {"MeteorId": hint}),
                {"GuildRaid": hit["GuildRaid"]},
            )
        for payload, key in [(body, "new-swing"), (dict(body, MeteorId=2), "swing")]:
            with self.assertRaises(ValueError):
                meteor.handle(reopened, meteor.EXCAVATE, payload, key)

    def test_signed_in_packet_path_from_guild_checkin_to_claim_and_swing(self):
        self.install_actions()

        def send(sequence, route, body):
            packet = request(route, body)
            packet["sequence_id"] = sequence
            return read_json_body(parse_packet(encode_packet(self.session.handle(packet))))

        check_in = send(20, "/guild/claim-guild-daily-attendance", {})
        self.assertEqual(check_in["UserMission"]["Event"]["501"]["Value"], 1)
        self.assertEqual(
            send(21, meteor.CLAIM, {"missionIds": [501]})["UserRaid"]["PickAxeCount"], 1
        )
        swing = send(22, meteor.EXCAVATE, {"MeteorId": 1, "Power": 120})
        self.assertEqual(swing["AddedItems"][0]["Amount"], 7)
        self.assertEqual(
            send(23, meteor.REFRESH, {"MeteorId": None})["GuildRaid"], swing["GuildRaid"]
        )

    def test_wrong_mission_power_and_expired_counts_do_not_change_save(self):
        account = self.install_actions(1)
        meteor.attendance(account)
        for route, payload in [
            (meteor.CLAIM, {"missionIds": [501, 502]}),
            (meteor.CLAIM, {"missionIds": [501, 501]}),
            (meteor.EXCAVATE, {"MeteorId": 1, "Power": 999}),
            (meteor.REFRESH, {"MeteorId": 999}),
            (meteor.EXCAVATE, {"MeteorId": True, "Power": 100}),
            (meteor.CLAIM, {"MissionIds": [501]}),
        ]:
            before = list(self.db.iterdump())
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                meteor.handle(account, route, payload, "invalid")
            self.assertEqual(before, list(self.db.iterdump()))
        # The next day is also a new season in this fixture.
        self.now = datetime(2026, 11, 19, 12, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            meteor.handle(account, meteor.CLAIM, {"missionIds": [501]}, "too-late")
        mission = meteor.attendance(account)["UserMission"]["Event"]["501"]
        self.assertTrue(mission["ExpireAt"].startswith("2026-11-20"))
        self.assertEqual(
            meteor.handle(account, meteor.CLAIM, {"missionIds": [501]}, "new-day")["UserRaid"][
                "PickAxeCount"
            ],
            2,
        )

    def test_all_rocks_excavated_convert_spares_once_and_season_rollover(self):
        account = self.install_actions(4)
        for i, rock in enumerate((1, 1, 2)):
            result = meteor.handle(
                account, meteor.EXCAVATE, {"MeteorId": rock, "Power": 100}, f"hit-{i}"
            )
        self.assertEqual(result["UserRaid"]["PickAxeCount"], 0)
        self.assertEqual(len(result["AddedItems"]), 2)
        member = next(iter(result["GuildRaid"]["ExcavationStatus"].values()))
        self.assertEqual((member["Damage"], member["TryCount"]), (250, 3))
        self.assertTrue(all(rock["ExtractedAt"] for rock in result["GuildRaid"]["MeteorStatus"]))
        meteor.attendance(account)
        redeemed = meteor.handle(account, meteor.CLAIM, {"missionIds": [501]}, "convert")
        self.assertEqual(
            (redeemed["UserRaid"]["PickAxeCount"], len(redeemed["AddedItems"])), (0, 1)
        )
        self.now = datetime(2026, 11, 19, tzinfo=timezone.utc)
        later = meteor.enter(account, {"IsPartial": False})
        self.assertEqual(later["GuildRaid"]["MeteorStatus"], [])
        self.assertEqual(later["UserRaid"]["PickAxeCount"], 0)
        self.assertEqual(account.profile()["UserRaid"]["PunchKingCoins"], 99)

    def test_native_entry_collections_and_both_cache_hints_preserve_account_and_currencies(self):
        profile = self.install()
        self.db.execute("PRAGMA query_only=ON")
        before, writes = list(self.db.iterdump()), self.db.total_changes
        for partial in (False, True, False):
            result = self.call({"IsPartial": partial})
            self.assertEqual(
                result["GuildRaid"],
                {"GuildId": 7, "MeteorSeasonId": 7, "MeteorStatus": [], "ExcavationStatus": {}},
            )
            self.assertEqual(result["MeteorExcavation"], [])
            self.assertEqual(result["AddedItems"], [])
            self.assertEqual(
                result["UserRaid"],
                {"UserId": profile["User"]["Id"], "MeteorSeasonId": 7, "MeteorClaimed": []},
            )
            self.assertNotIn("PickAxeCount", result["UserRaid"])
        self.assertEqual(self.store.account.profile(), profile)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, writes)

    def test_fresh_registered_guest_and_reconnect_roll_over_to_the_latest_started_season(self):
        profile = self.install(False)
        self.assertEqual(self.call({"IsPartial": False})["GuildRaid"]["MeteorSeasonId"], 7)
        self.now = datetime(2026, 11, 19, tzinfo=timezone.utc)
        self.store = GuestStore(self.db, self.root)
        self.session = BootstrapSession(self.store)
        self.session.handle(
            request("/auth/sign-in", {"AuthKind": 0, "AccessToken": "synthetic", "Reconnect": True})
        )
        self.assertEqual(self.call({"IsPartial": True})["GuildRaid"]["MeteorSeasonId"], 8)
        self.assertEqual(self.store.account.profile(), profile)

    def test_authentication_exact_schema_and_invalid_mutations_remain_guarded(self):
        with self.assertRaises(PacketError):
            self.call({"IsPartial": False})
        self.install()
        before = list(self.db.iterdump())
        for body in (
            None,
            {},
            [],
            {"isPartial": False},
            {"IsPartial": 0},
            {"IsPartial": False, "Claim": True},
        ):
            with self.subTest(body=body), self.assertRaises(PacketError):
                self.call(body)
        for route in ("/guild-meteor/excavate", "/guild-meteor/claim-pickaxe"):
            with self.assertRaises(PacketError):
                self.call({}, route)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_missing_membership_saved_progress_and_bad_catalogs_reject_without_repair(self):
        original = self.install()
        for mutate in (
            lambda p: p.update(GuildMember=None),
            lambda p: p["GuildMember"].update(UserId=1),
            lambda p: p["UserRaid"].update(MeteorSeasonId=7),
            lambda p: p["UserRaid"].update(MeteorClaimed=[3]),
        ):
            profile = copy.deepcopy(original)
            mutate(profile)
            with self.db:
                self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
            before = list(self.db.iterdump())
            with self.assertRaises(PacketError):
                self.call({"IsPartial": False})
            self.assertEqual(list(self.db.iterdump()), before)
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(original),))
        for mutate in (
            lambda c: c.update(fresh_local=False),
            lambda c: c["seasons"].append(c["seasons"][0]),
            lambda c: c["seasons"][0].update(id=True),
            lambda c: c["seasons"][0].update(**{"from": "2026-01-01"}),
        ):
            previous = self.catalog
            self.catalog = copy.deepcopy(previous)
            mutate(self.catalog)
            self.write_catalog()
            with self.assertRaises(PacketError):
                self.call({"IsPartial": False})
            self.catalog = previous
        (self.root / CATALOG).unlink()
        with self.assertRaises(PacketError):
            self.call({"IsPartial": False})
