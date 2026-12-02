# SPDX-License-Identifier: Apache-2.0
"""Verify Slime Juice through signed seasonal event packets."""

import json
import unittest
from datetime import datetime, timedelta, timezone

from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import live_slime_juice as juice
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class SlimeJuiceTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime.now(timezone.utc)
        catalog = {
            "seasondate": {
                "EventPeriod": [
                    {
                        "Id": 15,
                        "From": (self.now - timedelta(days=1)).isoformat(),
                        "To": (self.now + timedelta(days=1)).isoformat(),
                        "RewardUntil": (self.now + timedelta(days=4)).isoformat(),
                    }
                ]
            },
            "s3slimejuiceevents": {
                "SlimeJuiceEvents": [
                    {
                        "Id": 1,
                        "SeasonId": 15,
                        "CustomerSet": [1],
                        "CoinRewardSet": 1,
                        "SNSRewardSet": 1,
                    }
                ],
                "Constants": {"HoldingCoinMax": 1000},
                "ShopGrade": [
                    {"Grade": 1, "RequiredCoin": 500, "RequiredCustomer": 2, "RewardCoinMax": 600},
                    {"Grade": 2, "RequiredCoin": 0, "RequiredCustomer": 0, "RewardCoinMax": 700},
                ],
                "Customer": [
                    {"Id": i, "SetId": 1, "UnlockShopGrade": grade}
                    for i, grade in ((101, 1), (102, 1), (201, 2))
                ],
                "CoinRewards": [
                    {
                        "Step": n,
                        "SetId": 1,
                        "Coin": coin,
                        "Rewards": [{"ItemId": 70001, "Amount": 20}],
                    }
                    for n, coin in enumerate((250, 500, 1000), 1)
                ],
                "SNSRewards": [
                    {
                        "Step": 1,
                        "SetId": 1,
                        "Points": 2,
                        "Rewards": [{"ItemId": 70003, "Amount": 5}],
                    }
                ],
            },
            "items": [{"Id": i, "Type": "goods"} for i in (70001, 70003)],
        }
        source = ""
        for key, value in catalog.items():
            content = json.dumps(value)
            source += f"{key}\n{content}\n1\n{digest(content.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))

    def test_runs_claim_rewards_and_upgrade_without_spending_recognized_revenue(self):
        self.assertNotIn("1", self.store.account.profile()["UserEvent"].get(juice.RESOURCE, {}))
        event = {"EventId": 1}
        before = self.store.account.profile()
        for bad in (dict(IncCoin=601, AddCustomers=[]), dict(IncCoin=500, AddCustomers=[201])):
            with self.assertRaises(PacketError):
                self.call({**event, **bad}, juice.END, 81)
        self.assertEqual(self.store.account.profile(), before)
        run = {**event, "IncCoin": 600, "AddCustomers": [101, 102]}
        result = self.call(run, juice.END, 82)
        self.assertEqual(self.call(run, juice.END, 82), result)
        coin = self.call(event, juice.COIN, 83)
        self.assertEqual(sum(r["Amount"] for r in coin["AddedItems"]), 40)
        sns = self.call(event, juice.SNS, 84)
        self.assertEqual(sns["AddedItems"][0]["Amount"], 5)
        upgrade = self.call(event, juice.UPGRADE, 85)["UserEvent"][juice.RESOURCE]["1"]
        self.assertEqual((upgrade["ShopGrade"], upgrade["Coin"]), (2, 600))
        self.open_session(reconnect=True)
        capped = self.call({**run, "AddCustomers": [201, 102]}, juice.END, 86)
        self.assertEqual(capped["UserEvent"][juice.RESOURCE]["1"]["Coin"], 1000)
        self.assertEqual(
            capped["UserEvent"][juice.RESOURCE]["1"]["FollowCustomers"], [101, 102, 201]
        )
        self.assertEqual(self.call(event, juice.COIN, 87)["AddedItems"][0]["Amount"], 20)
        self.assertEqual(self.call(event, juice.COIN, 88)["AddedItems"], [])

    def test_only_reward_claims_remain_open_during_the_grace_period(self):
        event = {"EventId": 1}
        run = {**event, "IncCoin": 500, "AddCustomers": [101, 102]}
        self.call(run, juice.END, 92)
        account = self.store.account
        grace = self.now + timedelta(days=2)
        for route, body in ((juice.END, run), (juice.UPGRADE, event)):
            with self.assertRaises(ValueError):
                juice.handle(account, route, body, "grace-reject", grace)
        result = juice.handle(account, juice.COIN, event, "grace-claim", grace)
        self.assertEqual(result["UserEvent"][juice.RESOURCE]["1"]["LastCoinRewardedStep"], 2)
        with self.assertRaises(ValueError):
            juice.handle(account, juice.SNS, event, "expired", grace + timedelta(days=3))
