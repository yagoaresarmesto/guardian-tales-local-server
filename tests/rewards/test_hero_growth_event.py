# SPDX-License-Identifier: Apache-2.0
"""Hero Growth uses owned raw forms, persistent native counters and the Global calendar."""

import base64
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import hero_growth_event as growth
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import PacketError, encode_packet
from tests.account.test_snapshots import request, synthetic_snapshot


class HeroGrowthTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        self.now = datetime(2026, 8, 1, tzinfo=timezone.utc)
        clock = patch.object(growth, "datetime")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.return_value = self.now
        kinds = (
            ("LevelUp", 1),
            ("Evolve", 6),
            ("LimitBreakSpecificHero", 3),
            ("BlessSpecificHero", 2),
            ("AwakeningNodeCount", 3),
            ("SpecificGearLevel", 2),
            ("LimitBreakSpecificWeapon", 5),
            ("EngraveSpecificWeapon", 1),
            ("HGEEvolveWeaponRank6", 0),
            ("LevelUp", 2),
        )
        missions = [
            {
                "Id": i,
                "EventId": 18,
                "GroupId": 1 if i in (1, 10) else i,
                "Order": i,
                "Type": kind,
                "Key": 80 if i in (6, 7, 8, 9) else 70,
                "Value": n,
                "Rewards": [{"ItemId": 302, "Amount": 2}],
            }
            for i, (kind, n) in enumerate(kinds, 1)
        ]
        tables = {
            "seasondate": {
                "EventPeriod": [
                    {
                        "Id": 17,
                        "From": self.now.isoformat(),
                        "To": (self.now + timedelta(days=2)).isoformat(),
                        "RewardUntil": (self.now + timedelta(days=3)).isoformat(),
                    }
                ]
            },
            "s3herogrowthevent": {
                "Seasons": [{"Id": 18, "SeasonId": 17, "EventHeroId": 70}],
                "Missions": missions,
            },
            "heroes": [
                {"Id": i, "OriginId": 70, "Rank": rank, "Playable": True}
                for i, rank in ((70, 2), (72, 4), (2070, 6))
            ],
            "items": [
                {"Id": 302, "Type": "evolve_stone"},
                {"Id": 80, "Type": "weapon", "Rarity": 4, "EvolveTo": {"Default": 81}},
                {"Id": 81, "Type": "weapon", "Rarity": 5},
            ],
            "awakeningtreenodes": {"layout": [10000, 10001, 10004, 10009]},
            "charactertreeconfig": [{"OriginId": 70, "AwakeningTreeName": "layout"}],
            "weaponenhance": {"LevelExps": [{"TotalExps": 50}]},
            "exps2": {"LevelExps": [{"TotalExps": 80}]},
        }
        source = []
        for key, value in tables.items():
            raw = json.dumps(value)
            source.extend([key, raw, "1", digest(raw.encode())])
        (directory / "static_data_get.bin").write_bytes(
            compress(("\n".join(source) + "\n").encode())
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = GuestStore(self.db, directory)
        self.account = self.store.account
        self.session = BootstrapSession(self.store)
        self.seq = 20
        self.session.handle(
            request("/auth/sign-in", {"AuthKind": 0, "AccessToken": "local", "Reconnect": False})
        )
        p = synthetic_snapshot()["profile"]
        encoded = base64.b64encode(bytes((0b10011, 0))).decode()
        p["User"]["Characters"] = [
            {
                "CharacterId": 2070,
                "Experience": 80,
                "LimitBreaks": 3,
                "BlessLevel": 2,
                "AwakeningTree": "AAAAAA==|" + encoded,
            }
        ]
        p["User"]["ItemWeapons"] = [
            {"Id": 51, "ItemId": 80, "Amount": 1, "Experience": 50, "LimitBreaks": 5},
            {
                "Id": 52,
                "ItemId": 81,
                "Amount": 1,
                "Experience": 0,
                "LimitBreaks": 1,
                "EngraveOptions": [{"OptionId": 9}],
            },
        ]
        p["User"]["ItemIdCounter"] = max(p["User"]["ItemIdCounter"], 52)
        p["UserEvent"]["HeroGrowthEvents"] = {}
        self.db.execute(
            "INSERT INTO imported_account VALUES(1,?,?,?,?)", ("0" * 64, "test", "{}", "{}")
        )
        self.save(p)

    def save(self, profile):
        with self.db:
            save_profile(self.account, profile)

    def call(self, route, ids, seq=None, event=18):
        self.seq += 1
        p = request(route, {"EventId": event, "MissionIds": ids})
        p["sequence_id"] = seq or self.seq
        return read_json_body(parse_packet(encode_packet(self.session.handle(p))))

    def test_signed_batch_uses_all_nine_objectives_and_late_retry(self):
        ids = list(range(1, 11))
        p = self.account.profile()
        cleared = self.call(growth.CLEAR, ids)
        counts = cleared["UserEvent"]["HeroGrowthEvents"]["18"]["Missions"]
        self.assertEqual([counts[str(i)]["Value"] for i in ids], [1, 6, 3, 2, 3, 2, 5, 1, 1, 2])
        self.assertFalse(any(c["Rewarded"] for c in counts.values()))
        self.assertEqual(self.account.profile()["User"], p["User"])
        p = self.account.profile()
        p["User"]["ItemWeapons"].clear()
        self.save(p)
        self.clock.now.return_value = self.now + timedelta(days=2, hours=1)
        paid = self.call(growth.CLAIM, ids)
        self.assertEqual(sum(r["Amount"] for r in paid["AddedItems"]), 20)
        self.assertFalse(paid["DateChanged"])
        seq = self.seq
        self.assertEqual(self.call(growth.CLAIM, ids)["AddedItems"], [])
        before = self.account.profile()
        self.clock.now.return_value = self.now + timedelta(days=10)
        self.assertEqual(self.call(growth.CLAIM, ids, seq), paid)
        self.assertEqual(self.account.profile(), before)

    def test_requires_featured_hero_raw_equipment_and_matching_global_period(self):
        p = self.account.profile()
        hero = p["User"]["Characters"].pop()
        self.save(p)
        with self.assertRaises(PacketError):
            self.call(growth.CLEAR, [6])
        p["User"]["Characters"].append(hero)
        hero["Experience"] = 79
        hero["CharacterId"] = 72
        p["User"]["ItemWeapons"] = [
            {"ItemId": 80, "Amount": 1, "Experience": 49, "LimitBreaks": 4, "EngraveCeiling": 1},
            {
                "ItemId": 999,
                "Amount": 1,
                "Experience": 999,
                "LimitBreaks": 5,
                "EngraveOptions": [1],
            },
        ]
        self.save(p)
        for i in (2, 6, 7, 8, 9, 10):
            with self.subTest(i=i), self.assertRaises(PacketError):
                self.call(growth.CLEAR, [1, i])
        for when in (self.now - timedelta(seconds=1), self.now + timedelta(days=2, seconds=1)):
            self.clock.now.return_value = when
            with self.assertRaises(PacketError):
                self.call(growth.CLEAR, [1])
        self.assertEqual(self.account.profile(), p)

    def test_preserves_imported_values_and_both_payment_flags_and_rejects_mixed_batch(self):
        p = self.account.profile()
        p["UserEvent"]["HeroGrowthEvents"] = {
            "18": {
                "Id": 18,
                "Missions": {
                    "1": {"Id": 1, "Value": 1, "Rewarded": True},
                    "2": {"Id": 2, "Value": 6, "RewardedIds": [2]},
                    "7": {"Id": 7, "Value": 5, "RewardedIds": None, "Rewarded": False},
                },
            }
        }
        self.save(p)
        for ids, event in (([1, 1], 18), ([1], 100), ([], 18), ([7, 11], 18), ([7, 6], 18)):
            with self.subTest(ids=ids, event=event), self.assertRaises(PacketError):
                self.call(growth.CLAIM, ids, event=event)
        self.assertEqual(self.account.profile(), p)
        self.assertEqual(self.call(growth.CLAIM, [1, 2])["AddedItems"], [])
        paid = self.call(growth.CLAIM, [1, 2, 7])["AddedItems"]
        self.assertEqual(sum(r["Amount"] for r in paid), 2)
        self.assertEqual(self.call(growth.CLAIM, [7])["AddedItems"], [])
