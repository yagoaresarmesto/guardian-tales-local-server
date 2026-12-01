# SPDX-License-Identifier: Apache-2.0
"""Signed merch bag sales and World Exploration exchange against an imported fixture."""

import json
import unittest

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.inventory.items import inventory_item
from guardian_tales.inventory.merch_trade import EXCHANGE, SELL
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class MerchTradeTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        merch = {
            "Constants": dict(
                MerchRetailRate=0.5,
                ExchangeRateBluePrint=20,
                ExchangeRateMaterial=8,
                ExchangeRateEdict=240,
                ExchangeRateAccelerator=120,
                ExchangeRateThread=60,
                ExchangeOutput=70030,
            ),
            "MerchLevels": [
                dict(Level=n, ExpNeeded=[exp] * 3, GoldNeeded=cost)
                for n, (exp, cost) in enumerate(
                    [(10, [900, 1800, 3600]), (20, [1980, 3960, 7920]), (0, [3120, 6240, 12720])]
                )
            ],
            "MerchEvolves": [
                dict(Rarity=n, GoldNeeded=g)
                for n, g in enumerate([[5000, 0, 0], [5000, 10000, 0], [0, 0, 0]])
            ],
        }
        items = [
            dict(Id=150010, Name="base", Type="merch", OriginRarity=0, Rarity=0),
            dict(Id=151012, Name="upgraded", Type="merch", OriginRarity=1, Rarity=2),
            dict(Id=270001, Name="glue", Type="merchenhance", GoldNeeded=1800),
            dict(Id=160001, Name="blueprint_1_1", Type="blueprint"),
            dict(Id=140001, Name="merch_material_clay", Type="merchmaterial"),
            dict(Id=110005, Name="craft_skip_ticket", Type="ticket"),
            dict(Id=110006, Name="princess_edict", Type="ticket"),
            dict(Id=70007, Name="skein", Type="goods"),
        ]
        records = []
        for key, data in {"merch": merch, "items": items}.items():
            content = json.dumps(data)
            records.append(f"{key}\n{content}\n1\n{digest(content.encode())}\n")
        (self.references / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        p = self.store.account.profile()
        u = p["User"]
        for ident, spec, kind, count in [
            (501, 150010, "ItemMiscs", 1),
            (502, 151012, "ItemMiscs", 1),
            (503, 270001, "ItemStackables", 3),
            (504, 160001, "ItemStackables", 2),
            (505, 140001, "ItemStackables", 3),
            (506, 110005, "ItemStackables", 1),
            (507, 110006, "ItemStackables", 1),
        ]:
            row = inventory_item(ident, spec)
            row.update(Amount=count, Experience=32 if ident == 502 else 0)
            u[kind].append(row)
        u["Assets"] = [a for a in u["Assets"] if a["Id"] not in (70030, 70007)]
        u["Assets"].append(dict(Id=70007, Amount=2, Spent=5, MaxAdj=0, NextCharge=None))
        u["Characters"][0]["Merch"] = 502
        self.save_profile(p)

    def test_sell_confirmed_holder_and_preset_and_partial_upgrader_quantity(self):
        party = {"Cas": 4, "Presets": [{"Characters": [{"Merch": 502, "Weapon1": 123}]}]}
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO party_preset_state VALUES(1,?)", (json.dumps(party),)
            )
        p = self.store.account.profile()
        request = {"items": {"501": 1, "502": 1, "503": 2}}
        after = self.call(request, SELL, 70)
        self.assertEqual(
            self.asset(after, 70001)["Amount"] - self.asset(p, 70001)["Amount"], 450 + 7880 + 1800
        )
        self.assertIsNone(after["User"]["Characters"][0]["Merch"])
        self.assertEqual(self.store.account.profile()["UserMerch"], p["UserMerch"])
        self.assertEqual(after["User"]["Cas"], p["User"]["Cas"] + 1)
        self.assertFalse(any(i["Id"] in (501, 502) for i in after["User"]["ItemMiscs"]))
        self.assertEqual(
            next(r["Amount"] for r in after["User"]["ItemStackables"] if r["Id"] == 503), 1
        )
        state = preserved_read(self.db, "/preset/get-presets")["UserPartyPreset2"]
        self.assertEqual(state["Presets"][0]["Characters"], [{"Merch": None, "Weapon1": 123}])
        self.assertEqual(state["Cas"], 5)
        self.open_session(reconnect=True)
        self.assertEqual(self.call(request, SELL, 70), after)
        with self.assertRaises(PacketError):
            self.call({"items": {"503": 1}}, SELL, 70)

    def test_locked_wrong_kind_or_insufficient_quantity_rolls_back_whole_sale(self):
        p = self.store.account.profile()
        next(r for r in p["User"]["ItemMiscs"] if r["Id"] == 502)["Locked"] = True
        self.save_profile(p)
        for request in (
            {"items": {"501": 1, "502": 1}},
            {"items": {"501": 1, "504": 1}},
            {"items": {"503": 4}},
            {"Items": {"501": 1}},
            {"items": [501]},
            {"items": {"501": True}},
        ):
            with self.assertRaises(PacketError):
                self.call(request, SELL)
            self.assertEqual(self.store.account.profile(), p)

    def test_training_copy_is_protected(self):
        p = self.store.account.profile()
        p["User"]["TrainingSlots"] = {"3": {"ItemId": 502}}
        self.save_profile(p)
        with self.assertRaises(PacketError):
            self.call({"items": {"502": 1}}, SELL)
        self.assertEqual(self.store.account.profile(), p)

    def test_batch_exchange_converts_five_resource_types_and_keeps_later_drops_on_retry(self):
        first = self.call({}, EXCHANGE, 70)
        self.assertEqual(first["AddedItems"], [dict(Id=0, ItemId=70030, Amount=544)])
        self.assertEqual(self.asset(first, 70007)["Amount"], 0)
        self.assertEqual(self.asset(first, 70007)["Spent"], 7)
        self.assertEqual(self.asset(first, 70030)["Amount"], 544)
        self.assertFalse(
            any(r["Id"] in (504, 505, 506, 507) for r in first["User"]["ItemStackables"])
        )
        p = self.store.account.profile()
        p["User"]["ItemStackables"].append(inventory_item(508, 110006))
        self.save_profile(p)
        self.open_session(reconnect=True)
        duplicate = self.call(None, EXCHANGE, 70)
        self.assertEqual(duplicate["User"], p["User"])
        self.assertEqual(duplicate["AddedItems"], [])
        second = self.call({}, EXCHANGE, 71)
        self.assertEqual(self.asset(second, 70030)["Amount"], 784)
        empty = self.call(None, EXCHANGE, 72)
        self.assertEqual(empty["User"], second["User"])
        self.assertEqual(empty["AddedItems"], [])

    def test_locked_exchange_resource_preserves_all_balances_and_inventory(self):
        p = self.store.account.profile()
        next(r for r in p["User"]["ItemStackables"] if r["Id"] == 506)["Locked"] = True
        self.save_profile(p)
        with self.assertRaises(PacketError):
            self.call({}, EXCHANGE)
        self.assertEqual(self.store.account.profile(), p)
