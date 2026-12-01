# SPDX-License-Identifier: Apache-2.0
"""Signed Base Camp party, score, hourly production and visiting-airship contracts."""

import unittest
from unittest.mock import patch

from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement import basecamp_parties, village_tickets
from tests.village.test_village_harvest import NOW, VillageFixture

CAMP, INN, VISITOR = village_tickets.CAMP, village_tickets.INN, village_tickets.VISITOR
CHANGE, UNLOCK = village_tickets.CHANGE, village_tickets.UNLOCK


class VillageTicketTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        (self.references / "static_data_get.bin").write_bytes(b"synthetic test definitions")
        profile = self.store.account.profile()
        user = profile["User"]
        first = user["Characters"][0]
        self.hero = first["Id"]
        first.update(BlessLevel=1, LimitBreaks=0)
        spec = {
            "Id": first["CharacterId"],
            "CoopClass": "melee",
            "ElementalType": "None",
            "SummonCategory": "Story",
            "Rank": 0,
            "BattleClass": {"default": ["katana"]},
            "OriginId": 1,
        }
        self.rules = basecamp_parties.CampCatalog(
            {
                1: {"Level": 1, "PartySlotType": "None"},
                2: {"Level": 1, "PartySlotType": "Basic"},
                3: {"Level": 2, "PartySlotType": "Dark"},
                4: {"Level": 1, "PartySlotType": "OnehandSword"},
            },
            [
                {"Level": 1, "TotalExp": 1000, "NeedExp": 1000},
                {"Level": 2, "TotalExp": 1200, "NeedExp": 200},
            ],
            {1001},
            {first["CharacterId"]: spec},
            {110102: {"Type": "ticket", "Level": 2}, 110301: {"Type": "ticket", "Level": 1}},
            {"katana": "onehandsword"},
            {("Story", 0, 0): 60},
            {("Story", 0): 100},
            {"GuardianPointItemId": 70013, "PointToGoldRatio": 50},
            {
                "InnFactorLevelMigrationValue": 40,
                "VisitFollowerSPAdjustment": 140,
                "SuperSoulPointScale": 3,
                "VisitFollowerInterval": 50400,
                "SuperSoulPointProbability": 0.1,
            },
            50,
        )
        self.enterContext(patch.object(basecamp_parties, "catalog", return_value=self.rules))
        user["GuardianExperience"] = 0
        user["ItemStackables"].extend(
            [
                {"Id": 800001, "ItemId": 110102, "Amount": 3, "Locked": False},
                {"Id": 800002, "ItemId": 110301, "Amount": 3, "Locked": False},
            ]
        )
        user["ItemIdCounter"] = 800002
        self.save_profile(profile)
        self.initial["BaseCampParties"] = [{"Id": 1, "Characters": [self.hero]}]
        self.initial["Airship"] = {"NextVisitTime": NOW - 1, "NextSuperSoulPoint": True}
        self.save_village(self.initial)

    def rejected(self, route, body, seq=70):
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.call(body, route, seq)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_party_unlock_filter_and_cross_party_reuse(self):
        self.rejected(UNLOCK, {"partyId": 3})
        self.rejected(CHANGE, {"partyId": 2, "characterIds": [self.hero]})
        reply = self.call({"partyId": 2}, UNLOCK, 10)
        self.assertEqual(
            reply["UserLobbyVillage"]["BaseCampParties"][-1], {"Id": 2, "Characters": []}
        )
        for row in (2, 4):
            self.call({"partyId": row}, UNLOCK, 10 + row)
            saved = self.call({"partyId": row, "characterIds": [self.hero]}, CHANGE, 20 + row)
            self.assertEqual(
                saved["UserLobbyVillage"]["BaseCampParties"][-1]["Characters"], [self.hero]
            )
        self.rejected(CHANGE, {"partyId": 2, "characterIds": [self.hero, self.hero]})
        self.rules.slots[2]["PartySlotType"] = "Dark"
        self.rejected(CHANGE, {"partyId": 2, "characterIds": [self.hero]})
        self.call({"partyId": 2, "characterIds": []}, CHANGE, 60)
        self.assertEqual(self.store.account.profile()["User"]["Party"], reply["User"]["Party"])

    def test_guardian_ticket_uses_owned_instance_and_score_including_best_exclusive(self):
        prof = self.store.account.profile()
        prof["User"]["ItemWeapons"].append(
            {
                "Id": 700099,
                "ItemId": 9990,
                "Amount": 1,
                "LimitBreaks": 0,
                "EngraveOptions": [{"OptionId": 9, "Level": 1}],
            }
        )
        self.save_profile(prof)
        self.rules.items[9990] = {"ExclusiveCharacterId": 2}
        self.rejected(CAMP, {"itemId": 110102, "count": 1})
        order = {"itemId": 800001, "count": 1}
        reply = self.call(order, CAMP, 40)
        # 60 hero + 20 blessing + 100 Knight exclusive + 120 engraving, for two hours.
        self.assertEqual(reply["AddedItems"], [{"Id": 0, "ItemId": 70013, "Amount": 600}])
        self.assertEqual(
            next(r["Amount"] for r in reply["User"]["ItemStackables"] if r["Id"] == 800001), 2
        )
        self.open_session(reconnect=True)
        self.assertEqual(self.call(order, CAMP, 40), reply)
        self.rejected(CAMP, dict(order, count=2), 40)
        self.rejected(CAMP, dict(order, count=3))
        self.assertEqual(reply["UserLobbyVillage"], self.initial)

    def test_guardian_ticket_converts_excess_at_guardian_level_cap(self):
        prof = self.store.account.profile()
        prof["User"]["GuardianExperience"] = 1000
        self.save_profile(prof)
        reply = self.call({"itemId": 800001, "count": 1}, CAMP, 41)
        self.assertEqual(reply["AddedItems"], [{"Id": 0, "ItemId": 70001, "Amount": 4}])

    def test_inn_ticket_includes_working_buildings_and_keeps_all_production_clocks(self):
        reply = self.call({"count": 2}, INN, 42)
        self.assertEqual(
            reply["AddedItems"],
            [
                {"Id": 0, "ItemId": 70012, "Amount": 10020},
                {"Id": 0, "ItemId": 70001, "Amount": 1440},
            ],
        )
        self.assertEqual(reply["UserLobbyVillage"], self.initial)
        self.assertEqual(self.call({"count": 2}, INN, 42), reply)
        self.rejected(INN, {"count": 2})
        self.rejected(INN, {"count": 51})
        prof = self.store.account.profile()
        self.asset(prof, 70012)["MaxAdj"] = 1
        self.save_profile(prof)
        self.rejected(INN, {"count": 1})

    def test_visitor_clock_and_super_modifier_survive_reconnect(self):
        with patch.object(village_tickets.random, "random", return_value=0.5):
            first = self.call(None, VISITOR, 43)
        self.assertEqual(first["AddedItems"], [{"Id": 0, "ItemId": 70012, "Amount": 33600}])
        self.assertEqual(
            first["UserLobbyVillage"]["Airship"],
            {"NextVisitTime": NOW + 50400, "NextSuperSoulPoint": False},
        )
        self.open_session(reconnect=True)
        self.assertEqual(self.call({}, VISITOR, 43), first)
        self.rejected(VISITOR, None)
        self.session.signed_in = False
        self.rejected(INN, {"count": 1})
