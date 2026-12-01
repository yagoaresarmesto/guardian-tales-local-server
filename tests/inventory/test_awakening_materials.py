# SPDX-License-Identifier: Apache-2.0
"""Signed packet coverage for Awakening Stone recipes, weekly limits and legacy migration."""

import json
import unittest
from datetime import datetime

from guardian_tales.inventory.awakening_materials import CONSOLIDATE, EVOLVE, SWAP
from guardian_tales.inventory.items import inventory_item
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.village import GOLD, INT_MAX
from tests.village.test_village_harvest import NOW, VillageFixture


class AwakeningMaterialTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        specs = []
        for i in range(60001, 60018):
            rank = (i - 60001) // 3 if i < 60010 else min(max(i - 60014, 0), 2)
            specs.append(
                dict(
                    Id=i,
                    Type="material",
                    Rarity=rank,
                    EvolveTo={60014: 60015, 60013: 60017}.get(i, 0),
                    EvolveRequiredAmount=10 if i == 60013 else 2,
                    EvolveLimitCount=1 if i == 60017 else 210,
                    ExchangeLimitCount=280 if i <= 60009 else 0,
                    ExchangeRequiredAmount=1,
                    ExchangeRequiredGold=400,
                )
            )
        data = {
            "items": specs,
            "unlockfeature": [dict(Id=35, Type="QuestClear", Value={"Default": 38})],
        }
        records = []
        for key, value in data.items():
            content = json.dumps(value)
            records.append(f"{key}\n{content}\n1\n{digest(content.encode())}\n")
        (self.references / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        p = self.store.account.profile()
        p["UserProgress"]["QuestProgresses"] = [dict(Id=38, Grade=0)]
        u = p["User"]
        u["MaterialExchangeLimiters"] = []
        u["MaterialEvolveLimiters"] = []
        self.asset(p, GOLD).update(Amount=10000, Spent=0)
        u["ItemIdCounter"] = 1000
        for ident, spec, qty in [
            (802, 60001, 5),
            (803, 60002, 2),
            (804, 60014, 220),
            (805, 60013, 30),
        ]:
            row = inventory_item(ident, spec)
            row["Amount"] = qty
            u["ItemStackables"].append(row)
        self.save_profile(p)

    def amount(self, result, spec):
        return sum(r["Amount"] for r in result["User"]["ItemStackables"] if r["ItemId"] == spec)

    def test_synthesis_charges_the_source_quantity_and_consumes_one_target_allowance(self):
        request = dict(SourceItemId=805, EvolveAmount=1)
        first = self.call(request, EVOLVE, 70)
        self.assertEqual(self.amount(first, 60013), 20)
        self.assertEqual(first["AddedItems"], [dict(Id=1001, ItemId=60017, Amount=1)])
        (limiter,) = first["User"]["MaterialEvolveLimiters"]
        self.assertEqual((limiter["Id"], limiter["Amount"]), (60017, 1))
        reset = datetime.fromisoformat(limiter["NextResetTime"])
        self.assertEqual((reset.weekday(), reset.hour, reset.minute), (0, 0, 0))
        with self.assertRaises(PacketError):
            self.call(request, EVOLVE, 71, now=reset.timestamp() - 1)
        self.open_session(reconnect=True)
        retry = self.call(request, EVOLVE, 70)
        self.assertEqual(first["User"], retry["User"])
        second = self.call(request, EVOLVE, 71, now=reset.timestamp())
        self.assertEqual(self.amount(second, 60013), 10)
        self.assertEqual(self.amount(second, 60017), 2)
        self.assertEqual(second["User"]["MaterialEvolveLimiters"][0]["Amount"], 1)

    def test_same_grade_swap_charges_configured_gold_and_target_limit(self):
        before = self.store.account.profile()
        data = dict(SourceItemId=802, ExchangeItemSpecId=60002, ExchangeAmount=5)
        result = self.call(data, SWAP, 80)
        self.assertEqual(self.amount(result, 60001), 0)
        self.assertEqual(self.amount(result, 60002), 7)
        self.assertEqual(self.asset(result, GOLD)["Amount"], 8000)
        self.assertEqual(self.asset(result, GOLD)["Spent"], 2000)
        self.assertEqual(result["User"]["Cas"], before["User"]["Cas"] + 1)
        self.assertEqual(result["User"]["MaterialExchangeLimiters"][0]["Id"], 60002)
        self.assertEqual(self.call(data, SWAP, 80)["User"], result["User"])
        with self.assertRaises(PacketError):
            self.call(dict(data, ExchangeAmount=1), SWAP, 80)

    def test_legacy_migration_groups_all_nine_types_and_does_not_convert_later_drops_on_retry(self):
        p = self.store.account.profile()
        p["UserProgress"]["QuestProgresses"] = []
        for spec in range(60003, 60010):
            row = inventory_item(850 + spec - 60003, spec)
            row["Amount"] = 2
            p["User"]["ItemStackables"].append(row)
        self.save_profile(p)
        result = self.call(None, CONSOLIDATE, 70)
        self.assertEqual(
            [(r["ItemId"], r["Amount"]) for r in result["AddedItems"]],
            [(60014, 9), (60015, 6), (60016, 6)],
        )
        self.assertEqual(self.amount(result, 60014), 229)
        self.assertEqual(self.amount(result, 60013), 30)
        self.assertFalse(
            any(60001 <= r["ItemId"] <= 60009 for r in result["User"]["ItemStackables"])
        )
        p = self.store.account.profile()
        p["User"]["ItemStackables"].append(inventory_item(900, 60009))
        self.save_profile(p)
        self.assertEqual(self.call({}, CONSOLIDATE, 70), {"User": p["User"], "AddedItems": []})
        self.assertEqual(self.call({}, CONSOLIDATE, 71)["AddedItems"][0]["Amount"], 1)

    def test_invalid_requests_preserve_materials_gold_and_limits(self):
        data = dict(SourceItemId=802, ExchangeItemSpecId=60002, ExchangeAmount=1)
        before = self.store.account.profile()
        for body, route in [
            (dict(data, ExchangeItemSpecId=60001), SWAP),
            (dict(data, ExchangeItemSpecId=60009), SWAP),
            (dict(data, ExchangeItemSpecId=60014), SWAP),
            (dict(data, SourceItemId=60001), SWAP),
            (dict(data, ExchangeAmount=True), SWAP),
            (dict(data, ExchangeAmount=8), SWAP),
            (dict(SourceItemId=804, EvolveAmount=101), EVOLVE),
            (dict(SourceItemId=804), CONSOLIDATE),
        ]:
            with self.subTest(body=body), self.assertRaises(PacketError):
                self.call(body, route)
            self.assertEqual(self.store.account.profile(), before)
        before["UserProgress"]["QuestProgresses"] = []
        self.save_profile(before)
        with self.assertRaises(PacketError):
            self.call(data, SWAP)
        self.assertEqual(self.store.account.profile(), before)

    def test_existing_expired_limits_and_destination_overflow(self):
        p = self.store.account.profile()
        row = dict(Id=60015, Amount=210, NextResetTime="2024-03-25T00:00:00+00:00")
        p["User"]["MaterialEvolveLimiters"] = [row]
        self.save_profile(p)
        out = self.call(dict(SourceItemId=804, EvolveAmount=100), EVOLVE, 55, now=NOW)
        self.assertEqual(self.amount(out, 60014), 20)
        self.assertEqual(self.amount(out, 60015), 100)
        self.assertEqual(out["User"]["MaterialEvolveLimiters"][0]["Amount"], 100)
        p = self.store.account.profile()
        next(r for r in p["User"]["ItemStackables"] if r["ItemId"] == 60014)["Amount"] = INT_MAX
        self.save_profile(p)
        with self.assertRaises(PacketError):
            self.call({}, CONSOLIDATE, 56)
        self.assertEqual(self.store.account.profile(), p)
