# SPDX-License-Identifier: Apache-2.0
"""Handle Guardian Pass mission XP, gem skips and earned level rewards."""

import json
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer
from guardian_tales.summons.summon_payment import spend_gems

from .challenges import grant_reward
from .festival_missions import earned_experience
from .passes import FIRST_PASS_SEASON

MISSIONS = "/guardian-pass/claim-missions"
SKIP = "/guardian-pass/skip-level"
CLAIM = "/guardian-pass/claim-all"
ROUTES = (MISSIONS, SKIP, CLAIM)
TRACKS = ("Free", "Gold", "Platinum")


@lru_cache(maxsize=2)
def catalog(source, season_id):
    tables = source_tables(source)
    if "pass2" not in tables:
        raise ValueError("The installed Guardian Pass catalog is missing")
    try:
        data = json.loads(tables["pass2"][1])
        season = next(r for r in data["Seasons"] if r["Id"] == season_id)
        missions = {
            r["Id"]: (str(r["GroupId"]), r["Value"], r["PassExperience"])
            for r in data["Missions"]
            if r["PassSeasonId"] == season_id
        }
        rewards = {r["Level"]: r for r in data["Rewards"] if r["SeasonId"] == season_id}
        boxes = {
            r["Id"]
            for r in json.loads(tables.get("items", (None, "[]"))[1])
            if r["Type"] == "selectionbox"
        }
        xp = data["Constants"]["ExpPerLevel"]
        price = data["Constants"]["LevelSkipCost"]
        maximum = season.get("MaxLevel", data["Constants"].get("MaxLevel"))
    except (KeyError, StopIteration, TypeError) as error:
        raise ValueError("Guardian Pass season or progression data is missing") from error
    if not all(integer(n, minimum=1) for n in (xp, price, maximum)) or any(
        not integer(n, minimum=1) for triple in missions.values() for n in triple[1:]
    ):
        raise ValueError("Invalid Guardian Pass level or mission values")
    return xp, price, maximum, season.get("InfiniteMode") is True, missions, rewards, boxes


def pass_rewards(account, user, progress, rules):
    xp, _, maximum, infinite, _, rewards, boxes = rules
    earned = progress["Experience"] // xp + 1
    if not infinite:
        earned = min(earned, maximum)
    tier = progress.get("PassType")
    if not integer(tier, maximum=2) or not isinstance(progress.get("Claimed"), dict):
        raise ValueError("Invalid saved Guardian Pass entitlement")
    totals = Counter()
    changed = False
    for track in TRACKS[: tier + 1]:
        current = progress["Claimed"].get(track)
        if not integer(current):
            raise ValueError("Invalid saved Guardian Pass claim history")
        if current >= earned:
            continue
        rows = [(level, 1) for level in range(current + 1, min(earned, maximum) + 1)]
        extra = earned - max(current, maximum)
        if extra > 0:
            rows.append((maximum + 1, extra))
        for level, count in rows:
            row = rewards.get(level)
            if row is None:
                raise ValueError("Missing Guardian Pass rewards for this level")
            for item in row[track + "Rewards"]:
                totals[item["ItemId"]] += item["Amount"] * count
        progress["Claimed"][track] = earned
        changed = True
    added = []
    for ident, qty in totals.items():
        if not integer(qty, minimum=1):
            raise ValueError("Invalid Guardian Pass reward quantity")
        if ident in boxes:
            added.append(
                grant_reward(user, {}, dict(item_id=ident, amount=qty, storage="stackable"))
            )
        else:
            added.extend(grant_item(account, user, ident, qty))
    return changed, added


def perform(account, profile, route, body, rules):
    progress = profile["UserGuardianPass"]
    user = profile["User"]
    xp, price, maximum, _, missions, _, _ = rules
    value = progress.get("Experience")
    if not integer(value) or not integer(progress.get("Cas"), MAX_REVISION):
        raise ValueError("Invalid Guardian Pass experience or revision")
    added = []
    if route == CLAIM:
        changed, added = pass_rewards(account, user, progress, rules)
    elif route == MISSIONS:
        ids = body["missionIds"]
        if (
            not isinstance(ids, list)
            or len(ids) > 512
            or not all(integer(i, minimum=1) for i in ids)
        ):
            raise ValueError("Invalid Guardian Pass mission IDs")
        delta = earned_experience(
            progress.get("Missions"), missions, ids, datetime.now(timezone.utc)
        )
        if not integer(value + delta):
            raise ValueError("Guardian Pass experience overflow")
        progress["Experience"] += delta
        changed = bool(delta)
    else:
        current = value // xp + 1
        target = body["level"]
        if not integer(target, maximum=maximum, minimum=current):
            raise ValueError("Select a Guardian Pass target level within the normal season")
        delta = target - current
        if delta:
            spend_gems(user, delta * price)
            progress["Experience"] += delta * xp
        changed = bool(delta)
    if added or route == SKIP and changed:
        if not integer(user["Cas"], MAX_REVISION - 1):
            raise ValueError("Guardian Pass inventory revision overflow")
        user["Cas"] += 1
    if changed:
        if progress["Cas"] == MAX_REVISION or progress["Experience"] > INT_MAX:
            raise ValueError("Guardian Pass progression overflow")
        progress["Cas"] += 1
        if not progress["SeasonId"]:
            progress["SeasonId"] = FIRST_PASS_SEASON
        save_profile(account, profile)
    return {"AddedItems": added} if route == CLAIM else {}


def handle(account, route, body, operation_id=None):
    if route == CLAIM and not (account.references.directory / "static_data_get.bin").is_file():
        return account.claim_guardian_pass(body)
    body = {} if body is None else body
    fields = {CLAIM: set(), SKIP: {"level"}, MISSIONS: {"missionIds"}}
    if (
        account.needs_prologue()
        or not operation_id
        or route not in fields
        or not isinstance(body, dict)
        or set(body) != fields[route]
    ):
        raise ValueError("Guardian Pass changes require their native fields and an active account")
    source = account.references.read_bytes("static_data_get.bin")
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        progress = profile["UserGuardianPass"]
        season = progress["SeasonId"] or FIRST_PASS_SEASON
        rules = catalog(source, season)
        request = json.dumps([season, route, body], sort_keys=True)
        db.execute(
            "CREATE TABLE IF NOT EXISTS guardian_pass_actions(operation TEXT PRIMARY KEY,request TEXT NOT NULL,reply TEXT NOT NULL)"
        )
        receipt = db.execute(
            "SELECT request,reply FROM guardian_pass_actions WHERE operation=?", (operation_id,)
        ).fetchone()
        if receipt:
            if request != receipt[0]:
                raise ValueError("Guardian Pass packet identity reused")
            result = json.loads(receipt[1])
        else:
            result = perform(account, profile, route, body, rules)
            db.execute(
                "INSERT INTO guardian_pass_actions VALUES(?,?,?)",
                (operation_id, request, json.dumps(result)),
            )
        result["UserGuardianPass"] = progress
        if route in (SKIP, CLAIM):
            user = profile["User"]
            result["User"] = {
                k: user[k]
                for k in (
                    "Id",
                    "Cas",
                    "Assets",
                    "ItemIdCounter",
                    "ItemStackables",
                    "ItemWeapons",
                    "ItemMiscs",
                )
            }
        return result
