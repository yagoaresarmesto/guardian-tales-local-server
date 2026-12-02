# SPDX-License-Identifier: Apache-2.0
"""Speed Quiz boards, answers and milestone rewards for the installed Global calendar."""

import random
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import solo_dungeons as dungeons
from guardian_tales.rewards.live_event_rewards import definitions
from guardian_tales.rewards.live_points import grant_event_rewards
from guardian_tales.settlement.village import MAX_REVISION, integer

SETUP = "/live-event/set-up-quiz-board"
ANSWER = "/live-event/quiz-answer"
CLAIM = "/live-event/claim-quiz-rewards"
FIELDS = {
    SETUP: {"EventId"},
    ANSWER: {"EventId", "quizSetId", "answerId"},
    CLAIM: {"EventId", "QuizEventRewardType"},
}
ROUTES = tuple(FIELDS)
KINDS = {1: "Daily", 2: "Season"}
RNG = random.SystemRandom()
PLAY_COUNTER = 15


def now_utc():
    return datetime.now(timezone.utc)


def next_reset(now):
    return (
        (now.astimezone(timezone.utc) + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .isoformat()
    )


def points(deadline):
    return {"Points": 0, "ClaimedRewardStep": 0, "NextResetTime": deadline}


def deadline(stamp):
    if not isinstance(stamp, str):
        raise ValueError("Invalid daily Speed Quiz deadline")
    value = datetime.fromisoformat(stamp)
    if value.tzinfo is None:
        raise ValueError("Missing Speed Quiz deadline offset")
    return value


def update_day(state, now):
    reset = next_reset(now)
    counter = state.get("DailyPlayCount")
    daily = state.get("DailyPoints")
    if not isinstance(counter, dict) or not isinstance(daily, dict):
        raise ValueError("Missing Speed Quiz daily state")
    if now >= deadline(counter.get("NextDailyReset")):
        counter.update(PlayCount=0, RefillCount=0, NextDailyReset=reset)
    if now >= deadline(daily.get("NextResetTime")):
        daily.update(points(reset))


def eligible_rows(account, profile, windows, now):
    if account.needs_prologue():
        return []
    events = profile["UserEvent"].get("QuizEvents", {})
    result = []
    for event, (start, end, _) in windows.items():
        if start <= now <= end:
            row = events.get(str(event))
            if row is None:
                result.append(event)
            else:
                refreshed = deepcopy(row)
                update_day(refreshed, now)
                if refreshed != row:
                    result.append(event)
    return result


def save_events(account, profile):
    events = profile["UserEvent"]
    if events.get("UserId") != profile["User"]["Id"] or not integer(
        events.get("Cas"), MAX_REVISION - 1
    ):
        raise ValueError("Invalid Speed Quiz event resource")
    events["Cas"] += 1
    save_profile(account, profile)


def enroll(account, profile, now):
    data = definitions(account)
    if not data:
        return profile
    windows = data["quiz_play"]
    if not eligible_rows(account, profile, windows, now):
        return profile
    with account.db:
        account.db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        eligible = eligible_rows(account, profile, windows, now)
        for event in eligible:
            rows = profile["UserEvent"].setdefault("QuizEvents", {})
            if str(event) in rows:
                update_day(rows[str(event)], now)
            else:
                reset = next_reset(now)
                rows[str(event)] = {
                    "Id": event,
                    "DailyPoints": points(reset),
                    "SeasonPoints": points(data["quiz_claim"][event][1].isoformat()),
                    "DailyPlayCount": dict(
                        Type=PLAY_COUNTER,
                        PlayCount=0,
                        RefillCount=0,
                        NextCharge=None,
                        NextDailyReset=reset,
                        PlayLimitUpgradeExpireTime=None,
                    ),
                }
        if eligible:
            save_events(account, profile)
    return profile


def play(account, route, body, state, spec, questions, limits):
    event = spec["Id"]
    mode = "speed-quiz-" + str(event)
    counter = state["DailyPlayCount"]
    if route == SETUP:
        limit = limits.get(counter.get("Type"))
        if not integer(limit, minimum=1) or not integer(counter.get("PlayCount"), limit - 1):
            raise ValueError("No Speed Quiz attempts remaining today")
        pool = spec["QuizSetId"]
        if (
            len(set(pool)) != len(pool)
            or not set(pool) <= questions.keys()
            or not integer(spec["QuizNumber"], len(pool), 1)
        ):
            raise ValueError("Incomplete Speed Quiz question bank")
        counter["PlayCount"] += 1
        board = {
            "QuizSetIds": RNG.sample(pool, spec["QuizNumber"]),
            "CompletedQuizCount": 0,
            "NowPoints": 0,
        }
        run = {"board": board, "reset": counter["NextDailyReset"]}
    else:
        run = dungeons.active(account.db, mode, event)
        if not run or run["reset"] != counter["NextDailyReset"]:
            raise ValueError("Start a Speed Quiz board for this day")
        board = run["board"]
        index = board["CompletedQuizCount"]
        if index >= len(board["QuizSetIds"]) or board["QuizSetIds"][index] != body["quizSetId"]:
            raise ValueError("Answer the current Speed Quiz question")
        question = questions[body["quizSetId"]]
        answer = body["answerId"]
        if answer and answer not in question["AnswerIds"]:
            raise ValueError("Unknown choice for this Speed Quiz question")
        board["CompletedQuizCount"] += 1
        if answer == question["CorrectAnswerId"]:
            special = board["CompletedQuizCount"] % spec["QuizSpecialScoreNumber"] == 0
            board["NowPoints"] += spec["QuizSpecialScore"] if special else spec["QuizBasicScore"]
        if board["CompletedQuizCount"] == len(board["QuizSetIds"]):
            daily, season = state["DailyPoints"], state["SeasonPoints"]
            total = season["Points"] + board["NowPoints"]
            if not integer(total):
                raise ValueError("Speed Quiz season points exceed their range")
            daily["Points"] = max(daily["Points"], board["NowPoints"])
            season["Points"] = total
    dungeons.save_run(account.db, mode, event, run)
    return {"QuizBoard": board, "UserEvent": True}


def action(account, profile, route, body, args):
    data, now = args
    event = body["EventId"]
    kind = KINDS.get(body.get("QuizEventRewardType"))
    window = data["quiz_claim" if kind == "Season" else "quiz_play"].get(event)
    if not window or not window[0] <= now <= window[1]:
        raise ValueError("Speed Quiz is outside its scheduled period")
    events = profile["UserEvent"]
    state = events.get("QuizEvents", {}).get(str(event))
    if (
        not isinstance(state, dict)
        or state.get("Id") != event
        or events.get("UserId") != profile["User"]["Id"]
    ):
        raise ValueError("Enter this Speed Quiz event first")
    before = deepcopy(state)
    if now <= data["quiz_play"][event][1]:
        update_day(state, now)
    for key in ("SeasonPoints", "DailyPoints"):
        track = state.get(key)
        if (
            not isinstance(track, dict)
            or not integer(track.get("Points"))
            or not integer(track.get("ClaimedRewardStep"))
        ):
            raise ValueError("Invalid saved Speed Quiz points")
    if route == CLAIM:
        track = state[kind + "Points"]
        steps = data["quiz_rewards"].get((event, kind), [])
        if not steps:
            raise ValueError("Missing Speed Quiz reward definitions")
        earned = [
            r
            for r in steps
            if r["Step"] > track["ClaimedRewardStep"] and r["Points"] <= track["Points"]
        ]
        prizes = [prize for r in earned for prize in r["Rewards"]]
        result = grant_event_rewards(account, profile, data, prizes)
        if earned:
            track["ClaimedRewardStep"] = earned[-1]["Step"]
    else:
        result = play(
            account, route, body, state, window[2], data["quiz_questions"], data["play_limits"]
        )
    if state != before:
        save_events(account, profile)
    return result


def handle(account, route, body, operation_id):
    if (
        account.needs_prologue()
        or route not in FIELDS
        or not isinstance(body, dict)
        or set(body) != FIELDS[route]
        or not all(
            integer(value, minimum=0 if key == "answerId" else 1) for key, value in body.items()
        )
        or route == CLAIM
        and body["QuizEventRewardType"] not in KINDS
    ):
        raise ValueError("Invalid Speed Quiz request")
    data = definitions(account)
    if not data:
        raise ValueError("Speed Quiz requires its stock event catalog")
    return dungeons.transact(account, route, body, operation_id, action, (data, now_utc()))
