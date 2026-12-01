# SPDX-License-Identifier: Apache-2.0
"""Spend Guardian Points at the base camp and claim earned Guardian Level milestones."""

import json
from bisect import bisect_right
from functools import lru_cache

from guardian_tales.campaigns.story_interactions import spend
from guardian_tales.campaigns.story_quests import grant, save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables

UP = "/user/guardian-level-up"
CLAIM = "/user/claim-guardian-level-rewards"
ROUTES = (UP, CLAIM)


@lru_cache(maxsize=1)
def catalog(body):
    tables = source_tables(body)
    rules = json.loads(tables["guardianlevel"][1])
    levels = sorted(rules["GuardianLevel"], key=lambda row: row["Level"])
    return (
        levels,
        rules["Constants"]["GuardianPointItemId"],
        {r["Id"]: r for r in json.loads(tables["heroes"][1])},
        {r["Id"]: r for r in json.loads(tables["items"][1])},
    )


def qualifies(row, profile, heroes, weapons):
    stage = row.get("ClearedStageId")
    if stage and not profile["UserProgress"]["StageStates"].get(str(stage), 0) & 4:
        return False
    unique = [
        (hero, heroes[hero["CharacterId"]])
        for hero in profile["User"]["Characters"]
        if heroes.get(hero["CharacterId"], {}).get("SummonCategory") == "Unique"
    ]
    exclusive = {}
    for weapon in profile["User"]["ItemWeapons"]:
        ident = weapon["ItemId"]
        spec = weapons.get(ident, {})
        if spec.get("ExclusiveCharacterId") and spec.get("OriginRarity") == 4:
            exclusive[ident] = max(exclusive.get(ident, 0), weapon["LimitBreaks"])
    for requirements, counts in (
        ("UniqueHeroCounts", [r["LimitBreaks"] for r, _ in unique]),
        ("UniqueHeroEvolveCounts", [s["Rank"] for _, s in unique]),
        ("EpicExclWeaponCounts", exclusive.values()),
    ):
        for tier, need in enumerate(row.get(requirements, ())):
            if need and sum(value >= tier for value in counts) < need:
                return False
    return True


def current_index(levels, experience):
    return min(bisect_right([r["TotalExp"] for r in levels], experience), len(levels) - 1)


def advance(profile, levels, point, heroes, weapons):
    user = profile["User"]
    experience = user["GuardianExperience"]
    index = current_index(levels, experience)
    if index == len(levels) - 1:
        return False
    row = levels[index]
    if not qualifies(row, profile, heroes, weapons):
        raise ValueError("Guardian Level requirements have not been met")
    cost = row["TotalExp"] - experience
    spend(user, (point,), cost)
    user["GuardianExperience"] = row["TotalExp"]
    options = levels[index + 1].get("Options") or []
    user["Options"]["GuardianLevel"] = [
        dict(option, Locked=False, OptionSource=0) for option in options
    ]
    return True


def claim_levels(account, profile, levels):
    user = profile["User"]
    claimed = profile["UserClaimedReward"]
    history = set(claimed["ClaimedRewardsGuardianLevels"])
    index = current_index(levels, user["GuardianExperience"])
    pending = [
        row for row in levels[: index + 1] if row.get("Rewards") and row["Level"] not in history
    ]
    if not pending:
        return [], False
    rewards = [reward for row in pending for reward in row["Rewards"]]
    notices = grant(account, profile, rewards)["AddedItems"]
    claimed["ClaimedRewardsGuardianLevels"] += [r["Level"] for r in pending]
    claimed["Cas"] += 1
    return notices, True


def handle(account, route, body, operation_id):
    if (
        route not in ROUTES
        or body not in (None, {})
        or account.needs_prologue()
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
    ):
        raise ValueError("Guardian progression requires a signed request with no parameters")
    with hero_transaction(account.db):
        account.db.execute(
            "CREATE TABLE IF NOT EXISTS guardian_level_requests (operation TEXT PRIMARY KEY, route TEXT NOT NULL, notices TEXT NOT NULL)"
        )
        saved = account.db.execute(
            "SELECT route,notices FROM guardian_level_requests WHERE operation=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        if saved:
            if saved[0] != route:
                raise ValueError("Guardian Level request identity already used")
            notices = json.loads(saved[1])
        else:
            levels, point, heroes, weapons = catalog(
                account.references.read_bytes("static_data_get.bin")
            )
            if route == UP:
                notices = []
                changed = advance(profile, levels, point, heroes, weapons)
            else:
                notices, changed = claim_levels(account, profile, levels)
            if changed:
                save_profile(account, profile)
            account.db.execute(
                "INSERT INTO guardian_level_requests VALUES(?,?,?)",
                (operation_id, route, json.dumps(notices)),
            )
        user = profile["User"]
        result = {
            "User": {k: user[k] for k in ("Id", "Cas", "GuardianExperience", "Options", "Assets")}
        }
        if route == CLAIM:
            result["User"].update(
                ItemIdCounter=user["ItemIdCounter"], ItemStackables=user["ItemStackables"]
            )
            result.update(UserClaimedReward=profile["UserClaimedReward"], AddedItems=notices)
        return result
