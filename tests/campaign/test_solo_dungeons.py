# SPDX-License-Identifier: Apache-2.0
"""Solo stage protocol through the signed-in packet dispatcher."""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from guardian_tales.modes.expedition import unexplored
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import PacketError, encode_packet
from tests.account.test_snapshots import request, synthetic_snapshot


class SoloDungeonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        rows = [
            {
                "Id": 202010000 + n,
                "StageNo": n,
                "Event": ["Tower"],
                "Rewards": {"Default": [{"ItemId": 70001, "Amount": 10}]},
            }
            for n in range(1, 4)
        ]
        rows.append({"Id": 290020001, "StageNo": 1, "Event": ["Tower"], "Rewards": {"Default": []}})

        def drop(ident, amount):
            return {
                "CandidateSet": [
                    {"Items": [{"Probability": 1, "Item": {"ItemId": ident, "Amount": amount}}]}
                ]
            }

        first = dict(
            Id=404011009,
            ChapterId=401,
            Event=["Rift"],
            Tilemap={"Default": "new_rift_1"},
            OrderId=1,
            IsOpened=True,
            StageNo=9,
            Stamina=10,
            RewardType="Gold",
            BoostMultiplier=3,
            ClearTime=[{"Rank": "Gold", "Time": 120}, {"Rank": "Silver", "Time": 180}],
            BossRewards_Gold=drop(70001, 25),
            BossRewards_Silver=drop(70001, 12),
        )
        rows += [
            first,
            dict(first, Id=404011019, OrderId=2, IsOpened=False),
            dict(first, Id=404201085, ChapterId=420, Stamina=0),
            dict(
                first,
                Id=404110020,
                ChapterId=411,
                RewardType="EvolveNone",
                EvolveRewards_Gold=drop(91101, 1),
            ),
            dict(first, Id=620010019, ChapterId=1, EventRiftType="Normal", Stamina=0),
        ]
        tables = {
            "tower2": {
                "Towers": [{"ChapterId": 201, "Floors": 3}],
                "HeroTowers": [
                    {
                        "ChapterId": 2,
                        "TotalFloor": {"Default": 1},
                        "VersionFrom": {"KakaoGlobal": "v9.99"},
                    }
                ],
            },
            "stages": rows,
            "items": [
                {"Id": 70001, "Type": "goods"},
                {"Id": 110008, "Type": "ticket"},
                {"Id": 80315, "Type": "evolve_stone", "EvolveGroup": 101},
                {"Id": 80335, "Type": "evolve_stone", "EvolveGroup": 101},
                {"Id": 80001, "Type": "evolve_stone", "EvolveGroup": 1},
                {
                    "Id": 91101,
                    "Name": "evolve_stone_box_group_none",
                    "BoxType": "EvolveStone",
                    "EvolveGroups": [101],
                    "MinCount": 1,
                    "MaxCount": 1,
                },
            ],
            "counter": {
                "PlayCounter": [
                    {"Id": 10, "PlayLimit": 3},
                    {
                        "Id": 4,
                        "PlayLimit": 1,
                        "RefillAmount": 1,
                        "RefillLimit": 1,
                        "RefillCost": [300],
                        "RefillTicketId": 110017,
                        "RefillTicketAmount": 1,
                    },
                ]
            },
            "constants": {"PaidGoldDungeonTicketPrice": 100, "GemsForStageClearGrade": 50},
            "guardianlevel": {"Constants": {"MaxSweepCount": 50}},
            "s3liveevents": {
                "LiveEvents": [{"Id": 1, "EventRiftClearDrop": {"620010019": [280, 190]}}]
            },
        }
        self.write_tables(tables)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = GuestStore(self.db, self.root)
        self.session = BootstrapSession(self.store)
        profile = synthetic_snapshot()["profile"]
        for asset in profile["User"]["Assets"]:
            if asset["Id"] == 70006:
                asset["Amount"] = 60
            elif asset["Id"] == 70003:
                asset["Amount"] = 1000
        profile["UserEvent"]["LiveEvents"]["1"] = {
            "Id": 1,
            "RiftTicket": {"Type": 4, "PlayCount": 0, "RefillCount": 0},
        }
        with self.db:
            self.db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)", ("0" * 64, "test", "{}", "{}")
            )
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        self.seq = 0

    def write_tables(self, tables):
        lines = []
        for name, value in tables.items():
            raw = json.dumps(value)
            lines.extend([name, raw, "1", digest(raw.encode())])
        (self.root / "static_data_get.bin").write_bytes(
            compress(("\n".join(lines) + "\n").encode())
        )

    def call(self, route, body=None, seq=None):
        self.seq += 1
        packet = request(route, body)
        packet["sequence_id"] = seq or self.seq
        return read_json_body(parse_packet(encode_packet(self.session.handle(packet))))

    def login(self):
        self.call("/auth/sign-in", {"AuthKind": 0, "AccessToken": "local", "Reconnect": False})

    def test_unexplored_calendar_scoring_shop_and_rank_reward(self):
        self.write_tables(
            {
                "seasondate": {
                    "EventPeriod": [
                        {
                            "Id": 22000001,
                            "From": {"KakaoGlobal": "2026-03-17T14:00:00+09:00"},
                            "To": {"KakaoGlobal": "2026-04-14T13:59:59+09:00"},
                            "RewardUntil": {"KakaoGlobal": "2026-04-21T13:59:59+09:00"},
                        }
                    ]
                },
                "stages": [{"Id": 250020001, "Time": 120, "PartyCount": 3}],
                "items": [{"Id": 70001, "Type": "goods"}, {"Id": 70003, "Type": "goods"}],
                "unexploredexpeditionevents": {
                    "Seasons": [
                        {
                            "Id": 1,
                            "SeasonId": 22000001,
                            "StageId": 250020001,
                            "EventCoinExchangeMagnification": 16800,
                            "EventCoinPlayLimit": 320,
                        }
                    ],
                    "Constants": {
                        "RemainingTimeBonus": 5,
                        "RemainingPartyBonus": 0.1,
                        "PartySwitchingBonus": 0.0235,
                    },
                    "Ranks": [
                        {
                            "EventId": 1,
                            "RankRange": [1, 1],
                            "SeasonRewards": [{"ItemId": 70003, "Amount": 1000}],
                        }
                    ],
                    "Shop": [
                        {
                            "ShopId": 4,
                            "EventId": 1,
                            "Cash": 10,
                            "PurchaseLimitCount": 2,
                            "Rewards": [{"ItemId": 70001, "Amount": 100}],
                        }
                    ],
                },
            }
        )
        self.login()
        call = self.call
        result = {
            "PlayTime": "00:02:00",
            "KillScore": 1680000,
            "Survivors": 3,
            "PartySwitchingCount": 1,
        }
        now = self.enterContext(patch.object(unexplored, "utc_now"))
        now.return_value = datetime(2026, 4, 1, tzinfo=timezone.utc)
        with self.assertRaises(PacketError):
            call(unexplored.END, result)
        self.assertEqual(call(unexplored.TOP)["Rankings"], [])
        self.assertEqual(
            call(unexplored.ENTER, {"IsPartial": False})[unexplored.RESOURCE]["SeasonId"], 1
        )
        with self.assertRaises(PacketError):
            call(unexplored.BUY, {"ShopId": 4, "count": 1})
        done = call(unexplored.END, result, seq=70)
        self.assertEqual(done["TotalScore"], 2223480)
        self.assertTrue(done["NewRecord"])
        self.assertEqual(done[unexplored.RESOURCE]["EventCoinBalance"], 132)
        self.assertEqual(call(unexplored.END, result, seq=70), done)
        self.assertEqual(call(unexplored.MINE)["MyRanking"], 1)
        self.assertEqual(call(unexplored.TOP)["MyEntry"]["Value"], done["TotalScore"])
        self.assertFalse(call(unexplored.END, result)["NewRecord"])
        self.assertEqual(
            call(unexplored.END, result)[unexplored.RESOURCE]["PlayEarnedEventCoin"], 320
        )
        buy = call(unexplored.BUY, {"ShopId": 4, "count": 2}, seq=71)
        self.assertEqual(buy["AddedItems"][0]["Amount"], 200)
        self.assertEqual(call(unexplored.BUY, {"ShopId": 4, "count": 2}, seq=71), buy)
        with self.assertRaises(PacketError):
            call(unexplored.BUY, {"ShopId": 4, "count": 1})
        with self.assertRaises(PacketError):
            call(unexplored.CLAIM)
        now.return_value = datetime(2026, 4, 18, tzinfo=timezone.utc)
        with self.assertRaises(PacketError):
            call(unexplored.END, result)
        claim = call(unexplored.CLAIM, seq=72)
        self.assertEqual(claim["AddedItems"][0]["Amount"], 1000)
        self.assertEqual(call(unexplored.CLAIM, seq=72), claim)
        self.assertTrue(call(unexplored.DOT)["SeasonClaimed"])
        with self.assertRaises(PacketError):
            call(unexplored.CLAIM)
        now.return_value = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.assertFalse(call(unexplored.DOT)["SeasonId"])
        self.assertEqual(call(unexplored.TOP)["Rankings"], [])
        self.assertEqual(
            call(unexplored.ENTER, {"IsPartial": True})[unexplored.RESOURCE]["SeasonId"], 0
        )
        self.assertNotIn(unexplored.RESOURCE, self.store.account.profile())
        now.return_value = datetime(2026, 4, 18, tzinfo=timezone.utc)
        self.assertEqual(
            call(unexplored.ENTER, {"IsPartial": True})[unexplored.RESOURCE]["EventCoinBalance"],
            300,
        )

    def test_tower_normal_entry_order_progress_rewards_and_replay(self):
        self.login()
        self.assertEqual(self.call("/tower/enter")["UserProgress"]["Towers"], {})
        first = {"StageId": 202010001}
        second = {"StageId": 202010002}
        self.call("/tower/start-stage", first)
        self.call("/tower/open-stage", first)
        clear = dict(first, StageCustom={"StageId": 202010001})
        hit = self.call("/tower/clear-stage/v3", clear, seq=30)
        self.assertEqual(hit["AddedItems"], [{"Id": 0, "ItemId": 70001, "Amount": 10}])
        self.assertEqual(
            hit["UserProgress"]["Towers"]["20201"], {"Floor": 1, "Unlocked": True, "Cleared": True}
        )
        self.assertEqual(self.call("/tower/clear-stage/v3", clear, seq=30), hit)
        self.call("/tower/end-stage", first)
        self.call("/tower/start-stage", first)
        self.assertEqual(self.call("/tower/clear-stage/v3", clear)["AddedItems"], [])
        self.call("/tower/start-stage", second)
        self.call("/tower/end-stage", second)
        with self.assertRaises(PacketError):
            self.call("/tower/clear-stage/v3", dict(second, StageCustom={}))
        self.assertEqual(self.call("/tower/enter")["UserProgress"]["Towers"]["20201"]["Floor"], 2)

    def test_tower_rejects_locked_unpublished_foreign_or_unstarted_stage(self):
        with self.assertRaises(PacketError):
            self.call("/tower/enter")
        self.login()
        for route, body in [
            ("/tower/start-stage", {"StageId": 202010002}),
            ("/tower/start-stage", {"StageId": 290020001}),
            ("/tower/clear-stage/v3", {"StageId": 202010001, "StageCustom": {}}),
            (
                "/tower/clear-stage/v3",
                {"StageId": 202010001, "StageCustom": {"StageId": 202010002}},
            ),
        ]:
            with self.subTest(route=route, body=body), self.assertRaises(PacketError):
                self.call(route, body)
        self.assertEqual(self.store.account.profile()["UserProgress"]["Towers"], {})

    def rift_battle(self, ident, elapsed=50, boost=False, auto=True):
        body = {"StageId": ident}
        self.assertEqual(
            self.call("/rift/open-stage/v3", dict(body, Count=1, IsBoost=boost))["Tilemap"],
            "new_rift_1",
        )
        self.assertTrue(self.call("/rift/start-stage", body)["SendDamage"])
        self.call("/rift/add-loss-time", dict(body, LossTime=1))
        beat = self.call(
            "/rift/beat-monsters/v3", dict(body, MonsterHandleNames=["boss"], PlayTime=elapsed)
        )
        self.assertEqual(beat["PlayedTime"], elapsed)
        return self.call("/rift/clear-stage/v2", dict(body, IsAuto=auto, Damages=[100, 25]))

    def test_rift_rank_unlock_boost_and_atomic_sweep_retry(self):
        self.login()
        stage = {"StageId": 404011009}
        sweep = dict(stage, Count=2, IsBoost=True)
        with self.assertRaises(PacketError):
            self.call("/rift/sweep-stage/v2", sweep)
        with self.assertRaises(PacketError):
            self.call("/rift/start-stage", {"StageId": 404011019})
        slow = self.rift_battle(stage["StageId"], elapsed=140)
        self.assertEqual(slow["DropGold"], 12)
        self.assertEqual(slow["UserProgress"]["StageStates"]["404011019"], 1)
        with self.assertRaises(PacketError):
            self.call("/rift/sweep-stage/v2", sweep)
        won = self.rift_battle(stage["StageId"], boost=True, auto=False)
        self.assertEqual(won["DropGold"], 75)
        self.assertIn({"Id": 0, "ItemId": 70003, "Amount": 50}, won["AddedItems"])
        self.assertEqual(won["UserRecord"]["RiftClearCount"]["401"], 2)
        self.assertFalse(won["UserProgress"]["StageStates"]["404011009"] & 256)
        first = self.call("/rift/sweep-stage/v2", sweep, seq=50)
        self.assertEqual((first["DropGold"], first["AddedItems"]), (150, []))
        self.assertEqual(self.call("/rift/sweep-stage/v2", sweep, seq=50), first)
        self.assertEqual(first["User"]["StageBoostTicket"]["PlayCount"], 3)
        with self.assertRaises(PacketError):
            self.call("/rift/sweep-stage/v2", dict(sweep, Count=1000))
        self.assertEqual(self.store.account.profile()["UserRecord"]["RiftClearCount"]["401"], 4)
        replay = self.rift_battle(stage["StageId"])
        self.assertNotIn(70003, [i["ItemId"] for i in replay["AddedItems"]])
        self.call("/rift/end-stage", stage)
        with self.assertRaises(PacketError):
            self.call("/rift/clear-stage/v2", dict(stage, IsAuto=True, Damages=[]))

    def test_rift_gnome_tickets_stone_selection_and_event_refill(self):
        self.login()
        buy = self.call("/rift/buy-gnome-gold-dungeon-ticket", {"Count": 2}, seq=61)
        self.assertEqual(buy["AddedItems"][0]["Amount"], 2)
        self.assertEqual(
            self.call("/rift/buy-gnome-gold-dungeon-ticket", {"Count": 2}, seq=61), buy
        )
        self.rift_battle(404201085)
        ticket = next(
            i
            for i in self.store.account.profile()["User"]["ItemStackables"]
            if i["ItemId"] == 110008
        )
        self.assertEqual(ticket["Amount"], 1)
        choice = {"UniqueStoneId": 80335, "StoryStoneIds": [80001]}
        selected = self.call(
            "/rift/set-evolvestone-reward", {"RiftRewardType": 4, "RiftEvolveStoneReward": choice}
        )
        self.assertEqual(selected["UserProgress"]["RiftEvolveStoneRewards"]["EvolveNone"], choice)
        with self.assertRaises(PacketError):
            self.call(
                "/rift/set-evolvestone-reward",
                {"RiftRewardType": 5, "RiftEvolveStoneReward": choice},
            )
        won = self.rift_battle(404110020)
        self.assertIn(80335, [i["ItemId"] for i in won["AddedItems"]])
        self.rift_battle(620010019)
        recharged = self.call("/rift/reset-playcount", {"EventId": 1}, seq=89)
        self.assertEqual(recharged["UserEvent"]["LiveEvents"]["1"]["RiftTicket"]["PlayCount"], 0)
        self.assertEqual(self.call("/rift/reset-playcount", {"EventId": 1}, seq=89), recharged)
        self.rift_battle(620010019)
        with self.assertRaises(PacketError):
            self.call("/rift/reset-playcount", {"EventId": 1})
