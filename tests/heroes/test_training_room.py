# SPDX-License-Identifier: Apache-2.0
"""Training Room entry preserves saved slots, benefits, inventory and cooldowns."""

import copy
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from guardian_tales.heroes.training_room import (
    BOOST_FIELDS,
    JOIN,
    LEAVE,
    REACTIVATE,
    REACTIVATE_V2,
    ROUTE,
)
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import Packet, PacketError, encode_packet
from guardian_tales.settlement.village import MAX_REVISION
from tests.account.test_snapshots import synthetic_snapshot


def saved_slots():
    return {
        str(ident): {
            "Id": ident,
            "CharacterId": 1 if ident == 1 else 0,
            "ItemId": 1 if ident in (2, 5) else 0,
            "NextReactivateTime": (
                None
                if ident == 1
                else "2020-02-03T04:05:06+00:00" if ident % 2 else "2099-02-03T04:05:06+09:00"
            ),
            **{key: (ident + index) % 2 == 0 for index, key in enumerate(BOOST_FIELDS)},
            "PreservedMetadata": {"Value": ident},
        }
        for ident in range(1, 7)
    }


class TrainingRoomTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=os.environ.get("GT_TEST_TMP"))
        self.root = Path(self.temporary.name)
        self.path = self.root / "server.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.store = GuestStore(self.db, self.root)
        snapshot = synthetic_snapshot()
        snapshot["profile"]["User"]["TrainingSlots"] = saved_slots()
        with self.db:
            self.db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                ("0" * 64, "synthetic", json.dumps(snapshot["startup_reads"]), "{}"),
            )
        self.save(snapshot["profile"])
        self.open_session()

    def tearDown(self):
        self.db.close()
        self.temporary.cleanup()

    def save(self, profile):
        with self.db:
            self.db.execute("UPDATE local_account SET profile=? WHERE id=1", (json.dumps(profile),))

    def open_session(self):
        self.store = GuestStore(self.db, self.root)
        self.session = BootstrapSession(self.store)
        self.call(
            {"AuthKind": 0, "AccessToken": "synthetic-only", "Reconnect": True}, "/auth/sign-in"
        )

    def call(self, body=None, route=ROUTE, *, sequence=2101):
        packet = parse_packet(
            encode_packet(
                Packet(0, json.dumps(body).encode(), body_type=1, api=route, sequence_id=sequence)
            )
        )
        return read_json_body(parse_packet(encode_packet(self.session.handle(packet))))

    def assert_read(self, body=None):
        before, changes = list(self.db.iterdump()), self.db.total_changes
        profile = self.store.account.profile()
        expected = {"User": {key: profile["User"][key] for key in ("Id", "Cas", "TrainingSlots")}}
        self.assertEqual(self.call(body), expected)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)
        return expected

    def reject(self, body=None):
        before, changes = list(self.db.iterdump()), self.db.total_changes
        with self.assertRaises(PacketError):
            self.call(body)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)

    def test_imported_active_and_empty_slots_return_current_compact_user_without_changes(self):
        expected = self.assert_read()
        self.assertEqual(expected["User"]["TrainingSlots"], saved_slots())
        self.assertNotIn("Characters", expected["User"])
        self.assertNotIn("ItemWeapons", expected["User"])

    def test_native_empty_transport_null_and_empty_object_frames_are_equivalent(self):
        expected = self.assert_read()
        self.assertEqual(self.assert_read({}), expected)
        request = parse_packet(
            encode_packet(Packet(0, b"", body_type=0, api=ROUTE, sequence_id=2102))
        )
        before, changes = list(self.db.iterdump()), self.db.total_changes
        self.assertEqual(
            read_json_body(parse_packet(encode_packet(self.session.handle(request)))), expected
        )
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, changes)

    def test_query_only_database_keeps_assignments_benefits_cooldowns_and_all_saved_rows(self):
        self.db.execute("PRAGMA query_only=ON")
        self.assert_read()
        self.assert_read({})

    def test_empty_saved_map_does_not_initialize_or_unlock_training_slots(self):
        profile = self.store.account.profile()
        profile["User"]["TrainingSlots"] = {}
        self.save(profile)
        self.assertEqual(self.assert_read()["User"]["TrainingSlots"], {})

    def test_expired_future_nullable_and_fractional_timezone_values_are_preserved_verbatim(self):
        profile = self.store.account.profile()
        for ident, stamp in enumerate(
            (
                None,
                "0001-01-01T00:00:00+00:00",
                "2020-01-01T00:00:00Z",
                "2099-12-31T12:00:00+09:00",
                "2026-11-20T12:00:00.1234567+00:00",
                "2026-11-20T00:00:00-07:30",
            ),
            1,
        ):
            profile["User"]["TrainingSlots"][str(ident)]["NextReactivateTime"] = stamp
        self.save(profile)
        self.assert_read()

    def test_sparse_native_records_and_unknown_fields_are_retained_without_filling_defaults(self):
        profile = self.store.account.profile()
        profile["User"]["TrainingSlots"] = {"1": {"Id": 1, "FutureMetadata": [1, 2]}}
        self.save(profile)
        self.assertEqual(
            self.assert_read()["User"]["TrainingSlots"], profile["User"]["TrainingSlots"]
        )

    def test_bad_parameters_cannot_unlock_join_leave_or_reactivate_slots(self):
        for body in (True, False, 0, "", [], {"IsPartial": False}, {"SlotId": 1}, {"UserId": 1}):
            self.reject(body)

    def test_invalid_saved_owner_revision_and_slot_identity_reject_without_repairs(self):
        original = self.store.account.profile()
        for mutate in (
            lambda p: p["User"].update(Id=True),
            lambda p: p["User"].update(Cas=True),
            lambda p: p["User"].update(Cas=-1),
            lambda p: p["User"].update(Cas=MAX_REVISION + 1),
            lambda p: p["User"].update(TrainingSlots=None),
            lambda p: p["User"].update(TrainingSlots=[]),
            lambda p: p["User"]["TrainingSlots"].update({"01": {"Id": 1}}),
            lambda p: p["User"]["TrainingSlots"]["1"].update(Id=2),
            lambda p: p["User"]["TrainingSlots"]["1"].update(Id=True),
            lambda p: p["User"]["TrainingSlots"].update({"2": None}),
        ):
            profile = copy.deepcopy(original)
            mutate(profile)
            self.save(profile)
            self.reject()

    def test_invalid_assignment_flags_and_cooldown_types_reject_without_writes(self):
        original = self.store.account.profile()
        for field, value in (
            ("CharacterId", True),
            ("CharacterId", -1),
            ("CharacterId", "1"),
            ("ItemId", 1.0),
            ("ItemId", None),
            ("ItemId", 0x80000000),
            ("IsEvolve", 1),
            ("IsMyth", None),
            ("IsEngraving", "true"),
            ("NextReactivateTime", True),
            ("NextReactivateTime", "invalid"),
            ("NextReactivateTime", "2026-11-20T12:00:00"),
        ):
            profile = copy.deepcopy(original)
            profile["User"]["TrainingSlots"]["1"][field] = value
            self.save(profile)
            self.reject()

    def test_reopening_repetition_and_response_mutation_cannot_change_saved_training_data(self):
        expected = self.assert_read()
        reply = self.call()
        reply["User"]["TrainingSlots"]["1"]["CharacterId"] = 99
        self.assertEqual(self.call(), expected)
        self.db.close()
        self.db = sqlite3.connect(self.path)
        self.open_session()
        self.assertEqual(self.assert_read(), expected)

    def test_response_size_stays_independent_of_inventory_and_maximum_revision_can_be_read(self):
        profile = self.store.account.profile()
        profile["User"]["Cas"] = MAX_REVISION
        self.save(profile)
        before = len(json.dumps(self.assert_read()))
        profile["User"]["ItemStackables"] = [{"Id": i, "Amount": 3} for i in range(10000, 11000)]
        self.save(profile)
        self.assertEqual(len(json.dumps(self.assert_read())), before)

    def test_authentication_prologue_and_mutating_room_routes_remain_guarded(self):
        self.session.signed_in = False
        self.reject()
        self.open_session()
        for route in (
            JOIN,
            LEAVE,
            "/training-room/unlock",
            REACTIVATE,
            REACTIVATE_V2,
        ):
            before = list(self.db.iterdump())
            with self.assertRaises(PacketError):
                self.call({}, route)
            self.assertEqual(list(self.db.iterdump()), before)
        with sqlite3.connect(":memory:") as db:
            account = GuestStore(db, self.root).account
            before = list(db.iterdump())
            with self.assertRaises(ValueError):
                account.read(ROUTE)
            self.assertEqual(list(db.iterdump()), before)
            account.complete_prologue(
                "Initial",
                {
                    "IsMale": True,
                    "VoiceType": 0,
                    "Weapon1ItemId": 101,
                    "Weapon2ItemId": 102,
                    "BobLindaQuestGrade": 0,
                },
            )
            self.assertEqual(account.read(ROUTE)["User"]["TrainingSlots"], {})

    def assignment_fixture(self):
        tables = {
            "trainingroom": {
                "Constants": {
                    "ReactivateSec": 86400,
                    "ReactivateWeaponSec": 432000,
                    "ReactivateMerchSec": 86400,
                },
                "SlotOptions": [
                    {"SlotId": 1, "SlotType": "Hero"},
                    {"SlotId": 2, "SlotType": "Weapon", "Type": "WeaponItemLevel", "Value": 1},
                    {"SlotId": 3, "SlotType": "Merch"},
                    {"SlotId": 4, "SlotType": "Hero"},
                    {"SlotId": 5, "SlotType": "Weapon"},
                    {"SlotId": 6, "SlotType": "Merch"},
                    {"SlotId": 7, "SlotType": "Hero"},
                ],
            },
            "items": [
                {"Id": 100, "Type": "weapon", "ExclusiveCharacterId": 7},
                {"Id": 101, "Type": "weapon"},
                {"Id": 200, "Type": "merch"},
                {"Id": 201, "Type": "merchenhance"},
            ],
            "weaponenhance": {"LevelExps": [{"Level": 0, "TotalExps": 100}]},
        }
        (self.root / "static_data_get.bin").write_bytes(
            compress(
                "".join(
                    f"{key}\n{data}\n1\n{digest(data.encode())}\n"
                    for key, value in tables.items()
                    for data in (json.dumps(value),)
                ).encode()
            )
        )
        profile = self.store.account.profile()
        user = profile["User"]
        user["Characters"].append(dict(user["Characters"][0], Id=200))
        user["TrainingSlots"]["4"]["NextReactivateTime"] = "2020-01-01T00:00:00Z"
        self.save(profile)
        return profile

    def test_join_and_leave_keep_growth_and_retry_safely(self):
        original = self.assignment_fixture()
        body = {"SlotId": 4, "SlotType": 0, "Id": 200}
        joined = self.call(body, JOIN, sequence=301)
        expected = copy.deepcopy(original)
        expected["User"]["TrainingSlots"]["4"]["CharacterId"] = 200
        expected["User"]["Cas"] += 1
        self.assertEqual(joined["User"]["TrainingSlots"], expected["User"]["TrainingSlots"])
        self.assertEqual(self.store.account.profile(), expected)
        changes = self.db.total_changes
        self.assertEqual(self.call(dict(reversed(list(body.items()))), JOIN, sequence=301), joined)
        self.assertEqual(self.db.total_changes, changes)

        self.open_session()
        self.assertEqual(self.assert_read(), joined)
        left = self.call({"SlotId": 4}, LEAVE, sequence=302)
        self.assertEqual(left["User"]["TrainingSlots"]["4"]["CharacterId"], 0)
        self.assertGreater(
            left["User"]["TrainingSlots"]["4"]["NextReactivateTime"], "2020-01-01T00:00:00Z"
        )
        self.assertEqual(left["User"]["Cas"], joined["User"]["Cas"] + 1)
        self.assertEqual(self.call(body, JOIN, sequence=301), left)
        with self.assertRaisesRegex(PacketError, "cooling down"):
            self.call(body, JOIN, sequence=303)
        self.assertEqual(self.assert_read(), left)

    def test_join_rejects_other_slots_unknown_heroes_and_duplicate_assignments(self):
        self.assignment_fixture()
        body = {"SlotId": 4, "SlotType": "Hero", "Id": 200}
        before = list(self.db.iterdump())
        for changes in (
            {"SlotId": 1},
            {"SlotId": 2},
            {"SlotId": 6},
            {"SlotId": 7},
            {"SlotType": "Weapon"},
            {"Id": 1},
            {"Id": 9999},
            {"Id": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(PacketError):
                self.call(dict(body, **changes), JOIN, sequence=401)
        with self.assertRaises(PacketError):
            self.call({"SlotId": 7}, LEAVE, sequence=402)
        self.assertEqual(list(self.db.iterdump()), before)
        self.session.signed_in = False
        with self.assertRaises(PacketError):
            self.call(body, JOIN, sequence=401)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_weapon_and_merch_use_the_right_inventory_and_cooldown(self):
        for slot, kind, inventory, spec, cooldown in (
            (2, "Weapon", "ItemWeapons", 100, 432000),
            (3, "Merch", "ItemMiscs", 200, 86400),
        ):
            with self.subTest(kind=kind):
                profile = self.assignment_fixture()
                user = profile["User"]
                user[inventory] = [{"Id": 99, "ItemId": spec, "Amount": 1, "Experience": 100}]
                saved = user["TrainingSlots"][str(slot)]
                saved.update(ItemId=0, NextReactivateTime=None)
                self.save(profile)
                body = {"SlotType": kind, "SlotId": slot, "Id": 99}
                joined = self.call(body, JOIN, sequence=slot * 100)
                saved["ItemId"] = 99
                user["Cas"] += 1
                self.assertEqual(joined["User"]["TrainingSlots"], user["TrainingSlots"])
                self.assertEqual(self.store.account.profile(), profile)
                before = datetime.now(timezone.utc).replace(microsecond=0)
                left = self.call({"SlotId": slot}, LEAVE, sequence=slot * 100 + 1)
                after = datetime.now(timezone.utc)
                stamp = datetime.fromisoformat(
                    left["User"]["TrainingSlots"][str(slot)]["NextReactivateTime"]
                )
                self.assertLessEqual(before + timedelta(seconds=cooldown), stamp)
                self.assertLessEqual(stamp, after + timedelta(seconds=cooldown))
                saved.update(ItemId=0, NextReactivateTime=stamp.isoformat())
                user["Cas"] += 1
                self.assertEqual(self.store.account.profile(), profile)
                self.assertEqual(self.call(body, JOIN, sequence=slot * 100), left)
                with self.assertRaisesRegex(PacketError, "cooling down"):
                    self.call(body, JOIN, sequence=slot * 100 + 2)

    def test_item_training_rejects_unowned_ineligible_and_already_assigned_copies(self):
        profile = self.assignment_fixture()
        user = profile["User"]
        user["ItemWeapons"] = [
            {"Id": 91, "ItemId": 100, "Amount": 1, "Experience": 100},
            {"Id": 92, "ItemId": 100, "Amount": 1, "Experience": 99},
            {"Id": 93, "ItemId": 101, "Amount": 1, "Experience": 100},
        ]
        user["ItemMiscs"] = [
            {"Id": 94, "ItemId": 201, "Amount": 1},
            {"Id": 95, "ItemId": 200, "Amount": 1},
        ]
        user["TrainingSlots"]["2"].update(ItemId=0, NextReactivateTime=None)
        user["TrainingSlots"]["5"]["ItemId"] = 91
        user["TrainingSlots"]["6"]["ItemId"] = 95
        self.save(profile)
        before = list(self.db.iterdump())
        for slot, kind, ident in (
            (2, "Weapon", 91),
            (2, "Weapon", 92),
            (2, "Weapon", 93),
            (2, "Weapon", 99),
            (3, "Merch", 94),
            (3, "Merch", 95),
            (2, "Merch", 93),
            (6, "Merch", 91),
        ):
            with self.subTest(slot=slot, kind=kind, ident=ident), self.assertRaises(PacketError):
                self.call({"SlotId": slot, "SlotType": kind, "Id": ident}, JOIN, sequence=601)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_all_slot_types_reactivate_and_allow_join_with_inventory_untouched(self):
        profile = self.assignment_fixture()
        user = profile["User"]
        user["ItemWeapons"] = [{"Id": 91, "ItemId": 100, "Amount": 1, "Experience": 100}]
        user["ItemMiscs"] = [{"Id": 92, "ItemId": 200, "Amount": 1}]
        for slot in (4, 2, 3):
            user["TrainingSlots"][str(slot)].update(
                CharacterId=0, ItemId=0, NextReactivateTime="2099-02-03T04:05:06+00:00"
            )
        self.save(profile)
        for index, (slot, kind, ident, route, method) in enumerate(
            (
                (4, "Hero", 200, REACTIVATE_V2, {"UseTicket": False}),
                (2, "Weapon", 91, REACTIVATE_V2, {"UseTicket": True}),
                (3, "Merch", 92, REACTIVATE, {}),
            )
        ):
            with self.subTest(slot=slot):
                seq = 700 + 10 * index
                join = {"SlotId": slot, "SlotType": kind, "Id": ident}
                body = {"SlotId": slot, **method}
                with self.assertRaisesRegex(PacketError, "cooling down"):
                    self.call(join, JOIN, sequence=seq + 1)
                ready = self.call(body, route, sequence=seq)
                new_stamp = ready["User"]["TrainingSlots"][str(slot)]["NextReactivateTime"]
                self.assertLessEqual(datetime.fromisoformat(new_stamp), datetime.now(timezone.utc))
                saved = user["TrainingSlots"][str(slot)]
                saved["NextReactivateTime"] = new_stamp
                user["Cas"] += 1
                self.assertEqual(self.store.account.profile(), profile)
                self.assertEqual(self.call(body, route, sequence=seq + 4), ready)
                self.call(join, JOIN, sequence=seq + 1)
                left = self.call({"SlotId": slot}, LEAVE, sequence=seq + 2)
                self.open_session()
                self.assertEqual(self.call(body, route, sequence=seq), left)
                with self.assertRaisesRegex(PacketError, "cooling down"):
                    self.call(join, JOIN, sequence=seq + 3)
                saved.update(left["User"]["TrainingSlots"][str(slot)])
                user["Cas"] += 2
                self.assertEqual(self.store.account.profile(), profile)

    def test_reactivation_rejects_malformed_occupied_or_unavailable_slots(self):
        self.assignment_fixture()
        before = list(self.db.iterdump())
        for body in (
            {"SlotId": 4},
            {"SlotId": 4, "UseTicket": 1},
            {"SlotId": 7, "UseTicket": False},
            {"SlotId": 1, "UseTicket": False},
            {"SlotId": 2, "UseTicket": True},
        ):
            with self.subTest(body=body), self.assertRaises(PacketError):
                self.call(body, REACTIVATE_V2, sequence=801)
        self.assertEqual(list(self.db.iterdump()), before)
