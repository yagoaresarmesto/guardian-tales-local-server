# SPDX-License-Identifier: Apache-2.0
"""Signed local purchases using preserved custom stock from both native shop screens."""

import json
import unittest

from guardian_tales.accounts.snapshots import CLIENT, validate_snapshot
from guardian_tales.campaigns.campaign import STAGE_CLEARED, STAGE_OPENED
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement import heavenhold_shops as shops
from guardian_tales.settlement import legacy_heavenhold
from tests.village.test_village_harvest import VillageFixture


class HeavenholdShopTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        source = {
            "heavenholddeploydata": [
                {"Id": 10, "Level": 1, "BuildingType": "Inn"},
                {"Id": 11, "Level": 1, "BuildingType": "Shop", "RewardAmount": 1},
            ],
            "heavenholdspot": [{"Id": 1, "SpecId": 10, "X": 17, "Y": 28}],
            "unlockfeature": [
                {"Id": 6, "Type": "StageClear", "Value": {"Default": 100}},
                {"Id": 96, "Type": "StageOpen", "Value": {"Default": 1900}},
            ],
            "heavenholddata": {
                "Constants": {},
                "FarmBuilding": [{"Id": 21, "BuildingType": "Shop", "StorageAmount": 1}],
            },
            "items": [
                {"Id": 70001, "Type": "goods"},
                {"Id": 210001, "Type": "farmmaterial"},
            ],
        }
        raw = ""
        for key, value in source.items():
            row = json.dumps(value)
            raw += f"{key}\n{row}\n1\n{digest(row.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(raw.encode()))
        profile = self.store.account.profile()
        profile["UserProgress"]["StageStates"] = {"100": STAGE_CLEARED}
        profile["UserHeavenHoldFarm"] = {
            "UserId": profile["User"]["Id"],
            "Buildings": [{"Id": 8, "SpecId": 21, "WorkType": 0}],
            "PurchasedShopItemCount": {},
        }
        self.asset(profile, 70025).update(Amount=100, Spent=0)
        self.save_profile(profile)
        self.future = "2099-01-01T00:00:00+00:00"

    def offer(self, ident=300, **updates):
        row = dict(
            Id=ident,
            ItemId=70001,
            Amount=2,
            Prices=[4, 9],
            Currency="SoulPoint",
            DailyPurchasableCount=4,
        )
        return dict(row, **updates)

    def capture(self, values):
        snapshot = json.loads(self.source.read_text())
        for route, data in values.items():
            snapshot["startup_reads"][route] = {"body_type": 1, "value": data}
        validate_snapshot(snapshot)
        with self.db:
            self.db.execute(
                "UPDATE imported_account SET startup_reads=?",
                (json.dumps(snapshot["startup_reads"]),),
            )

    def fallback(self, **entries):
        (self.references / shops.STOCK).write_text(json.dumps({"client": CLIENT, **entries}))

    def test_legacy_capture_overrides_fallback_and_updates_shared_town(self):
        original = {
            "DeployData": [{"Id": 2, "SpecId": 11, "WorkType": 0}],
            "PurchasedShopItemCount": {"300": 1},
            "SaleProductIds": [300, 301],
            "NextShopRefreshTime": self.future,
            "Visitors": [{"Id": 2}],
        }
        self.capture(
            {
                legacy_heavenhold.ENTER: {"UserHeavenHold": original},
                shops.ENTER: {shops.OFFER_KEYS[shops.ENTER]: [self.offer(), self.offer(301)]},
            }
        )
        self.fallback(SaleHeavenHoldShopItems=[self.offer(302)])
        before = self.db.total_changes
        read = self.call(None, shops.ENTER)
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(read["UserHeavenHold"], original)
        self.assertEqual([r["Id"] for r in read["SaleHeavenHoldShopItems"]], [300, 301])
        body = {"ShopItemId": 300, "Amount": 3}
        result = self.call(body, shops.BUY)
        self.assertEqual(result["usedPrice"], 27)
        self.assertEqual(result["AddedItems"], [{"Id": 0, "ItemId": 70001, "Amount": 6}])
        self.assertEqual(self.asset(result, 70012)["Amount"], 73)
        changed = dict(original, PurchasedShopItemCount={"300": 4})
        self.assertEqual(result["UserHeavenHold"], changed)
        self.assertEqual(legacy_heavenhold.current(self.store.account), changed)
        self.open_session(reconnect=True)
        self.assertEqual(self.call(body, shops.BUY), result)
        for order, seq in [
            (dict(body, Amount=2), 51),
            (dict(body, Amount=1), 52),
            (dict(body, ShopItemId=301), 53),
        ]:
            with self.assertRaises(PacketError):
                self.call(order, shops.BUY, seq)
        self.assertEqual(self.asset(self.store.account.profile(), 70012)["Amount"], 73)

    def test_farm_reference_stock_spends_fishing_coins_and_grants_materials(self):
        self.fallback(
            SaleHeavenHoldFarmShopItems=[
                self.offer(ItemId=210001, Currency="FishCoin"),
                self.offer(301),
            ]
        )
        before = self.db.total_changes
        read = self.call({}, shops.FARM)
        self.assertEqual(read["UserHeavenHoldFarm"]["SaleProductIds"], [300, 301])
        self.assertEqual(before, self.db.total_changes)
        order = {"ShopItemId": 300, "Count": 2}
        result = self.call(order, shops.BUY_FARM)
        self.assertEqual(result["usedPrice"], 13)
        self.assertEqual(self.asset(result, 70025)["Amount"], 87)
        self.assertEqual(result["AddedItems"][0]["Amount"], 4)
        self.assertGreater(result["AddedItems"][0]["Id"], 0)
        self.assertEqual(
            self.store.account.profile()["UserHeavenHoldFarm"], result["UserHeavenHoldFarm"]
        )
        (self.references / shops.STOCK).unlink()
        self.open_session(reconnect=True)
        self.assertEqual(self.call(order, shops.BUY_FARM), result)

    def test_missing_stock_partial_catalog_and_spoofed_orders_leave_save_untouched(self):
        def reject(route, body):
            before = list(self.db.iterdump())
            with self.assertRaises(PacketError):
                self.call(body, route, 57)
            self.assertEqual(list(self.db.iterdump()), before)

        reject(shops.ENTER, None)
        reject(shops.FARM, None)
        self.fallback(SaleHeavenHoldFarmShopItems=[self.offer(Prices=[200], Currency="FishCoin")])
        reject(shops.BUY_FARM, {"ShopItemId": 300, "Count": 1})
        reject(shops.BUY_FARM, {"ShopItemId": 300, "Count": True})
        reject(shops.BUY_FARM, {"ShopItemId": 300, "Count": 1, "usedPrice": 0})
        self.fallback(SaleHeavenHoldFarmShopItems=[self.offer(ItemId=99999)])
        reject(shops.BUY_FARM, {"ShopItemId": 300, "Count": 1})
        profile = self.store.account.profile()
        profile["UserProgress"]["StageStates"]["1900"] = STAGE_OPENED
        self.save_profile(profile)
        reject(shops.ENTER, None)
        self.session.signed_in = False
        reject(shops.FARM, {})

    def test_expired_capture_resets_counts_and_invalid_optional_reads_are_rejected(self):
        data = {
            "SaleHeavenHoldFarmShopItems": [self.offer()],
            "UserHeavenHoldFarm": {
                "SaleProductIds": [300],
                "PurchasedShopItemCount": {"300": 4},
                "NextShopRefreshTime": "2000-01-01T00:00:00Z",
            },
        }
        self.capture({shops.FARM: data})
        result = self.call({"ShopItemId": 300, "Count": 1}, shops.BUY_FARM)
        self.assertEqual(result["usedPrice"], 4)
        self.assertEqual(result["UserHeavenHoldFarm"]["PurchasedShopItemCount"], {"300": 1})
        for bad in (
            dict(data, User={"Cas": 4}),
            dict(data, UserHeavenHoldFarm={"UserId": 7}),
            dict(data, SaleHeavenHoldFarmShopItems=[self.offer(), self.offer()]),
        ):
            with self.assertRaises(ValueError):
                self.capture({shops.FARM: bad})

    def test_external_catalog_must_match_build_and_existing_sale_ids(self):
        stored = self.store.account.profile()
        stored["UserHeavenHoldFarm"]["SaleProductIds"] = [301]
        self.save_profile(stored)
        self.fallback(SaleHeavenHoldFarmShopItems=[self.offer()])
        with self.assertRaisesRegex(PacketError, "cannot be resolved"):
            self.call({}, shops.FARM)
        self.fallback(
            client=dict(CLIENT, region="other"), SaleHeavenHoldFarmShopItems=[self.offer(301)]
        )
        with self.assertRaisesRegex(PacketError, "client version"):
            self.call({}, shops.FARM)
