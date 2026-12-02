# SPDX-License-Identifier: Apache-2.0
"""Signed Evolution Stone exchanges preserve stock and receipts atomically."""

import json
import unittest

from guardian_tales.inventory.evolution_stone_exchange import CRYSTALS, HERO_CRYSTAL, LEGACY
from guardian_tales.inventory.items import inventory_item
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class EvolutionStoneExchangeTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        specs = [
            {"Id": ident, "Name": name, "Type": "evolve_stone", "Rarity": rank, "StoneType": kind}
            for ident, name, rank, kind in (
                (80001, "retired_knight", 1, "HeroEvolve"),
                (80002, "retired_hero", 1, "HeroEvolve"),
                (81000, "evolve_stone_rare", 1, "HeroEvolve"),
                (82001, "first_unique", 2, "HeroEvolve"),
                (82002, "second_unique", 2, "HeroEvolve"),
                (85001, "first_myth", 3, "HeroMyth"),
                (89001, "normal_hero", 0, "HeroEvolve"),
            )
        ]
        tables = {
            "items": specs,
            "constants": {
                "EvolveStoneExchangeCostStory": 80,
                "EvolveStoneExchangeCostUnique": 40,
                "MythStoneExchangeCost": 20,
            },
        }
        source = ""
        for key, value in tables.items():
            content = json.dumps(value)
            source += f"{key}\n{content}\n1\n{digest(content.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))
        profile = self.store.account.profile()
        user = profile["User"]
        user["ItemIdCounter"] = 100
        user["ItemStackables"] = [
            dict(inventory_item(i + 10, spec["Id"]), Amount=amount)
            for i, (spec, amount) in enumerate(zip(specs, (200, 125, 160, 18, 30, 25, 80)))
        ]
        self.save_profile(profile)

    def test_legacy_migration_keeps_unified_balance_and_carries_receipt(self):
        result = self.call(None, LEGACY, 50)
        self.assertEqual(result["AddedItems"], [{"Id": 12, "ItemId": 81000, "Amount": 325}])
        stacks = {r["ItemId"]: r["Amount"] for r in result["User"]["ItemStackables"]}
        self.assertNotIn(80001, stacks)
        self.assertNotIn(80002, stacks)
        self.assertEqual(stacks[81000], 485)
        self.open_session(reconnect=True)
        self.assertEqual(self.call({}, LEGACY, 50)["AddedItems"], [])
        self.assertEqual(self.call({}, LEGACY, 51)["AddedItems"], [])

    def test_exchange_uses_instance_ids_and_totals_within_each_rarity(self):
        request = {"ExchangeStones": {"12": 80, "13": 18, "14": 22, "15": 20}}
        result = self.call(request, CRYSTALS, 60)
        self.assertEqual(result["AddedItems"], [{"Id": 0, "ItemId": HERO_CRYSTAL, "Amount": 3}])
        stacks = {r["Id"]: r["Amount"] for r in result["User"]["ItemStackables"]}
        self.assertNotIn(13, stacks)
        self.assertEqual((stacks[12], stacks[14], stacks[15]), (80, 8, 5))
        self.assertEqual(self.call(request, CRYSTALS, 60)["AddedItems"], [])
        with self.assertRaises(PacketError):
            self.call({"ExchangeStones": {"12": 80}}, CRYSTALS, 60)
        self.assertEqual(self.store.account.profile()["User"], result["User"])

    def test_rejects_nonexchangeable_selection_without_writing(self):
        before = list(self.db.iterdump())
        for selection in ({"13": 18}, {"16": 80}, {"12": 240}, {"012": 80}, {"81000": 80}):
            with self.subTest(selection=selection), self.assertRaises(PacketError):
                self.call({"ExchangeStones": selection}, CRYSTALS, 70)
            self.assertEqual(list(self.db.iterdump()), before)
