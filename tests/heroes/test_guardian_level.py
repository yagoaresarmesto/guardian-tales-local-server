# SPDX-License-Identifier: Apache-2.0
"""Guardian Points, milestone receipts and the collection gate at level 75."""

import json
import sqlite3
import unittest
from unittest.mock import patch

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes import guardian_level as guardian
from guardian_tales.inventory.items import inventory_item
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError
from tests.account.test_snapshots import request


class GuardianLevelTests(unittest.TestCase):
    def test_signed_level_up_cost_bonus_and_duplicate_claim(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        store = GuestStore(db)
        account = store.account
        account.complete_prologue(
            "Knight",
            {
                "IsMale": True,
                "VoiceType": 0,
                "Weapon1ItemId": 101,
                "Weapon2ItemId": 102,
                "BobLindaQuestGrade": 0,
            },
        )
        profile = account.profile()
        user = profile["User"]
        user["Assets"] = [a for a in user["Assets"] if a["Id"] != 70013] + [
            {"Id": 70013, "Amount": 900, "Spent": 0}
        ]
        initial = user["Cas"]
        save_profile(account, profile)
        db.commit()
        self.enterContext(patch.object(account.references, "read_bytes", return_value=b"x"))
        rows = [
            {"Level": 1, "TotalExp": 700, "Rewards": [{"ItemId": 70003, "Amount": 100}]},
            {"Level": 2, "TotalExp": 2100, "Options": [{"OptionId": 63, "Level": 3}]},
        ]
        self.enterContext(patch.object(guardian, "catalog", return_value=(rows, 70013, {}, {})))
        session = BootstrapSession(store)
        session.signed_in = True

        def call(route, seq):
            q = request(route)
            q["sequence_id"] = seq
            return json.loads(session.handle(q).body)

        self.assertEqual(call(guardian.UP, 2), call(guardian.UP, 2))
        after = account.profile()["User"]
        self.assertEqual(after["GuardianExperience"], 700)
        self.assertEqual(after["Cas"], initial + 1)
        self.assertEqual(after["Options"]["GuardianLevel"][0]["Level"], 3)
        self.assertEqual(next(a["Amount"] for a in after["Assets"] if a["Id"] == 70013), 200)
        with self.assertRaises(PacketError):
            call(guardian.CLAIM, 2)

        def award(_, profile, rewards):
            profile["User"]["Cas"] += 1
            return {"AddedItems": rewards}

        with patch.object(guardian, "grant", side_effect=award):
            first = call(guardian.CLAIM, 3)
            self.assertEqual(first["AddedItems"], rows[0]["Rewards"])
            self.assertEqual(first, call(guardian.CLAIM, 3))
            self.assertEqual(call(guardian.CLAIM, 4)["AddedItems"], [])

    def test_epic_exclusive_requirement_counts_distinct_specs(self):
        weapons = {
            1: {"OriginRarity": 4, "ExclusiveCharacterId": 9},
            2: {"OriginRarity": 4, "ExclusiveCharacterId": 8},
        }
        items = [inventory_item(1, 1), inventory_item(2, 1)]
        items[1]["LimitBreaks"] = 1
        profile = {
            "User": {"Characters": [], "ItemWeapons": items},
            "UserProgress": {"StageStates": {}},
        }
        condition = {"EpicExclWeaponCounts": [2, 1, 0, 0, 0, 0]}
        self.assertFalse(guardian.qualifies(condition, profile, {}, weapons))
        items.append(inventory_item(3, 2))
        self.assertTrue(guardian.qualifies(condition, profile, {}, weapons))
