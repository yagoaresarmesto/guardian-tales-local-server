# SPDX-License-Identifier: Apache-2.0
"""Yutnori claims and purchases use earned balances, original dates and separate saved state."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import live_web as web
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class WebEventTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 2, 20, tzinfo=timezone.utc)
        self.end = self.now + timedelta(days=1)
        self.sequence = 20
        self.event = {"EventId": 1}
        self.record = {
            "Id": 1,
            "Type": 0,
            "Token": 12,
            "Points": 150,
            "ClaimedRewardStep": 0,
            "Cash": 11,
            "PurchaseCounter": {},
            "Data": {"Turn": 14},
        }

        def reward(amount):
            return [{"itemid": 70001, "Amount": amount}]

        tables = {
            "webevents": {
                "WebEvents": [{"Id": 1, "SeasonId": 2000342, "Type": "Yutnori"}],
                "PointRewards": [
                    {"EventId": 1, "Step": k, "Points": v, "Rewards": reward(3 * k)}
                    for k, v in enumerate((80, 120, 190), 1)
                ],
                "Shops": [
                    dict(
                        EventId=1,
                        ShopId=i,
                        Cash=c,
                        Rewards=reward(n),
                        PurchasePeriod="None",
                        PurchaseLimitCount=limit,
                    )
                    for i, c, n, limit in ((1, 5, 7, 2), (2, 1, 3, 0))
                ],
            },
            "items": [{"Id": 70001, "Type": "goods"}],
            "seasondate": {
                "EventPeriod": [
                    {
                        "Id": 2000342,
                        "From": {"KakaoGlobal": (self.now - timedelta(days=1)).isoformat()},
                        "To": {"KakaoGlobal": self.end.isoformat()},
                        "RewardUntil": {"KakaoGlobal": (self.end + timedelta(days=2)).isoformat()},
                    }
                ]
            },
        }
        contents = []
        for key, value in tables.items():
            raw = json.dumps(value)
            contents.extend((key, raw, "1", digest(raw.encode())))
        (self.references / "static_data_get.bin").write_bytes(
            compress(("\n".join(contents) + "\n").encode())
        )

    def seed(self):
        profile = self.store.account.profile()
        profile["UserEvent"]["WebEvents"] = {"1": self.record}
        profile["UserEvent"]["LiveEvents"] = {"1": dict(self.record, Cash=888, Points=888)}
        self.save_profile(profile)

    def send(self, route, extra=None, sequence=None):
        self.sequence += 1
        with patch("guardian_tales.rewards.live_points.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.now
            return self.call({**self.event, **(extra or {})}, route, sequence or self.sequence)

    def test_calendar_owner_threshold_cash_and_retry(self):
        with self.assertRaises(PacketError):
            self.send(web.ALL)
        self.seed()
        before = self.store.account.profile()
        for route, args in (
            (web.CLAIM, {"Step": 2}),
            (web.CLAIM, {"Step": 4}),
            (web.ALL, {"Points": 5000}),
            (web.BUY, {"BuyShopId": 1, "Count": 3}),
            (web.BUY, {"BuyShopId": 1, "Count": True}),
            (web.BUY, {"BuyShopId": 2, "Count": 12}),
        ):
            with self.assertRaises(PacketError):
                self.send(route, args)
        self.assertEqual(self.store.account.profile(), before)
        earned = self.send(web.CLAIM, {"Step": 1})
        self.assertEqual(earned["AddedItems"][0]["Amount"], 3)
        self.assertEqual(
            self.send(web.CLAIM, {"Step": 1}, self.sequence)["AddedItems"], earned["AddedItems"]
        )
        self.assertFalse(self.send(web.CLAIM, {"Step": 1})["AddedItems"])
        more = self.send(web.ALL)
        state = more["UserEvent"]["WebEvents"]["1"]
        self.assertEqual((state["Cash"], state["ClaimedRewardStep"], state["Points"]), (11, 2, 150))
        self.assertEqual(more["AddedItems"][0]["Amount"], 6)
        self.assertFalse(self.send(web.ALL)["AddedItems"])
        with self.assertRaises(PacketError):
            self.send(web.CLAIM, {"Step": 3})
        self.assertEqual(more["UserEvent"]["LiveEvents"], before["UserEvent"]["LiveEvents"])
        self.assertEqual((state["Data"], state["Token"]), (self.record["Data"], 12))
        self.now = self.end + timedelta(hours=1)
        req = {"BuyShopId": 1, "Count": 2}
        bought = self.send(web.BUY, req)
        state = bought["UserEvent"]["WebEvents"]["1"]
        self.assertEqual((state["Cash"], state["PurchaseCounter"]["1"]["Count"]), (1, 2))
        self.assertEqual(bought["AddedItems"][0]["Amount"], 14)
        self.assertEqual(bought["AddedItems"], self.send(web.BUY, req, self.sequence)["AddedItems"])
        with self.assertRaises(PacketError):
            self.send(web.BUY, {"BuyShopId": 1, "Count": 1})
        self.assertEqual(
            self.send(web.BUY, {"BuyShopId": 2, "Count": 1})["UserEvent"]["WebEvents"]["1"]["Cash"],
            0,
        )
        self.now = self.end + timedelta(days=3)
        with self.assertRaises(PacketError):
            self.send(web.ALL)

    def test_capped_stock_and_failed_grant_roll_back_history_and_balances(self):
        self.record.update(Cash=200, PurchaseCounter={"1": {"Count": 1, "NextResetTime": None}})
        self.seed()
        before = self.store.account.profile()
        with self.assertRaises(PacketError):
            self.send(web.BUY, {"BuyShopId": 1, "Count": 2})
        with patch(
            "guardian_tales.rewards.live_points.award", side_effect=ValueError("Invalid grant")
        ):
            with self.assertRaises(PacketError):
                self.send(web.BUY, {"BuyShopId": 1, "Count": 1})
        self.assertEqual(self.store.account.profile(), before)
        self.assertEqual(
            self.send(web.BUY, {"BuyShopId": 1, "Count": 1})["UserEvent"]["WebEvents"]["1"]["Cash"],
            195,
        )
