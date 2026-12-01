# SPDX-License-Identifier: Apache-2.0
"""Verify farm fishing and workshop callers, including imports and replay."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from guardian_tales.campaigns.campaign import FREE_GEMS
from guardian_tales.inventory.items import inventory_item
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement import farm_fishing as fish
from guardian_tales.settlement import farm_workshop as shop
from guardian_tales.settlement import heavenhold_farm as farm
from tests.account.test_snapshots import request, synthetic_snapshot


class FarmFishingTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "static_data_get.bin").write_bytes(b"fixture")
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.store = GuestStore(db, root)
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True
        self.seq = 5
        fish_spec = dict(
            Id=30001,
            GroupId=30001,
            Rarity=0,
            FishType="Fish",
            Habitat="Farm",
            KnowledgeVisible=True,
            Price=3,
            MinLength=4,
            MaxLength=4,
            EatNormal=True,
            AcquiredReward=50,
            MaximumSizeReward=60,
        )
        definitions = [
            dict(Id=i, GroupId=i, BuildingType=t, Level=1, Position=[0, 0], FirstSetting=True)
            for i, t in enumerate(("Aquarium", "HomeParty", "MysteryPot", "Decoration"), 1)
        ]
        definitions.append(dict(definitions[-1], Id=5, FirstSetting=False))
        drop = {"Candidate": {"Items": [{"Item": {"ItemId": 32, "Amount": 1}, "Probability": 1}]}}
        self.rules = {
            "FarmBuilding": definitions,
            "FarmFish": [fish_spec],
            "FarmObstacleSpot": [],
            "FishingTools": [
                dict(Id=11, FishingToolType="Rod", Rarity=1),
                dict(Id=12, FishingToolType="Bait", Rarity=0, FishRate=[100], SpecialRate=0),
                dict(Id=15, FishingToolType="Theme", Name="wreck"),
                dict(Id=16, FishingToolType="Theme", Name="aquarium_theme_default"),
            ],
            "Currencies": {fish.FISH_COIN, FREE_GEMS},
            "PartyCountLimit": 50,
            "FarmBlueprints": [dict(Id=14, FarmBuildingGroupId=4, AddFarmBuildableCount=1)],
            "FarmVillager": [
                dict(Id=1001, VillagerType="Normal"),
                dict(Id=1002, VillagerType="Special"),
            ],
            "FarmRecipe": [
                dict(
                    Id=9,
                    Material="Fish",
                    RequiredRodRarity=1,
                    RarityPoint=[100],
                    AccidentItemId=13,
                    AccidentCount=1,
                    ItemId=12,
                    Count=2,
                )
            ],
            "Constants": dict(
                FishingInventoryLimit=200,
                IceboxInventoryLimit=12,
                AquariumInvenCount=1,
                FishingFailWeight=0,
                FishReleaseReward=drop,
                FishSellLimit=20,
                FishReleaseLimit=20,
                FishingCoinLimit=10000,
                RecipeMaterialLimit=20,
                RecipeAccidentRate=0,
                RecipeGreatSuccessRate=0,
                RecipeGreatSuccessFactor=3,
                FishingBaitLimit=1000,
                HomePartyHostCost=[dict(ItemId=32, Amount=1)],
                FarmVillagerRewardWeight=[1, 0, 0],
                FarmVillagerSummonCeilingCount=29,
                FarmVillagerTier1SubReward=drop,
                FarmVillagerTier2Reward=drop,
            ),
        }
        self.enterContext(
            patch("guardian_tales.settlement.farm_state.catalog", return_value=self.rules)
        )
        snapshot = synthetic_snapshot()
        profile = snapshot["profile"]
        user = profile["User"]
        for item, amount in ((11, 1), (12, 10), (14, 2), (32, 5)):
            user["ItemIdCounter"] += 1
            row = inventory_item(user["ItemIdCounter"], item)
            row["Amount"] = amount
            user["ItemStackables"].append(row)
        snapshot["startup_reads"][fish.ALL] = {
            "body_type": 1,
            "value": {"FishCollections": {"30002": 11}, "MaxFishes": [], "NewFishes": []},
        }
        with db:
            db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
            db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                ("test", "test", json.dumps(snapshot["startup_reads"]), "{}"),
            )

    def send(self, route, body=None, seq=None):
        if seq is None:
            self.seq += 1
            seq = self.seq
        packet = request(route, body)
        packet["sequence_id"] = seq
        return json.loads(self.session.handle(packet).body)

    def catch_one(self):
        candidates = self.send(fish.CAST, {"ItemId": 12})["Fishes"]
        self.send(fish.CATCH, {"Fish": candidates[1]})
        return candidates[1]

    def test_paid_cast_only_awards_one_server_issued_candidate_and_preserves_import(self):
        cast = self.send(fish.CAST, {"ItemId": 12}, 1)
        self.assertEqual(self.send(fish.CAST, {"ItemId": 12}, 1), cast)
        chosen = cast["Fishes"][0]
        with self.assertRaises(PacketError):
            self.send(fish.CATCH, {"Fish": dict(chosen, Size=99)})
        caught = self.send(fish.CATCH, {"Fish": chosen}, 2)
        self.assertEqual(caught[farm.RESOURCE]["FishInventory"], [chosen])
        self.assertEqual(self.send(fish.CATCH, {"Fish": chosen}, 2), caught)
        with self.assertRaises(PacketError):
            self.send(fish.CATCH, {"Fish": cast["Fishes"][2]})
        self.assertEqual(self.send(fish.ALL)["FishCollections"], {"30002": 11, "30001": 4})
        self.assertEqual(self.send(fish.UPDATED), {"NewFishes": [30001], "MaxFishes": [30001]})
        for max_size, amount in ((False, 50), (True, 60)):
            body = {"FishSpecIds": [30001], "IsMax": max_size}
            result = self.send(fish.CLAIM, body)
            self.assertEqual(result["AddedItems"][0]["Amount"], amount)
            with self.assertRaises(PacketError):
                self.send(fish.CLAIM, body)
        self.assertEqual(self.send(fish.UPDATED), {"NewFishes": [], "MaxFishes": []})

    def test_aquarium_capacity_atomic_movement_ownership_and_disposal(self):
        fish1 = self.catch_one()
        fish2 = self.catch_one()
        with self.assertRaises(PacketError):
            self.send(fish.MOVE, {"MoveFishes": {"1": [fish1["Id"], fish2["Id"]]}})
        output = self.send(fish.MOVE, {"MoveFishes": {"1": [fish1["Id"]]}})
        self.assertEqual(output["Fishes"], [dict(fish1, Floor=1)])
        with self.assertRaises(PacketError):
            self.send(fish.THEME, {"Floor": 1, "ItemId": 15})
        self.assertEqual(
            self.send(fish.THEME, {"Floor": 1, "ItemId": 16})[farm.RESOURCE]["Aquariums"],
            [{"Id": 1, "ThemeSpecId": 16}],
        )
        self.send(farm.LOCK, {"FishIds": [fish1["Id"]]})
        sell = {"FishIds": [fish1["Id"]], "IsSell": True}
        with self.assertRaises(PacketError):
            self.send(fish.DISPOSE, sell)
        self.send(farm.UNLOCK, {"FishIds": [fish1["Id"]]})
        self.assertEqual(self.send(fish.DISPOSE, sell)["AddedItems"][0]["Amount"], 3)
        released = self.send(fish.DISPOSE, {"FishIds": [fish2["Id"]], "IsSell": False})
        self.assertEqual(released[farm.RESOURCE]["FishInventory"], [])
        self.assertEqual(released["AddedItems"][0]["ItemId"], 32)

    def test_recipes_blueprints_variants_and_hosting(self):
        caught = self.catch_one()
        output = self.send(shop.POT, {"RecipeId": 9, "MaterialIds": [caught["Id"]]})
        self.assertEqual((output["CraftResult"], output["AddedItems"][0]["Amount"]), (2, 2))
        self.assertEqual(output[farm.RESOURCE]["FishInventory"], [])
        self.assertEqual(self.send(shop.BLUEPRINT)[farm.RESOURCE]["ExtraBuildingCount"], {"4": 2})
        self.assertEqual(self.send(shop.BLUEPRINT)[farm.RESOURCE]["ExtraBuildingCount"], {"4": 2})
        self.assertEqual(
            self.send(shop.VARIANT, {"BuildingId": 4, "ChangeBuildingSpecId": 5})[farm.RESOURCE][
                "Buildings"
            ][-1]["SpecId"],
            5,
        )
        with self.assertRaises(PacketError):
            self.send(shop.VARIANT, {"BuildingId": 4, "ChangeBuildingSpecId": 2})
        self.assertEqual(self.send(shop.SINGLE_PARTY)[farm.RESOURCE]["Villagers"], [1001])
        party = self.send(shop.PARTY, {"Count": 2})
        self.assertEqual(party[farm.RESOURCE]["Villagers"], [1001])
        self.assertEqual(len(party["AddedItems"]), 2)

    def test_collection_reads_are_read_only_and_an_abandoned_cast_expires(self):
        self.store.db.execute("PRAGMA query_only=ON")
        self.assertEqual(self.send(fish.ALL)["FishCollections"], {"30002": 11})
        self.assertEqual(self.send(fish.UPDATED)["NewFishes"], [])
        self.store.db.execute("PRAGMA query_only=OFF")
        old = self.send(fish.CAST, {"ItemId": 12})["Fishes"][0]
        current = self.send(fish.CAST, {"ItemId": 12})["Fishes"][0]
        with self.assertRaises(PacketError):
            self.send(fish.CATCH, {"Fish": old})
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True
        self.assertEqual(
            self.send(fish.CATCH, {"Fish": current})[farm.RESOURCE]["FishInventory"], [current]
        )

    def test_mystery_pot_cannot_charge_locked_fish_and_honors_each_result(self):
        caught = self.catch_one()
        body = {"RecipeId": 9, "MaterialIds": [caught["Id"]]}
        self.send(farm.LOCK, {"FishIds": [caught["Id"]]})
        with self.assertRaises(PacketError):
            self.send(shop.POT, body)
        self.send(farm.UNLOCK, {"FishIds": [caught["Id"]]})
        self.rules["Constants"]["RecipeAccidentRate"] = 1
        accident = self.send(shop.POT, body)
        self.assertEqual((accident["CraftResult"], accident["AddedItems"][0]["ItemId"]), (1, 13))
        self.rules["Constants"].update(RecipeAccidentRate=0, RecipeGreatSuccessRate=1)
        success = self.send(shop.POT, {"RecipeId": 9, "MaterialIds": [self.catch_one()["Id"]]})
        self.assertEqual((success["CraftResult"], success["AddedItems"][0]["Amount"]), (3, 6))
        self.rules["FarmRecipe"][0]["RarityPoint"] = [0]
        fail = self.send(shop.POT, {"RecipeId": 9, "MaterialIds": [self.catch_one()["Id"]]})
        self.assertEqual((fail["CraftResult"], fail["AddedItems"]), (0, []))
