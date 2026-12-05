# SPDX-License-Identifier: Apache-2.0
"""Signed building and portal transitions on the original Heavenhold board."""

import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from guardian_tales.campaigns.campaign import STAGE_CLEARED
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import offline_ad_actions as ads
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement import legacy_buildings as b
from guardian_tales.settlement.legacy_heavenhold import ENTER, RESOURCE, current, write
from tests.village.test_village_harvest import NOW, VillageFixture


class LegacyBuildingTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        specs = []
        for kind, group, levels in [("Inn", 100, [1, 2]), ("Manufacture", 200, [0, 1, 2])]:
            for level in levels:
                specs.append(
                    dict(
                        Id=group + level,
                        GroupId=group,
                        Level=level,
                        BuildingType=kind,
                        Time=60,
                        SoulPoint=10,
                        BuildableCount=1,
                        DeployType="Building",
                    )
                )
        for ident, kind, inn in [
            (800, "BuildingSpot", 0),
            (801, "BuildingSpot", 0),
            (802, "BuildingSpot", 2),
            (900, "LandmarkSpot", 0),
        ]:
            specs.append(dict(Id=ident, BuildingType=kind, InnLevel=inn))
        portal = dict(GroupId=500, DeployType="Portal")
        specs += [
            dict(portal, Id=500, PortalType="Closed", UnlockFeatureId=23),
            dict(
                portal,
                Id=501,
                PortalType="Popup",
                PopupType="GuardianBaseCamp",
                UnlockFeatureId=125,
            ),
            dict(portal, Id=502, PortalType="Popup", PopupType="GuardianBaseCamp"),
            dict(Id=920, BuildingType="ObstacleSpot"),
            dict(Id=700, DeployType="Obstacle", RewardType="RandomItem", RewardId=8, SoulPoint=25),
        ]
        spots = [
            dict(Id=i, SpecId=spec, X=17 if i == 1 else i, Y=28 if i == 1 else 0)
            for i, spec in enumerate([900, 800, 801, 802, 500, 920], 1)
        ]
        rules = dict(
            heavenholddeploydata=specs,
            heavenholdspot=spots,
            heavenholdpreset2=[dict(Id=1, SpecId=101), dict(Id=6, SpecId=700)],
            lobbyvillage={"Candidate": [dict(GroupId=8, ItemId=70001, Amount=50, Probability=1)]},
            unlockfeature=[
                dict(Id=6, Type="StageClear", Value={"Default": 110010014}),
                dict(Id=96, Type="StageOpen", Value={"Default": 100190001}),
                dict(Id=23, Type="QuestClear", Value={"Default": 48}),
                dict(Id=125, Type="GuardianLevel", Value={"Default": 2}),
            ],
            guardianlevel={
                "GuardianLevel": [dict(Level=1, TotalExp=100), dict(Level=2, TotalExp=200)]
            },
        )
        records = []
        for name, value in rules.items():
            raw = json.dumps(value)
            records.extend((name, raw, "1", digest(raw.encode())))
        (self.references / "static_data_get.bin").write_bytes(
            compress(("\n".join(records) + "\n").encode())
        )
        p = self.store.account.profile()
        p["UserProgress"]["StageStates"]["110010014"] = STAGE_CLEARED
        p["User"]["GuardianExperience"] = 0
        for ident, budget in [(70011, 1), (70003, 10)]:
            asset = next((r for r in p["User"]["Assets"] if r["Id"] == ident), None)
            if asset is None:
                p["User"]["Assets"].append(
                    dict(Id=ident, Amount=budget, Spent=0, MaxAdj=0, NextCharge=None)
                )
            else:
                asset.update(Amount=budget, Spent=0)
        self.save_profile(p)
        self.call({}, ENTER, 48)

    def rejected(self, route, body, seq=91):
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.call(body, route, seq)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_legacy_ad_reduces_the_saved_timer_and_normal_completion_still_works(self):
        self.call({"BuildingId": 2, "BuildingSpecId": 200}, b.START, 51)
        account = self.store.account
        state = current(account)
        state["DeployData"][1]["EndTime"] = NOW + 1000
        with self.db:
            write(self.db, state)
        settings = {"AdBuildingUpgrade": {"KakaoGlobal": True}, "AdBuildingUpgradeLimitSec": 600}
        with patch.object(ads, "rules", return_value=(settings, {23: {"PlayLimit": 3}})):
            result = ads.handle(
                account,
                ads.LEGACY,
                {"BuildingId": 2},
                "ad-legacy",
                datetime.fromtimestamp(NOW, timezone.utc),
            )
        self.assertEqual(result[RESOURCE]["DeployData"][1]["EndTime"], NOW + 400)
        self.assertEqual(result["UserClaimedReward"]["Ad"]["Counters"]["23"]["PlayCount"], 1)
        completed = self.call(
            {
                "BuildingId": 2,
                "EndTime": NOW + 400,
                "ServerTime": NOW + 400,
                "QuickComplete": False,
            },
            b.COMPLETE,
            52,
            now=NOW + 400,
        )
        self.assertEqual(completed["DeployData"]["SpecId"], 201)

    def test_removing_stock_obstacle_pays_once_and_rejects_insufficient_funds(self):
        body = {"DeployId": 6}
        p = self.store.account.profile()
        self.asset(p, 70012)["Amount"] = 24
        self.save_profile(p)
        self.rejected(b.REMOVE, body)
        self.asset(p, 70012)["Amount"] = 25
        self.save_profile(p)
        result = self.call(body, b.REMOVE, 51)
        self.assertEqual(self.asset(result, 70012)["Amount"], 0)
        self.assertEqual(self.asset(result, 70001)["Amount"], 150)
        self.assertEqual(result["DeployData"]["SpecId"], 920)
        self.assertEqual(result["AddedItems"], [dict(Id=0, ItemId=70001, Amount=50)])
        self.assertEqual(self.call(body, b.REMOVE, 51)["AddedItems"], [])
        self.rejected(b.REMOVE, body)

    def test_build_timer_budget_worker_and_retry(self):
        order = dict(BuildingId=2, BuildingSpecId=200)
        result = self.call(order, b.START, 51)
        self.assertEqual(result["DeployData"], dict(Id=2, SpecId=200, WorkType=1, EndTime=NOW + 60))
        self.assertEqual(result[RESOURCE]["WorkerUsingCount"], 1)
        self.assertEqual(self.asset(result, 70012)["Amount"], 90)
        self.open_session(reconnect=True)
        self.assertEqual(self.call(order, b.START, 51), result)
        self.rejected(b.START, dict(BuildingId=1, BuildingSpecId=102))
        self.rejected(b.SWAP, dict(DeployId1=2, DeployId2=3))
        finish = dict(BuildingId=2, EndTime=NOW + 60, ServerTime=NOW + 120, QuickComplete=False)
        self.rejected(b.COMPLETE, finish)
        self.rejected(b.COMPLETE, dict(finish, EndTime=NOW + 61))
        out = self.call(finish, b.COMPLETE, 52, now=NOW + 60)
        self.assertEqual(out["DeployData"], dict(Id=2, SpecId=201, WorkType=0, EndTime=0))
        self.assertEqual(out[RESOURCE]["WorkerUsingCount"], 0)
        self.assertEqual(self.asset(out, 70003)["Amount"], 10)
        self.rejected(b.START, dict(BuildingId=3, BuildingSpecId=200))
        self.rejected(b.START, dict(BuildingId=2, BuildingSpecId=202))

    def test_cancellation_restores_plot_and_does_not_refund_construction(self):
        self.call(dict(BuildingId=2, BuildingSpecId=200), b.START, 51)
        canceled = self.call(dict(BuildingId=2), b.CANCEL, 52)
        self.assertEqual(
            (canceled["DeployData"]["SpecId"], self.asset(canceled, 70012)["Amount"]), (800, 90)
        )
        self.call(dict(BuildingId=1, BuildingSpecId=102), b.START, 53)
        out = self.call(dict(BuildingId=1), b.CANCEL, 54)
        self.assertEqual((out["DeployData"]["SpecId"], self.asset(out, 70012)["Amount"]), (101, 80))
        self.rejected(b.CANCEL, dict(BuildingId=1))

    def test_quick_completion_and_swap_preserve_physical_plots(self):
        self.call(dict(BuildingId=2, BuildingSpecId=200), b.START, 51)
        req = dict(BuildingId=2, EndTime=NOW + 60, ServerTime=NOW, QuickComplete=True)
        result = self.call(req, b.COMPLETE, 52)
        self.assertEqual(self.asset(result, 70003)["Amount"], 9)
        self.assertEqual(self.asset(self.call(req, b.COMPLETE, 52), 70003)["Amount"], 9)
        self.rejected(b.SWAP, dict(DeployId1=2, DeployId2=4))
        self.rejected(b.SWAP, dict(DeployId1=1, DeployId2=3))
        moved = self.call(dict(DeployId1=2, DeployId2=3), b.SWAP, 53)[RESOURCE]
        self.assertEqual([r["SpecId"] for r in moved["DeployData"][:3]], [101, 800, 201])
        demolished = self.call(dict(DeployId=3), b.REMOVE, 54)
        self.assertEqual(demolished["DeployData"]["SpecId"], 801)
        self.assertEqual(self.asset(demolished, 70012)["Amount"], 90)
        self.rejected(b.REMOVE, dict(DeployId=3))
        self.rejected(b.REMOVE, dict(DeployId=1))

    def test_quest_and_guardian_gate_base_camp_and_preserve_its_clock(self):
        order = dict(BuildingId=5)
        self.rejected(b.UNLOCK, order)
        p = self.store.account.profile()
        p["UserProgress"]["QuestProgresses"].append(dict(Id=48, Grade=0))
        self.save_profile(p)
        start = self.call(order, b.UNLOCK, 51)
        self.assertEqual(start["DeployData"], dict(Id=5, SpecId=501, WorkType=0, EndTime=NOW))
        self.rejected(b.UPGRADE_PORTAL, order)
        p = self.store.account.profile()
        p["User"]["GuardianExperience"] = 100
        self.save_profile(p)
        upgrade = self.call(order, b.UPGRADE_PORTAL, 52, now=NOW + 180)
        self.assertEqual(upgrade["DeployData"], dict(Id=5, SpecId=502, WorkType=0, EndTime=NOW))
        self.rejected(b.UPGRADE_PORTAL, order)
