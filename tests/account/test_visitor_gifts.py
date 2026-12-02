# SPDX-License-Identifier: Apache-2.0
"""Signed Backroom visitor gifts, bulk friendship claims, calendar and retries."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from guardian_tales.accounts import my_room
from guardian_tales.accounts import visitor_gifts as visitor
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture

TUESDAY = datetime(2025, 3, 18, 12, tzinfo=timezone.utc)
LAST_SECOND = datetime(2025, 4, 8, 4, 59, 59, tzinfo=timezone.utc)
INSTALLED = Path(__file__).resolve().parents[2] / "local/client-data/reference/static_data_get.bin"


class VisitorGiftTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        # A compact extract of the White Day calendar, two weekday gifts and one regular gift.
        gift = dict(
            EventId=1, Cost=1000, FriendshipValue=1800, PurchasePeriod="Daily", PurchaseLimitCount=5
        )
        first = [{"ItemId": i, "Amount": n} for i, n in [(70003, 100), (70014, 3), (70006, 50)]]
        tables = {
            "items": [{"Id": i, "Type": "goods"} for i in [70003, 70014, 70006]],
            "seasondate": {
                "EventPeriod": [
                    dict(
                        Id=2000268,
                        From="2025-03-18T14:00:00+09:00",
                        To="2025-04-01T13:59:59+09:00",
                        RewardUntil="2025-04-08T13:59:59+09:00",
                    )
                ]
            },
            "visitorevents": {
                "VisitorEvents.KakaoGlobal": [{"Id": 1, "SeasonId": 2000268}],
                "Constants": {"MaxLevel": 1, "BonusDayScale": 0},
                "Presents": [
                    dict(gift, Id=10001, BonusDay=[1, 5]),
                    dict(gift, Id=10002, BonusDay=[2, 4]),
                    dict(
                        Id=10005,
                        EventId=1,
                        Cost=500,
                        FriendshipValue=400,
                        PurchasePeriod="None",
                        PurchaseLimitCount=0,
                    ),
                ],
                "FriendshipLevel": [
                    dict(EventId=1, Step=1, Points=1000, Rewards=first),
                    dict(EventId=1, Step=2, Points=11000, Rewards=[dict(ItemId=70003, Amount=1)]),
                ],
            },
        }
        source = []
        for key, value in tables.items():
            raw = json.dumps(value)
            source.extend([key, raw, "1", digest(raw.encode())])
        (self.references / "static_data_get.bin").write_bytes(
            compress(("\n".join(source) + "\n").encode())
        )
        self.seed()

    def seed(self, currency=10000, friendship=0, claimed=0):
        profile = self.store.account.profile()
        profile["UserEvent"]["VisitorEvents"] = {
            "1": dict(
                Id=1, Points=currency, Friendship=dict(Points=friendship, ClaimedRewardStep=claimed)
            )
        }
        self.save_profile(profile)

    def send(self, route, seq, now=TUESDAY, **args):
        with patch.object(visitor, "datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            return self.call(dict(eventId=1, **args), route, seq)

    def reject(self, route, seq, now=TUESDAY, **args):
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.send(route, seq, now, **args)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_weekday_limit_resets_and_original_gift_retries_are_idempotent(self):
        self.reject(visitor.GIFTS, 59, presentsId=10001, buyCount=1)
        gift = dict(presentsId=10002, buyCount=5)
        result = self.send(visitor.GIFTS, 60, **gift)
        state = result["UserEvent"]["VisitorEvents"]["1"]
        self.assertEqual((state["Points"], state["Friendship"]["Points"]), (5000, 9000))
        self.assertEqual(state["PurchaseCounter"]["10002"]["Count"], 5)
        self.assertEqual(
            datetime.fromisoformat(state["PurchaseCounter"]["10002"]["NextResetTime"]),
            datetime(2025, 3, 19, tzinfo=timezone.utc),
        )
        self.open_session(reconnect=True)
        self.assertEqual(self.send(visitor.GIFTS, 60, **gift), result)
        self.reject(visitor.GIFTS, 60, presentsId=10002, buyCount=1)
        self.reject(visitor.GIFTS, 61, presentsId=10002, buyCount=1)
        later = self.send(visitor.GIFTS, 62, TUESDAY + timedelta(days=2), **gift)
        state = later["UserEvent"]["VisitorEvents"]["1"]
        self.assertEqual((state["Points"], state["Friendship"]["Points"]), (0, 18000))
        self.assertEqual(state["PurchaseCounter"]["10002"]["Count"], 5)

    def test_regular_gift_during_reward_window_and_closed_or_missing_event(self):
        self.seed(currency=1000)
        gift = dict(presentsId=10005, buyCount=2)
        self.reject(visitor.GIFTS, 62, TUESDAY - timedelta(days=1), **gift)
        self.reject(visitor.GIFTS, 63, LAST_SECOND + timedelta(seconds=1), **gift)
        self.reject(visitor.GIFTS, 64, LAST_SECOND, presentsId=10005, buyCount=True)
        self.reject(visitor.GIFTS, 65, LAST_SECOND, presentsId=10005, buyCount=3)
        state = self.send(visitor.GIFTS, 66, LAST_SECOND, **gift)["UserEvent"]["VisitorEvents"]["1"]
        self.assertEqual((state["Points"], state["Friendship"]["Points"]), (0, 800))
        self.assertNotIn("PurchaseCounter", state)
        profile = self.store.account.profile()
        profile["UserEvent"]["VisitorEvents"] = {}
        self.save_profile(profile)
        self.reject(visitor.GIFTS, 67, **gift)
        self.reject(visitor.CLAIM, 68)

    def test_claim_first_step_exact_items_boundaries_and_repeat_receipt(self):
        self.seed(friendship=999)
        self.reject(visitor.CLAIM, 61)
        self.seed(friendship=1000)
        self.reject(visitor.CLAIM, 61, LAST_SECOND + timedelta(seconds=1))
        result = self.send(visitor.CLAIM, 61, LAST_SECOND)
        self.assertEqual(
            {r["ItemId"]: r["Amount"] for r in result["AddedItems"]},
            {70003: 100, 70014: 3, 70006: 50},
        )
        self.assertEqual(
            result["UserEvent"]["VisitorEvents"]["1"]["Friendship"],
            {"Points": 1000, "ClaimedRewardStep": 1},
        )
        self.open_session(reconnect=True)
        self.assertEqual(self.send(visitor.CLAIM, 61, LAST_SECOND + timedelta(seconds=1)), result)
        self.reject(visitor.CLAIM, 62, LAST_SECOND)

    @unittest.skipUnless(INSTALLED.is_file(), "matching game reference unavailable")
    def test_installed_50_steps_three_repeats_and_backroom_media(self):
        self.references = INSTALLED.parent
        self.open_session(reconnect=True)
        self.seed(friendship=195501)
        result = self.send(visitor.CLAIM, 77)
        friend = result["UserEvent"]["VisitorEvents"]["1"]["Friendship"]
        self.assertEqual(friend, {"Points": 165501, "ClaimedRewardStep": 53})
        awarded = {r["ItemId"] for r in result["AddedItems"]}
        self.assertTrue({345010, 340008, 220024, 9110474}.issubset(awarded))
        room = self.call({"IsPartial": True}, my_room.ROUTE, 78)["UserMyRoom"]
        self.assertTrue({345010, 340008}.issubset(room["Used"]))
        self.assertEqual(self.send(visitor.CLAIM, 77)["AddedItems"], result["AddedItems"])
        self.reject(visitor.CLAIM, 79)
