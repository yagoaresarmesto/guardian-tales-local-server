# SPDX-License-Identifier: Apache-2.0
"""Signed requests from the character settings and Coffee Grinder popups."""

import json
import sqlite3
import unittest
from unittest.mock import patch

from guardian_tales.accounts import appearance
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.rewards import coffee_grinders
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError
from tests.account.test_snapshots import request


class CharacterSettingsTests(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        store = GuestStore(db)
        self.account = store.account
        self.account.complete_prologue(
            "Knight",
            dict(
                IsMale=True, VoiceType=0, Weapon1ItemId=101, Weapon2ItemId=102, BobLindaQuestGrade=0
            ),
        )
        self.enterContext(patch.object(self.account.references, "read_bytes", return_value=b"test"))
        self.session = BootstrapSession(store)
        self.session.signed_in = True

    def call(self, route, body, seq):
        q = request(route, body)
        q["sequence_id"] = seq
        return json.loads(self.session.handle(q).body)["User"]

    def test_change_gender_at_same_rank_preserves_equipment_and_ignores_old_retries(self):
        profile = self.account.profile()
        profile["User"]["Characters"][0]["CharacterId"] = 59
        save_profile(self.account, profile)
        self.account.db.commit()
        rows = [
            {"Id": i, "OriginId": o, "Rank": rank, "SummonCategory": "Story"}
            for i, o, rank in [(2, 2, 0), (59, 2, 4), (1, 1, 0), (45, 1, 4)]
        ]
        with patch.object(
            appearance,
            "appearance_catalog",
            return_value=(
                {r["Id"]: r for r in rows},
                {(r["OriginId"], r["Rank"]): r for r in rows},
                4,
            ),
        ):
            body = {"CharacterId": 1, "VoiceType": 2}
            new = self.call(appearance.GENDER, body, 110)
            self.assertEqual(
                new["Characters"][0], dict(profile["User"]["Characters"][0], CharacterId=45)
            )
            self.assertEqual(new["VoiceType"], 2)
            new = self.call(appearance.SPRITE, {"CharacterId": 1, "SpriteRank": 0}, 111)
            self.assertEqual(new["Characters"][0]["SpriteRank"], 0)
            self.call(appearance.VOICE, {"VoiceType": 1}, 112)
            retry = self.call(appearance.GENDER, body, 110)
            self.assertEqual((retry["Characters"][0]["CharacterId"], retry["VoiceType"]), (45, 1))
            for route, body in (
                (appearance.GENDER, {"CharacterId": 900, "VoiceType": 2}),
                (appearance.SPRITE, {"CharacterId": 1, "SpriteRank": 6}),
                (appearance.VOICE, {"VoiceType": True}),
            ):
                with self.assertRaises(PacketError):
                    self.call(route, body, 113)

    def test_grinders_refill_reserve_and_preserve_funds_at_cap_or_on_retry(self):
        profile = self.account.profile()
        assets = {a["Id"]: a for a in profile["User"]["Assets"]}
        assets[70006]["MaxAdj"] = 26
        assets[70010]["Amount"] = 15
        assets[70032]["Amount"] = 2895
        save_profile(self.account, profile)
        self.account.db.commit()
        with patch.object(coffee_grinders, "rules", return_value=(63, 90, 1, 5, 10, 3000)):

            def balances(seq):
                result = self.call(coffee_grinders.ROUTE, None, seq)
                rows = {a["Id"]: a for a in result["Assets"]}
                return rows[70006]["MaxAdj"], rows[70010]["Amount"], rows[70032]["Amount"]

            self.assertEqual(balances(71), (27, 10, 2985))
            self.assertEqual(balances(72), (27, 5, 2995))
            self.assertEqual(balances(71), (27, 5, 2995))
            with self.assertRaises(PacketError):
                balances(73)
            self.assertEqual(balances(72), (27, 5, 2995))
