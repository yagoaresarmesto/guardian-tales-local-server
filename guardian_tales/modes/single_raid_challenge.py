# SPDX-License-Identifier: Apache-2.0
"""Persist Boss Rush's three-step seasonal challenges and personal reward thresholds."""

from copy import deepcopy

from guardian_tales.campaigns.story_quests import grant, save_profile
from guardian_tales.modes import solo_dungeons
from guardian_tales.settlement.village import MAX_REVISION, integer
from guardian_tales.teams.presets import owned_party_preset

CHALLENGE = "/single-raid/challenge"
RULES = "/single-raid/set-rules"
START = "/single-raid/start-stage"
END = "/single-raid/end-stage"
CONCLUDE = "/single-raid/conclude"
CLAIM = "/single-raid/claim-rewards"
ROUTES = (CHALLENGE, RULES, START, END, CONCLUDE, CLAIM)
MODE = "single-raid"


def state(profile, season):
    ident = season.id if season else -1
    saved = profile.get("UserSingleRaid")
    if isinstance(saved, dict) and saved.get("SeasonId") == ident:
        return saved
    return dict(
        SeasonId=ident,
        DivisionId=0,
        ScoreRecord=0,
        RewardClaimedList=[],
        Concluded=False,
        StepStatus=[],
        StepStatusRecord=[],
    )


def rankings(profile, season, challenges):
    saved = state(profile, season)
    if not saved["ScoreRecord"]:
        return {"Rankings": [], "MyRank": None}
    user = profile["User"]
    specs = {c["Id"]: c["CharacterId"] for c in user["Characters"]}
    steps = []
    for step in saved["StepStatusRecord"]:
        match = challenges.get(step["ChallengeId"])
        if match and step["Score"] is not None:
            boss = str(match[0]["BossId"])
            steps.append(
                dict(
                    Id=step["Id"],
                    ChallengeId=step["ChallengeId"],
                    Score=step["Score"],
                    PlayedCharactersSpecIds=[
                        specs[i] for i in step["PlayedCharacters"] if i in specs
                    ],
                    Rules=step["Rules"].get(boss, []),
                )
            )
    member = profile.get("GuildMember") or {}
    record = dict(
        UserId=user["Id"],
        UserName=user["Name"],
        GuildName="Local guild" if member.get("GuildId") else "",
        Avatar=member.get("Avatar"),
        Ranking=1,
        Value=saved["ScoreRecord"],
        GuardianExperience=user.get("GuardianExperience", 0),
        GuardianMasteryLevel=user.get("GuardianMasteryLevel", 0),
        SingleRaidStepStatus=steps,
    )
    return {"Rankings": [record], "MyRank": 1}


def new_steps(previous, season, challenges):
    steps = [
        dict(Id=i, ChallengeId=0, PlayedCharacters=[], Rules={}, Score=None) for i in (1, 2, 3)
    ]
    previous_rules = {s["Id"]: s.get("Rules", {}) for s in previous}
    for spec, _, allowed in challenges.values():
        if spec["Season"] == season.id:
            i, boss = spec["ChallengeStep"], str(spec["BossId"])
            if boss in previous_rules.get(i, {}):
                steps[i - 1]["Rules"][boss] = [r for r in previous_rules[i][boss] if r in allowed]
    return steps


def open_step(saved, number):
    steps = saved["StepStatus"]
    if (
        saved["Concluded"]
        or not integer(number, 3, 1)
        or len(steps) != 3
        or steps[number - 1].get("Score") is not None
        or any(s.get("Score") is None for s in steps[: number - 1])
    ):
        raise ValueError("Start a challenge and complete the preceding Boss Rush steps first")
    return steps[number - 1]


def conclude(saved):
    total = sum(s["Score"] or 0 for s in saved["StepStatus"])
    if not integer(total):
        raise ValueError("Invalid Boss Rush total score")
    if total > saved["ScoreRecord"]:
        saved["ScoreRecord"] = total
        saved["StepStatusRecord"] = deepcopy(saved["StepStatus"])
    saved["Concluded"] = True


def pay(account, profile, saved, season, body):
    steps = body.get("Steps")
    if (
        set(body) != {"Steps"}
        or not isinstance(steps, list)
        or not steps
        or any(not integer(s, minimum=1) or s not in season.rewards for s in steps)
        or len(set(steps)) != len(steps)
    ):
        raise ValueError("Select distinct Boss Rush reward steps from the current season")
    if any(saved["ScoreRecord"] < season.rewards[s]["Score"] for s in steps):
        raise ValueError("Reach every selected Boss Rush reward threshold before claiming")
    pending = sorted(set(steps) - set(saved["RewardClaimedList"]))
    items = [
        dict(ItemId=item.get("ItemId", item.get("itemid")), Amount=item["Amount"])
        for tier in pending
        for item in season.rewards[tier]["Rewards"]
    ]
    if items and not integer(profile["User"].get("Cas"), MAX_REVISION - 1):
        raise ValueError("Invalid account revision for a Boss Rush reward claim")
    added = grant(account, profile, items)["AddedItems"] if items else []
    saved["RewardClaimedList"] = sorted(set(saved["RewardClaimedList"]) | set(pending))
    return {"User": True, "AddedItems": added}


def set_rules(step, body, season, challenges):
    boss, rules = body.get("BossId"), body.get("Rules")
    if set(body) != {"Step", "BossId", "Rules"} or not integer(boss, minimum=1):
        raise ValueError("Select a Boss Rush step, boss and rules")
    match = next(
        (
            m
            for m in challenges.values()
            if m[0]["Season"] == season.id
            and m[0]["ChallengeStep"] == step["Id"]
            and m[0]["BossId"] == boss
        ),
        None,
    )
    if (
        not match
        or not isinstance(rules, list)
        or any(not integer(i, minimum=1) or i not in match[2] for i in rules)
        or len(set(rules)) != len(rules)
    ):
        raise ValueError("Choose distinct authored rules allowed for this Boss Rush opponent")
    tiers = [season.trial_groups[i] for i in rules if i in season.trial_groups]
    if len(set(tiers)) != len(tiers):
        raise ValueError("Select one difficulty for each Boss Rush trial")
    step["Rules"][str(boss)] = rules


def start_battle(account, profile, saved, season, challenges, body, active):
    if set(body) != {"ChallengeId"} or not integer(body["ChallengeId"], minimum=1):
        raise ValueError("Choose a Boss Rush challenge ID")
    challenge = body["ChallengeId"]
    match = challenges.get(challenge)
    if not match or match[0]["Season"] != season.id:
        raise ValueError("This Boss Rush stage belongs to another season")
    step = open_step(saved, match[0]["ChallengeStep"])
    if active:
        if active["challenge"] == challenge:
            return
        raise ValueError("Finish or abandon the active Boss Rush stage first")
    selected = profile["User"].get("SelectedPresetId", {}).get("SingleRaid")
    if not integer(selected, 809, 800):
        raise ValueError("Select one of your ten Boss Rush party presets first")
    party = owned_party_preset(account.db, profile, selected)
    heroes = [c["Id"] for c in party["Characters"]]
    used = {c for s in saved["StepStatus"] for c in s["PlayedCharacters"]}
    if used.intersection(heroes):
        raise ValueError("A hero already used in this challenge cannot fight a second step")
    run = dict(
        challenge=challenge, heroes=heroes, rules=step["Rules"].get(str(match[0]["BossId"]), [])
    )
    solo_dungeons.save_run(account.db, MODE, season.id, run)


def action(account, profile, route, body, args):
    season, challenges, now, score = args
    lobby_exit = (
        route == END
        and body == {"Damages": None, "Abandoned": True, "ElapsedMilliseconds": 0}
        and body.get("Abandoned") is True
        and type(body.get("ElapsedMilliseconds")) is int
    )
    if (
        season is None
        and not lobby_exit
        or season
        and now > season.end
        and route not in (END, CLAIM)
    ):
        raise ValueError("No Global Boss Rush season is accepting this action")
    previous = profile.get("UserSingleRaid") or {}
    saved = state(profile, season)
    active = solo_dungeons.active(account.db, MODE, season.id) if season else None
    if lobby_exit and not active:
        return {
            "PrevScoreRecord": saved["ScoreRecord"],
            "Result": dict(
                IsValid=False, Killed=False, Damage=0, Bonus=0, StageScore=0, TimeScore=0, Score=0
            ),
        }
    profile["UserSingleRaid"] = saved
    result = {}
    if route in (CHALLENGE, CONCLUDE) and body:
        raise ValueError("This Boss Rush action accepts no parameters")
    if route == CHALLENGE:
        if not saved["StepStatus"] or saved["Concluded"]:
            steps = new_steps(previous.get("StepStatus", []), season, challenges)
            saved.update(Concluded=False, StepStatus=steps)
    elif route == CLAIM:
        result = pay(account, profile, saved, season, body)
    elif route == RULES:
        if active:
            raise ValueError("Boss Rush rules are fixed while the stage is running")
        set_rules(open_step(saved, body.get("Step")), body, season, challenges)
    elif route == START:
        start_battle(account, profile, saved, season, challenges, body, active)
        result["PrevScoreRecord"] = saved["ScoreRecord"]
    elif route == END:
        if (
            not active
            or set(body) != {"Damages", "ElapsedMilliseconds", "Abandoned"}
            or type(body["Abandoned"]) is not bool
        ):
            raise ValueError("Finish the active Boss Rush stage with its damage and elapsed time")
        match = challenges[active["challenge"]]
        step = open_step(saved, match[0]["ChallengeStep"])
        damages = [] if lobby_exit else body["Damages"]
        total = score(match, body["ElapsedMilliseconds"], active["rules"], damages)
        result.update(Result=total, PrevScoreRecord=saved["ScoreRecord"])
        if body["Abandoned"] or now > season.end:
            total.update(IsValid=False, Score=0)
        else:
            step.update(
                ChallengeId=active["challenge"],
                PlayedCharacters=active["heroes"],
                Score=total["Score"],
            )
            if step["Id"] == 3:
                conclude(saved)
        account.db.execute("DELETE FROM solo_dungeon_active WHERE mode=?", (MODE,))
    elif route == CONCLUDE:
        if active or not saved["StepStatus"]:
            raise ValueError("Finish the active battle before concluding the Boss Rush challenge")
        result["PrevScoreRecord"] = saved["ScoreRecord"]
        if not saved["Concluded"]:
            conclude(saved)
    save_profile(account, profile)
    return result


def handle(account, route, body, operation_id, season, challenges, now, score):
    if body is None and route in (CHALLENGE, CONCLUDE):
        body = {}
    if not isinstance(body, dict):
        raise ValueError("Invalid Boss Rush request")
    result = solo_dungeons.transact(
        account, route, body, operation_id, action, (season, challenges, now, score)
    )
    result["UserSingleRaid"] = state(account.profile(), season)
    return result
