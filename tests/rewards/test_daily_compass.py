# SPDX-License-Identifier: Apache-2.0
"""Missions use committed stage, roster and daily state, including imported rewards."""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import garage
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import daily_compass as m
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import PacketError, encode_packet
from tests.account.test_snapshots import request, synthetic_snapshot


class Missions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        tables = {
            "missions": {
                "Constants": {
                    "DailyMissionPointReward": [500, 1000],
                    "DailyMissionReward": [[{"ItemId": 70003, "Amount": n}] for n in (40, 80)],
                    "Compass": {"Default": {"Rewards": [[{"ItemId": 70003, "Amount": 100}]]}},
                },
                "DailyMission2": [
                    {"Id": 13, "Type": "SignIn", "Value": 1, "Points": 100, "Rewards": []},
                    {"Id": 8, "Type": "GarageClear", "Value": 3, "Points": 100, "Rewards": []},
                    {"Id": 5, "Type": "RogueChessClear", "Value": 3, "Points": 200, "Rewards": []},
                ],
                "PastureMission": [
                    {
                        "Id": 500003,
                        "Type": "GiveMonsterFood",
                        "Value": 1,
                        "Rewards": [{"ItemId": 70027, "Amount": 10}],
                    }
                ],
                "CompassMission": [
                    {
                        "Id": 1,
                        "Step": 1,
                        "Type": "Stage",
                        "Key": 100020005,
                        "Rewards": [{"CharacterId": 470, "Level": 19}],
                    },
                    {
                        "Id": 2,
                        "Step": 1,
                        "Type": "LevelUp",
                        "Key": 470,
                        "Value": 60,
                        "Rewards": [{"ItemId": 80470, "Amount": 160}],
                    },
                ],
            },
            "heroes": [
                {"Id": i, "OriginId": 470, "Rank": rank, "Playable": True}
                for i, rank in ((470, 2), (471, 3), (472, 4), (20470, 6))
            ],
            "exps2": {"LevelExps": [{"TotalExps": i * 37} for i in range(1, 151)]},
            "items": [
                {"Id": 70003, "Type": "goods"},
                {"Id": 70027, "Type": "goods"},
                {"Id": 80470, "Type": "evolve_stone"},
            ],
        }
        lines = []
        for key, value in tables.items():
            raw = json.dumps(value)
            lines.extend([key, raw, "1", digest(raw.encode())])
        (directory / "static_data_get.bin").write_bytes(
            compress(("\n".join(lines) + "\n").encode())
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = GuestStore(self.db, directory)
        self.account = self.store.account
        self.session = BootstrapSession(self.store)
        profile = synthetic_snapshot()["profile"]
        with self.db:
            save_profile(self.account, profile)
            self.db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)", ("0" * 64, "test", "{}", "{}")
            )
        self.seq = 0
        self.call("/auth/sign-in", {"AuthKind": 0, "AccessToken": "local", "Reconnect": False})

    def call(self, route, body=None, seq=None):
        self.seq += 1
        packet = request(route, body)
        packet["sequence_id"] = seq or self.seq
        return read_json_body(parse_packet(encode_packet(self.session.handle(packet))))

    def test_daily_milestones_import_flags_rollback_and_midnight(self):
        info = self.call(m.READ)["UserMission"]["Daily"]
        self.assertEqual(info["Counters"]["13"]["Value"], 1)
        with self.assertRaises(PacketError):
            self.call(m.DAILY, {"missionIds": [13, 8]})
        self.assertFalse(
            self.account.profile()["UserMission"]["Daily"]["Counters"]["13"]["Rewarded"]
        )
        profile = self.account.profile()
        garage.record_clear(profile, {"StageNo": 100}, 2)
        garage.record_clear(profile, {"StageNo": 110}, 1)
        self.assertEqual(profile["UserRecord"]["Misc"]["UpperGarageCount"], 1)
        profile["UserMission"]["Daily"]["Scores"] = 800
        with self.db:
            save_profile(self.account, profile)
        earned = self.call(m.DAILY, {"missionIds": [13, 8]})
        self.assertEqual(earned["UserMission"]["Daily"]["Scores"], 1000)
        first = self.call(m.POINTS)
        self.assertEqual(first["UserMission"]["Daily"]["Rewarded"], 500)
        seq = self.seq
        self.assertEqual(first["AddedItems"], self.call(m.POINTS, seq=seq)["AddedItems"])
        second = self.call(m.POINTS)
        self.assertEqual(
            (second["AddedItems"][0]["Amount"], second["UserMission"]["Daily"]["Rewarded"]),
            (80, 1000),
        )
        self.assertFalse(self.call(m.POINTS)["AddedItems"])
        tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
        rolled = m.handle(self.account, m.POINTS, None, "tomorrow", tomorrow)
        self.assertTrue(rolled["DateChanged"])
        self.assertEqual(rolled["UserMission"]["Daily"]["Scores"], 0)
        self.assertFalse(rolled["AddedItems"])
        self.assertEqual(set(rolled["UserMission"]["Daily"]["Counters"]), {"13"})

    def test_pasture_and_tetis_only_count_committed_successful_actions(self):
        self.call(m.READ)
        with self.db:
            self.db.execute(
                "INSERT INTO heavenhold_requests VALUES(?,?,?,?,?)",
                ("p", "/pasture/feed-monster", "{}", "{}", 0),
            )
            self.db.execute(
                "CREATE TABLE tetis_requests(id,route,request,season,response,user_changed)"
            )
            for i, won in enumerate((True, False, True)):
                self.db.execute(
                    "INSERT INTO tetis_requests VALUES(?,?,?,1,'{}',0)",
                    (
                        i,
                        "/rogue-chess3/end-stage",
                        json.dumps({"EndStageInfo": {"IsCleared": won}}),
                    ),
                )
        first = self.call(m.READ)["UserMission"]["Daily"]["Counters"]
        self.assertEqual(first["5"]["Value"], 2)
        self.assertEqual(first, self.call(m.READ)["UserMission"]["Daily"]["Counters"])
        grant = self.call(m.DAILY, {"missionIds": [500003]})
        self.assertEqual(grant["AddedItems"][0]["Amount"], 10)
        self.assertFalse(self.call(m.DAILY, {"missionIds": [500003]})["AddedItems"])

    def test_compass_step_requires_earned_missions_and_preserves_evolved_hero(self):
        p = self.account.profile()
        p["UserProgress"]["StageStates"]["100020005"] = 4
        with self.db:
            save_profile(self.account, p)
        with self.assertRaises(PacketError):
            self.call(m.STEP, {"step": 1})
        with self.assertRaises(PacketError):
            self.call(m.COMPASS, {"missionIds": [1, 2]})
        first = self.call(m.COMPASS, {"missionIds": [1]})
        self.assertEqual(first["AddedCharacters"], [{"CharacterId": 470, "Experience": 19 * 37}])
        p = self.account.profile()
        hero = next(h for h in p["User"]["Characters"] if h["CharacterId"] == 470)
        hero.update(CharacterId=471, Experience=59 * 37)
        # Also exercise a saved account which owned the evolved hero before this claim.
        p["UserMission"]["Compass"]["MissionClaimed"] = ""
        with self.db:
            save_profile(self.account, p)
        second = self.call(m.COMPASS, {"missionIds": [1, 2]})
        self.assertEqual(second["AddedCharacters"], [])
        self.assertEqual(second["AddedItems"][0]["ItemId"], 80470)
        self.assertEqual(self.call(m.STEP, {"step": 1})["UserMission"]["Compass"]["StepClaimed"], 1)
        self.assertFalse(self.call(m.STEP, {"step": 1})["AddedItems"])
        self.assertFalse(self.call(m.COMPASS, {"missionIds": [1, 2]})["AddedItems"])
