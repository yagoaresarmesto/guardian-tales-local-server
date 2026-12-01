# SPDX-License-Identifier: Apache-2.0
"""Signed Expedition relic forge packets, native inventory updates and retries."""

import json
import unittest
from unittest.mock import patch

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.inventory import relic_forge as forge
from guardian_tales.inventory.items import inventory_item
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.packet_reader import PacketError
from tests.village.test_village_harvest import VillageFixture


def spec(grade):
    basic = [dict(OptionId=10, MinLevel=1, MaxLevel=grade + 3, Probability=1)]
    sub = [dict(OptionId=12, MinLevel=2, MaxLevel=5, Probability=1)]
    resistance = [dict(OptionId=13, MinLevel=grade * 100, MaxLevel=grade * 100 + 10, Probability=1)]
    return dict(
        Id=190001 + grade,
        GroupId=1,
        Type="relic",
        OriginRarity=grade,
        EvolveTo=190002 + grade if grade in (2, 3) else 0,
        BaseOptions=[basic, basic, basic if grade >= 3 else []],
        ChangeOptions=[sub, resistance],
    )


def saved(source, option, level):
    return dict(OptionId=option, Level=level, OptionSource=source, Locked=source == 2)


class RelicForgeTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        grades = [
            dict(
                Rarity=i,
                DecompositionDrop=a,
                EvolveTicketDrop=b,
                EvolveNeeded=c,
                EvolveRequireGrade=0,
            )
            for i, (a, b, c) in enumerate(
                [(1, 0, 0), (10, 0, 0), (30, 0, 15), (0, 5, 25), (0, 13, 0)]
            )
        ]
        tables = {"expedition": {"Relic": grades}, "items": [spec(i) for i in range(5)]}
        records = []
        for key, data in tables.items():
            content = json.dumps(data)
            records.append(f"{key}\n{content}\n1\n{digest(content.encode())}\n")
        (self.references / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        p = self.store.account.profile()
        u = p["User"]
        for i in range(5):
            item = inventory_item(50001 + i, 190001 + i)
            item["RelicOptions"] = [saved(1, 10, 3), saved(1, 10, 2)]
            if i >= 3:
                item["RelicOptions"].append(saved(1, 10, 4))
            item["RelicOptions"].extend([saved(2, 12, 4), saved(2, 13, i * 100 + 3)])
            u["ItemMiscs"].append(item)
        u["Assets"] = [a for a in u["Assets"] if a["Id"] not in (forge.SUPERIOR, forge.ARCANE)]
        u["Assets"].append(dict(Id=forge.SUPERIOR, Amount=40, MaxAdj=0, NextCharge=None, Spent=5))
        u["Characters"][0]["Relic"] = 50003
        self.save_profile(p)

    @staticmethod
    def row(user, ident=50003):
        return next(r for r in user["ItemMiscs"] if r["Id"] == ident)

    def test_evolve_owned_copy_twice_reconnect_and_preserve_bonus_rolls(self):
        p = self.store.account.profile()
        before = self.row(p["User"])
        before["Locked"] = True
        self.save_profile(p)
        body = {"RelicId": 50003}
        with patch.object(forge, "randbelow", return_value=0):
            first = self.call(body, forge.EVOLVE, 68)
        result = self.row(first["User"])
        self.assertEqual(result["ItemId"], 190004)
        self.assertTrue(result["Locked"])
        self.assertEqual(first["User"]["Characters"][0]["Relic"], 50003)
        self.assertEqual([r["Level"] for r in result["RelicOptions"]], [3, 2, 1, 4, 303])
        self.assertEqual([r["Locked"] for r in result["RelicOptions"]], [False] * 3 + [True] * 2)
        self.open_session(reconnect=True)
        self.assertEqual(self.call(body, forge.EVOLVE, 68), first)
        second = self.call(body, forge.EVOLVE, 69)
        self.assertEqual(self.row(second["User"])["ItemId"], 190005)
        self.assertEqual(self.asset(second, forge.SUPERIOR)["Spent"], 45)
        self.assertEqual(self.asset(second, forge.SUPERIOR)["Amount"], 0)
        self.assertEqual(self.call(body, forge.EVOLVE, 68), second)
        with self.assertRaises(PacketError):
            self.call(body, forge.EVOLVE, 70)

    def test_no_endowment_is_preserved(self):
        p = self.store.account.profile()
        item = self.row(p["User"])
        item["RelicOptions"] = item["RelicOptions"][:2]
        self.save_profile(p)
        evolved = self.call({"RelicId": 50003}, forge.EVOLVE)
        self.assertEqual(
            [o["OptionSource"] for o in self.row(evolved["User"])["RelicOptions"]], [1, 1, 1]
        )

    def test_batch_breakdown_all_grades_counts_both_assets_once(self):
        p = self.store.account.profile()
        ids = list(range(50001, 50006))
        party = {"Cas": 10, "Presets": [{"Characters": [{"Relic": 50003, "Weapon1": 123}]}]}
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO party_preset_state VALUES(1,?)", (json.dumps(party),)
            )
        response = self.call({"ItemIds": ids}, forge.BREAK)
        self.assertFalse(any(i["Id"] in ids for i in response["User"]["ItemMiscs"]))
        self.assertIsNone(response["User"]["Characters"][0]["Relic"])
        self.assertEqual(response["User"]["Cas"], p["User"]["Cas"] + 1)
        self.assertEqual(self.asset(response, forge.ARCANE)["Amount"], 41)
        self.assertEqual(self.asset(response, forge.SUPERIOR)["Amount"], 58)
        changed = preserved_read(self.db, "/preset/get-presets")["UserPartyPreset2"]
        self.assertEqual(changed["Cas"], 11)
        self.assertEqual(changed["Presets"][0]["Characters"], [{"Relic": None, "Weapon1": 123}])
        self.open_session(reconnect=True)
        self.assertEqual(self.call({"ItemIds": ids}, forge.BREAK), response)

    def test_entire_batch_rolls_back_on_invalid_selection(self):
        p = self.store.account.profile()
        self.row(p["User"], 50005)["Locked"] = True
        self.save_profile(p)
        for selection in ([50001, 50005], [50001, 50001], [50001, 99999], {50001: 1}, [False]):
            with self.assertRaises(PacketError):
                self.call({"ItemIds": selection}, forge.BREAK)
            self.assertEqual(self.store.account.profile(), p)
        self.row(p["User"], 50005).update(Locked=False, JewelSlots=[123])
        self.save_profile(p)
        with self.assertRaises(PacketError):
            self.call({"ItemIds": [50001, 50005]}, forge.BREAK)
        self.assertEqual(self.store.account.profile(), p)

    def test_unavailable_evolution_and_invalid_saved_option_do_not_charge(self):
        p = self.store.account.profile()
        self.row(p["User"])["RelicOptions"][0]["Level"] = 800
        self.save_profile(p)
        for value in (50001, 50002, 50003, 50005, False):
            with self.assertRaises(PacketError):
                self.call({"RelicId": value}, forge.EVOLVE)
            self.assertEqual(self.store.account.profile(), p)
        self.asset(p, forge.SUPERIOR)["Amount"] = 24
        self.save_profile(p)
        with self.assertRaises(PacketError):
            self.call({"RelicId": 50004}, forge.EVOLVE)
        self.assertEqual(self.store.account.profile(), p)
