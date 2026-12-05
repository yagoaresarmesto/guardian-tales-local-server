# SPDX-License-Identifier: Apache-2.0
"""Awakening Dungeon packet replay, ticket settlement, phase awards and stage gates."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from guardian_tales.modes import garage
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import offline_ad_actions as ads
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError
from tests.account.test_snapshots import request, synthetic_snapshot


class GarageTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        drop = {"FixedItems": [{"ItemId": 70001, "Amount": 2}]}
        stage = {
            "Id": 100,
            "ChapterId": 0,
            "OrderId": 1,
            "Event": ["Garage"],
            "IsOpened": True,
            "Name": "garage",
            "Phase": [1, 2],
            "ClearPhase": [{"Rank": "Gold", "Phase": 2}, {"Rank": "Bronze", "Phase": 1}],
            "PhaseRewards": drop,
            "GoldenCarRewards": drop,
            "ClearRewards": drop,
        }
        tables = {
            "stages": [
                stage,
                dict(stage, Id=200, OrderId=2, IsOpened=False),
                dict(stage, Id=300, VersionFrom={"KakaoGlobal": "v9.99"}),
            ],
            "counter": {
                "PlayCounter": [
                    {
                        "Id": 1,
                        "PlayLimit": 3,
                        "RefillAmount": 1,
                        "RefillLimit": 30,
                        "RefillCost": [100],
                    },
                    {"Id": 22, "PlayLimit": 1},
                ]
            },
            "constants": {"GarageGoldenCarChance": 0, "AdGarageTicket": {"KakaoGlobal": True}},
        }
        records = []
        for key, table in tables.items():
            data = json.dumps(table)
            records.append(f"{key}\n{data}\n1\n{digest(data.encode())}\n")
        (root / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        self.store = GuestStore(self.db, root)
        self.session = BootstrapSession(self.store)
        self.session.handle(
            request("/auth/sign-in", {"AuthKind": 0, "AccessToken": "local", "Reconnect": False})
        )
        with self.db:
            profile = synthetic_snapshot()["profile"]
            profile["UserProgress"]["StageStates"] = {}
            for asset in profile["User"]["Assets"]:
                if asset["Id"] == 70003:
                    asset["Amount"] = 500
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
            self.db.execute("INSERT INTO prologue_selection VALUES(1,'local','{}')")

    def call(self, operation, seq, stage=100, **fields):
        body = (
            {"StageId": stage, **fields} if operation not in (garage.REFILL, ads.GARAGE) else None
        )
        packet = request(operation, body)
        packet["sequence_id"] = seq
        return json.loads(self.session.handle(packet).body)

    def test_offline_pass_refills_each_used_ticket_after_previous_daily_watch(self):
        profile = self.store.account.profile()
        ticket = profile["User"]["GarageTicket"]
        ticket.update(PlayCount=3, RefillCount=1, NextDailyReset="2099-12-31T00:00:00+00:00")
        counters = profile["UserClaimedReward"]["Ad"]["Counters"]
        counters["22"] = dict(ticket, Type=22, RefillCount=0, PlayCount=1)
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))

        lobby = json.loads(self.session.handle(request("/auth/fetch-account")).body)
        # A client with the old exhausted counter blocks the request at the button.
        self.assertEqual(lobby["UserClaimedReward"]["Ad"]["Counters"]["22"]["PlayCount"], 0)
        result = self.call(ads.GARAGE, 200)
        self.assertEqual(result["User"]["GarageTicket"]["PlayCount"], 2)
        self.assertEqual(result["User"]["GarageTicket"]["RefillCount"], 1)
        self.assertEqual(result["User"]["Assets"], profile["User"]["Assets"])
        self.assertEqual(result["UserClaimedReward"]["Ad"]["Counters"]["22"]["PlayCount"], 0)
        self.assertEqual(self.call(ads.GARAGE, 200), result)
        for seq, used in ((201, 1), (202, 0)):
            result = self.call(ads.GARAGE, seq)
            self.assertEqual(result["User"]["GarageTicket"]["PlayCount"], used)
            self.assertEqual(result["User"]["GarageTicket"]["RefillCount"], 1)
            self.assertEqual(result["User"]["Assets"], profile["User"]["Assets"])
        packet = request(ads.GARAGE)
        packet["sequence_id"] = 203
        self.assertEqual(self.session.handle(packet).result_type, 1)
        self.assertEqual(self.store.account.profile()["User"]["GarageTicket"]["PlayCount"], 0)
        self.assertIn("NormalRewardItems", self.call(garage.OPEN, 204))

    def test_failed_requests_resume_and_gold_clear_then_sweep_with_gem_refill(self):
        with self.assertRaises(PacketError):
            self.call(garage.OPEN, 1, stage=200)
        with self.assertRaises(PacketError):
            self.call(garage.OPEN, 1, stage=300)
        with self.assertRaises(PacketError):
            self.call(garage.SWEEP, 1, Count=1)
        run = self.call(garage.OPEN, 1)
        self.assertEqual(len(run["NormalRewardItems"]), 2)
        self.assertEqual(self.call(garage.OPEN, 1), run)
        self.assertIn("Now", self.call(garage.START, 2))
        self.call(garage.LOSS, 3, LossTime=1)
        flags = {"1": 0, "2": 0}
        before = list(self.db.iterdump())
        for phases in ({"1": 1}, {"3": 0}, [1, 2]):
            with self.assertRaises(PacketError):
                self.call(garage.CLEAR, 4, PhaseCleared=phases, IsAuto=False)
        self.assertEqual(list(self.db.iterdump()), before)
        clear = self.call(garage.CLEAR, 4, PhaseCleared=flags, IsAuto=True)
        self.assertEqual(clear["Rank"], 1)
        self.assertEqual(clear["AddedItems"][0]["Amount"], 6)
        self.assertEqual(clear["UserProgress"]["StageStates"]["100"], 4 | 128 | 256)
        self.assertEqual(clear["UserProgress"]["StageStates"]["200"], 1)
        self.assertEqual(clear["User"]["GarageTicket"]["PlayCount"], 0)
        self.assertEqual(self.call(garage.CLEAR, 4, PhaseCleared=flags, IsAuto=True), clear)
        self.call(garage.END, 5)
        self.call(garage.OPEN, 6, stage=200)
        sweep = self.call(garage.SWEEP, 7, Count=4)
        self.assertEqual(sweep["User"]["GarageTicket"]["PlayCount"], 3)
        self.assertEqual(sweep["User"]["GarageTicket"]["RefillCount"], 1)
        self.assertEqual(
            next(x for x in sweep["User"]["Assets"] if x["Id"] == 70003)["Amount"], 400
        )
        self.assertEqual(sweep["AddedItems"][0]["Amount"], 24)
        self.assertEqual(self.call(garage.SWEEP, 7, Count=4), sweep)
        self.call(garage.REFILL, 8)
        before = list(self.db.iterdump())
        for count in (100, True):
            with self.assertRaises(PacketError):
                self.call(garage.SWEEP, 9, Count=count)
        with self.assertRaises(PacketError):
            self.call(garage.SWEEP, 7, Count=1)
        self.assertEqual(list(self.db.iterdump()), before)
