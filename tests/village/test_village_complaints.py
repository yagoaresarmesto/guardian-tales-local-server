# SPDX-License-Identifier: Apache-2.0
"""Signed Civil Affairs Center state, payments, daily board and retries."""

import json
import unittest
from datetime import datetime, timezone

from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.village import GOLD, SOUL_POINTS
from guardian_tales.settlement.village_complaints import (
    ACCEPT,
    CHARGE,
    CLAIM,
    INTERACT,
    REFRESH,
    REFUSE,
    SERVICE,
)
from tests.village.test_village_harvest import NOW, VillageFixture


class VillageComplaintTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()

        def spec(i):
            return dict(
                Id=i,
                Type="HireSpecialist" if i == 3 else "FindNpc",
                ClearConditions=[
                    dict(Key=(400000 + i if i == 3 else 1000 + i), Value=2 if i == 2 else 1)
                ],
                Rewards=[dict(ItemId=SOUL_POINTS, Amount=200)],
                UnlockConditions=[dict(Type="CenterLevel", Value=2 if i == 12 else 1)],
            )

        self.offers = [spec(i) for i in range(1, 13)]
        self.offers[10]["To"] = {"KakaoGlobal": "2020-01-01T00:00:00+00:00"}
        village = dict(
            Constants=dict(
                ServiceReward=[dict(ItemId=GOLD, Amount=i) for i in (10, 20, 30, 40)],
                ServiceRewardCondition=[1, 2, 3, 4],
            ),
            LobbyBuildings=[dict(Id=200701, Level=1, PortalType="CommunityCenter", IsOpened=True)],
            Complaints=self.offers,
            ComplaintEvents=[dict(Id=400003, Choices=[401, 402, 403, 404])],
            ComplaintEventchoices=[
                dict(
                    Id=401,
                    EventId=400003,
                    ChoiceType="Buy",
                    CostItemId=GOLD,
                    CostItemValue=1,
                    ChoiceRewards=[dict(ItemId=90036, Amount=1)],
                    ChoiceRewardScaleRatio={},
                ),
                dict(Id=402, EventId=400003, ChoiceType="Denied"),
                dict(Id=403, EventId=400003, ChoiceType="Migration"),
                dict(Id=404, EventId=400003, ChoiceType="Refuse"),
            ],
        )
        tables = {
            "lobbyvillage": village,
            "counter": dict(PlayCounter=[dict(Id=13, PlayLimit=3, ChargeInterval=360)]),
            "items": [
                dict(Id=GOLD, Type="goods"),
                dict(Id=SOUL_POINTS, Type="goods"),
                dict(
                    Id=90036,
                    Type="gachaitem",
                    BoxType="DropItem",
                    DropItems=dict(
                        Candidate=dict(
                            MinCount=1,
                            MaxCount=1,
                            Items=[dict(Item=dict(ItemId=GOLD, Amount=17), Probability=1)],
                        )
                    ),
                ),
            ],
        }
        records = []
        for key, x in tables.items():
            content = json.dumps(x)
            records.append(f"{key}\n{content}\n1\n{digest(content.encode())}\n")
        (self.references / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        self.initial["Buildings"].append(dict(Id=99, SpecId=200701, Status=0))
        end = datetime.fromtimestamp(NOW + 1_000_000, timezone.utc).isoformat()
        self.initial.update(
            ComplaintDailyResetTime=end,
            ServicePoint=0,
            ServicePointRewardStep=0,
            Complaints=[dict(SpecId=i, Status=1, Interaction={}) for i in (1, 2, 3, 4)],
        )
        self.save_village(self.initial)

    def test_batch_objectives_claim_milestones_and_retry(self):
        self.call({"complaintIds": [1, 2]}, ACCEPT, 61)
        for seq, i in ((62, 1), (63, 2)):
            self.call(dict(complaintId=i, conditionKey=1000 + i, eventChoiceId=None), INTERACT, seq)
        with self.assertRaises(PacketError):
            self.call({"complaintIds": [1, 2]}, CLAIM, 64)
        self.call(dict(complaintId=2, conditionKey=1002), INTERACT, 65)
        claim = self.call({"complaintIds": [1, 2]}, CLAIM, 64)
        self.assertEqual(claim["UserLobbyVillage"]["ServicePoint"], 2)
        self.assertEqual(claim["UserRecord"]["Misc"]["ComplaintClear"], 2)
        self.assertEqual(sum(r["Amount"] for r in claim["AddedItems"]), 400)
        self.assertEqual(claim["UserLobbyVillage"]["Complaints"][0]["Status"], 3)
        self.open_session(reconnect=True)
        self.assertEqual(self.call({"complaintIds": [1, 2]}, CLAIM, 64), claim)
        with self.assertRaises(PacketError):
            self.call({"complaintIds": [1]}, CLAIM, 66)
        payment = self.call(None, SERVICE, 67)
        self.assertEqual(payment["UserLobbyVillage"]["ServicePointRewardStep"], 2)
        self.assertEqual(self.asset(payment, GOLD)["Amount"], 130)
        self.assertEqual(self.call({}, SERVICE, 67), payment)
        with self.assertRaises(PacketError):
            self.call({}, SERVICE, 68)

    def test_specialist_cost_choice_and_draw_are_atomic(self):
        self.call({"complaintIds": [3]}, ACCEPT, 60)
        action = dict(complaintId=3, conditionKey=400003, eventChoiceId=401)
        spent = self.asset(self.store.account.profile(), GOLD)["Spent"]
        for change in (
            dict(eventChoiceId=None),
            dict(eventChoiceId=800),
            dict(conditionKey=400004),
            dict(eventChoiceId=404),
        ):
            with self.assertRaises(PacketError):
                self.call(dict(action, **change), INTERACT, 61)
        got = self.call(action, INTERACT, 61)
        self.assertEqual(self.asset(got, GOLD)["Amount"], 116)
        self.assertEqual(self.asset(got, GOLD)["Spent"], spent + 1)
        self.assertEqual(got["AddedItems"][0]["Amount"], 17)
        self.assertEqual(self.call(action, INTERACT, 61), got)
        with self.assertRaises(PacketError):
            self.call(action, INTERACT, 63)
        self.assertEqual(
            self.call({"complaintIds": [3]}, CLAIM, 64)["UserLobbyVillage"]["ServicePoint"], 1
        )

    def test_declined_migration_completes_and_wrong_price_rolls_back(self):
        self.call({"complaintIds": [3]}, ACCEPT, 60)
        p = self.store.account.profile()
        self.asset(p, GOLD)["Amount"] = 0
        self.save_profile(p)
        action = dict(complaintId=3, conditionKey=400003, eventChoiceId=401)
        with self.assertRaises(PacketError):
            self.call(action, INTERACT, 61)
        self.assertEqual(self.store.account.profile(), p)
        r = self.call(dict(action, eventChoiceId=402), INTERACT, 61)
        self.assertEqual(r["AddedItems"], [])
        self.assertEqual(r["UserLobbyVillage"]["Complaints"][2]["Interaction"], {"400003": 1})

    def test_accept_migration_records_the_event_and_has_no_item_reward(self):
        self.call({"complaintIds": [3]}, ACCEPT, 60)
        result = self.call(
            dict(complaintId=3, conditionKey=400003, eventChoiceId=403), INTERACT, 61
        )
        self.assertEqual(result["AddedItems"], [])
        self.assertEqual(result["UserLobbyVillage"]["Complaints"][2]["Interaction"], {"400003": 1})

    def test_refusals_replace_only_selected_offers_and_recharge_at_six_hours(self):
        got = self.call(dict(complaintIds=[1, 2, 3]), REFUSE, 61)
        rows = got["UserLobbyVillage"]["Complaints"]
        self.assertEqual(rows[3]["SpecId"], 4)
        self.assertTrue(all(5 <= r["SpecId"] <= 10 for r in rows[:3]))
        self.assertEqual(len({r["SpecId"] for r in rows}), 4)
        self.assertEqual(got["UserLobbyVillage"]["RefuseCount"]["PlayCount"], 3)
        with self.assertRaises(PacketError):
            self.call(dict(complaintIds=[4]), REFUSE, 62, now=NOW + 21599)
        charged = self.call({}, CHARGE, 63, now=NOW + 21600)
        self.assertEqual(charged["UserLobbyVillage"]["RefuseCount"]["PlayCount"], 2)
        self.assertEqual(
            self.call(dict(complaintIds=[4]), REFUSE, 64, now=NOW + 21600)["UserLobbyVillage"][
                "RefuseCount"
            ]["PlayCount"],
            3,
        )

    def test_daily_refresh_drops_stale_request_without_claiming_from_the_new_board(self):
        self.initial["ComplaintDailyResetTime"] = "2024-01-01T00:00:00+00:00"
        self.initial.update(ServicePoint=4, ServicePointRewardStep=3)
        self.save_village(self.initial)
        now = self.call({"complaintIds": [3]}, CLAIM, 61)
        self.assertTrue(now["RefreshComplaints"])
        self.assertEqual(now["AddedItems"], [])
        self.assertEqual(now["UserLobbyVillage"]["ServicePoint"], 0)
        self.assertEqual(self.call({"complaintIds": [3]}, CLAIM, 61), now)
        again = self.call({}, REFRESH, 62)
        self.assertFalse(again["RefreshComplaints"])
        self.assertEqual(again["UserLobbyVillage"], now["UserLobbyVillage"])
