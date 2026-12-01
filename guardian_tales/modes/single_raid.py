# SPDX-License-Identifier: Apache-2.0
"""Single Raid season information and unranked practice for the 3.57 Global catalog."""

import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.modes.guild.guild_raid import party_damage_total
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import integer

ENTRY = "/single-raid/enter"
RANKINGS = "/single-raid/get-rankings"
START = "/single-raid/start-practice"
END = "/single-raid/end-practice"
ROUTES = (ENTRY, RANKINGS, START, END)


def date(stamp):
    if " " in stamp:
        value = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    else:
        value = datetime.fromisoformat(stamp)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@lru_cache(maxsize=1)
def catalog(body):
    tables = source_tables(body)
    try:
        periods = {r["Id"]: r for r in json.loads(tables["seasondate"][1])["EventPeriod"]}
        stages = {r["Id"]: r for r in json.loads(tables["stages"][1])}
        seasons, challenges = [], {}
        for key in ("singleraid", "singleraidevent"):
            table = json.loads(tables[key][1])
            rules = {r["Id"]: r for r in table["Rules"]}
            bans = {r["BossId"]: r["RuleBanIds"] for r in table["RuleBanList"]}
            enabled = {}
            for season in table["Seasons"]:
                period = periods[season["SeasonId"]]
                start = period["From"].get("KakaoGlobal")
                end = period["To"].get("KakaoGlobal")
                if start and end:
                    seasons.append((date(start), date(end), season["Id"]))
                    enabled[season["Id"]] = season["RuleId"]
            for spec in table["Challenge"]:
                if spec["Season"] in enabled:
                    allowed = {
                        i: rules[i]["BonusScoreRate"]
                        for i in enabled[spec["Season"]]
                        if i not in bans.get(spec["BossId"], [])
                    }
                    challenges[spec["Id"]] = (spec, stages[spec["StageId"]]["TimeLimit"], allowed)
    except (KeyError, TypeError) as exc:
        raise ValueError("Missing Single Raid challenges, rules or dates for Global") from exc
    return seasons, challenges


def handle(account, route, body):
    if account.needs_prologue():
        raise ValueError("Complete the prologue before opening Single Raid")
    if route == RANKINGS:
        if body not in (None, {}):
            raise ValueError("Single Raid rankings accept no parameters")
        return {"Rankings": [], "MyRank": None}
    seasons, challenges = catalog(account.references.read_bytes("static_data_get.bin"))
    if route == ENTRY:
        if (
            not isinstance(body, dict)
            or set(body) != {"IsPartial"}
            or type(body["IsPartial"]) is not bool
        ):
            raise ValueError("Single Raid entry requires Boolean IsPartial")
        now = datetime.now(timezone.utc)
        current = max((period for period in seasons if period[0] <= now <= period[1]), default=None)
        active_id = current[2] if current else -1
        saved = account.profile().get("UserSingleRaid")
        if not isinstance(saved, dict) or saved.get("SeasonId") != active_id:
            saved = dict(
                SeasonId=active_id,
                DivisionId=0,
                ScoreRecord=0,
                RewardClaimedList=[],
                Concluded=False,
                StepStatus=[],
                StepStatusRecord=[],
            )
        return {"IsPartial": False, "UserSingleRaid": saved}
    fields = (
        {"ChallengeId"}
        if route == START
        else {"ChallengeId", "Rules", "Damages", "ElapsedMilliseconds"}
    )
    if (
        not isinstance(body, dict)
        or set(body) != fields
        or not integer(body["ChallengeId"], minimum=1)
    ):
        raise ValueError("Invalid Single Raid practice request")
    match = challenges.get(body["ChallengeId"])
    if not match:
        raise ValueError("Choose a preserved Global Single Raid challenge")
    if route == START:
        return {}
    spec, seconds, allowed = match
    elapsed, rules = body["ElapsedMilliseconds"], body["Rules"]
    if (
        not integer(elapsed)
        or not isinstance(rules, list)
        or any(not integer(r, minimum=1) or r not in allowed for r in rules)
        or len(set(rules)) != len(rules)
    ):
        raise ValueError("Invalid Single Raid elapsed time or rules")
    damage = min(spec["BossHp"], party_damage_total(body["Damages"]))
    killed = damage == spec["BossHp"]
    stage_score = spec["BaseScore"] * damage // spec["BossHp"]
    time_score = (
        spec["TimeScore"] * max(0, seconds * 1000 - elapsed) // (seconds * 1000) if killed else 0
    )
    kill_bonus = spec["KillBonusScore"] if killed else 0
    total = int(
        (stage_score + time_score + kill_bonus)
        * spec.get("BonusFactor", 1)
        * (100 + sum(allowed[r] for r in rules))
        / 100
    )
    return {
        "Result": {
            "Killed": killed,
            "Damage": damage,
            "Bonus": kill_bonus,
            "StageScore": stage_score,
            "TimeScore": time_score,
            "Score": total,
            "IsValid": True,
        }
    }
