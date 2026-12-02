# SPDX-License-Identifier: Apache-2.0
"""Verify the old lobby initializes once and stays independent of modern Heavenhold."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from guardian_tales.campaigns.campaign import STAGE_CLEARED, STAGE_OPENED
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement import (
    legacy_basecamp,
    legacy_gift,
    legacy_harvest,
    legacy_heavenhold,
)
from guardian_tales.settlement.legacy_heavenhold import ENTER, RESOURCE
from tests.village.test_village_harvest import VillageFixture


class LegacyHeavenholdTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        catalog = {
            "heavenholddeploydata": [
                {
                    "Id": 100001,
                    "Level": 1,
                    "BuildingType": "Inn",
                    "RewardAmount": 5760,
                    "FactorType": "All",
                    "FactorValue": 30,
                },
                {"Id": 910001, "Level": 1, "BuildingType": "LandmarkSpot"},
                {"Id": 200200, "DeployType": "Portal"},
                {"Id": 300001, "RewardId": 70001, "RewardAmount": 120, "RewardProduction": 0.01},
            ],
            "heavenholdspot": [
                {"Id": 39, "SpecId": 910001, "X": 17, "Y": 28},
                {"Id": 136, "SpecId": 200200, "X": 0, "Y": 0},
            ],
            "unlockfeature": [
                {"Id": 6, "Type": "StageClear", "Value": {"Default": 110010014}},
                {"Id": 96, "Type": "StageOpen", "Value": {"Default": 100190001}},
            ],
            "constants": {"NumSlideMaxCount": 50},
            "lobbyvillage": {
                "Candidate": [
                    {"GroupId": 9999, "ItemId": 70001, "Amount": 1000, "Probability": 1.0}
                ]
            },
            "followers": {
                "Followers": [
                    {"Id": 1, "HeavenholdVisitRegard": False},
                    {"Id": 2, "HeavenholdVisitRegard": True},
                    {"Id": 3, "HeavenholdVisitRegard": True},
                ]
            },
            "heavenholddata": {
                "Constants": {
                    "CircuitTime": 60,
                    "PrincessPresentCandidate": 9999,
                    "PrincessPresentInterval": 360,
                    "SPBonus": 0.005,
                    "MaxSPGeneration": 8,
                    "InnHeroMaxCount": [9],
                    "SuperSoulPointMaxCountV2": [1],
                    "SuperSoulPointScale": 3,
                    "ResourceRewardTime": 600,
                    "DefaultMaxSP": 0,
                    "VisitFollowerMaxCount": 4,
                    "VisitFollowerInterval": 50400,
                    "VisitFollowerSPAdjustment": 140,
                    "SuperSoulPointProbability": 0.1,
                }
            },
        }
        source = ""
        for key, value in catalog.items():
            content = json.dumps(value)
            source += f"{key}\n{content}\n1\n{digest(content.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))

    def save_stage(self, ident, progress):
        p = self.store.account.profile()
        p["UserProgress"]["StageStates"][str(ident)] = progress
        self.save_profile(p)

    def test_princess_gift_pays_one_due_reward_and_respects_the_saved_timer(self):
        self.save_stage(110010014, STAGE_CLEARED)
        now = 1_800_000_000
        due = datetime.fromtimestamp(now, timezone.utc)
        state = self.call(None, ENTER, 75)[RESOURCE]
        state["NextGiftTime"] = due.isoformat().replace("+00:00", ".0000001Z")
        with self.db:
            legacy_heavenhold.write(self.db, state)
        self.assertNotIn("AddedItems", self.call(None, legacy_gift.ROUTE, 76, now=now))
        claimed = self.call(None, legacy_gift.ROUTE, 77, now=now + 1)
        self.assertEqual(claimed["AddedItems"], [{"Id": 0, "ItemId": 70001, "Amount": 1000}])
        self.assertEqual(self.asset(claimed, 70001)["Amount"], 1100)
        self.assertEqual(
            datetime.fromisoformat(claimed[RESOURCE]["NextGiftTime"]),
            due + timedelta(hours=6, seconds=1),
        )
        self.open_session(reconnect=True)
        for sequence in (76, 77):
            self.assertNotIn(
                "AddedItems", self.call(None, legacy_gift.ROUTE, sequence, now=now + 86400)
            )
        self.assertNotIn("AddedItems", self.call({}, legacy_gift.ROUTE, 78, now=now + 100))
        self.assertEqual(self.asset(self.store.account.profile(), 70001)["Amount"], 1100)

    def test_princess_gift_preserves_invalid_or_modern_boards(self):
        self.save_stage(110010014, STAGE_CLEARED)
        state = self.call(None, ENTER, 75)[RESOURCE]
        state["NextGiftTime"] = "yesterday"
        with self.db:
            legacy_heavenhold.write(self.db, state)
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.call({}, legacy_gift.ROUTE, 76)
        self.assertEqual(list(self.db.iterdump()), before)
        self.save_stage(100190001, STAGE_OPENED)
        with self.assertRaises(PacketError):
            self.call({}, legacy_gift.ROUTE, 77)

    def test_signed_entry_keeps_an_independent_legacy_state_through_reconnect(self):
        self.save_stage(110010014, STAGE_CLEARED)
        main_profile = self.store.account.profile()
        captured_reads = self.db.execute("SELECT startup_reads FROM imported_account").fetchone()
        payload = self.call({"IsPartial": False, "LastLobbyShopUpdated": None}, ENTER, 75)
        state = payload[RESOURCE]
        self.assertEqual(payload["PrincessAlarm"], 0)
        self.assertEqual([x["SpecId"] for x in state["DeployData"]], [100001, 200200])
        self.open_session(reconnect=True)
        before = self.db.total_changes
        self.assertEqual(
            self.call(
                {"IsPartial": True, "LastLobbyShopUpdated": state["NextShopRefreshTime"]}, ENTER, 76
            ),
            payload,
        )
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(self.store.account.profile(), main_profile)
        self.assertEqual(
            self.db.execute("SELECT startup_reads FROM imported_account").fetchone(), captured_reads
        )

    def test_rejects_bad_cache_hint_or_ineligible_story_progress(self):
        with self.assertRaises(PacketError):
            self.call({}, ENTER)
        self.save_stage(110010014, STAGE_CLEARED)
        for bad in (
            {"IsPartial": 0, "LastLobbyShopUpdated": None},
            {"IsPartial": True, "LastLobbyShopUpdated": "bad"},
        ):
            with self.subTest(bad=bad), self.assertRaises(PacketError):
                self.call(bad, ENTER)
        self.save_stage(100190001, STAGE_OPENED)
        with self.assertRaises(PacketError):
            self.call({}, ENTER)
        self.assertIsNone(
            self.db.execute(
                "SELECT name FROM sqlite_master WHERE name='legacy_heavenhold_state'"
            ).fetchone()
        )

    def test_basecamp_party_harvests_use_legacy_portal_clock_and_owned_ticket(self):
        self.save_stage(110010014, STAGE_CLEARED)
        p = self.store.account.profile()
        user = p["User"]
        hero = user["Characters"][0]
        hero.update(BlessLevel=0, LimitBreaks=0)
        user["ItemStackables"].append({"Id": 99, "ItemId": 110102, "Amount": 2, "Locked": False})
        user["ItemIdCounter"] = 99
        self.save_profile(p)
        now = 1_800_000_000
        state = self.call(None, ENTER, 75)[RESOURCE]
        with self.assertRaises(PacketError):
            self.call({"PartyId": 1}, legacy_basecamp.UNLOCK, 76)
        state["DeployData"].append(
            {"Id": 139, "SpecId": 200501, "WorkType": 0, "EndTime": now - 3600}
        )
        with self.db:
            legacy_heavenhold.write(self.db, state)
        data = SimpleNamespace(
            slots={1: {"Level": 1, "PartySlotType": "None"}},
            levels=[
                {"Level": 1, "TotalExp": 1000, "NeedExp": 1000},
                {"Level": 2, "TotalExp": 1200, "NeedExp": 200},
            ],
            items={110102: {"Type": "ticket", "Level": 2}},
            heroes={
                hero["CharacterId"]: {
                    "OriginId": 1,
                    "Rank": 1,
                    "ElementalType": "None",
                    "SummonCategory": "Story",
                }
            },
            hero_scores={("Story", 1, 0): 70},
            weapon_scores={},
            guardian={
                "GuardianPointItemId": 70013,
                "PointToGoldRatio": 50,
                "HarvestGuardianPointMaxTime": 86400,
                "HarvestGuardianPointMinTime": 60,
            },
        )
        with patch.object(legacy_basecamp.basecamp_parties, "catalog", return_value=data):
            self.call({"PartyId": 1}, legacy_basecamp.UNLOCK, 77)
            self.call({"PartyId": 1, "CharacterIds": [hero["Id"]]}, legacy_basecamp.CHANGE, 78)
            with patch.object(legacy_basecamp.time, "time", return_value=now):
                earned = self.call({"HarvestTime": now}, legacy_basecamp.HARVEST, 79)
                self.assertEqual(earned["AddedItems"], [{"Id": 0, "ItemId": 70013, "Amount": 70}])
                again = self.call({"HarvestTime": now}, legacy_basecamp.HARVEST, 80)
                self.assertEqual(again["AddedItems"], [])
            ticket = self.call({"Count": 1, "ItemId": 99}, legacy_basecamp.TICKET, 81)
            self.assertEqual(ticket["AddedItems"], [{"Id": 0, "ItemId": 70013, "Amount": 140}])
            self.assertEqual(ticket[RESOURCE]["DeployData"][-1]["EndTime"], now)
            self.assertEqual(
                self.call({"Count": 1, "ItemId": 99}, legacy_basecamp.TICKET, 81)["AddedItems"], []
            )

    def test_inn_and_gold_production_harvest_then_ticket_without_advancing_clock(self):
        self.save_stage(110010014, STAGE_CLEARED)
        p = self.store.account.profile()
        p["User"]["ItemStackables"].append(
            {"Id": 99, "ItemId": 110301, "Amount": 2, "Locked": False}
        )
        p["User"]["ItemIdCounter"] = 99
        self.save_profile(p)
        state = self.call(None, ENTER, 75)[RESOURCE]
        state["DeployData"].append({"Id": 140, "SpecId": 300001, "WorkType": 0, "EndTime": 0})
        stamp = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        state["LastHarvestTime"] = {"SoulPoint": stamp, "Building": stamp}
        with self.db:
            legacy_heavenhold.write(self.db, state)
        first = self.call(None, legacy_harvest.ALL, 87)
        self.assertEqual(
            first["AddedItems"],
            [{"Id": 0, "ItemId": 70012, "Amount": 2424}, {"Id": 0, "ItemId": 70001, "Amount": 36}],
        )
        self.assertEqual(self.call(None, legacy_harvest.ALL, 88)["AddedItems"], [])
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.call({"count": 1, "clientFinalSoulPointGen": 203}, legacy_harvest.TICKET, 89)
        self.assertEqual(list(self.db.iterdump()), before)
        order = {"count": 1, "clientFinalSoulPointGen": 202}
        result = self.call(order, legacy_harvest.TICKET, 90)
        self.assertEqual(result["AddedItems"], first["AddedItems"])
        self.assertEqual(result[RESOURCE]["LastHarvestTime"], first[RESOURCE]["LastHarvestTime"])
        self.assertEqual(self.call(order, legacy_harvest.TICKET, 90)["AddedItems"], [])

    def test_owned_visitor_is_seeded_and_collection_advances_the_visit_clock(self):
        self.save_stage(110010014, STAGE_CLEARED)
        p = self.store.account.profile()
        p["UserProgress"]["Followers"] = [1, 2]
        self.save_profile(p)
        state = self.call(None, ENTER, 75)[RESOURCE]
        self.assertEqual([row["Id"] for row in state["Visitors"]], [2])
        request = {"VisitorIds": [2]}
        with self.assertRaises(PacketError):
            self.call(request, legacy_harvest.VISITOR, 80)
        now = int(datetime.now(timezone.utc).timestamp())
        state["Visitors"][0].update(NextSuperSoulPoint=True, NextVisitTime=now - 100)
        with self.db:
            legacy_heavenhold.write(self.db, state)
        with patch.object(legacy_harvest.random, "random", return_value=0.5):
            result = self.call(request, legacy_harvest.VISITOR, 81)
        self.assertEqual(result["AddedItems"], [{"Id": 0, "ItemId": 70012, "Amount": 12600}])
        scheduled = result[RESOURCE]["Visitors"][0]
        self.assertGreaterEqual(scheduled["NextVisitTime"], now + 50400)
        self.assertFalse(scheduled["NextSuperSoulPoint"])
        self.assertEqual(self.call(request, legacy_harvest.VISITOR, 81)["AddedItems"], [])
        with self.assertRaises(PacketError):
            self.call(request, legacy_harvest.VISITOR, 82)
