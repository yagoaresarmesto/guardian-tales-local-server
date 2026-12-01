# SPDX-License-Identifier: Apache-2.0
"""Published daily and Myth Compass objectives, milestone rewards and claim flags."""

import base64
import json
from bisect import bisect_right
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes import knight_training
from guardian_tales.heroes.characters import new_character
from guardian_tales.modes import solo_dungeons as dungeons
from guardian_tales.modes.guild.punchking_season import timestamp
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.imported_hero_knowledge import opened_nodes
from guardian_tales.settlement.village import integer

READ = "/mission/get-user-mission"
DAILY = "/mission/claim-daily-all"
POINTS = "/mission/claim-daily-reward"
COMPASS = "/mission/claim-compass-all"
STEP = "/mission/claim-compass-step"
ROUTES = (DAILY, POINTS, COMPASS, STEP)


@lru_cache(maxsize=2)
def catalog(path, stamp, size):
    tables = source_tables(path.read_bytes())

    def rows(name, default):
        return json.loads(tables[name][1]) if name in tables else default

    m = rows("missions", {})
    if "DailyMission2" not in m:
        return None
    c = m["Constants"]
    periods = {r["Id"]: r for r in rows("seasondate", {}).get("EventPeriod", [])}
    extra = rows("dailymissionadditionalevent", {})
    bonuses = {r["Id"]: r["Rewards"] for r in extra.get("RewardSet", [])}
    events = []
    for event in extra.get("Event", []):
        period = periods.get(event["SeasonId"])
        if period and all(dungeons.region(period.get(k)) for k in ("From", "To")):
            events.append(
                (
                    timestamp(period, "From"),
                    timestamp(period, "To"),
                    [bonuses[k] for k in event["RewardSet"]],
                )
            )
    trees = rows("awakeningtreenodes", {})
    return {
        "daily": {
            r["Id"]: r
            for r in m["DailyMission2"] + m.get("PastureMission", [])
            if r.get("Enabled", True) and dungeons.available(r)
        },
        "points": list(zip(c["DailyMissionPointReward"], c["DailyMissionReward"], strict=True)),
        "events": events,
        "compass": {r["Id"]: r for r in m["CompassMission"] if dungeons.available(r)},
        "steps": dungeons.region(c["Compass"])["Rewards"],
        "heroes": {
            r["Id"]: (r["OriginId"], r["Rank"]) for r in rows("heroes", []) if r.get("Playable")
        },
        "levels": [0] + [r["TotalExps"] for r in rows("exps2", {}).get("LevelExps", [])],
        "nodes": {
            r["OriginId"]: len(trees[r["AwakeningTreeName"]])
            for r in rows("charactertreeconfig", [])
        },
        "items": {r["Id"]: r for r in rows("items", [])},
    }


def rules(account):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        return None
    stat = path.stat()
    return catalog(path, stat.st_mtime_ns, stat.st_size)


def hero_for(user, origin, data):
    return next(
        (
            h
            for h in user["Characters"]
            if data["heroes"].get(h["CharacterId"], (None,))[0] == origin
        ),
        None,
    )


def progress(profile, row, data):
    kind, key = row["Type"], row.get("Key")
    if kind in {
        "Stage",
        "RiftStage",
        "SideStoryStageClear",
        "MythRiftStageClear",
        "RedShardRiftStageClear",
    }:
        return int(bool(profile["UserProgress"]["StageStates"].get(str(key), 0) & 4))
    record = profile["UserRecord"]
    if kind == "GarageClear":
        return record.get("GarageClearCount", 0)
    if kind == "UpperGarageClear":
        return record.get("Misc", {}).get("UpperGarageCount", 0)
    if kind == "Evolve6Equips":
        return record.get("EvolveWeaponCount", {}).get("5", 0)
    hero = hero_for(profile["User"], key, data)
    if not hero:
        return 0
    if kind == "LevelUp":
        return bisect_right(data["levels"], hero["Experience"])
    if kind == "Evolve":
        rank = data["heroes"][hero["CharacterId"]][1]
        return rank if rank >= 6 else rank + 1
    if kind == "LimitBreakSpecificHero":
        return hero["LimitBreaks"]
    if kind in {"OpenChainSkill", "AwakeningNodeCount"}:
        # The first special node (index zero) grants this Compass hero's support skill.
        indices = [0] if kind == "OpenChainSkill" else range(data["nodes"][key])
        return opened_nodes(hero.get("AwakeningTree"), indices)
    raise ValueError("Unsupported Compass objective")


def claimed(bits, ident):
    index, bit = divmod(ident, 8)
    return index < len(bits) and bool(bits[index] & (1 << bit))


def mission_ids(body, specs):
    ids = body.get("missionIds")
    if (
        set(body) != {"missionIds"}
        or not isinstance(ids, list)
        or not 1 <= len(ids) <= len(specs)
        or any(type(i) is not int or i not in specs for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Select distinct, published mission IDs")
    return ids


def compass(profile, route, body, data):
    info = profile["UserMission"]["Compass"]
    bits = bytearray(base64.b64decode(info["MissionClaimed"], validate=True))
    step = info["StepClaimed"] + 1
    specs = data["compass"]
    if route == STEP:
        if set(body) != {"step"} or not integer(body["step"], len(data["steps"]), 1):
            raise ValueError("Select a published Compass step")
        requested = body["step"]
        if requested < step:
            return []
        targets = [i for i, row in specs.items() if row["Step"] == step]
        if requested != step or not targets or not all(claimed(bits, i) for i in targets):
            raise ValueError("Claim every mission in the current Compass step first")
        info["StepClaimed"] = step
        return data["steps"][step - 1]
    rewards = []
    for ident in mission_ids(body, specs):
        row = specs[ident]
        if claimed(bits, ident):
            continue
        if row["Step"] != step or progress(profile, row, data) < row.get("Value", 1):
            raise ValueError("Complete the selected Compass objective in the current step")
        index, bit = divmod(ident, 8)
        bits.extend(bytes(max(0, index + 1 - len(bits))))
        bits[index] |= 1 << bit
        rewards.extend(row["Rewards"])
    info["MissionClaimed"] = base64.b64encode(bits).decode()
    return rewards


def award(account, profile, rewards, data):
    items, heroes = [], []
    user = profile["User"]
    for reward in rewards:
        if "CharacterId" not in reward:
            items.append(reward)
            continue
        spec = reward["CharacterId"]
        if hero_for(user, data["heroes"][spec][0], data):
            continue
        ident = user["CharacterIdCounter"] + 1
        if not integer(ident, minimum=1) or any(c["Id"] >= ident for c in user["Characters"]):
            raise ValueError("Invalid hero inventory counter")
        hero = new_character(ident, spec)
        hero["Experience"] = data["levels"][reward["Level"]]
        user["Characters"].append(hero)
        user["CharacterIdCounter"] = ident
        heroes.append({"CharacterId": spec, "Experience": hero["Experience"]})
    cas = user["Cas"]
    result = knight_training.deliver(account, profile, items, data["items"])
    if heroes and cas == user["Cas"]:
        user["Cas"] += 1
    result["AddedCharacters"].extend(heroes)
    return result


def apply(account, profile, route, body, context):
    from . import daily_progress

    data, now = context
    mission = profile["UserMission"]
    before = json.dumps(mission, sort_keys=True)
    rewards, result = [], {}
    if route in (DAILY, POINTS):
        changed_date = daily_progress.refresh(account, profile, data, now)
        daily = mission["Daily"]
        result["DateChanged"] = changed_date
        if route == DAILY:
            for ident in mission_ids(body, data["daily"]):
                row = data["daily"][ident]
                counter = daily["Counters"].get(str(ident), {})
                if counter.get("Rewarded") or changed_date:
                    continue
                if counter.get("Value", 0) < row["Value"]:
                    raise ValueError("Complete the daily objective before claiming it")
                counter["Rewarded"] = True
                maximum = data["points"][-1][0]
                daily["Scores"] += min(row.get("Points", 0), max(0, maximum - daily["Scores"]))
                rewards.extend(row["Rewards"])
        elif not changed_date:
            # Saved clients store the last paid score threshold (0/500/1000).
            paid = daily["Rewarded"]
            if paid not in {0, *(target for target, _ in data["points"])}:
                raise ValueError("Invalid saved daily reward threshold")
            for index, (target, drops) in enumerate(data["points"]):
                if target <= paid:
                    continue
                if daily["Scores"] < target:
                    raise ValueError("Daily mission score has not reached the next milestone")
                rewards.extend(drops)
                for start, end, extra in data["events"]:
                    if start <= now <= end:
                        rewards.extend(extra[index])
                daily["Rewarded"] = target
                break
    else:
        rewards = compass(profile, route, body, data)
    result.update(award(account, profile, rewards, data))
    if before != json.dumps(mission, sort_keys=True):
        mission["Cas"] += 1
        save_profile(account, profile)
    result["UserMission"] = True
    if result["AddedItems"] or result["AddedCharacters"]:
        result["User"] = True
    return result


def handle(account, route, body, operation_id=None, now=None):
    from . import daily_progress

    if route == READ:
        if body not in (None, {}):
            raise ValueError("Mission read accepts no arguments")
        return {"UserMission": daily_progress.read(account, now)}
    data = rules(account)
    if not data or account.needs_prologue():
        raise ValueError("Mission rewards need a completed prologue and the stock mission catalog")
    body = {} if body is None and route == POINTS else body
    if not isinstance(body, dict) or (route == POINTS and body):
        raise ValueError("Invalid mission reward request")
    return dungeons.transact(
        account, route, body, operation_id, apply, (data, now or datetime.now(timezone.utc))
    )
