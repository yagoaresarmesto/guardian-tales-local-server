# SPDX-License-Identifier: Apache-2.0
"""The client redeems each discontinued Boss Rush balance as one conversion."""

import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from guardian_tales.inventory.retired_raid_currency import (
    ESSENCE,
    ESSENCE_ITEM,
    HERO_CRYSTAL,
    MEMENTO,
    MEMENTO_ITEM,
)
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.village import GOLD, INT_MAX
from guardian_tales.summons import collab_mileage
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

    def test_expired_collaboration_mileage_converts_at_one_for_one(self):
        catalog = {
            "items": [
                {"Id": 73001, "Name": "limited_mileage_ticket"},
                {"Id": 73002, "Name": "limited_mileage_ticket_2"},
            ],
            "liveevent": {
                "CollaborationEvents": [{"Id": 1, "SeasonId": 401}, {"Id": 2, "SeasonId": 402}]
            },
            "seasondate": {
                "EventPeriod": [
                    {"Id": 401, "To": {"KakaoGlobal": "2023-02-01T04:59:59+00:00"}},
                    {"Id": 402, "To": {"KakaoGlobal": "2023-03-01T04:59:59+00:00"}},
                ]
            },
        }
        source = ""
        for key, value in catalog.items():
            content = json.dumps(value)
            source += f"{key}\n{content}\n1\n{digest(content.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))
        p = self.store.account.profile()
        p["User"]["Assets"] = [
            {"Id": 73001, "Amount": 25, "Spent": -2},
            {"Id": 73002, "Amount": 75, "Spent": 0},
            {"Id": collab_mileage.MILEAGE, "Amount": 55, "Spent": 3},
        ]
        self.save_profile(p)
        with patch.object(
            collab_mileage, "current_time", return_value=datetime(2023, 2, 15, tzinfo=timezone.utc)
        ):
            reply = self.call(None, collab_mileage.ROUTE, 90)
            assets = {x["Id"]: x for x in reply["User"]["Assets"]}
            self.assertEqual(reply["ExchangeMileage"], 25)
            self.assertEqual(assets[73001]["Amount"], 0)
            self.assertEqual(assets[73002]["Amount"], 75)
            self.assertEqual(assets[collab_mileage.MILEAGE]["Amount"], 80)
            self.assertEqual(self.call({}, collab_mileage.ROUTE, 90)["ExchangeMileage"], 0)
            self.assertEqual(self.call({}, collab_mileage.ROUTE, 91)["ExchangeMileage"], 0)
