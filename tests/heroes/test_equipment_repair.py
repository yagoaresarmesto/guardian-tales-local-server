# SPDX-License-Identifier: Apache-2.0
"""Login repairs only numeric equipment references absent from the owned inventory."""

import copy
import sqlite3
import unittest

from guardian_tales.heroes.characters import new_character
from guardian_tales.heroes.equipment_repair import REPAIR
from guardian_tales.heroes.hero_equipment import SLOTS
from guardian_tales.inventory.items import inventory_item
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.village import MAX_REVISION
from tests.village.test_village_harvest import VillageFixture


class EquipmentRepairTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        profile = self.store.account.profile()
        user = profile["User"]
        user.update(CharacterIdCounter=3, ItemIdCounter=103)
        user["Characters"] = [new_character(i, 100 + i) for i in (1, 2, 3)]
        user["ItemWeapons"] = [inventory_item(101, 800001)]
        user["ItemMiscs"] = [inventory_item(102, 800002)]
        user["ItemStackables"] = [inventory_item(103, 800003)]
        self.save_profile(profile)

    def test_scoped_repair_and_receipt_return_current_gear(self):
        profile = self.store.account.profile()
        user = profile["User"]
        first, second, untouched = user["Characters"]
        first.update(dict.fromkeys(SLOTS, 404))
        first["EquipCostumes"] = {"1": 102, "2": 404, "3": None}
        second.update(Weapon1=101, Weapon2=0, Costume=102, Orb1=103)
        untouched.update(Weapon1=101, Orb2=404, EquipCostumes={"1": 404})
        self.save_profile(profile)
        expected = copy.deepcopy(profile)
        expected["User"]["Cas"] += 1
        expected["User"]["Characters"][0].update(dict.fromkeys(SLOTS, None))
        del expected["User"]["Characters"][0]["EquipCostumes"]["2"]
        expected["User"]["Characters"][1]["Weapon2"] = None
        body = {"characterIds": [1, 2]}
        result = self.call(body, REPAIR)
        self.assertEqual(self.store.account.profile(), expected)
        self.assertEqual(
            result["User"], {k: expected["User"][k] for k in ("Id", "Cas", "Characters")}
        )
        # A later edit can introduce a distinct problem. Replaying the original
        # login packet only returns the latest roster; a new request can fix it.
        expected["User"]["Characters"][0]["Weapon1"] = 405
        self.save_profile(expected)
        self.open_session(reconnect=True)
        self.assertEqual(
            self.call(body, REPAIR)["User"]["Characters"], expected["User"]["Characters"]
        )
        self.assertEqual(self.store.account.profile(), expected)
        with self.assertRaises(PacketError):
            self.call({"characterIds": [3]}, REPAIR)
        self.assertIsNone(self.call(body, REPAIR, 52)["User"]["Characters"][0]["Weapon1"])

    def test_native_empty_embedded_and_valid_references_do_not_change_revision(self):
        p = self.store.account.profile()
        first, second, _ = p["User"]["Characters"]
        first.update(
            Weapon1=101,
            Relic={"Id": 502, "ItemId": 800005},
            EquipCostumes={"1": {"Id": 503}, "8": 102},
        )
        del first["Merch"]
        second.update(Weapon1=101)
        self.save_profile(p)
        for sequence in (54, 54, 56):
            self.assertEqual(
                self.call({"characterIds": [1, 2]}, REPAIR, sequence)["User"]["Cas"],
                p["User"]["Cas"],
            )
        self.assertEqual(self.store.account.profile(), p)

    def test_invalid_requests_ambiguous_inventory_and_overflow_roll_back(self):
        p = self.store.account.profile()
        p["User"]["Characters"][0]["Weapon1"] = 404
        self.save_profile(p)
        for body in (
            None,
            {},
            {"CharacterIds": [1]},
            {"characterIds": []},
            {"characterIds": [1, 1]},
            {"characterIds": [True]},
            {"characterIds": [1, 101]},
            {"characterIds": [1], "rewards": []},
            {"characterIds": "1"},
        ):
            with self.assertRaises(PacketError):
                self.call(body, REPAIR)
            self.assertEqual(self.store.account.profile(), p)
        p["User"]["ItemStackables"][0]["Id"] = 101
        self.save_profile(p)
        with self.assertRaises(PacketError):
            self.call({"characterIds": [1]}, REPAIR)
        self.assertEqual(self.store.account.profile(), p)
        p["User"]["ItemStackables"][0]["Id"] = 103
        p["User"]["Cas"] = MAX_REVISION
        self.save_profile(p)
        with self.assertRaises(PacketError):
            self.call({"characterIds": [1]}, REPAIR)
        self.assertEqual(self.store.account.profile(), p)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM hero_equipment_requests").fetchone()[0], 0
        )

    def test_database_error_rolls_back_both_heroes(self):
        p = self.store.account.profile()
        for hero in p["User"]["Characters"]:
            hero["Costume"] = -1
        self.save_profile(p)
        self.db.execute(
            "CREATE TEMP TRIGGER fail_repair BEFORE INSERT ON hero_equipment_requests BEGIN SELECT RAISE(ABORT,'test rollback'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.call({"characterIds": [1, 2]}, REPAIR)
        self.assertEqual(self.store.account.profile(), p)
