# SPDX-License-Identifier: Apache-2.0
"""Solo Raid season selection, offline ranked challenges and unranked practice."""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.modes import single_raid_challenge as scored
from guardian_tales.modes.guild.guild_raid import party_damage_total
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import integer

ENTRY = "/single-raid/enter"
RANKINGS = "/single-raid/get-rankings"
START = "/single-raid/start-practice"
END = "/single-raid/end-practice"
MUTATIONS = scored.ROUTES
ROUTES = (ENTRY, RANKINGS, START, END, *MUTATIONS)


@dataclass(frozen=True)
class Season:
    id: int
    start: datetime
    end: datetime
    reward_until: datetime
    rewards: dict
    trial_groups: dict


def current_time():
    return datetime.now(timezone.utc)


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
            trial_groups = {
                i: r["SpriteName"] for i, r in rules.items() if r.get("RuleStep", 0) > 0
            }
            bans = {r["BossId"]: r["RuleBanIds"] for r in table["RuleBanList"]}
            enabled = {}
            for season in table["Seasons"]:
                period = periods[season["SeasonId"]]
                start = period["From"].get("KakaoGlobal")
                end = period["To"].get("KakaoGlobal")
                if start and end:
                    until = (period.get("RewardUntil") or {}).get("KakaoGlobal") or end
                    rewards = {
                        row["Step"]: row
                        for row in table.get("Rewards", [])
                        if row["RewardGroupId"] == season.get("RewardGroupId")
                    }
                    seasons.append(
                        Season(
                            season["Id"], date(start), date(end), date(until), rewards, trial_groups
                        )
                    )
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


def handle(account, route, body, operation_id=None):
    if account.needs_prologue():
        raise ValueError("Complete the prologue before opening Single Raid")
    if route == RANKINGS:
        if body not in (None, {}):
            raise ValueError("Single Raid rankings accept no parameters")
        if not (account.profile().get("UserSingleRaid") or {}).get("ScoreRecord"):
            return {"Rankings": [], "MyRank": None}
    seasons, challenges = catalog(account.references.read_bytes("static_data_get.bin"))
    now = current_time()
    season = max(
        (s for s in seasons if s.start <= now <= s.reward_until),
        key=lambda s: s.start,
        default=None,
    )
    if route in MUTATIONS:
        return scored.handle(account, route, body, operation_id, season, challenges, now, score)
    if route == RANKINGS:
        return scored.rankings(account.profile(), season, challenges)
    if route == ENTRY:
        if (
            not isinstance(body, dict)
            or set(body) != {"IsPartial"}
            or type(body["IsPartial"]) is not bool
        ):
            raise ValueError("Single Raid entry requires Boolean IsPartial")
        return {"IsPartial": False, "UserSingleRaid": scored.state(account.profile(), season)}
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
    return {"Result": score(match, body["ElapsedMilliseconds"], body["Rules"], body["Damages"])}


def score(match, elapsed, rules, damages):
    spec, seconds, allowed = match
    if (
        not integer(elapsed)
        or not isinstance(rules, list)
        or any(not integer(r, minimum=1) or r not in allowed for r in rules)
        or len(set(rules)) != len(rules)
    ):
        raise ValueError("Invalid Single Raid elapsed time or rules")
    damage = min(spec["BossHp"], party_damage_total(damages))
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
        "Killed": killed,
        "Damage": damage,
        "Bonus": kill_bonus,
        "StageScore": stage_score,
        "TimeScore": time_score,
        "Score": total,
        "IsValid": True,
    }
