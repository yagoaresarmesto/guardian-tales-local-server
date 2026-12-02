# SPDX-License-Identifier: Apache-2.0
"""Signed recruitment, outpost event choices, clocks and replayed packets."""

import json
import unittest
from unittest.mock import patch

from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.village import GOLD, SOUL_POINTS
from guardian_tales.settlement.village_dispatch import PREPARE
from guardian_tales.settlement.village_outpost import FINISH, RECRUIT, SETTLE, START
from tests.village.test_village_harvest import NOW, VillageFixture


class VillageOutpostTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        buildings = [
            dict(Id=1001, Level=10, BuildingType="Inn"),
            dict(
                Id=3001,
                Level=1,
                PortalType="DispatchBase",
                IsOpened=True,
                Section=3,
                DispatchId=301,
            ),
            dict(
                Id=2001,
                Level=2,
                Section=3,
                Specialization="Strength",
                Effect=[
                    dict(Type="DispatchTimeDecrease", Value=10),
                    dict(Type="EventSpDecrease", Value=20),
                ],
            ),
        ]
        constants = dict(
            RarityDispatchTimeDecrease=[0, 5, 10],
            SpecializationMatchTimeDecrease=10,
            RarityDispatchEventSpDecrease=[0, 5, 10],
            SpecializationMatchEventSpDecrease=10,
        )
        dispatch = dict(
            Id=301,
            StartEvents=[101],
            FinishEvents=[301],
            FinishEventsNoChoices=[302],
            FinishEventRate=0.5,
            RewardGroup=1,
            DispatchTime=20,
        )
        events = [dict(Id=i, ChoiceGroupId=g) for i, g in ((101, 1), (301, 2), (302, 0))]
        choices = [
            dict(Id=i, GroupId=i, CostItemValue=10, CostItemId=SOUL_POINTS, ChoiceRewardGroup=i + 1)
            for i in (1, 2)
        ]
        village = dict(
            LobbyBuildings=buildings,
            Constants=constants,
            Dispatches=[dispatch],
            DispatchEvents=events,
            DispatchChoices=choices,
            Settler=[dict(Id=1)],
            Candidate=[
                dict(GroupId=g, Probability=100, Amount=g * 2, ItemId=GOLD) for g in (1, 2, 3)
            ],
        )

        def follower(i):
            return dict(Id=i, Rarity=2, Specialization="Strength", HeavenholdVisitRegard=True)

        followers = dict(
            Followers=[follower(10), follower(20), follower(30)],
            Constants=dict(FollowerSummonCeilingCount=10),
            FollowerGroup=[
                dict(
                    Id=1,
                    CharacterIds=[10, 20, 30],
                    UnlockInnLevel=10,
                    UnlockFollowerCount=1,
                    RecruitSpCost=10,
                    FollowerSummonProbability=0.1,
                    FollowerTierWeight=[0.5, 0.3, 0.2],
                )
            ],
        )
        items = [
            dict(Id=SOUL_POINTS, Type="goods"),
            dict(Id=GOLD, Type="goods"),
            dict(Id=330001, Type="SettlerSummon", SettlerId=1),
        ]
        records = []
        for name, value in dict(lobbyvillage=village, followers=followers, items=items).items():
            encoded = json.dumps(value)
            records.append(f"{name}\n{encoded}\n1\n{digest(encoded.encode())}\n")
        (self.references / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        self.initial["Buildings"][2].update(Status=0, EndTime=0)
        self.initial.update(Dispatches=[], SettlerIds=[], VillagerSummonCount=0)
        self.save_village(self.initial)
        profile = self.store.account.profile()
        profile["UserProgress"]["Followers"] = [10, 20]
        profile["User"]["ItemMiscs"].append(dict(Id=887, ItemId=330001, Locked=False))
        self.save_profile(profile)

    def test_select_prepare_start_and_finish_with_service_buildings(self):
        self.call(dict(dispatchBuildingId=3), PREPARE, 60)
        with patch(
            "guardian_tales.settlement.village_outpost_dispatch.random.random", return_value=0
        ):
            started = self.call(dict(dispatchBuildingId=3, choiceId=1), START, 61)
            self.assertEqual(self.asset(started, SOUL_POINTS)["Amount"], 92)
            base = started["UserLobbyVillage"]["Buildings"][2]
            self.assertEqual((base["Status"], base["EndTime"]), (4, NOW + 8 * 60))
            with self.assertRaises(PacketError):
                self.call(dict(dispatchBuildingId=3, choiceId=2), FINISH, 62, now=NOW + 479)
            with self.assertRaises(PacketError):
                self.call(dict(dispatchBuildingId=3, choiceId=1), FINISH, 62, now=NOW + 480)
            end = self.call(dict(dispatchBuildingId=3, choiceId=2), FINISH, 62, now=NOW + 480)
        self.assertEqual(sum(r["Amount"] for r in end["AddedItems"]), 8)
        self.assertEqual(end["StartChoiceAddedItems"][0]["Amount"], 4)
        self.assertEqual(self.asset(end, GOLD)["Amount"], 112)
        self.assertEqual(self.asset(end, SOUL_POINTS)["Amount"], 84)
        self.assertEqual(end["UserLobbyVillage"]["Dispatches"], [])
        self.open_session(reconnect=True)
        self.assertEqual(
            self.call(dict(dispatchBuildingId=3, choiceId=2), FINISH, 62, now=NOW + 502), end
        )
        with self.assertRaises(PacketError):
            self.call(dict(dispatchBuildingId=3, choiceId=2), FINISH, 63, now=NOW + 503)
        self.call(dict(dispatchBuildingId=3), PREPARE, 64)

    def test_finish_event_without_a_choice(self):
        self.call(dict(dispatchBuildingId=3), PREPARE, 60)
        with patch(
            "guardian_tales.settlement.village_outpost_dispatch.random.random", return_value=0.9
        ):
            self.call(dict(dispatchBuildingId=3, choiceId=1), START, 61)
            result = self.call(
                dict(dispatchBuildingId=3, choiceId=None), FINISH, 62, now=NOW + 1000
            )
        self.assertEqual(self.asset(result, SOUL_POINTS)["Amount"], 92)
        self.assertEqual(self.asset(result, GOLD)["Amount"], 106)

    def test_auto_recruit_stops_at_guarantee_and_only_uses_discovered_visitors(self):
        self.initial["VillagerSummonCount"] = 8
        self.save_village(self.initial)
        with patch("guardian_tales.settlement.village_outpost.random.random", return_value=0.9):
            req = dict(followerGroupId=1, count=10)
            r = self.call(req, RECRUIT, 60)
            self.assertEqual((r["Success"], r["SummonVillagerId"], r["SummonCount"]), (True, 20, 2))
            self.assertEqual(self.asset(r, SOUL_POINTS)["Amount"], 80)
            self.assertEqual(r["UserLobbyVillage"]["VillagerSummonCount"], 0)
            self.assertEqual(self.call(req, RECRUIT, 60), r)
            with self.assertRaises(PacketError):
                self.call(req, RECRUIT, 61)

    def test_failed_recruit_consumes_one_attempt_and_persists_pity(self):
        with patch("guardian_tales.settlement.village_outpost.random.random", return_value=0.9):
            result = self.call(dict(followerGroupId=1, count=1), RECRUIT, 60)
        self.assertFalse(result["Success"])
        self.assertEqual(result["SummonCount"], 1)
        self.assertEqual(result["UserLobbyVillage"]["VillagerSummonCount"], 1)
        self.assertEqual(self.asset(result, SOUL_POINTS)["Amount"], 90)

    def test_invitation_uses_owned_item_instance_once(self):
        with self.assertRaises(PacketError):
            self.call(dict(itemId=330001), SETTLE, 60)
        result = self.call(dict(itemId=887), SETTLE, 60)
        self.assertEqual(result["UserLobbyVillage"]["SettlerIds"], [1])
        self.assertFalse(any(i["Id"] == 887 for i in result["User"]["ItemMiscs"]))
        self.assertEqual(self.asset(result, SOUL_POINTS)["Amount"], 100)
        self.open_session(reconnect=True)
        self.assertEqual(self.call(dict(itemId=887), SETTLE, 60), result)
        with self.assertRaises(PacketError):
            self.call(dict(itemId=887), SETTLE, 61)
