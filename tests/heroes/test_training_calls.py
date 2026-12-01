# SPDX-License-Identifier: Apache-2.0
"""Packet-level progression and resource isolation for training and preset reads."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from guardian_tales.heroes import knight_training as knight
from guardian_tales.heroes import training_unlock as room
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import PacketError, encode_packet
from guardian_tales.teams import preset_reads
from tests.account.test_snapshots import request, synthetic_snapshot


class TrainingCallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "static_data_get.bin").write_bytes(b"synthetic")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = GuestStore(self.db, root)
        snap = synthetic_snapshot()
        self.profile = snap["profile"]
        self.profile["User"]["TrainingSlots"] = {}
        self.profile["UserProgress"]["QuestProgresses"] = [{"Id": 38, "Grade": -1}]
        self.profile["UserPartyPreset"] = {"Presets": [{"Id": 5}]}
        self.groups = {
            "UserPartyPreset2": {"Cas": 1, "Presets": [{"Id": 60000}, {"Id": 10000}]},
            "UserMultiPartyPreset": {"Cas": 1, "Presets": [{"Id": 90000}]},
            "UserCharacterListPreset": {"Cas": 1, "Presets": [{"Id": 170000}]},
        }
        snap["startup_reads"]["/preset/get-presets"]["value"] = self.groups
        self.db.execute(
            "INSERT INTO imported_account VALUES(1,?,?,?,?)",
            ("digest", "synthetic", json.dumps(snap["startup_reads"]), "{}"),
        )
        self.save()
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True
        self.session.request_epoch = "fixture"

    def save(self):
        with self.db:
            self.db.execute(
                "UPDATE local_account SET profile=? WHERE id=1", (json.dumps(self.profile),)
            )

    def call(self, route, body, sequence=41):
        packet = request(route, body)
        packet["sequence_id"] = sequence
        return read_json_body(parse_packet(encode_packet(self.session.handle(packet))))

    def test_world_missions_rewards_selection_and_retry(self):
        stone = {"ItemId": 1234, "Amount": 2}
        worlds = {
            1: {"Rewards": [], "RewardSlotId": {"Default": 100}},
            2: {"Rewards": [stone]},
        }
        missions = {101: {"World": 1, "Rewards": [stone]}, 201: {"World": 2, "Rewards": []}}
        choices = {80: {**stone, "Level": 0, "SlotId": 100}}
        with patch.object(
            knight,
            "catalog",
            return_value=(worlds, missions, choices, {1234: {"Type": "evolve_stone"}}),
        ):
            batch = {"MissionIds": [101]}
            with self.assertRaises(PacketError):
                self.call(knight.CLEAR, {"MissionIds": [101, 201]})
            self.assertEqual(
                self.store.account.profile()["UserProgress"]["KnightTraining"]["Missions"], {}
            )
            with self.assertRaises(PacketError):
                self.call(knight.CLAIM, batch)
            self.call(knight.CLEAR, batch)
            self.assertEqual(len(self.call(knight.CLAIM, batch, 42)["AddedItems"]), 1)
            with self.assertRaises(PacketError):
                self.call(knight.WORLD, {"RewardId": 79}, 43)
            picked = self.call(knight.WORLD, {"RewardId": 80}, 43)
            self.assertEqual(picked["UserProgress"]["KnightTraining"]["SlotRewardId"], {"1": 80})
            self.assertEqual(picked, self.call(knight.WORLD, {"RewardId": 80}, 43))
            stack = next(i for i in picked["User"]["ItemStackables"] if i["ItemId"] == 1234)
            self.assertEqual(stack["Amount"], 4)
            with self.assertRaises(PacketError):
                self.call(knight.WORLD, {"RewardId": 0}, 43)
            with self.assertRaises(PacketError):
                self.call(knight.WORLD, {"RewardId": 0}, 44)
            self.call(knight.CLEAR, {"MissionIds": [201]}, 44)
            self.call(knight.CLAIM, {"MissionIds": [201]}, 45)
            self.assertEqual(
                self.call(knight.WORLD, {"RewardId": 0}, 46)["UserProgress"]["KnightTraining"][
                    "World"
                ],
                3,
            )
            self.profile["UserProgress"]["KnightTraining"] = None
            self.save()
            with self.assertRaises(PacketError):
                self.call(knight.CLEAR, batch, 47)

    def test_training_unlock_gates_slot_order_and_single_revision(self):
        options = [
            {"SlotId": 1, "OptionType": t, "Type": "QuestClear", "Value": 38}
            for t in ("EvolveAndMaxLevel", "Awakening")
        ]
        with patch.object(room, "catalog", return_value=({"SlotOptions": options}, {}, 5, [])):
            body = {"SlotId": 1, "OptionType": 0}
            with self.assertRaises(PacketError):
                self.call(room.ROUTE, body)
            self.profile["UserProgress"]["QuestProgresses"][0]["Grade"] = 0
            self.save()
            with self.assertRaises(PacketError):
                self.call(room.ROUTE, {**body, "OptionType": 1})
            updated = self.call(room.ROUTE, body)
            self.assertTrue(updated["User"]["TrainingSlots"]["1"]["IsEvolve"])
            self.assertEqual(updated, self.call(room.ROUTE, body))
            with self.assertRaises(PacketError):
                self.call(room.ROUTE, {**body, "OptionType": True}, 42)
            second = self.call(room.ROUTE, {**body, "OptionType": 1}, 42)
            self.assertEqual(second["User"]["Cas"], updated["User"]["Cas"] + 1)
            self.assertTrue(second["User"]["TrainingSlots"]["1"]["IsAwakening"])

    def test_preset_read_preserves_distinct_resources_imports_and_edits(self):
        typed = preset_reads.TYPED
        merged = {"Cas": 22, "Presets": [{"Id": 60000}, {"Id": 190000}]}
        self.db.execute("INSERT INTO party_preset_state VALUES(1,?)", (json.dumps(merged),))
        self.db.commit()
        self.db.execute("PRAGMA query_only=ON")
        for i in range(1, 20):
            name = (
                "UserMultiPartyPreset"
                if i == 9
                else "UserCharacterListPreset" if i in (12, 17) else "UserPartyPreset2"
            )
            expected = merged if name == "UserPartyPreset2" else self.groups[name]
            self.assertEqual(self.call(typed, {"PresetType": i}), {name: expected})
        self.assertEqual(
            self.call(preset_reads.LEGACY, None),
            {"UserPartyPreset": self.profile["UserPartyPreset"]},
        )
        for body in ({"PresetType": True}, {"PresetType": 20}, {}):
            with self.assertRaises(PacketError):
                self.call(typed, body)
        self.db.execute("PRAGMA query_only=OFF")
        self.db.execute("DELETE FROM imported_account")
        self.assertEqual(self.call(typed, {"PresetType": 1}), {"UserPartyPreset2": merged})
