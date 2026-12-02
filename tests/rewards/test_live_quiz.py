# SPDX-License-Identifier: Apache-2.0
"""Signed Speed Quiz board flow, real score rules, daily resets and claim grace."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import live_quiz as quiz
from guardian_tales.rewards.live_events import ROUTE as ENTER
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class SpeedQuizTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 1, 7, 8, tzinfo=timezone.utc)
        self.end = self.now + timedelta(days=2)
        self.sequence = 20
        self.event = {"EventId": 3}
        sets = [
            {"Id": k, "AnswerIds": [10 * k + i for i in range(1, 4)], "CorrectAnswerId": 10 * k + 1}
            for k in range(1, 9)
        ]
        quiz_data = {
            "QuizEvents": [
                dict(
                    Id=3,
                    SeasonId=100,
                    QuizSetId=[s["Id"] for s in sets],
                    QuizNumber=5,
                    QuizSpecialScoreNumber=5,
                    QuizBasicScore=20,
                    QuizSpecialScore=40,
                    Timer=15,
                )
            ],
            "QuizEventSets": sets,
            "QuizEventAnswers": [{"Id": i} for s in sets for i in s["AnswerIds"]],
            "QuizEventRewards": [
                dict(
                    EventId=3,
                    RewardsType=kind,
                    Step=step,
                    Points=points,
                    Rewards=[{"Amount": step, "ItemId": 70001}],
                )
                for kind in ("Daily", "Season")
                for step, points in enumerate((20, 80, 150), 1)
            ],
        }
        tables = {
            "quizevents": quiz_data,
            "counter": {"PlayCounter": [{"Id": 15, "PlayLimit": 3}]},
            "seasondate": {
                "EventPeriod": [
                    {
                        "Id": 100,
                        "From": (self.now - timedelta(days=1)).isoformat(),
                        "To": self.end.isoformat(),
                        "RewardUntil": (self.end + timedelta(days=3)).isoformat(),
                    }
                ]
            },
            "items": [{"Id": 70001, "Type": "goods"}],
        }
        lines = []
        for name, value in tables.items():
            raw = json.dumps(value)
            lines.extend([name, raw, "1", digest(raw.encode())])
        (self.references / "static_data_get.bin").write_bytes(
            compress(("\n".join(lines) + "\n").encode())
        )

    def send(self, route, body=None, sequence=None):
        self.sequence += 1
        with (
            patch.object(quiz, "now_utc", return_value=self.now),
            patch("guardian_tales.rewards.live_events.datetime") as clock,
        ):
            clock.now.return_value = self.now
            return self.call(body, route, sequence or self.sequence)

    def quiz_state(self, result):
        return result["UserEvent"]["QuizEvents"]["3"]

    def start(self):
        self.send(ENTER)
        return self.send(quiz.SETUP, self.event)

    def answer(self, question, choice):
        return self.send(quiz.ANSWER, {**self.event, "quizSetId": question, "answerId": choice})

    def test_partial_score_bonus_timeout_out_of_order_retry_and_persistence(self):
        started = self.start()
        self.assertEqual(self.quiz_state(started)["DailyPlayCount"]["PlayCount"], 1)
        self.assertEqual(
            self.send(quiz.SETUP, self.event, self.sequence)["QuizBoard"], started["QuizBoard"]
        )
        ids = started["QuizBoard"]["QuizSetIds"]
        self.assertEqual(len(set(ids)), 5)
        for question, choice in ((ids[1], 0), (ids[0], 9999), (ids[0], True)):
            with self.assertRaises(PacketError):
                self.answer(question, choice)
        for i, k in enumerate(ids):
            choice = 0 if i == 0 else 10 * k + 2 if i == 1 else 10 * k + 1
            result = self.answer(k, choice)
            self.assertEqual(result["QuizBoard"]["NowPoints"], (0, 0, 20, 40, 80)[i])
            self.assertEqual(result["QuizBoard"]["CompletedQuizCount"], i + 1)
            self.assertEqual(self.quiz_state(result)["SeasonPoints"]["Points"], 80 if i == 4 else 0)
            self.assertEqual(
                self.send(
                    quiz.ANSWER, {**self.event, "quizSetId": k, "answerId": choice}, self.sequence
                )["QuizBoard"],
                result["QuizBoard"],
            )
            if i == 2:
                self.open_session(reconnect=True)
        self.assertEqual(self.quiz_state(result)["DailyPoints"]["Points"], 80)
        with self.assertRaises(PacketError):
            self.answer(ids[-1], 10 * ids[-1] + 1)
        second = self.start()
        for i, k in enumerate(second["QuizBoard"]["QuizSetIds"]):
            result = self.answer(k, 10 * k + 1 if i < 2 else 0)
        self.assertEqual(
            (
                self.quiz_state(result)["DailyPoints"]["Points"],
                self.quiz_state(result)["SeasonPoints"]["Points"],
            ),
            (80, 120),
        )
        claim = {**self.event, "QuizEventRewardType": 1}
        paid = self.send(quiz.CLAIM, claim)
        self.assertEqual([r["Amount"] for r in paid["AddedItems"]], [1, 2])
        self.assertEqual(self.quiz_state(paid)["DailyPoints"]["ClaimedRewardStep"], 2)
        self.assertEqual(
            self.send(quiz.CLAIM, claim, self.sequence)["AddedItems"], paid["AddedItems"]
        )
        self.assertEqual(self.send(quiz.CLAIM, claim)["AddedItems"], [])

    def test_reset_discards_abandoned_score_preserves_season_and_enforces_claim_windows(self):
        self.send(ENTER)
        for _ in range(3):
            run = self.send(quiz.SETUP, self.event)
            q = run["QuizBoard"]["QuizSetIds"][0]
            self.answer(q, 10 * q + 1)
        with self.assertRaises(PacketError):
            self.send(quiz.SETUP, self.event)
        self.now += timedelta(days=1)
        with self.assertRaises(PacketError):
            self.answer(run["QuizBoard"]["QuizSetIds"][1], 0)
        entered = self.quiz_state(self.send(ENTER))
        self.assertEqual(entered["DailyPlayCount"]["PlayCount"], 0)
        self.assertEqual(entered["SeasonPoints"]["Points"], 0)
        run = self.send(quiz.SETUP, self.event)
        for k in run["QuizBoard"]["QuizSetIds"]:
            result = self.answer(k, k * 10 + 1)
        self.assertEqual(self.quiz_state(result)["SeasonPoints"]["Points"], 120)
        self.now = self.end + timedelta(seconds=1)
        for route, body in (
            (quiz.SETUP, self.event),
            (quiz.CLAIM, {**self.event, "QuizEventRewardType": 1}),
        ):
            with self.assertRaises(PacketError):
                self.send(route, body)
        claim = {**self.event, "QuizEventRewardType": 2}
        self.assertEqual(
            self.quiz_state(self.send(quiz.CLAIM, claim))["SeasonPoints"]["ClaimedRewardStep"], 2
        )
        self.now += timedelta(days=4)
        with self.assertRaises(PacketError):
            self.send(quiz.CLAIM, claim)

    def test_inactive_calendar_and_malformed_requests_do_not_enroll_or_spend(self):
        self.now -= timedelta(days=5)
        self.assertFalse(self.send(ENTER)["UserEvent"]["QuizEvents"])
        with self.assertRaises(PacketError):
            self.send(quiz.SETUP, self.event)
        self.now += timedelta(days=5)
        self.send(ENTER)
        before = self.store.account.profile()
        for route, body in (
            (quiz.SETUP, {"EventId": 9}),
            (quiz.SETUP, dict(EventId=3, NowPoints=800)),
            (quiz.CLAIM, {**self.event, "QuizEventRewardType": 0}),
        ):
            with self.assertRaises(PacketError):
                self.send(route, body)
        self.assertEqual(self.store.account.profile(), before)
