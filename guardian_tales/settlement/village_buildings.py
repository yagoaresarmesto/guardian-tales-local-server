# SPDX-License-Identifier: Apache-2.0
"""Heavenhold building placement, appearance, monument and manufacture management."""

import json
from functools import lru_cache
from typing import NamedTuple

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables

from . import farm_state, village_construction
from .village import MAX_REVISION, SOUL_POINTS, current_village, integer

PREFIX = "/lobby-village/"
SKIN = PREFIX + "change-building-asset"
SWAP = PREFIX + "swap-building"
REMOVE = PREFIX + "remove-building"
UNLOCK = PREFIX + "unlock-building"
MANUFACTURE = PREFIX + "upgrade-manufacture"
FIELDS = {
    **village_construction.FIELDS,
    SKIN: ("buildingId", "assetIndex"),
    SWAP: ("buildingId1", "buildingId2"),
    REMOVE: ("buildingId",),
    UNLOCK: ("buildingSpecId",),
    MANUFACTURE: ("ManufactureType",),
}
ROUTES = tuple(FIELDS)
REMOVABLE = {"House", "Facility", "SupplyDepot", "Monument", "Landmark"}


class BuildingCatalog(NamedTuple):
    buildings: dict
    spots: dict
    sections: dict
    constants: dict
    heroes: dict


@lru_cache(maxsize=1)
def catalog(body):
    tables = source_tables(body)
    rules = json.loads(tables["lobbyvillage"][1])
    groups = {r["Id"]: r for r in rules["SpotGroupList"]}
    return BuildingCatalog(
        {r["Id"]: r for r in rules["LobbyBuildings"]},
        {r["Id"]: groups[r["SpecId"]] for r in json.loads(tables["lobbyvillagespot"][1])},
        {r["Id"]: r for r in rules["Sections"]},
        rules["Constants"],
        {r["Id"]: r for r in json.loads(tables["heroes"][1])},
    )


def building(village, ident):
    return farm_state.by_id(village["Buildings"], ident)


def inn_spec(village, specs):
    inn = next(
        (
            s
            for r in village["Buildings"]
            if (s := specs.get(r["SpecId"], {})).get("BuildingType") == "Inn"
        ),
        None,
    )
    if inn is None:
        raise ValueError("This village has no inn")
    return inn


def open_section(profile, village, section, data):
    specs, sections = data.buildings, data.sections
    rule = sections.get(section)
    if not rule or rule["VersionFrom"]["KakaoGlobal"] == "v9.99":
        return False
    required = rule["RequirementQuestId"]
    return inn_spec(village, specs)["Level"] >= rule["RequirementInnLevel"] and (
        not required
        or any(
            q["Id"] == required and q["Grade"] >= 0
            for q in profile["UserProgress"]["QuestProgresses"]
        )
    )


def spend_sp(user, amount):
    if amount:
        farm_state.pay(user, [{"ItemId": SOUL_POINTS, "Amount": amount}])


def unlock_monument(profile, village, ident, data):
    specs = data.buildings
    spec = specs.get(ident, {})
    if spec.get("BuildingType") != "Monument" or spec.get("Level") != 0:
        raise ValueError("Select a monument in the unlock catalog")
    if ident in village["UnlockBuildings"]:
        return
    cond, value = spec.get("UnlockCondition"), spec["UnlockValue"]
    if cond == "Section":
        if not open_section(profile, village, value, data):
            raise ValueError("Unlock the required village section first")
    elif cond == "Blueprint":
        user = profile["User"]
        if not any(
            r["ItemId"] == value and r["Amount"] > 0 for r in user["ItemStackables"]
        ) and not any(r["ItemId"] == value for r in user["ItemMiscs"]):
            raise ValueError("The required monument blueprint is missing")
    elif cond == "InnLevel":
        if inn_spec(village, specs)["Level"] < value:
            raise ValueError("Upgrade the village inn first")
    elif cond not in (None, "None"):
        raise ValueError("Unknown monument prerequisite")
    spend_sp(profile["User"], spec["UnlockSP"])
    village["UnlockBuildings"].append(ident)


def move(profile, village, first, second, data):
    specs, spots = data.buildings, data.spots
    src, dest = spots.get(first), spots.get(second)
    if (
        first == second
        or not src
        or not dest
        or src["SpotType"] != dest["SpotType"]
        or src["SpotType"] not in ("BuildingSpot", "MonumentSpot", "LandmarkSpot")
    ):
        raise ValueError("Choose compatible village building spots")
    if not open_section(profile, village, dest["Section"], data):
        raise ValueError("Unlock the target village section first")
    buildings = {r["Id"]: r for r in village["Buildings"]}
    a, b = buildings.get(first), buildings.get(second)
    if not a:
        raise ValueError("The source spot has no building")
    for row, target in ((a, dest), (b, src)):
        if row is None:
            continue
        spec = specs.get(row["SpecId"], {})
        if (
            row["Status"] not in (0, 2)
            or spec.get("BuildingType") not in REMOVABLE
            or (
                spec["BuildingType"] in ("House", "Facility", "SupplyDepot")
                and spec.get("Section") != target["Section"]
            )
        ):
            raise ValueError("This building cannot move to the selected spot")
    a["Id"] = second
    if b:
        b["Id"] = first


def update(profile, village, route, body, data):
    specs, constants = data.buildings, data.constants
    user = profile["User"]
    if route == SWAP:
        move(profile, village, body["buildingId1"], body["buildingId2"], data)
    elif route == UNLOCK:
        unlock_monument(profile, village, body["buildingSpecId"], data)
    elif route == MANUFACTURE:
        m = farm_state.by_id(village["Manufacture"], body["ManufactureType"], "Type")
        level = m["Level"]
        costs = constants["InnManufactureUpgradeCost"]
        if not 1 <= level <= len(costs) or level >= inn_spec(village, specs)["MaxManufactureLevel"]:
            raise ValueError("The inn does not allow a higher manufacture level")
        spend_sp(user, costs[level - 1])
        m["Level"] += 1
    else:
        row = building(village, body["buildingId"])
        spec = specs.get(row["SpecId"], {})
        if row["Status"] not in (0, 2):
            raise ValueError("The selected village building is busy")
        if route == SKIN:
            index = body["assetIndex"]
            if not isinstance(spec.get("AlternativeAssetName"), list) or not 0 <= index <= len(
                spec["AlternativeAssetName"]
            ):
                raise ValueError("Select an available appearance for this building")
            if row["AssetIdx"] != index:
                spend_sp(user, constants["BuildingColorChangeCost"])
                row["AssetIdx"] = index
        elif (
            spec.get("BuildingType") in REMOVABLE
            and spec.get("GroupId") not in constants["NonDestructibleBuildings"]
        ):
            village["Buildings"].remove(row)
        else:
            raise ValueError("This village building cannot be removed")


def handle(account, route, body, operation_id):
    if (
        not operation_id
        or account.needs_prologue()
        or not isinstance(body, dict)
        or set(body) != set(FIELDS[route])
        or not all(
            (
                type(v) is bool
                if k == "quickComplete"
                else integer(v, minimum=0 if k == "assetIndex" else 1)
            )
            for k, v in body.items()
        )
    ):
        raise ValueError("Invalid Heavenhold building request or account")
    data = catalog(account.references.read_bytes("static_data_get.bin"))
    db = account.db
    with hero_transaction(db):
        profile = account.profile()
        village = current_village(db)
        user = profile["User"]
        if user["Id"] != village.get("UserId"):
            raise ValueError("The village belongs to a different account")
        db.execute(
            "CREATE TABLE IF NOT EXISTS village_building_requests (id TEXT PRIMARY KEY, route TEXT, body TEXT)"
        )
        encoded = json.dumps(body, sort_keys=True, separators=(",", ":"))
        prior = db.execute(
            "SELECT route,body FROM village_building_requests WHERE id=?", (operation_id,)
        ).fetchone()
        if prior:
            if prior != (route, encoded):
                raise ValueError("Building request identity was used for another action")
            return {"User": user, "UserLobbyVillage": village}
        old_village = json.dumps(village)
        old_assets = json.dumps(user["Assets"])
        if route in village_construction.FIELDS:
            village_construction.update(db, profile, village, route, body, data)
        else:
            update(profile, village, route, body, data)
        if old_assets != json.dumps(user["Assets"]):
            if not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError("Account revision overflow")
            user["Cas"] += 1
            save_profile(account, profile)
        if old_village != json.dumps(village):
            if not integer(village["Cas"], MAX_REVISION - 1):
                raise ValueError("Village revision overflow")
            village["Cas"] += 1
            db.execute(
                "INSERT INTO village_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
                (json.dumps(village, separators=(",", ":")),),
            )
        db.execute(
            "INSERT INTO village_building_requests VALUES(?,?,?)", (operation_id, route, encoded)
        )
        return {"User": user, "UserLobbyVillage": village}
