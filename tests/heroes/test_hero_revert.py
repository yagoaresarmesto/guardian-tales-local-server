# SPDX-License-Identifier: Apache-2.0
"""Signed Limited Reset packets refund only the selected hero's paid growth."""

import copy
import sqlite3
import unittest

from guardian_tales.heroes.hero_awakening import awaken
from guardian_tales.heroes.hero_revert import HERO_XP, ROUTE
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.village import GOLD, INT_MAX
from tests.heroes.test_hero_awakening import AwakeningFixture


class LimitedResetTests(AwakeningFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        user = self.profile["User"]
        user["Assets"].append(dict(Id=HERO_XP, Amount=2000, Spent=678))
        user["Options"]["AccountBuffs"] = {
            "HeroRevert": "2999-01-01T00:00:00+00:00",
            "AwakeningDc": "2999-01-01T00:00:00+00:00",
        }
        user["Characters"][0].update(Experience=111, BlessLevel=2, Flag=1, Knowledge=7)
        self.save_profile(self.profile)

    def test_reset_refunds_spent_gold_xp_and_paid_stones_and_replays_after_reconnect(self):
        self.awaken([1, 2], discount=True)
        awaken(
            self.store.account,
            dict(CharacterId=1, NodeIndices=[3], discountBuff=False),
            "editor-free-node",
            free=True,
        )
        before = self.store.account.profile()
        hero = before["User"]["Characters"][0]
        self.assertEqual(hero["AwakeningTreeGold"], 14)
        body = {"CharacterId": 1}
        result = self.call(body, ROUTE, sequence=52)
        self.assertEqual(
            result["AddedItems"],
            [
                {"Id": 0, "ItemId": HERO_XP, "Amount": 111},
                {"Id": 2, "ItemId": 70, "Amount": 4},
                {"Id": 0, "ItemId": GOLD, "Amount": 14},
            ],
        )
        expected = copy.deepcopy(before)
        user = expected["User"]
        user["Cas"] += 1
        user["Characters"][0].update(Experience=0, AwakeningTree="", AwakeningTreeGold=0)
        self.asset(expected, GOLD)["Amount"] += 14
        self.asset(expected, HERO_XP)["Amount"] += 111
        user["ItemStackables"][0]["Amount"] += 4
        self.assertEqual(self.store.account.profile(), expected)
        self.assertEqual(result["User"], user)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM free_awakening_nodes").fetchone()[0], 0
        )
        self.db.close()
        self.db = sqlite3.connect(self.state / "server.sqlite3")
        self.open_session(reconnect=True)
        self.assertEqual(self.call(body, ROUTE, sequence=52), result)
        for request, seq in ((body, 53), ({"CharacterId": 2}, 52)):
            with self.assertRaises(PacketError):
                self.call(request, ROUTE, sequence=seq)
        self.assertEqual(self.store.account.profile(), expected)

    def test_eligibility_invalid_mask_and_overflow_preserve_progress(self):
        for name, change in (
            ("missing buff", lambda u: u["Options"].update(AccountBuffs={})),
            (
                "expired buff",
                lambda u: u["Options"]["AccountBuffs"].update(
                    HeroRevert="2020-01-01T00:00:00+00:00"
                ),
            ),
            ("recall flag", lambda u: u["Characters"][0].update(Flag=3)),
            (
                "same hero in training",
                lambda u: u.update(TrainingSlots={"1": {"Id": 1, "CharacterId": 1}}),
            ),
            (
                "same origin in training",
                lambda u: u.update(TrainingSlots={"1": {"Id": 1, "CharacterId": 2}}),
            ),
            ("unknown nodes", lambda u: u["Characters"][0].update(AwakeningTree="CwAAAA==|//8=")),
            ("overflow", lambda u: u["Assets"][0].update(Amount=INT_MAX)),
        ):
            with self.subTest(name=name):
                profile = copy.deepcopy(self.profile)
                profile["User"]["Characters"][0]["AwakeningTreeGold"] = 1
                change(profile["User"])
                self.save_profile(profile)
                with self.assertRaises(PacketError):
                    self.call({"CharacterId": 1}, ROUTE)
                self.assertEqual(self.store.account.profile(), profile)
                self.assertEqual(
                    self.db.execute("SELECT COUNT(*) FROM solo_dungeon_receipts").fetchone()[0], 0
                )

    def test_xp_only_with_another_origin_in_training_and_invalid_requests(self):
        self.profile["User"].update(TrainingSlots={"1": {"Id": 1, "CharacterId": 3}})
        self.save_profile(self.profile)
        for body in (
            {"CharacterId": True},
            {"CharacterId": 999},
            {"CharacterId": 1, "Amount": 999},
        ):
            with self.assertRaises(PacketError):
                self.call(body, ROUTE)
        self.assertEqual(self.store.account.profile(), self.profile)
        self.assertEqual(
            self.call({"CharacterId": 1}, ROUTE)["AddedItems"],
            [{"Id": 0, "ItemId": HERO_XP, "Amount": 111}],
        )
