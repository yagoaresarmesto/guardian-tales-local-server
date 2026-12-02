# SPDX-License-Identifier: Apache-2.0
"""Server-issued Arena bot descriptors, stock team loadouts, cancellation and free settlement."""

import copy
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from guardian_tales.heroes.characters import new_character
from guardian_tales.inventory.items import inventory_item
from guardian_tales.modes import arena_practice as arena
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class ArenaPracticeTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.marker = self.references / arena.MARKER
        self.seq = 25
        self.now = datetime(2026, 12, 2, 12, 15, tzinfo=timezone.utc)
        self.network = dict(TestMode=False, Mcc=123, Mnc=456, CountryCode="ZZ", GeoCountryCode="ZZ")
        rows = [
            dict(
                Id=i,
                Name="Stock bot",
                PartyId=1,
                CharacterId=300 + i,
                CharacterLevel=i + 1,
                Weapon1=901,
                Weapon1Level=i,
                Weapon2=0,
                Weapon2Level=0,
                Accessory1=911,
                Accessory1Level=1,
            )
            for i in (1, 2, 3)
        ]
        tables = {
            "arena": {
                "Bot": rows,
                "OpenTime": [{"Region": "Europe", "ValidFrom": "12:00:00", "ValidTo": "13:59:59"}],
                "Seasons": [
                    {
                        "SeasonId": 360,
                        "IsOpened": {"KakaoGlobal": True},
                        "MapId": {"KakaoGlobal": 303020007},
                    }
                ],
            },
            "stages": [{"Id": 303020007, "Event": ["Arena"]}],
            "heroes": [{"Id": r["CharacterId"]} for r in rows],
            "items": [{"Id": k, "Type": "weapon"} for k in (901, 911)],
            "weaponenhance": {"LevelExps": [{"TotalExps": i * 8} for i in range(1, 5)]},
            "exps2": {"LevelExps": [{"TotalExps": i * 17} for i in range(1, 6)]},
        }
        lines = []
        for k, v in tables.items():
            raw = json.dumps(v)
            lines.extend((k, raw, "1", digest(raw.encode())))
        (self.references / "static_data_get.bin").write_bytes(
            compress(("\n".join(lines) + "\n").encode())
        )
        profile = self.store.account.profile()
        user = profile["User"]
        user["Characters"] = [new_character(i, 200 + i) for i in (1, 2, 3)]
        user["ItemWeapons"] = [inventory_item(8, 901)]
        user["SelectedPresetId"]["Arena"] = 1003
        self.save_profile(profile)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO party_preset_state VALUES(1,?)",
                (
                    json.dumps(
                        {
                            "Cas": 1,
                            "Presets": [
                                {
                                    "Id": 1003,
                                    "Characters": [
                                        {"Id": i, "Weapon1": 8 if i == 1 else 0} for i in (1, 2, 3)
                                    ],
                                }
                            ],
                        }
                    ),
                ),
            )
        self.original = copy.deepcopy(self.store.account.profile())

    def send(self, route, body=None, seq=None):
        self.seq += 1
        with patch.object(arena, "now_utc", return_value=self.now):
            return self.call(body, route, seq or self.seq)

    def offer(self, seq=None):
        self.assertEqual(self.send(arena.MATCH, self.network, seq), {})
        (packet,) = self.session.take_pushes()
        self.assertEqual(packet.api, "/push/coop")
        return json.loads(packet.body)

    def test_signed_mode_gate_stock_loadouts_start_and_consistent_retry(self):
        with self.assertRaises(PacketError):
            self.send(arena.ENTER)
        self.marker.touch()
        resource = self.send(arena.ENTER, {"IsPartial": True})["UserArena"]
        self.assertEqual(
            (resource["SeasonId"], resource["PvpParty"], resource["Ticket"]["Type"]),
            (360, [1, 2, 3], 2),
        )
        self.assertIsNone(self.send(arena.RANK)["Ranking"])
        self.assertEqual(self.send(arena.RANKINGS)["Rankings"], [])
        self.assertEqual(self.send(arena.BATTLE_INFOS, {"SeasonId": 360, "Tier": 0})["Infos"], [])
        m = self.offer()
        self.assertEqual(self.offer(self.seq), m)
        self.assertTrue(m["IsBotMatch"])
        self.assertEqual((m["Mode"], m["StageId"], m["CoopServerAddr"]), (2, 303020007, None))
        host, bot = m["Slots"]
        self.assertEqual(host["User"]["Id"], m["HostUserId"])
        self.assertEqual(host["User"]["Characters"][0]["Weapon1"], 8)
        self.assertEqual(host["User"]["ItemWeapons"][0]["Id"], 8)
        self.assertEqual(bot["User"]["Name"], "Stock bot")
        self.assertEqual([r["Experience"] for r in bot["User"]["Characters"]], [34, 51, 68])
        self.assertEqual(
            [r["Experience"] for r in bot["User"]["ItemWeapons"]], [8, 8, 16, 8, 24, 8]
        )
        self.assertNotEqual(bot["User"]["Id"], host["User"]["Id"])
        receipt = self.db.execute(
            "SELECT request FROM solo_dungeon_receipts WHERE request LIKE '%request-matching%'"
        ).fetchone()[0]
        self.assertNotIn("GeoCountryCode", receipt)
        ident = {"CoopId": m["CoopId"]}
        end = {**ident, "Result": 3, "Damages": [155, 240, 0, 0], "HighestDamage": 150}
        with self.assertRaises(PacketError):
            self.send(arena.END, end)
        self.assertEqual(self.send(arena.START, ident), {})
        self.open_session(reconnect=True)
        result = self.send(arena.END, end)
        self.assertEqual(
            result, {"AddedTrophy": 0, "AddedTrophyWinningStreakBonus": 0, "AddedItems": []}
        )
        self.assertEqual(self.send(arena.END, end), result)
        with self.assertRaises(PacketError):
            self.send(arena.END, {**end, "Result": 1})
        self.assertEqual(self.store.account.profile(), self.original)

    def test_session_hours_stale_offers_and_cancel(self):
        self.marker.touch()
        self.now = self.now.replace(hour=14)
        with self.assertRaises(PacketError):
            self.send(arena.MATCH, self.network)
        self.now = self.now.replace(hour=12)
        stale = self.offer()
        seq = self.seq
        self.send(arena.CANCEL)
        self.send(arena.MATCH, self.network, seq)
        self.assertFalse(self.session.take_pushes())
        with self.assertRaises(PacketError):
            self.send(arena.START, {"CoopId": stale["CoopId"]})
        latest = self.offer()
        self.assertNotEqual(stale["CoopId"], latest["CoopId"])
        with self.assertRaises(PacketError):
            self.send(arena.START, {"CoopId": True})
        self.assertEqual(self.store.account.profile(), self.original)
