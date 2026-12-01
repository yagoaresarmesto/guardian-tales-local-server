# SPDX-License-Identifier: Apache-2.0
"""The client redeems each discontinued Boss Rush balance as one conversion."""

import unittest

from guardian_tales.inventory.retired_raid_currency import (
    ESSENCE,
    ESSENCE_ITEM,
    HERO_CRYSTAL,
    MEMENTO,
    MEMENTO_ITEM,
)
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.village import GOLD, INT_MAX
from tests.village.test_village_harvest import VillageFixture


class BossRushCurrencyTests(VillageFixture, unittest.TestCase):
    def test_rates_apply_to_total_and_retries_cannot_spend_later_balances(self):
        profile = self.store.account.profile()
        user = profile["User"]
        user["Assets"] = [dict(Id=MEMENTO_ITEM, Amount=3, Spent=-7)]
        user["ItemStackables"] = [dict(Id=i, ItemId=ESSENCE_ITEM, Amount=2) for i in range(1, 4)]
        self.save_profile(profile)
        for route, seq, source, debit, target, credit in (
            (ESSENCE, 51, ESSENCE_ITEM, 6, HERO_CRYSTAL, 2),
            (MEMENTO, 52, MEMENTO_ITEM, 3, GOLD, 30000),
        ):
            result = self.call({}, route, sequence=seq)
            self.assertEqual(result["ExchangeItems"], {str(source): debit})
            self.assertEqual(result["AddedItems"], [{"Id": 0, "ItemId": target, "Amount": credit}])
            self.assertEqual(self.call({}, route, sequence=seq)["AddedItems"], [])
        self.assertEqual(self.store.account.profile()["User"]["ItemStackables"], [])
        with self.assertRaises(PacketError):
            self.call({}, MEMENTO, sequence=51)

    def test_overflow_rejects_without_spending_owned_tokens(self):
        profile = self.store.account.profile()
        profile["User"]["Assets"] = [
            dict(Id=MEMENTO_ITEM, Amount=1, Spent=0),
            dict(Id=GOLD, Amount=INT_MAX, Spent=0),
        ]
        self.save_profile(profile)
        with self.assertRaises(PacketError):
            self.call({}, MEMENTO, sequence=51)
        self.assertEqual(self.store.account.profile(), profile)
