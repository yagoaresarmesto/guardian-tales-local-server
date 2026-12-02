# SPDX-License-Identifier: Apache-2.0
"""Hero Growth Event milestones from the owned featured hero and equipment."""

import json
from bisect import bisect_right
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.punchking_season import timestamp
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.modes.solo_dungeons import region, transact
from guardian_tales.rewards.daily_compass import hero_for
from guardian_tales.rewards.imported_hero_knowledge import opened_nodes
from guardian_tales.rewards.live_event_rewards import award, definitions
from guardian_tales.settlement.village import MAX_REVISION, integer

CLEAR = "/live-event/hero-growth-event/set-cleared"
CLAIM = "/live-event/hero-growth-event/claim-all"
ROUTES = (CLEAR, CLAIM)


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)

    def rows(name, default):
        return json.loads(tables[name][1]) if name in tables else default

    growth = rows("s3herogrowthevent", {})
    dates = {r["Id"]: r for r in rows("seasondate", {}).get("EventPeriod", [])}
    windows = {}
    featured = set()
    for spec in growth.get("Seasons", []):
        period = dates.get(spec["SeasonId"], {})
        if all(region(period.get(key)) for key in ("From", "To")):
            end_key = "RewardUntil" if region(period.get("RewardUntil")) else "To"
            windows[spec["Id"]] = (
                spec["EventHeroId"],
                timestamp(period, "From"),
                timestamp(period, "To"),
                timestamp(period, end_key),
            )
            featured.add(spec["EventHeroId"])
    missions = {}
    for row in growth.get("Missions", []):
        missions.setdefault(row["EventId"], {})[row["Id"]] = row
    layouts = rows("awakeningtreenodes", {})
    return {
        "windows": windows,
        "missions": missions,
        "heroes": {
            r["Id"]: (r["OriginId"], r["Rank"])
            for r in rows("heroes", [])
            if r.get("Playable") and r["OriginId"] in featured
        },
        "nodes": {
            r["OriginId"]: [n % 1000 for n in layouts[r["AwakeningTreeName"]]]
            for r in rows("charactertreeconfig", [])
            if r["OriginId"] in featured
        },
        "hero_xp": [r["TotalExps"] for r in rows("exps2", {}).get("LevelExps", [])],
        "weapon_xp": [r["TotalExps"] for r in rows("weaponenhance", {}).get("LevelExps", [])],
    }


def progress(user, hero, row, rules, items):
    kind, key = row["Type"], row["Key"]
    if kind == "LevelUp":
        return 1 + bisect_right(rules["hero_xp"], hero["Experience"])
    if kind == "Evolve":
        rank = rules["heroes"][hero["CharacterId"]][1]
        return rank if rank >= 6 else rank + 1
    if kind == "LimitBreakSpecificHero":
        return hero["LimitBreaks"]
    if kind == "BlessSpecificHero":
        return hero["BlessLevel"]
    if kind == "AwakeningNodeCount":
        return opened_nodes(hero.get("AwakeningTree"), rules["nodes"][key])

    # ItemUtil.GetItemGroupList follows the event weapon's evolution family.
    family = set()
    while key in items and key not in family:
        family.add(key)
        key = region(items[key].get("EvolveTo"))
    weapons = [w for w in user["ItemWeapons"] if w["ItemId"] in family and w["Amount"] > 0]
    if kind == "SpecificGearLevel":
        return max(
            (1 + bisect_right(rules["weapon_xp"], w["Experience"]) for w in weapons), default=0
        )
    if kind == "LimitBreakSpecificWeapon":
        return max((w["LimitBreaks"] for w in weapons), default=0)
    if kind == "EngraveSpecificWeapon":
        return int(any(w.get("EngraveOptions") for w in weapons))
    if kind == "HGEEvolveWeaponRank6":
        return int(any(items[w["ItemId"]]["Rarity"] >= 5 for w in weapons))
    raise ValueError("Unknown Hero Growth mission objective")


def apply(account, profile, route, body, args):
    data, rules, now = args
    user, events = profile["User"], profile["UserEvent"]
    event, ids = body["EventId"], body["MissionIds"]
    period = rules["windows"].get(event)
    missions = rules["missions"].get(event, {})
    if period is None:
        raise ValueError("This Hero Growth event has no Global schedule")
    featured, start, end, reward_end = period
    deadline = end if route == CLEAR else reward_end
    if (
        not start <= now <= deadline
        or not all(i in missions for i in ids)
        or events.get("UserId") != user["Id"]
        or not integer(events.get("Cas"), MAX_REVISION - 1)
    ):
        raise ValueError("Select missions from the scheduled Hero Growth event")
    hero = hero_for(user, featured, rules)
    records = events.setdefault("HeroGrowthEvents", {})
    if not isinstance(records, dict):
        raise ValueError("Invalid Hero Growth event collection")
    record = records.get(str(event), {"Id": event, "Missions": {}})
    if (
        not isinstance(record, dict)
        or record.get("Id") != event
        or not isinstance(record.get("Missions"), dict)
    ):
        raise ValueError("Invalid Hero Growth event record")
    counts = record["Missions"]
    rewards, changed = [], False
    for i in ids:
        spec = missions[i]
        target = max(1, spec["Value"])
        count = counts.get(
            str(i), {"Id": i, "Value": 0, "Rewarded": False, "RewardedIds": [], "ExpireAt": None}
        )
        if (
            not isinstance(count, dict)
            or count.get("Id") != i
            or not integer(count.get("Value"))
            or type(count.get("Rewarded", False)) is not bool
            or count.get("RewardedIds") is not None
            and not isinstance(count["RewardedIds"], list)
        ):
            raise ValueError("Invalid Hero Growth mission counter")
        if count.get("Rewarded") or i in (count.get("RewardedIds") or []):
            continue
        if route == CLEAR:
            if count["Value"] >= target:
                continue
            if not hero or progress(user, hero, spec, rules, data["items"]) < target:
                raise ValueError("This Hero Growth milestone has not been reached")
            count["Value"] = target
        else:
            if count["Value"] < target:
                raise ValueError("Record this Hero Growth milestone before collecting it")
            count["Rewarded"] = True
            count["RewardedIds"] = [*(count.get("RewardedIds") or []), i]
            rewards.extend(spec["Rewards"])
        counts[str(i)] = count
        changed = True
    result = {"UserEvent": True}
    if route == CLAIM:
        added = award(account, profile, data, rewards)
        result.update(User=True, AddedItems=added, AddedCharacters=[], DateChanged=False)
        if added:
            if not integer(user.get("Cas"), MAX_REVISION - 1):
                raise ValueError("Invalid user revision for Hero Growth rewards")
            user["Cas"] += 1
    if changed:
        records[str(event)] = record
        events["Cas"] += 1
        save_profile(account, profile)
    return result


def handle(account, route, body, operation_id, now=None):
    if (
        route not in ROUTES
        or account.needs_prologue()
        or not isinstance(body, dict)
        or set(body) != {"EventId", "MissionIds"}
        or not integer(body["EventId"], minimum=1)
        or not isinstance(body["MissionIds"], list)
        or not 1 <= len(body["MissionIds"]) <= 512
        or not all(integer(i, minimum=1) for i in body["MissionIds"])
        or len(set(body["MissionIds"])) != len(body["MissionIds"])
    ):
        raise ValueError("Choose distinct Hero Growth mission IDs")
    data = definitions(account)
    if not data:
        raise ValueError("Hero Growth requires the matching event catalog")
    return transact(
        account,
        route,
        body,
        operation_id,
        apply,
        (data, catalog(data["source"]), now or datetime.now(timezone.utc)),
    )
