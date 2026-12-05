# SPDX-License-Identifier: Apache-2.0
"""Exercise village Secret Shop entry, authoritative prices, grants, caps and retries."""

import json
import unittest
from datetime import datetime, timedelta, timezone

from guardian_tales.accounts.snapshots import preserved_read, validate_snapshot
from guardian_tales.lobby_ui import lobby_shop
from guardian_tales.lobby_ui.lobby import village_shop
from guardian_tales.modes.guild.raid_static import compress, decode, digest
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.village_purchase import ROUTE as BUY
from tests.account.test_snapshots import request
from tests.village.test_village_harvest import VillageFixture

SHOP = "/lobby-village/enter-shop"


class VillageShopTests(VillageFixture, unittest.TestCase):
    def stock(self, currency="SoulPoint", item=70001, expired=False, cap=4, slots=1):
        tables = {
            "lobbyvillage": {
                "LobbyBuildings": [{"Id": 1001, "Effect": [{"Type": "Shop", "Value": slots}]}],
                "SpotGroupList": [],
                "Sections": [],
                "Constants": {},
            },
            "lobbyvillagespot": [],
            "heroes": [],
            "unlockfeature": [],
            "items": [{"Id": 70001, "Type": "goods"}, {"Id": 84001, "Type": "evolve_stone"}],
        }
        source = ""
        for key, value in tables.items():
            row = json.dumps(value)
            source += f"{key}\n{row}\n1\n{digest(row.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))
        reads = json.loads(
            self.db.execute("SELECT startup_reads FROM imported_account").fetchone()[0]
        )
        entry = reads["/lobby-village/enter"]["value"]
        village = entry["UserLobbyVillage"]
        village.update(
            SaleProductIds=[12, 14],
            NextShopRefreshTime="2000-01-01T00:00:00Z" if expired else "2099-12-01T00:00:00Z",
        )
        offer = {
            "Id": 12,
            "ItemId": item,
            "Amount": 3,
            "Currency": currency,
            "Prices": [10, 15, 20],
            "DailyPurchasableCount": cap,
        }
        reads[SHOP] = {
            "body_type": 1,
            "value": {"LobbyVillageShopItems": [offer, dict(offer, Id=14)]},
        }
        snapshot = json.loads(self.source.read_text())
        snapshot["startup_reads"] = reads
        validate_snapshot(snapshot)
        with self.db:
            self.db.execute("UPDATE imported_account SET startup_reads=?", (json.dumps(reads),))

    def test_price_steps_give_items_and_retries_replay_the_same_order(self):
        self.stock()
        self.assertEqual(self.call(None, SHOP, 49)["LobbyVillageShopItems"][0]["Currency"], 7)
        order = {"shopItemId": 12, "amount": 3}
        response = self.call(order, BUY)
        self.assertEqual(response["usedPrice"], 55)
        self.assertEqual(response["AddedItems"], [{"Id": 0, "ItemId": 70001, "Amount": 9}])
        self.assertEqual(self.asset(response, 70012)["Amount"], 45)
        self.assertEqual(self.asset(response, 70001)["Amount"], 109)
        self.assertEqual(response["UserLobbyVillage"]["PurchasedShopItemCount"], {"12": 4})
        self.open_session(reconnect=True)
        self.assertEqual(self.call(order, BUY), response)
        self.assertEqual(self.call(None, SHOP)["UserLobbyVillage"], response["UserLobbyVillage"])
        for body, seq in [(dict(order, amount=1), 51), (order, 52)]:
            with self.assertRaises(PacketError):
                self.call(body, BUY, seq)
        self.assertEqual(self.asset(self.store.account.profile(), 70012)["Amount"], 45)

    def main_shop_rows(self):
        response = self.session.handle(request("/shop/get-sales-lobbyshop"))
        self.assertEqual(response.body_type, 2)
        return json.loads(decode(response.body))

    def test_item_tables_do_not_populate_main_shop_and_old_orders_are_rejected(self):
        goods = (70001, 70004, 70005, 70024, 70032, 71001, 100040)
        items = json.dumps([{"Id": ident, "Type": "goods"} for ident in goods])
        source = f"items\n{items}\n1\n{digest(items.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))
        before = list(self.db.iterdump())
        self.assertEqual(self.main_shop_rows(), [])
        for ident in (2_002_000_009, 2_002_000_013, 2_002_000_035):
            with self.assertRaises(PacketError):
                self.call({"ShopItemId": ident, "Amount": 1}, lobby_shop.BUY)
        self.assertEqual(before, list(self.db.iterdump()))

    def test_main_shop_replays_external_rows_and_settles_only_supported_orders(self):
        self.stock()
        offer = {
            "Id": 81,
            "ItemId": 70001,
            "Amount": 5,
            "Level": 0,
            "GroupId": 2,
            "Category": "Resource",
            "Currency": 4,
            "Prices": [9],
            "PurpleCoinId": 10019,
            "SortNum": {"Default": 8, "Switch": -1},
            "PurchasableLimitCount": {"Default": -1},
            "PurchasablePeriod": 0,
        }
        rows = [offer, dict(offer, Id=82, PurchasableLimitCount={"Default": 2})]
        path = self.references / lobby_shop.SALES_FILE
        path.write_text(json.dumps(rows + [dict(offer, Id=2_002_000_009)]))
        self.assertEqual(self.main_shop_rows(), rows)
        profile = self.store.account.profile()
        self.asset(profile, 71019)["Amount"] = 35
        self.save_profile(profile)
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.call({"ShopItemId": 82, "Amount": 1}, lobby_shop.BUY)
        self.assertEqual(before, list(self.db.iterdump()))
        order = {"ShopItemId": 81, "Amount": 2}
        response = self.call(order, lobby_shop.BUY)
        self.assertEqual(response["usedPrice"], 18)
        self.assertEqual(self.asset(response, 71019)["Amount"], 17)
        self.assertEqual(self.asset(response, 70001)["Amount"], 110)
        self.assertEqual(response["UserShop"]["Purchase"]["81"], 2)
        self.assertEqual(self.call(order, lobby_shop.BUY), response)
        path.write_text(json.dumps([offer, offer]))
        with self.assertRaises(PacketError):
            self.main_shop_rows()

    def test_daily_counter_rolls_over_and_gems_buy_a_stack(self):
        self.stock(currency="Gem", item=84001, expired=True)
        profile = self.store.account.profile()
        for ident, balance in ((70002, 20), (70003, 7)):
            assets = profile["User"]["Assets"]
            if not any(r["Id"] == ident for r in assets):
                assets.append({"Id": ident, "Amount": 0, "Spent": 0})
            self.asset(profile, ident).update(Amount=balance, Spent=0)
        self.save_profile(profile)
        self.assertEqual(self.call(None, SHOP)["UserLobbyVillage"]["PurchasedShopItemCount"], {})
        reply = self.call({"shopItemId": 12, "amount": 2}, BUY)
        self.assertEqual(reply["usedPrice"], 25)
        self.assertEqual([self.asset(reply, ident)["Amount"] for ident in (70003, 70002)], [0, 2])
        reward = reply["AddedItems"][0]
        self.assertGreater(reward["Id"], 0)
        self.assertEqual((reward["ItemId"], reward["Amount"]), (84001, 6))
        self.assertEqual(reply["UserLobbyVillage"]["PurchasedShopItemCount"], {"12": 2})

    def test_missing_stock_locked_slot_unknown_reward_and_funds_roll_back(self):
        def reject(body):
            before = list(self.db.iterdump())
            with self.assertRaises(PacketError):
                self.call(body, BUY)
            self.assertEqual(list(self.db.iterdump()), before)

        order = {"shopItemId": 12, "amount": 1}
        reject(order)
        self.stock(item=123456)
        reject(order)
        self.stock()
        reject(dict(order, shopItemId=14))
        reject(dict(order, amount=True))
        reject(dict(order, usedPrice=0))
        profile = self.store.account.profile()
        self.asset(profile, 70012)["Amount"] = 1
        self.save_profile(profile)
        reject(order)
        self.session.signed_in = False
        reject(order)

    def test_expired_import_with_ids_only_opens_without_writes_or_a_refresh_loop(self):
        current = dict(
            self.initial,
            NextShopRefreshTime="2000-01-01T00:00:00+00:00",
            SaleProductIds=[51, 52],
            PurchasedShopItemCount={"51": 1},
        )
        self.save_village(current)
        before = self.db.total_changes
        reply = self.call(None, SHOP)
        self.assertEqual(reply["LobbyVillageShopItems"], [])
        deadline = datetime.fromisoformat(reply["UserLobbyVillage"]["NextShopRefreshTime"])
        self.assertGreater(deadline, datetime.now(timezone.utc))
        self.assertEqual(
            reply["UserLobbyVillage"], dict(current, NextShopRefreshTime=deadline.isoformat())
        )
        self.assertEqual(self.call({}, SHOP), reply)
        self.assertEqual(
            preserved_read(self.db, "/lobby-village/enter")["UserLobbyVillage"], current
        )
        self.assertEqual(self.db.total_changes, before)

    def test_current_clock_and_supplied_product_rows_are_forwarded(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        deadline = (now + timedelta(hours=2)).isoformat()
        reads = json.loads(
            self.db.execute("SELECT startup_reads FROM imported_account").fetchone()[0]
        )
        entry = reads["/lobby-village/enter"]["value"]
        entry["UserLobbyVillage"]["NextShopRefreshTime"] = deadline
        offers = [{"Id": 52, "DailyPurchasableCount": 2}, {"Id": 51, "DailyPurchasableCount": 1}]
        entry["LobbyVillageShopItems"] = offers
        with self.db:
            self.db.execute("UPDATE imported_account SET startup_reads=?", (json.dumps(reads),))
        self.assertEqual(
            village_shop(self.db, None, now),
            {"LobbyVillageShopItems": offers, "UserLobbyVillage": entry["UserLobbyVillage"]},
        )

    def test_entry_rejects_purchase_parameters_and_requires_sign_in(self):
        before = self.db.total_changes
        with self.assertRaises(PacketError):
            self.call({"amount": 1}, SHOP)
        self.session.signed_in = False
        with self.assertRaises(PacketError):
            self.call(None, SHOP)
        self.assertEqual(self.db.total_changes, before)

    def test_item_definitions_alone_never_stock_the_village_shop(self):
        items = json.dumps([{"Id": i, "Type": "goods"} for i in (70001, 70005, 70008, 70032)])
        source = f"items\n{items}\n1\n{digest(items.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))
        before = list(self.db.iterdump())
        self.assertEqual(self.call(None, SHOP)["LobbyVillageShopItems"], [])
        with self.assertRaises(PacketError):
            self.call({"shopItemId": 2_001_000_001, "amount": 1}, BUY)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_withdrawn_village_slots_recover_captured_rotation_and_counts(self):
        self.stock()
        retired_ids = list(range(2_001_000_001, 2_001_000_005))
        self.save_village(
            dict(
                self.initial,
                SaleProductIds=retired_ids,
                PurchasedShopItemCount={str(retired_ids[0]): 1},
            )
        )
        before = list(self.db.iterdump())
        shop = self.call(None, SHOP)
        self.assertEqual(shop["UserLobbyVillage"]["SaleProductIds"], [12, 14])
        self.assertEqual(shop["UserLobbyVillage"]["PurchasedShopItemCount"], {"12": 1})
        with self.assertRaises(PacketError):
            self.call({"shopItemId": retired_ids[0], "amount": 1}, BUY)
        self.assertEqual(list(self.db.iterdump()), before)
        result = self.call({"shopItemId": 12, "amount": 1}, BUY)
        self.assertEqual(result["usedPrice"], 15)
        self.assertEqual(result["UserLobbyVillage"]["PurchasedShopItemCount"], {"12": 2})
