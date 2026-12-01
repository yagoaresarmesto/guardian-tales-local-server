# SPDX-License-Identifier: Apache-2.0
"""Book collection thresholds, official baselines and signed retries."""

import json
import sqlite3
import unittest
from unittest.mock import patch

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.inventory.items import inventory_item
from guardian_tales.rewards import equipment_book as book
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError
from tests.account.test_snapshots import request


class EquipmentBookTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = GuestStore(self.db)
        self.account = self.store.account
        self.account.complete_prologue(
            "Book",
            {
                "IsMale": True,
                "VoiceType": 0,
                "Weapon1ItemId": 101,
                "Weapon2ItemId": 102,
                "BobLindaQuestGrade": 0,
            },
        )
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True
        self.session.request_epoch = "book"
        self.save = self.account.profile()
        self.save["User"]["ItemWeapons"] = [inventory_item(1, 101), inventory_item(2, 102)]
        self.store_profile()
        self.rules = (
            {101: ("Bow", 1, True), 102: ("Bow", 2, True), 103: ("Bow", 5, False)},
            {4: {"ItemId": [101, 102], "ItemLevel": [0, 1], "OptionId": 36, "Level": 5}},
            {"Bow": [20, 50, 80]},
            [100, 200, 300],
            70003,
            [10, 20, 30, 40, 50, 60],
            {"bow": 23},
        )
        self.enterContext(patch.object(book, "selected_rules", return_value=self.rules))

    def store_profile(self):
        self.db.execute("UPDATE local_account SET profile=?", (json.dumps(self.save),))
        self.db.commit()

    def call(self, route, body=None, seq=1):
        packet = request(route, body)
        packet["sequence_id"] = seq
        return json.loads(self.session.handle(packet).body)

    def test_book_claims_persist_and_retries_do_not_repeat_rewards(self):
        state = self.call(book.ALL)
        self.assertEqual(state["NewItems"], [101, 102])
        self.assertEqual(self.call(book.CHECK), {"Result": True})
        self.assertEqual(state["NewCustomCollections"], [])
        self.assertEqual(state["NewItemMastery"], [4])
        with self.assertRaises(PacketError):
            self.call(book.SET, {"CollectionId": 4})
        self.save["User"]["ItemWeapons"][1]["Experience"] = 100
        self.store_profile()
        self.call(book.SET, {"CollectionId": 4})
        self.call(book.SETS, {"collectionIds": [4]}, 2)
        mastery = self.call(book.MASTERY, {"ItemType": "Bow"}, 3)
        self.assertEqual(mastery["Level"], 1)
        self.assertEqual(
            {r["OptionId"]: r["Level"] for r in mastery["User"]["Options"]["ItemCollection"]},
            {36: 5, 23: 1},
        )
        self.assertEqual(mastery, self.call(book.MASTERY, {"ItemType": "Bow"}, 3))
        claimed = self.call(book.ITEMS, {"itemSpecIds": [101, 102, 102]}, 4)
        self.assertEqual(claimed["AddedItems"], [{"Id": 0, "ItemId": 70003, "Amount": 50}])
        self.assertEqual(claimed, self.call(book.ITEMS, {"itemSpecIds": [101, 102, 102]}, 4))
        self.assertEqual(self.call(book.ITEMS, {"itemSpecIds": [101, 102]}, 5)["AddedItems"], [])
        with self.assertRaises(PacketError):
            self.call(book.ITEMS, {"itemSpecIds": [101]}, 4)
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True
        self.assertEqual(self.call(book.CHECK), {"Result": False})
        self.assertEqual(self.call(book.ALL)["CustomCollections"], [4])
        self.assertEqual(preserved_read(self.db, book.ALL), self.call(book.ALL))
        self.assertEqual(self.call(book.NEW), {k: [] for k in book.PENDING})

    def test_imported_already_collected_item_cannot_be_paid_again(self):
        base = {
            "ItemCollections": {"101": 1},
            "CustomCollections": [],
            "ItemMastery": {"Bow": 2},
            "NewItems": [],
            "NewCustomCollections": [],
            "NewItemMastery": [],
        }
        self.db.execute(
            "INSERT INTO imported_account VALUES (1,?,?,?,?)",
            ("0" * 64, "test", json.dumps({book.ALL: {"value": base}}), "{}"),
        )
        self.db.commit()
        self.assertEqual(self.call(book.NEW)["NewItems"], [102])
        self.assertEqual(self.call(book.ITEMS, {"itemSpecIds": [101]})["AddedItems"], [])
        self.assertEqual(self.call(book.ALL)["ItemMastery"], {"Bow": 2})
        self.assertEqual(self.call(book.ALL)["ItemCollections"]["101"], 1)
        with self.assertRaises(PacketError):
            self.call(book.ITEMS, {"itemSpecIds": [999]}, 5)
