# SPDX-License-Identifier: Apache-2.0
"""Signed six-slot Death Match practice and its scoreless result contract."""

import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from guardian_tales.heroes.characters import new_character
from guardian_tales.inventory.items import inventory_item
from guardian_tales.modes import deathmatch_practice as dm
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class DeathMatchPracticeTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.marker = self.references / dm.MARKER
        self.marker.touch()
        self.seq = 85
        self.now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        rows = [
            dict(
                Id=team * 10 + i,
                Name=f"Stock {team}",
                PartyId=team,
                CharacterId=200 + i,
                CharacterLevel=i,
                Weapon1=901,
                Weapon1Level=1,
                Weapon2=0,
                Weapon2Level=0,
                Accessory1=911,
                Accessory1Level=2,
            )
            for team in range(1, 7)
            for i in (1, 2, 3)
        ]
        self.tables = {
            "deathmatch": {
                "Constants": {
                    "RotationStartSeasonId": {"KakaoGlobal": 326},
                    "RotationMapModeId": [
                        {"MapId": 330010001, "OpenedMode": "None"},
                        {"MapId": 330010001, "OpenedMode": "FreeForAll"},
                    ],
                },
                "ModeSpec": [{"ModeType": "FreeForAll", "IsSoloMode": True}],
                "OpenTime": [{"Region": "Europe", "ValidFrom": "11:00:00", "ValidTo": "14:59:59"}],
            },
            "arena": {"Bot": rows},
            "stages": [{"Id": 330010001, "Event": ["DeathMatch", "DeathMatch.lua"]}],
            "heroes": [{"Id": i} for i in (201, 202, 203)],
            "items": [{"Id": i, "Type": "weapon"} for i in (901, 911)],
            "weaponenhance": {"LevelExps": [{"TotalExps": 0}, {"TotalExps": 31}]},
            "exps2": {"LevelExps": [{"TotalExps": 0}, {"TotalExps": 3}, {"TotalExps": 7}]},
        }
        self.write_reference()
        profile = self.store.account.profile()
        profile["User"]["Characters"] = [new_character(i, 200 + i) for i in (1, 2, 3)]
        profile["User"]["ItemWeapons"] = [inventory_item(8, 901)]
        profile["User"]["SelectedPresetId"]["DeathMatch"] = 1101
        self.save_profile(profile)
        self.original = self.store.account.profile()
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO party_preset_state VALUES(1,?)",
                (
                    json.dumps(
                        {
                            "Cas": 1,
                            "Presets": [
                                {
                                    "Id": 1101,
                                    "Characters": [{"Id": 1, "Weapon1": 8}, {"Id": 2}, {"Id": 3}],
                                }
                            ],
                        }
                    ),
                ),
            )

    def write_reference(self):
        lines = []
        for key, value in self.tables.items():
            raw = json.dumps(value)
            lines.extend((key, raw, "1", digest(raw.encode())))
        (self.references / "static_data_get.bin").write_bytes(
            compress(("\n".join(lines) + "\n").encode())
        )

    def send(self, route, body=None, seq=None):
        self.seq += 1
        with patch.object(dm, "now_utc", return_value=self.now):
            return self.call(body, route, self.seq if seq is None else seq)

    def match(self, seq=None):
        self.assertEqual(
            self.send(dm.MATCH, {"TestMode": False, "CountryCode": "ZZ", "Mcc": 111}, seq), {}
        )
        (packet,) = self.session.take_pushes()
        self.assertEqual((packet.api, packet.packet_type, packet.body_type), ("/push/coop", 2, 1))
        return json.loads(packet.body)

    def test_enter_match_prepare_finish_retry(self):
        before = list(self.db.iterdump())
        arena = self.send(dm.ENTER, {"IsPartial": True})["UserArena"]
        self.assertEqual(
            (arena["DeathMatchSeasonId"], arena["DeathMatchTicket"]["Type"]), (327, 11)
        )
        self.assertEqual(arena["DeathMatchParty"], [1, 2, 3])
        self.assertEqual(self.send(dm.RANK), {"Ranking": None})
        self.assertEqual(self.send(dm.RANKINGS), {"Rankings": []})
        self.assertEqual(list(self.db.iterdump()), before)
        match = self.match()
        self.assertEqual(
            (match["StageId"], match["Mode"], match["IsBotMatch"], match["Observers"]),
            (330010001, 6, True, []),
        )
        self.assertIsNone(match["CoopServerAddr"])
        slots = match["Slots"]
        self.assertEqual(len({s["TeamId"] for s in slots}), 6)
        self.assertEqual(len({s["User"]["Id"] for s in slots}), 6)
        self.assertEqual(slots[0]["User"]["Id"], match["HostUserId"])
        self.assertEqual(slots[0]["User"]["Characters"][0]["Weapon1"], 8)
        self.assertEqual(len({s["User"]["Name"] for s in slots[1:]}), 5)
        for s in slots:
            u = s["User"]
            self.assertEqual(s["UserArena"]["DeathMatchParty"], u["Party"]["Characters"])
            self.assertNotIn("Assets", u)
        self.assertEqual([c["Experience"] for c in slots[1]["User"]["Characters"]], [0, 3, 7])
        receipt = self.db.execute(
            "SELECT request FROM solo_dungeon_receipts WHERE request LIKE '%request-matching%'"
        ).fetchone()[0]
        self.assertNotIn("CountryCode", receipt)
        self.assertNotIn("Mcc", receipt)
        ident = {"CoopId": match["CoopId"]}
        report = dict(
            ident,
            Result="Defeated",
            Ranking=4,
            Damages=[0] * 6,
            Damaged=[1] * 6,
            Kill=[0] * 6,
            Death=[1] * 6,
            HighestDamage=0,
        )
        with self.assertRaises(PacketError):
            self.send(dm.START, ident)
        self.send(dm.PREPARE, ident)
        with self.assertRaises(PacketError):
            self.send(dm.END, report)
        self.send(dm.START, ident)
        self.open_session(reconnect=True)
        for invalid in [
            dict(report, Kill=True),
            dict(report, Damaged=[1] * 3),
            dict(report, Ranking=7),
        ]:
            with self.assertRaises(PacketError):
                self.send(dm.END, invalid)
        self.assertEqual(self.send(dm.END, report), dm.OUTCOME)
        self.assertEqual(self.send(dm.END, dict(report, Result=3)), dm.OUTCOME)
        with self.assertRaises(PacketError):
            self.send(dm.END, dict(report, HighestDamage=31))
        self.assertEqual(self.original, self.store.account.profile())

    def test_closed_disabled_wrong_stage_incomplete_party(self):
        self.marker.unlink()
        with self.assertRaises(PacketError):
            self.send(dm.ENTER, {"IsPartial": False})
        self.marker.touch()
        self.now = self.now.replace(hour=17)
        with self.assertRaises(PacketError):
            self.match()
        self.now = self.now.replace(hour=12)
        self.tables["stages"][0]["Event"] = ["Arena"]
        self.write_reference()
        with self.assertRaises(PacketError):
            self.match()
        self.tables["stages"][0]["Event"] = ["DeathMatch"]
        self.write_reference()
        p = self.store.account.profile()
        p["User"]["SelectedPresetId"]["DeathMatch"] = 0
        self.save_profile(p)
        with self.assertRaises(PacketError):
            self.match()
        self.assertFalse(self.session.take_pushes())
        self.assertIsNone(
            self.db.execute(
                "SELECT name FROM sqlite_master WHERE name='deathmatch_bot_runs'"
            ).fetchone()
        )

    def test_replace_cancel_and_reconnect_after_offer(self):
        first = self.match(70)
        self.open_session(reconnect=True)
        self.assertEqual(self.match(70), first)
        self.send(dm.PREPARE, {"CoopId": first["CoopId"]})
        self.send(dm.CANCEL)
        self.send(dm.MATCH, {"TestMode": False}, 70)
        self.assertFalse(self.session.take_pushes())
        second = self.match()
        third = self.match()
        self.assertNotEqual(second["CoopId"], third["CoopId"])
        for unavailable in (first["CoopId"], second["CoopId"], True, 999):
            with self.assertRaises(PacketError):
                self.send(dm.PREPARE, {"CoopId": unavailable})
        self.assertEqual(self.send(dm.PREPARE, {"CoopId": third["CoopId"]}), {})
