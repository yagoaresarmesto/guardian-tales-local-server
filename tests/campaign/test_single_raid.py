# SPDX-License-Identifier: Apache-2.0
"""Observed Single Raid entry and practice request forms on a synthetic account."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from guardian_tales.modes import single_raid
from guardian_tales.modes import single_raid_challenge as scored
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError
from tests.account.test_snapshots import request, synthetic_snapshot
from tests.village.test_village_harvest import VillageFixture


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


class ScoredSingleRaidTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        common = dict(
            Seasons=[dict(Id=2, SeasonId=903, RuleId=[7, 8, 9], RewardGroupId=5)],
            Challenge=[
                dict(
                    Id=201 + i,
                    Season=2,
                    ChallengeStep=i + 1,
                    BossId=11 + i,
                    StageId=12,
                    BossHp=1000,
                    BaseScore=200,
                    TimeScore=100,
                    KillBonusScore=300,
                )
                for i in range(3)
            ],
            RuleBanList=[dict(BossId=11, RuleBanIds=[8])],
            Rules=[
                dict(Id=7, BonusScoreRate=10, RuleStep=1, SpriteName="trial_damage"),
                dict(Id=8, BonusScoreRate=25),
                dict(Id=9, BonusScoreRate=30, RuleStep=2, SpriteName="trial_damage"),
            ],
            Rewards=[
                dict(
                    RewardGroupId=5,
                    Step=i,
                    Score=limit,
                    Rewards=[dict(itemid=70001, Amount=10 * i)],
                )
                for i, limit in ((1, 200), (2, 1500))
            ],
        )

        def date(day):
            return {"KakaoGlobal": f"2021-01-{day:02d}T00:00:00+00:00"}

        period = dict(Id=903, From=date(1), To=date(10), RewardUntil=date(12))
        tables = {
            "seasondate": {"EventPeriod": [period]},
            "stages": [dict(Id=12, TimeLimit=100)],
            "singleraid": dict(common, Seasons=[], Challenge=[]),
            "singleraidevent": common,
            "items": [dict(Id=70001, Type="goods")],
        }
        records = []
        for key, value in tables.items():
            raw = json.dumps(value)
            records.append(f"{key}\n{raw}\n1\n{digest(raw.encode())}\n")
        (self.references / "static_data_get.bin").write_bytes(compress("".join(records).encode()))
        self.clock = self.enterContext(
            patch.object(
                single_raid, "current_time", return_value=single_raid.date(date(5)["KakaoGlobal"])
            )
        )
        p = self.store.account.profile()
        user = p["User"]
        first = user["Characters"][0]
        user["Characters"].extend(
            dict(first, Id=i, CharacterId=first["CharacterId"] + i) for i in (2, 3)
        )
        user["CharacterIdCounter"] = 3
        user["SelectedPresetId"]["SingleRaid"] = 0
        self.save_profile(p)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO party_preset_state VALUES(1,?)",
                (json.dumps({"Cas": 0, "Presets": []}),),
            )
        for i in range(3):
            self.call(
                {
                    "PartyPreset": dict(
                        Id=800 + i, Order=999, Name=f"Team {i}", Characters=[{"Id": i + 1}]
                    ),
                    "SetSelected": False,
                },
                "/preset/set-presets",
                4 + i,
            )
        self.select(0)
        self.end = {"ElapsedMilliseconds": 50000, "Damages": [1000], "Abandoned": False}

    def select(self, index):
        return self.call({"PresetId": 800 + index}, "/preset/set-selected-preset", 10 + index)

    def test_three_step_personal_best_rules_payouts_and_reconnect(self):
        self.assertEqual(self.call(None, scored.CHALLENGE, 20)["UserSingleRaid"]["ScoreRecord"], 0)
        self.call({"Step": 1, "BossId": 11, "Rules": [7]}, scored.RULES, 21)
        with self.assertRaises(PacketError):
            self.call({"ChallengeId": 202}, scored.START, 22)
        for i in range(3):
            if i:
                with self.assertRaises(PacketError):
                    self.call({"ChallengeId": 201 + i}, scored.START, 30 + i)
                self.select(i)
            self.call({"ChallengeId": 201 + i}, scored.START, 30 + i)
            response = self.call(self.end, scored.END, 40 + i)
            self.assertEqual(response["Result"]["Score"], 605 if i == 0 else 550)
        result = response["UserSingleRaid"]
        self.assertTrue(result["Concluded"])
        self.assertEqual(result["ScoreRecord"], 1705)
        self.assertEqual(
            [x["PlayedCharacters"] for x in result["StepStatusRecord"]], [[1], [2], [3]]
        )
        ranking = self.call(None, single_raid.RANKINGS)["Rankings"][0]
        self.assertEqual((ranking["Ranking"], ranking["Value"]), (1, 1705))
        self.assertEqual(ranking["SingleRaidStepStatus"][0]["Rules"], [7])
        self.assertEqual(self.call(None, scored.CONCLUDE, 50)["UserSingleRaid"], result)
        self.open_session(reconnect=True)
        self.assertEqual(self.call(self.end, scored.END, 40)["UserSingleRaid"], result)
        before = self.asset(self.store.account.profile(), 70001)["Amount"]
        self.clock.return_value = single_raid.date("2021-01-11 0:00:00")
        with self.assertRaises(PacketError):
            self.call(None, scored.CHALLENGE, 70)
        claim = self.call({"Steps": [2, 1]}, scored.CLAIM, 70)
        self.assertEqual(claim["UserSingleRaid"]["RewardClaimedList"], [1, 2])
        self.assertEqual(self.asset(claim, 70001)["Amount"], before + 30)
        for sequence in (70, 71):
            self.assertEqual(
                self.asset(self.call({"Steps": [2, 1]}, scored.CLAIM, sequence), 70001)["Amount"],
                before + 30,
            )
        self.clock.return_value = single_raid.date("2021-01-13 0:00:00")
        self.assertEqual(
            self.call({"IsPartial": False}, single_raid.ENTRY)["UserSingleRaid"]["SeasonId"], -1
        )
        with self.assertRaises(PacketError):
            self.call({"Steps": [1]}, scored.CLAIM, 72)

    def test_early_conclusion_abandonment_and_unearned_payout(self):
        self.call(None, scored.CHALLENGE, 28)
        for changes in (
            dict(Rules=[8]),
            dict(Step=2),
            dict(BossId=13),
            dict(Rules=[7, 7]),
            dict(Rules=[7, 9]),
        ):
            body = dict(dict(Rules=[], Step=1, BossId=11), **changes)
            with self.assertRaises(PacketError):
                self.call(body, scored.RULES, 29)
        self.call({"ChallengeId": 201}, scored.START, 30)
        for route, body in (
            (scored.CONCLUDE, {}),
            (scored.RULES, dict(Step=1, BossId=11, Rules=[])),
            (scored.END, dict(self.end, Damages=[-1])),
        ):
            with self.assertRaises(PacketError):
                self.call(body, route, 31)
        abandoned = self.call(dict(self.end, Abandoned=True), scored.END, 32)
        self.assertFalse(abandoned["Result"]["IsValid"])
        self.assertIsNone(abandoned["UserSingleRaid"]["StepStatus"][0]["Score"])
        self.call({"ChallengeId": 201}, scored.START, 33)
        self.call(self.end, scored.END, 34)
        ended = self.call(None, scored.CONCLUDE, 35)["UserSingleRaid"]
        self.assertEqual(ended["ScoreRecord"], 550)
        for steps in ([1, 2], [1, 1], [True], [], [4]):
            with self.assertRaises(PacketError):
                self.call({"Steps": steps}, scored.CLAIM, 38)
        self.assertFalse(self.store.account.profile()["UserSingleRaid"]["RewardClaimedList"])
        self.call(None, scored.CHALLENGE, 39)
        saved = self.call(None, scored.CONCLUDE, 41)["UserSingleRaid"]
        self.assertEqual(saved["StepStatusRecord"], ended["StepStatusRecord"])
        self.assertEqual(saved["ScoreRecord"], 550)

    def test_ten_preset_slots_select_reorder_delete_and_new_guest(self):
        with self.assertRaises(PacketError):
            self.call({"PresetId": 810}, "/preset/set-selected-preset", 91)
        self.call({"PresetType": 8, "Order": [2, 1, 0] + [0] * 7}, "/preset/reorder-preset", 92)
        self.call({"PresetId": 800}, "/preset/delete-preset", 93)
        p = self.store.account.profile()
        self.assertEqual(p["User"]["SelectedPresetId"]["SingleRaid"], 0)
        with self.db:
            self.db.execute("DELETE FROM imported_account")
            self.db.execute("DELETE FROM party_preset_state")
            self.db.execute(
                "INSERT OR REPLACE INTO prologue_selection(id,name,info) VALUES(1,'Knight','{}')"
            )
        self.call(
            {
                "PartyPreset": dict(Id=809, Name="Fresh", Order=999, Characters=[{"Id": 1}]),
                "SetSelected": True,
            },
            "/preset/set-presets",
            94,
        )
        self.call(None, scored.CHALLENGE, 95)
        self.assertEqual(
            self.call(None, "/preset/get-presets")["UserPartyPreset2"]["Presets"][0]["Id"], 809
        )
        self.call({"ChallengeId": 201}, scored.START, 96)
        self.assertEqual(
            self.call(self.end, scored.END, 97)["UserSingleRaid"]["StepStatus"][0]["Score"], 550
        )

    def test_native_lobby_cleanup_and_season_expiry(self):
        body = {"Damages": None, "Abandoned": True, "ElapsedMilliseconds": 0}
        self.call(None, scored.CHALLENGE, 20)
        self.call({"ChallengeId": 201}, scored.START, 21)
        self.assertFalse(self.call(body, scored.END, 22)["Result"]["IsValid"])
        self.assertFalse(self.call(body, scored.END, 23)["Result"]["IsValid"])
        self.call({"ChallengeId": 201}, scored.START, 24)
        self.clock.return_value = single_raid.date("2021-01-11 0:00:00")
        result = self.call(self.end, scored.END, 25)
        self.assertFalse(result["Result"]["IsValid"])
        self.assertIsNone(result["UserSingleRaid"]["StepStatus"][0]["Score"])
        self.clock.return_value = single_raid.date("2021-01-13 0:00:00")
        self.assertEqual(self.call(body, scored.END, 26)["UserSingleRaid"]["SeasonId"], -1)
