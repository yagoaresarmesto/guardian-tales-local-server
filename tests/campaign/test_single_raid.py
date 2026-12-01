# SPDX-License-Identifier: Apache-2.0
"""Observed Single Raid entry and practice request forms on a synthetic account."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from guardian_tales.modes import single_raid
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError
from tests.account.test_snapshots import request, synthetic_snapshot


class SingleRaidTests(unittest.TestCase):
    def test_closed_season_and_practice_use_installed_challenges_without_save_writes(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        session = BootstrapSession(GuestStore(db, root))
        with db:
            db.execute("INSERT INTO prologue_selection(id,name,info) VALUES(1,'Knight','{}')")
            db.execute(
                "UPDATE local_account SET profile=? WHERE id=1",
                (json.dumps(synthetic_snapshot()["profile"]),),
            )
        dates = {"KakaoGlobal": "2021-01-01 0:00:00"}
        common = dict(
            Seasons=[{"Id": 2, "SeasonId": 903, "RuleId": [7]}],
            Challenge=[
                {
                    "Id": 204,
                    "Season": 2,
                    "BossId": 8,
                    "StageId": 12,
                    "BossHp": 1000,
                    "BaseScore": 200,
                    "TimeScore": 100,
                    "KillBonusScore": 300,
                }
            ],
            RuleBanList=[],
            Rules=[{"Id": 7, "BonusScoreRate": 10}],
        )
        tables = {
            "seasondate": {"EventPeriod": [{"Id": 903, "From": dates, "To": dates}]},
            "stages": [{"Id": 12, "TimeLimit": 100}],
            "singleraid": dict(common, Seasons=[], Challenge=[]),
            "singleraidevent": common,
        }
        source = "".join(
            f"{key}\n{value}\n1\n{digest(value.encode())}\n"
            for key, value in ((k, json.dumps(v)) for k, v in tables.items())
        )
        (root / "static_data_get.bin").write_bytes(compress(source.encode()))
        db.execute("PRAGMA query_only=ON")

        def send(route, **body):
            return json.loads(session.handle(request(route, body)).body)

        with self.assertRaises(PacketError):
            send(single_raid.ENTRY, IsPartial=False)
        session.signed_in = True
        self.assertEqual(send(single_raid.ENTRY, IsPartial=True)["UserSingleRaid"]["SeasonId"], -1)
        self.assertEqual(send(single_raid.RANKINGS), {"Rankings": [], "MyRank": None})
        self.assertEqual(send(single_raid.START, ChallengeId=204), {})
        body = {
            "ChallengeId": 204,
            "ElapsedMilliseconds": 50000,
            "Damages": [550, 500],
            "Rules": [7],
        }
        result = send(single_raid.END, **body)["Result"]
        self.assertEqual(
            result,
            {
                "Damage": 1000,
                "Bonus": 300,
                "Killed": True,
                "IsValid": True,
                "StageScore": 200,
                "TimeScore": 50,
                "Score": 605,
            },
        )
        self.assertEqual(send(single_raid.END, **body)["Result"], result)
        self.assertEqual(
            send(single_raid.END, **dict(body, Damages=[500]))["Result"]["TimeScore"], 0
        )
        for changes in ({"Rules": [5]}, {"Rules": [7, 7]}, {"Damages": [-2]}, {"ChallengeId": 999}):
            with self.assertRaises(PacketError):
                send(single_raid.END, **dict(body, **changes))
