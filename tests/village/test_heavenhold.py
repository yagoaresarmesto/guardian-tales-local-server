# SPDX-License-Identifier: Apache-2.0
"""Exercise native Farm and Pasture actions through signed-in packets."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement import farm_work, pasture
from guardian_tales.settlement import heavenhold_farm as farm
from guardian_tales.settlement import pasture_collection as book
from guardian_tales.settlement import pasture_visitors as visitors
from tests.account.test_snapshots import request, synthetic_snapshot


class HeavenholdTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        hut = dict(
            Id=10001,
            Level=1,
            BuildingType="Hut",
            GroupId=10000,
            ResourceCost=[dict(ItemId=210001, Amount=5), dict(ItemId=210004, Amount=5)],
            Position=[-1, 4],
            FarmBuildableCount=1,
            StorageAmount=2,
        )
        craft = dict(hut, Id=10301, BuildingType="CraftTable", GroupId=10300, FirstSetting=True)
        data = {
            "FarmBuilding": [
                hut,
                craft,
                dict(craft, Id=10302, Level=2, FirstSetting=False, ConstructTime=600),
                dict(
                    hut,
                    Id=10401,
                    BuildingType="Garden",
                    GroupId=10400,
                    FarmBuildableCount=2,
                    ResourceCost=[],
                ),
            ],
            "FarmObstacleSpot": [dict(Id=1, ObstacleId=1), dict(Id=2, ObstacleId=2)],
            "FarmObstacle": [
                dict(Id=1, Rewards=[hut["ResourceCost"][0]]),
                dict(Id=2, Rewards=[hut["ResourceCost"][1]]),
            ],
            "Constants": {
                "TutorialRarity": 0,
                "MonsterBondAffinityValue": 5,
                "MonsterMaxAffinityPoint": 100,
                "MonsterStatueWaitTime": 0,
                "MonsterStatuePrayCost": [dict(ItemId=210001, Amount=5)],
                "MonsterStatueNormalRewardWeight": [1],
                "MonsterStatuePrayCeilingCount": 49,
            },
            "PastureMonster": [
                dict(Id=991001, Rarity=0, SpeciesId=1, AcquiredReward=100, MaxAffinityReward=100)
            ],
            "PastureBuilding": [dict(Level=1, BuildingType="MonsterHouse", StorageAmount=2)],
        }
        body = json.dumps(data)
        items = json.dumps(
            [
                dict(Id=180003, Type="seed", NeedStamina=4, Rewards=[dict(ItemId=70032, Amount=5)]),
                dict(Id=70032, Type="goods"),
            ]
        )
        (root / "static_data_get.bin").write_bytes(
            compress(
                (
                    f"heavenholddata\n{body}\n1\n{digest(body.encode())}\n"
                    f"items\n{items}\n1\n{digest(items.encode())}\n"
                ).encode()
            )
        )
        self.store = GuestStore(self.db, root)
        self.session = BootstrapSession(self.store)
        snap = synthetic_snapshot()
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(snap["profile"]),))
            self.db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                ("test", "test", json.dumps(snap["startup_reads"]), "{}"),
            )

    def send(self, route, body, seq):
        packet = request(route, body)
        packet["sequence_id"] = seq
        return json.loads(self.session.handle(packet).body)

    def test_farm_tutorial_and_duplicate_requests(self):
        with self.assertRaises(PacketError):
            self.send(farm.ENTER, {"IsPartial": False}, 1)
        self.session.signed_in = True
        self.assertEqual(
            self.send(farm.ENTER, {"IsPartial": True}, 2)[farm.RESOURCE]["Obstacles"], [1, 2]
        )
        create = {"FarmBuildingSpecId": 10001}
        with self.assertRaises(PacketError):
            self.send(farm.CREATE, create, 3)
        pickup = self.send(farm.GATHER, {"RemoveIndexes": [0, 1]}, 4)
        self.assertEqual([x["Amount"] for x in pickup["AddedItems"]], [5, 5])
        first = self.send(farm.CREATE, create, 5)
        self.assertEqual([b["SpecId"] for b in first[farm.RESOURCE]["Buildings"]], [10301, 10001])
        self.assertEqual(first, self.send(farm.CREATE, create, 5))
        self.assertEqual(
            self.send(farm.GATHER, {"RemoveIndexes": [0, 1]}, 4)["User"]["Cas"],
            first["User"]["Cas"],
        )
        for route, body, seq in (
            (farm.CREATE, create, 6),
            (farm.GATHER, {"RemoveIndexes": [0]}, 7),
            (farm.CREATE, create, 4),
        ):
            with self.assertRaises(PacketError):
                self.send(route, body, seq)
        self.assertEqual(self.store.account.profile()[farm.RESOURCE], first[farm.RESOURCE])

    def test_pasture_hatch_once_and_keep_best_score(self):
        self.session.signed_in = True
        self.assertEqual(
            self.send(pasture.ENTER, {"IsPartial": False}, 1)[pasture.RESOURCE]["Monsters"], []
        )
        hatched = self.send(pasture.TUTORIAL, {}, 2)[pasture.RESOURCE]
        self.assertEqual(hatched["Monsters"][0]["SpecId"], 991001)
        self.assertEqual(self.send(pasture.TUTORIAL, None, 3)[pasture.RESOURCE], hatched)
        self.send(pasture.SCORE, {"Score": 100}, 4)
        self.send(pasture.SCORE, {"Score": 10}, 5)
        self.send(pasture.BOND, {"MonsterId": 1}, 6)
        with self.assertRaises(PacketError):
            self.send(pasture.BOND, {"MonsterId": 1}, 7)
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True
        state = self.send(pasture.ENTER, {"IsPartial": True}, 8)[pasture.RESOURCE]
        self.assertEqual((state["Score"], state["Monsters"][0]["Affinity"]), (100, 5))

    def test_batch_plants_and_harvests_using_spent_stamina(self):
        self.session.signed_in = True
        account = self.store.account
        profile = account.profile()
        profile["User"]["ItemStackables"].append(dict(Id=500, ItemId=180003, Amount=2))
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        for i in [1, 2]:
            self.send(farm.CREATE, {"FarmBuildingSpecId": 10401}, i)
        self.send(farm_work.MULTI_PLANT, {"SeedSpecId": 180003, "GardenIds": [2, 3]}, 3)
        body = {"GardenIds": [2, 3]}
        with self.assertRaises(PacketError):
            self.send(farm_work.HARVEST, body, 4)
        profile = account.profile()
        next(a for a in profile["User"]["Assets"] if a["Id"] == 70006)["Spent"] += 4
        with self.db:
            self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        result = self.send(farm_work.HARVEST, body, 5)
        self.assertEqual(sum(r["Amount"] for r in result["AddedItems"]), 10)
        self.assertTrue(all(b["SeedSpecId"] == 0 for b in result[farm.RESOURCE]["Buildings"]))
        self.assertEqual(result, self.send(farm_work.HARVEST, body, 5))
        with self.assertRaises(PacketError):
            self.send(farm_work.HARVEST, body, 6)

    def test_upgrade_waits_for_timer_and_cancel_refunds_once(self):
        self.session.signed_in = True
        self.send(farm.GATHER, {"RemoveIndexes": [0, 1]}, 1)
        body = {"BuildingId": 1}
        changed = self.send(farm_work.UPGRADE, body, 2)[farm.RESOURCE]["Buildings"][0]
        self.assertEqual((changed["WorkType"], changed["SpecId"]), (1, 10302))
        with self.assertRaises(PacketError):
            self.send(farm_work.COMPLETE, dict(body, QuickComplete=False), 3)
        refund = self.send(farm_work.CANCEL, body, 4)
        self.assertEqual(refund[farm.RESOURCE]["Buildings"][0]["SpecId"], 10301)
        self.assertEqual(refund, self.send(farm_work.CANCEL, body, 4))

    def test_book_merges_import_and_prayer_can_be_retried_after_adoption(self):
        self.session.signed_in = True
        self.send(farm.GATHER, {"RemoveIndexes": [0]}, 1)
        self.assertTrue(self.send(pasture.TUTORIAL, {}, 2)["IsCollection"])
        expected = {"1": 2, "991001": 0}
        self.assertEqual(self.send(book.READ, None, 3)[book.BOOK], expected)
        first = self.send(book.CLAIM, {"MonsterSpecIds": [991001], "IsMax": False}, 4)
        self.assertEqual(first["AddedItems"], [{"Id": 0, "ItemId": 70003, "Amount": 100}])
        self.assertEqual(
            first, self.send(book.CLAIM, {"MonsterSpecIds": [991001], "IsMax": False}, 4)
        )
        with self.assertRaises(PacketError):
            self.send(book.CLAIM, {"MonsterSpecIds": [991001], "IsMax": False}, 5)
        prayed = self.send(visitors.PRAY, {"PrayRarity": 0}, 6)
        self.assertEqual(prayed[pasture.RESOURCE]["WaitingMonsters"][0]["Id"], 2)
        self.assertFalse(self.send(visitors.VISIT, {"MonsterId": 2}, 7)["IsCollection"])
        after = self.send(visitors.PRAY, {"PrayRarity": 0}, 6)
        self.assertEqual(after[pasture.RESOURCE]["WaitingMonsters"], [])
        self.assertEqual(after["User"]["Cas"], prayed["User"]["Cas"])
        released = self.send(visitors.RELEASE, {"MonsterId": 1}, 8)
        self.assertEqual([r["Id"] for r in released[pasture.RESOURCE]["Monsters"]], [2])
        self.assertEqual(self.send(book.READ, {}, 9)[book.NEW], [])
