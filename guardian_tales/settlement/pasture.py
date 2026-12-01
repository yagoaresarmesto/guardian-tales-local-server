# SPDX-License-Identifier: Apache-2.0
"""Persist the local monster pasture, agility scores, housing and affinity."""

import secrets
from datetime import datetime, timezone
from functools import partial

from . import farm_state, pasture_collection, pasture_visitors
from .village import INT_MAX, integer

RESOURCE = "UserPasture"
ENTER = "/pasture/enter"
COLLECTION = pasture_collection.READ
TUTORIAL = "/pasture/tutorial"
SCORE = "/pasture/record-score"
HOUSE = "/pasture/upgrade-building"
NPC = "/pasture/upgrade-npc"
LAYOUT = "/pasture/change-observation-building"
BOND = "/pasture/bond-monster"
BOND_ALL = "/pasture/bond-monster-all"
FEED = "/pasture/feed-monster"
FEED_V2 = "/pasture/feed-monster/v2"
CLAIM = "/pasture/claim-affinity-reward"
ACCESSORY = "/pasture/change-accessory"
REJECT = "/pasture/reject-monster"
FIELDS = {
    **pasture_visitors.FIELDS,
    pasture_collection.CLAIM: {"IsMax", "MonsterSpecIds"},
    TUTORIAL: set(),
    SCORE: {"Score"},
    HOUSE: set(),
    NPC: set(),
    LAYOUT: {"Buildings"},
    BOND: {"MonsterId"},
    BOND_ALL: set(),
    FEED: {"MonsterId", "FoodId"},
    FEED_V2: {"MonsterId", "FoodId", "Amount"},
    CLAIM: {"MonsterId"},
    ACCESSORY: {"MonsterId", "AccessorySpecId"},
    REJECT: {"MonsterId"},
}
ROUTES = (ENTER, COLLECTION, *FIELDS)


def initial(user_id, rules):
    return {
        "UserId": user_id,
        "IsTutorial": False,
        "HouseLevel": 0,
        "NpcLevel": 1,
        "Score": 0,
        "PrayCount": 0,
        "IdCounter": 0,
        "Monsters": [],
        "WaitingMonsters": [],
        "ObservationBuilding": [],
    }


def tutorial(saved, rules):
    if saved.get("IsTutorial"):
        return
    if not saved["Monsters"]:
        options = [
            r
            for r in rules["PastureMonster"]
            if r["Rarity"] == rules["Constants"]["TutorialRarity"]
        ]
        if not options or not integer(saved["IdCounter"], maximum=INT_MAX - 1):
            raise ValueError("Invalid starter monster catalog or ID counter")
        # ClearTutorial sends no species choice; its next instruction reads Monsters[0].
        saved["IdCounter"] += 1
        saved["Monsters"].append(
            pasture_visitors.monster_row(saved["IdCounter"], secrets.choice(options)["Id"])
        )
    saved["IsTutorial"] = True
    saved["HouseLevel"] = max(1, saved["HouseLevel"])


def upgrade(user, saved, rules, route):
    if route == HOUSE:
        level = saved["HouseLevel"] + 1
        match = next(
            (
                r
                for r in rules["PastureBuilding"]
                if r["BuildingType"] == "MonsterHouse" and r["Level"] == level
            ),
            None,
        )
        if not match:
            raise ValueError("The monster house is at its maximum level")
        farm_state.pay(user, match["ResourceCost"])
        saved["HouseLevel"] = level
    else:
        rows = rules["PastureNpcRewards"]
        current = farm_state.by_id(rows, saved["NpcLevel"], "Level")
        following = farm_state.by_id(rows, current["Level"] + 1, "Level")
        farm_state.pay(
            user,
            [
                {
                    "ItemId": rules["Constants"]["PastureNpcLevelUpItem"],
                    "Amount": current["LevelupCost"],
                }
            ],
        )
        saved["NpcLevel"] = following["Level"]
    return {}, True


def bond(user, saved, rules, route, body):
    now = datetime.now(timezone.utc)
    if route == BOND:
        monsters = [farm_state.by_id(saved["Monsters"], body["MonsterId"])]
    else:
        if not any(
            r["Level"] <= saved["NpcLevel"] and r["RewardType"] == "AllBond"
            for r in rules["PastureNpcRewards"]
        ):
            raise ValueError("Bond All is not unlocked yet")
        monsters = saved["Monsters"]
    cap = rules["Constants"]["MonsterMaxAffinityPoint"]
    eligible = [
        r
        for r in monsters
        if r["Affinity"] < cap and str(r.get("LastAffinityTime", ""))[:10] != now.date().isoformat()
    ]
    if not eligible:
        raise ValueError("No monsters available to bond today")
    if route == BOND_ALL:
        farm_state.pay(
            user, [{"ItemId": 70001, "Amount": rules["Constants"]["MonsterBondAllCost"]}]
        )
    for row in eligible:
        row["Affinity"] = min(cap, row["Affinity"] + rules["Constants"]["MonsterBondAffinityValue"])
        row["LastAffinityTime"] = now.isoformat()
    return {}, route == BOND_ALL


def apply(db, user, saved, rules, route, body):
    if body is None and not FIELDS[route]:
        body = {}
    if not isinstance(body, dict) or set(body) != FIELDS[route]:
        raise ValueError("Invalid pasture request fields")
    for key in (
        "MonsterId",
        "FoodId",
        "ItemId",
        "BuildingSpecId",
        "Amount",
        "AccessorySpecId",
        "Score",
    ):
        if key in body and not integer(
            body[key], minimum=0 if key in ("AccessorySpecId", "Score") else 1
        ):
            raise ValueError("Invalid pasture ID, score or quantity")
    cap = rules["Constants"]["MonsterMaxAffinityPoint"]
    if route == pasture_collection.CLAIM:
        return pasture_collection.claim(db, user, rules, body)
    if route in pasture_visitors.FIELDS:
        extras, inventory = pasture_visitors.apply(user, saved, rules, route, body)
        if route == pasture_visitors.VISIT:
            extras["IsCollection"] = pasture_collection.record(db, saved["Monsters"][-1:], cap)
        return extras, inventory
    if route == TUTORIAL:
        tutorial(saved, rules)
        return {"IsCollection": pasture_collection.record(db, saved["Monsters"][:1], cap)}, False
    elif route == SCORE:
        saved["Score"] = max(saved["Score"], body["Score"])
    elif route in (NPC, HOUSE):
        return upgrade(user, saved, rules, route)
    elif route == LAYOUT:
        buildings = body["Buildings"]
        unlocked = [r for r in rules["PastureNpcRewards"] if r["Level"] <= saved["NpcLevel"]]
        allowed = {r["RewardKey"] for r in unlocked if r["RewardType"] == "Building"}
        if (
            not isinstance(buildings, list)
            or len(buildings) > max((r["SpotCount"] for r in unlocked), default=0)
            or any(not integer(b) or (b and b not in allowed) for b in buildings)
            or len(set(b for b in buildings if b)) != sum(bool(b) for b in buildings)
        ):
            raise ValueError("Invalid observation building layout")
        saved["ObservationBuilding"] = buildings
    elif route in (BOND, BOND_ALL):
        extras, inventory = bond(user, saved, rules, route, body)
        monsters = (
            saved["Monsters"]
            if route == BOND_ALL
            else [farm_state.by_id(saved["Monsters"], body["MonsterId"])]
        )
        extras["IsCollection"] = pasture_collection.record(db, monsters, cap)
        return extras, inventory
    elif route == REJECT:
        saved["WaitingMonsters"].remove(
            farm_state.by_id(saved["WaitingMonsters"], body["MonsterId"])
        )
    else:
        monster = farm_state.by_id(saved["Monsters"], body["MonsterId"])
        if route == CLAIM:
            if monster["Affinity"] < cap or monster.get("IsRewarded"):
                raise ValueError("The affinity reward is unavailable")
            monster["IsRewarded"] = True
            return {
                "AddedItems": farm_state.grant(user, rules["Constants"]["MonsterMaxAffinityReward"])
            }, True
        if route == ACCESSORY:
            accessory = body["AccessorySpecId"]
            if accessory:
                farm_state.by_id(rules["PastureMonsterAccessory"], accessory)
            monster["Accessory"] = accessory
        else:
            food = farm_state.by_id(rules["PastureFood"], body["FoodId"])
            spec = farm_state.by_id(rules["PastureMonster"], monster["SpecId"])
            if food["TargetSpeciesId"] != spec["SpeciesId"] or monster["Affinity"] >= cap:
                raise ValueError("This monster cannot eat the selected food")
            amount = body.get("Amount", 1)
            farm_state.pay(user, [{"ItemId": food["Id"], "Amount": amount}])
            monster["Affinity"] = min(cap, monster["Affinity"] + food["AffinityValue"] * amount)
            return {"IsCollection": pasture_collection.record(db, [monster], cap)}, True
    return {}, False


def handle(account, route, body, operation_id):
    if route == COLLECTION:
        if body not in (None, {}):
            raise ValueError("Pasture collection accepts no arguments")
        return pasture_collection.read(account.db)
    if route == ENTER:
        return farm_state.read(account, body, RESOURCE, initial)
    return farm_state.transaction(
        account, route, body, operation_id, RESOURCE, initial, partial(apply, account.db)
    )
