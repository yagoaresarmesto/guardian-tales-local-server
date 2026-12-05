# SPDX-License-Identifier: Apache-2.0
"""Verify Heavenhold construction, costs, retries and changes to captured villages."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from guardian_tales.rewards import offline_ad_actions as ads
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import PacketError, encode_packet
from guardian_tales.settlement import village_buildings as village
from guardian_tales.settlement import village_construction as jobs
from tests.account.test_snapshots import request, synthetic_snapshot


class VillageBuildingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "static_data_get.bin").write_bytes(b"synthetic")
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.store = GuestStore(db, root)
        snap = synthetic_snapshot()
        user = snap["profile"]["User"]
        for item, amount in ((70011, 1), (70012, 5000), (70005, 100), (70003, 100)):
            a = next((a for a in user["Assets"] if a["Id"] == item), None)
            if a is None:
                a = {"Id": item, "Spent": 0}
                user["Assets"].append(a)
            a["Amount"] = amount
        initial = {
            "UserId": user["Id"],
            "Cas": 1,
            "WorkerUsingCount": 0,
            "UnlockBuildings": [],
            "Buildings": [{"Id": 1, "SpecId": 10001, "Status": 0, "AssetIdx": 0, "EndTime": 0}],
            "Manufacture": [{"Type": 1, "Level": 1}],
        }
        snap["startup_reads"]["/lobby-village/enter"]["value"]["UserLobbyVillage"] = initial
        db.execute(
            "INSERT INTO imported_account VALUES(1,?,?,?,?)",
            ("x", "village", json.dumps(snap["startup_reads"]), "{}"),
        )
        with db:
            db.execute(
                "UPDATE local_account SET profile=? WHERE id=1", (json.dumps(snap["profile"]),)
            )
        inn = {
            "Id": 10001,
            "Level": 4,
            "GroupId": 10000,
            "BuildingType": "Inn",
            "MaxManufactureLevel": 2,
        }
        house = {
            "Id": 31000,
            "Level": 0,
            "GroupId": 31000,
            "Section": 1,
            "BuildableCount": 1,
            "BuildingType": "House",
            "InnLevel": 1,
            "Time": 120,
            "SoulPoint": 300,
            "StarPiece": 2,
            "Effect": [],
            "UpgradeRequirement": [],
            "AlternativeAssetName": ["alt"],
        }
        monument = {
            "Id": 40000,
            "Level": 0,
            "GroupId": 40000,
            "Section": 0,
            "BuildingType": "Monument",
            "UnlockValue": 1,
            "UnlockCondition": "Section",
            "UnlockSP": 500,
        }
        specs = {s["Id"]: s for s in [inn, house, monument, dict(house, Id=31001, Level=1)]}
        spot = {"SpotType": "BuildingSpot", "Section": 1}
        data = village.BuildingCatalog(
            specs,
            {10: spot, 11: spot},
            {
                1: {
                    "VersionFrom": {"KakaoGlobal": "v3.00"},
                    "RequirementInnLevel": 1,
                    "RequirementQuestId": 0,
                }
            },
            {
                "InnManufactureUpgradeCost": [700],
                "BuildingColorChangeCost": 25,
                "NonDestructibleBuildings": [],
            },
            {},
            {},
        )
        self.data = data
        m = patch.object(village, "catalog", return_value=data)
        m.start()
        self.addCleanup(m.stop)
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True
        self.session.request_epoch = "fixture"

    def call(self, route, body, seq):
        packet = request(route, body)
        packet["sequence_id"] = seq
        return read_json_body(parse_packet(encode_packet(self.session.handle(packet))))

    def test_village_ad_shortens_active_job_and_preserves_costs(self):
        self.data.buildings[31001]["Time"] = 1200
        before = self.call(jobs.START, {"buildingId": 10, "buildingSpecId": 31001}, 60)
        settings = {"AdBuildingUpgrade": {"KakaoGlobal": True}, "AdBuildingUpgradeLimitSec": 600}
        with patch.object(ads, "rules", return_value=(settings, {23: {"PlayLimit": 3}})):
            result = self.call(ads.VILLAGE, {"buildingId": 10}, 61)
            self.assertEqual(self.call(ads.VILLAGE, {"buildingId": 10}, 61), result)
        self.assertFalse(result["Completed"])
        self.assertEqual(result["UserLobbyVillage"]["WorkerUsingCount"], 1)
        self.assertEqual(
            result["UserLobbyVillage"]["Buildings"][1]["EndTime"],
            before["UserLobbyVillage"]["Buildings"][1]["EndTime"] - 600,
        )
        self.assertEqual(self.store.account.profile()["User"]["Assets"], before["User"]["Assets"])

    def test_deploy_saves_owned_people_and_enforces_portal_unlock(self):
        state = village.current_village(self.store.db)
        state["VillagerIds"] = [37]
        profile = self.store.account.profile()
        hero = profile["User"]["Characters"][0]
        self.data.heroes[hero["CharacterId"]] = {"ElementalType": "Ice"}
        self.data.buildings.update(
            {
                20: {"BuildingType": "Facility", "FollowerSlots": 1},
                21: {"BuildingType": "Attraction", "HeroSlots": 1, "RequireElemental": "Ice"},
                30: {
                    "Id": 30,
                    "BuildingType": "Portal",
                    "GroupId": 30,
                    "Level": 0,
                    "IsOpened": False,
                    "UnlockFeatureId": 23,
                    "InnLevel": 0,
                },
                31: {
                    "Id": 31,
                    "BuildingType": "Portal",
                    "GroupId": 30,
                    "Level": 1,
                    "IsOpened": True,
                    "PortalType": "TrainingRoom",
                },
            }
        )
        state["Buildings"].extend({"Id": i, "SpecId": i, "Status": 0} for i in (20, 21, 30))
        with self.store.db:
            self.store.db.execute("INSERT INTO village_state VALUES(1,?)", (json.dumps(state),))
        body = {"villagerInfos": {"20": [37]}, "heroInfos": {"21": [hero["Id"]]}}
        res = self.call(village.DEPLOY, body, 1)["UserLobbyVillage"]
        self.assertEqual(village.building(res, 20)["DeployVillagers"], [37])
        self.assertEqual(village.building(res, 21)["DeployHeroes"], [hero["Id"]])
        with self.assertRaises(PacketError):
            self.call(
                village.DEPLOY, {"villagerInfos": {"20": []}, "heroInfos": {"21": [99999]}}, 2
            )
        self.assertEqual(self.call(village.DEPLOY, body, 1)["UserLobbyVillage"], res)
        self.data.features[23] = {"Type": "QuestClear", "Value": {"Default": 987}}
        with self.assertRaises(PacketError):
            self.call(village.PORTAL, {"buildingId": 30}, 2)
        profile["UserProgress"]["QuestProgresses"].append({"Id": 987, "Grade": 0})
        with self.store.db:
            self.store.db.execute(
                "UPDATE local_account SET profile=? WHERE id=1", (json.dumps(profile),)
            )
        result = self.call(village.PORTAL, {"buildingId": 30}, 2)
        self.assertEqual(village.building(result["UserLobbyVillage"], 30)["SpecId"], 31)
        self.assertEqual(self.call(village.PORTAL, {"buildingId": 30}, 2), result)

    def test_build_cancel_time_paid_completion_and_retry(self):
        new = {"buildingId": 10, "buildingSpecId": 31000}
        with patch.object(jobs.time, "time", return_value=1000):
            res = self.call(jobs.START, new, 1)
            self.assertEqual(res["UserLobbyVillage"]["Buildings"][-1]["EndTime"], 1120)
            self.assertEqual(res, self.call(jobs.START, new, 1))
            with self.assertRaises(PacketError):
                self.call(jobs.COMPLETE, {"buildingId": 10, "quickComplete": False}, 2)
            with self.assertRaises(PacketError):
                self.call(jobs.COMPLETE, {"buildingId": 10, "quickComplete": 1}, 2)
            cancelled = self.call(jobs.CANCEL, {"buildingId": 10}, 2)
            self.assertEqual(len(cancelled["UserLobbyVillage"]["Buildings"]), 1)
            self.assertEqual(
                next(a["Amount"] for a in cancelled["User"]["Assets"] if a["Id"] == 70012), 5000
            )
            self.call(jobs.START, new, 3)
            res = self.call(jobs.COMPLETE, {"buildingId": 10, "quickComplete": True}, 4)
            self.assertEqual(
                next(a["Amount"] for a in res["User"]["Assets"] if a["Id"] == 70003), 98
            )
            self.assertEqual(res["UserLobbyVillage"]["WorkerUsingCount"], 0)
            self.call(jobs.START, {**new, "buildingSpecId": 31001}, 5)
        with patch.object(jobs.time, "time", return_value=1121):
            response = self.call(jobs.COMPLETE, {"buildingId": 10, "quickComplete": False}, 6)
            self.assertEqual(response["UserLobbyVillage"]["Buildings"][-1]["SpecId"], 31001)
        with self.assertRaises(PacketError):
            self.call(jobs.START, {**new, "buildingId": 11}, 7)

    def test_management_preserves_wallet_and_assignments_on_retries_and_failures(self):
        self.call(jobs.START, {"buildingId": 10, "buildingSpecId": 31000}, 1)
        self.call(jobs.COMPLETE, {"buildingId": 10, "quickComplete": True}, 2)
        self.call(village.SKIN, {"buildingId": 10, "assetIndex": 1}, 3)
        with self.assertRaises(PacketError):
            self.call(village.SKIN, {"buildingId": 10, "assetIndex": 2}, 4)
        self.call(village.SWAP, {"buildingId1": 10, "buildingId2": 11}, 4)
        after = self.call(village.REMOVE, {"buildingId": 11}, 5)
        self.assertEqual(after, self.call(village.REMOVE, {"buildingId": 11}, 5))
        with self.assertRaises(PacketError):
            self.call(village.REMOVE, {"buildingId": 1}, 6)
        self.call(village.UNLOCK, {"buildingSpecId": 40000}, 6)
        self.call(village.UNLOCK, {"buildingSpecId": 40000}, 7)
        res = self.call(village.MANUFACTURE, {"ManufactureType": 1}, 8)
        self.assertEqual(res["UserLobbyVillage"]["Manufacture"], [{"Type": 1, "Level": 2}])
        self.assertEqual(res["UserLobbyVillage"]["UnlockBuildings"], [40000])
        self.assertEqual(next(a["Amount"] for a in res["User"]["Assets"] if a["Id"] == 70012), 3475)
        with self.assertRaises(PacketError):
            self.call(village.MANUFACTURE, {"ManufactureType": 1}, 9)
