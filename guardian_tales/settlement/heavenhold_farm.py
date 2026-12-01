# SPDX-License-Identifier: Apache-2.0
"""Local Heavenhold Farm entry, construction, gathering and fish protection."""

import time
from functools import partial

from . import farm_fishing, farm_state, farm_work, farm_workshop
from .village import INT_MAX, integer

RESOURCE = "UserHeavenHoldFarm"
ENTER = "/heavenholdfarm/enter"
CREATE = "/heavenholdfarm/create-building"
MOVE = "/heavenholdfarm/move-building"
REMOVE = "/heavenholdfarm/remove-building"
GATHER = "/heavenholdfarm/remove-obstacle"
MOVE_SPOT = "/heavenholdfarm/move-obstacle-spot"
LOCK = "/heavenholdfarm/lock-fish"
UNLOCK = "/heavenholdfarm/unlock-fish"
FIELDS = {
    **farm_workshop.FIELDS,
    **farm_fishing.FIELDS,
    **farm_work.FIELDS,
    CREATE: {"FarmBuildingSpecId"},
    MOVE: {"BuildingId", "Position"},
    REMOVE: {"BuildingId"},
    GATHER: {"RemoveIndexes"},
    MOVE_SPOT: {"SpecId", "Position"},
    LOCK: {"FishIds"},
    UNLOCK: {"FishIds"},
}
READS = (ENTER, farm_fishing.ALL, farm_fishing.UPDATED)
ROUTES = (*READS, *FIELDS)


def new_building(ident, spec):
    return {
        "Id": ident,
        "SpecId": spec["Id"],
        "Position": spec["Position"][:],
        "WorkType": 0,
        "EndTime": 0,
        "SeedSpecId": 0,
        "CumulativeUsedStamina": 0,
    }


def initial(user_id, rules):
    spots = sorted((rules or {}).get("FarmObstacleSpot", []), key=lambda r: r["Id"])
    if any(row["Id"] != i for i, row in enumerate(spots, 1)):
        raise ValueError("Invalid Heavenhold Farm obstacle layout")
    starting = [s for s in (rules or {}).get("FarmBuilding", []) if s.get("FirstSetting")]
    return {
        "UserId": user_id,
        "Obstacles": [s["ObstacleId"] for s in spots],
        "Buildings": [new_building(i, s) for i, s in enumerate(starting, 1)],
        "PurchasedShopItemCount": {},
        "SaleProductIds": [],
        "ExtraBuildingCount": {},
        "FishInventory": [],
        "Aquariums": [],
        "Villagers": [],
        "ObstacleSpots": {},
    }


def level(farm, specs, kind):
    return max(
        (
            specs[b["SpecId"]]["Level"]
            for b in farm["Buildings"]
            if b["SpecId"] in specs and specs[b["SpecId"]]["BuildingType"] == kind
        ),
        default=0,
    )


def create(user, farm, rules, ident):
    specs = {r["Id"]: r for r in rules["FarmBuilding"]}
    spec = specs.get(ident)
    if (
        spec is None
        or spec["Level"] != 1
        or spec.get("ConstructTime", 0) != 0
        or level(farm, specs, "CraftTable") < spec.get("CraftTableLevel", -1)
    ):
        raise ValueError("This building is unavailable at the current crafting level")
    group = spec["GroupId"]
    limit = spec["FarmBuildableCount"] + farm["ExtraBuildingCount"].get(str(group), 0)
    if spec["BuildingType"] == "Garden":
        limit += max(
            (
                specs[b["SpecId"]]["StorageAmount"]
                for b in farm["Buildings"]
                if b["SpecId"] in specs and specs[b["SpecId"]]["BuildingType"] == "Hut"
            ),
            default=0,
        )
    count = sum(
        specs[b["SpecId"]]["GroupId"] == group for b in farm["Buildings"] if b["SpecId"] in specs
    )
    if count >= limit:
        raise ValueError("Farm building limit reached")
    if spec.get("BlueprintId") and not farm["ExtraBuildingCount"].get(str(group), 0):
        raise ValueError("The building blueprint has not been unlocked")
    ident = max((b["Id"] for b in farm["Buildings"]), default=0) + 1
    if not integer(ident, minimum=1):
        raise ValueError("No farm building IDs available")
    farm_state.pay(user, spec["ResourceCost"])
    farm["Buildings"].append(new_building(ident, spec))
    return {}, bool(spec["ResourceCost"])


def gather(user, farm, rules, slots):
    if (
        not isinstance(slots, list)
        or not slots
        or not all(integer(i, len(farm["Obstacles"]) - 1) for i in slots)
        or len(set(slots)) != len(slots)
    ):
        raise ValueError("Invalid farm obstacle slots")
    specs = {r["Id"]: r for r in rules["FarmBuilding"]}
    storehouse = level(farm, specs, "Storehouse")
    rewards = []
    for i in slots:
        spec = farm_state.by_id(rules["FarmObstacle"], farm["Obstacles"][i])
        for drop in spec["Rewards"]:
            item, amount = drop["ItemId"], drop["Amount"]
            storage = rules["MaterialStorage"].get(item)
            if storage:
                # GetMaxFarmResource adds the Storehouse bonus to the base capacity.
                cap = rules["Constants"]["DefaultMaxFarmResource"]
                if storehouse:
                    cap += storage[storehouse - 1]
                owned = sum(r["Amount"] for r in user["ItemStackables"] if r["ItemId"] == item)
                amount = max(0, min(amount, cap - owned))
            if amount:
                rewards.extend(farm_state.grant(user, [{"ItemId": item, "Amount": amount}]))
        farm["Obstacles"][i] = 0
    return {"AddedItems": rewards}, bool(rewards)


def regrow(db, farm, rules, now):
    spots = {r["Id"] - 1: r["ObstacleId"] for r in rules["FarmObstacleSpot"]}
    for (slot,) in db.execute("SELECT slot FROM farm_obstacle_regrowth WHERE due<=?", (now,)):
        if slot in spots and slot < len(farm["Obstacles"]) and not farm["Obstacles"][slot]:
            farm["Obstacles"][slot] = spots[slot]


def apply(db, user, farm, rules, route, body):
    if body is None and not FIELDS[route]:
        body = {}
    if not isinstance(body, dict) or set(body) != FIELDS[route]:
        raise ValueError("Invalid Heavenhold Farm request fields")
    now = int(time.time())
    regrow(db, farm, rules, now)
    db.execute("DELETE FROM farm_obstacle_regrowth WHERE due<=?", (now,))
    for key in (
        "FarmBuildingSpecId",
        "BuildingId",
        "SpecId",
        "GardenId",
        "TargetSpecId",
        "SeedSpecId",
        "RecipeId",
        "ItemId",
        "ChangeBuildingSpecId",
    ):
        if key in body and not integer(body[key], minimum=1):
            raise ValueError("Invalid Heavenhold Farm ID")
    if "Position" in body:
        pos = body["Position"]
        if (
            not isinstance(pos, list)
            or len(pos) != 2
            or not all(integer(v, minimum=-INT_MAX) for v in pos)
        ):
            raise ValueError("Farm positions require two grid coordinates")
    if route in farm_work.FIELDS:
        return farm_work.apply(user, farm, rules, route, body)
    if route in farm_workshop.FIELDS:
        return farm_workshop.apply(user, farm, rules, route, body)
    if route in farm_fishing.FIELDS:
        return farm_fishing.apply(db, user, farm, rules, route, body)
    if route == CREATE:
        return create(user, farm, rules, body["FarmBuildingSpecId"])
    if route in (MOVE, REMOVE):
        row = farm_state.by_id(farm["Buildings"], body["BuildingId"])
        spec = farm_state.by_id(rules["FarmBuilding"], row["SpecId"])
        if row.get("WorkType", 0) or row.get("SeedSpecId"):
            raise ValueError("The selected building is busy")
        if route == MOVE and spec["IsMovable"]:
            row["Position"] = pos
        elif route == REMOVE and spec["IsDeconstructable"]:
            farm["Buildings"].remove(row)
        else:
            raise ValueError("This action is unavailable for the selected building")
    elif route == GATHER:
        slots = body["RemoveIndexes"]
        result = gather(user, farm, rules, slots)
        # The client supplies the spot species and yields. Use a daily local
        # respawn for each harvested spot; the original scheduler is server-side.
        db.executemany(
            "INSERT OR REPLACE INTO farm_obstacle_regrowth VALUES(?,?)",
            ((slot, now + 86400) for slot in slots),
        )
        return result
    elif route == MOVE_SPOT:
        farm_state.by_id(rules["FarmObstacleSpot"], body["SpecId"])
        farm["ObstacleSpots"][str(body["SpecId"])] = pos
    else:
        for ident in farm_state.ids(body["FishIds"]):
            farm_state.by_id(farm["FishInventory"], ident)["Locked"] = route == LOCK
    return {}, False


def handle(account, route, body, operation_id):
    if route in (farm_fishing.ALL, farm_fishing.UPDATED):
        if body not in (None, {}):
            raise ValueError("The farm fish collection accepts no arguments")
        book = farm_fishing.collection(account.db)
        if route == farm_fishing.ALL:
            return book
        return {key: book.get(key, []) for key in ("NewFishes", "MaxFishes")}
    if route == ENTER:
        # Older minimal reference packs still support the empty Expedition farm read.
        rules = None
        if (account.references.directory / "static_data_get.bin").is_file():
            from guardian_tales.modes.guild.raid_static import source_tables

            source = account.references.read_bytes("static_data_get.bin")
            if "heavenholddata" in source_tables(source):
                rules = farm_state.catalog(source)
        result = farm_state.read(account, body, RESOURCE, initial, rules)
        if rules:
            regrow(account.db, result[RESOURCE], rules, int(time.time()))
        return result
    return farm_state.transaction(
        account, route, body, operation_id, RESOURCE, initial, partial(apply, account.db)
    )
