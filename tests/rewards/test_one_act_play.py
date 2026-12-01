# SPDX-License-Identifier: Apache-2.0
"""The Heavenhold theatre pays only released, unlocked, previously unclaimed episodes."""

import base64
import json
import unittest

from guardian_tales.inventory.items import inventory_item
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards.one_act_play import CLAIM
from guardian_tales.runtime.packet_reader import PacketError
from tests.village.test_village_harvest import VillageFixture


def scene(ident, **fields):
    row = dict(
        Id=ident,
        Visible=True,
        Category="Comic",
        UnlockQuestId=27,
        UnlockItemId=0,
        Rewards=[{"ItemId": 70003, "Amount": 10}],
    )
    return dict(row, **fields)


class OneActPlayTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        scenes = [
            scene(1, Visible=False),
            scene(
                7,
                Category="XLog",
                UnlockQuestId=0,
                UnlockItemId=32001,
                Rewards=[{"ItemId": 70003, "Amount": 50}],
            ),
            scene(16),
            scene(24, VersionFrom={"KakaoGlobal": "v9.99"}),
            scene(45, Category="VisitorBook", UnlockQuestId=0),
            scene(48, Category="VisitorBook", UnlockQuestId=0, UnlockItemId=21587),
            scene(49, DateFrom={"KakaoGlobal": "2099-01-01T00:00:00+09"}),
        ]
        tables = {"oneactplaydata": scenes, "items": [dict(Id=70003, Type="goods")]}
        records = []
        for key, data in tables.items():
            content = json.dumps(data)
            records.append(f"{key}\n{content}\n1\n{digest(content.encode())}\n")
        (self.references / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        p = self.store.account.profile()
        self.asset(p, 70003)["Amount"] = 100
        p["UserProgress"]["QuestProgresses"] = [{"Id": 27, "Grade": -1}]
        p["UserClaimedReward"]["OneActPlay"] = ""
        self.save_profile(p)

    def test_completed_quest_pays_once_across_reconnect_and_new_sequence(self):
        body = {"OneActPlayId": 16}
        with self.assertRaises(PacketError):
            self.call(body, CLAIM)
        p = self.store.account.profile()
        p["UserProgress"]["QuestProgresses"][0]["Grade"] = 0
        self.save_profile(p)
        reward = self.call(body, CLAIM)
        self.assertEqual(self.asset(reward, 70003)["Amount"], 110)
        self.assertEqual(reward["AddedItems"], [{"Id": 0, "ItemId": 70003, "Amount": 10}])
        self.assertEqual(
            base64.b64decode(reward["UserClaimedReward"]["OneActPlay"]), bytes((0, 0, 1))
        )
        self.open_session(reconnect=True)
        for sequence in (51, 52):
            repeated = self.call(body, CLAIM, sequence)
            self.assertEqual(repeated["User"], reward["User"])
            self.assertEqual(repeated["UserClaimedReward"], reward["UserClaimedReward"])
            self.assertEqual(repeated["AddedItems"], [])
        with self.assertRaises(PacketError):
            self.call({"OneActPlayId": 45}, CLAIM, 51)

    def test_item_gated_log_and_visitor_book(self):
        p = self.store.account.profile()
        p["User"]["ItemMiscs"].append(inventory_item(60001, 32001))
        self.save_profile(p)
        log = self.call({"OneActPlayId": 7}, CLAIM, 70)
        self.assertEqual(self.asset(log, 70003)["Amount"], 150)
        self.assertEqual(self.call({"OneActPlayId": 45}, CLAIM, 71)["AddedItems"][0]["Amount"], 10)
        with self.assertRaises(PacketError):
            self.call({"OneActPlayId": 48}, CLAIM, 72)
        p = self.store.account.profile()
        p["User"]["ItemStackables"].append(inventory_item(60002, 21587))
        self.save_profile(p)
        self.assertEqual(self.call({"OneActPlayId": 48}, CLAIM, 72)["AddedItems"][0]["Amount"], 10)

    def test_captured_claim_flag_without_the_former_unlock_item(self):
        p = self.store.account.profile()
        p["UserClaimedReward"]["OneActPlay"] = "gA=="
        self.save_profile(p)
        result = self.call({"OneActPlayId": 7}, CLAIM)
        self.assertEqual(result["AddedItems"], [])
        self.assertEqual(result["UserClaimedReward"], p["UserClaimedReward"])
        self.assertEqual(self.store.account.profile(), p)

    def test_hidden_unreleased_unknown_and_invalid_episodes_do_not_change_the_save(self):
        p = self.store.account.profile()
        p["UserProgress"]["QuestProgresses"][0]["Grade"] = 0
        self.save_profile(p)
        for ident in (1, 24, 49, 999, 0, True):
            with self.assertRaises(PacketError):
                self.call({"OneActPlayId": ident}, CLAIM)
            self.assertEqual(self.store.account.profile(), p)
