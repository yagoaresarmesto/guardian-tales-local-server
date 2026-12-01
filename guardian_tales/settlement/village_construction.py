# SPDX-License-Identifier: Apache-2.0
"""Heavenhold construction jobs and their stock build costs and worker timers."""

import json
import time

from guardian_tales.summons.summon_payment import spend_gems

from . import farm_state
from .village import MAX_TIME, SOUL_POINTS

START = "/lobby-village/upgrade-building"
CANCEL = "/lobby-village/upgrade-building-cancel"
COMPLETE = "/lobby-village/upgrade-building-complete"
FIELDS = {
    START: ("buildingId", "buildingSpecId"),
    CANCEL: ("buildingId",),
    COMPLETE: ("buildingId", "quickComplete"),
}
WORKER = 70011
STAR_PIECE = 70005


def costs(spec):
    return [
        {"ItemId": item, "Amount": spec[field]}
        for item, field in ((SOUL_POINTS, "SoulPoint"), (STAR_PIECE, "StarPiece"))
        if spec.get(field, 0) > 0
    ]


def price(seconds):
    # LobbyBuildingUpgradeCostCalculator switches to two-minute units after one day.
    if seconds <= 0:
        return 0
    return max(1, min(86400, seconds) // 60 + max(0, seconds - 86400) // 120)


def start(db, profile, village, ident, target, data, now):
    from .village_buildings import inn_spec, open_section

    specs, spots, constants = data.buildings, data.spots, data.constants
    rows = village["Buildings"]
    row = next((r for r in rows if r["Id"] == ident), None)
    if not (spec := specs.get(target)) or not (spot := spots.get(ident)):
        raise ValueError("Unknown building or location")
    kind = spec["BuildingType"]
    if kind in ("Obstacle", "Portal") or not open_section(profile, village, spot["Section"], data):
        raise ValueError("This building or its section is unavailable")
    level = spec.get("Level", 0)
    group = spec["GroupId"]
    if row:
        prev = specs.get(row["SpecId"], {})
        if (
            row["Status"] not in (0, 2)
            or prev.get("GroupId") != group
            or prev.get("Level", -1) + 1 != level
        ):
            raise ValueError("Choose the next level of an available building")
    else:
        allowed_spot = {
            "Facility": "BuildingSpot",
            "SupplyDepot": "BuildingSpot",
            "House": "BuildingSpot",
            "Landmark": "LandmarkSpot",
            "Monument": "MonumentSpot",
        }.get(kind)
        if (
            spot["SpotType"] != allowed_spot
            or spec.get("Section", 0) not in (0, spot["Section"])
            or level > 1
        ):
            raise ValueError("This building cannot be constructed at that location")
        base = next(
            (r for r in specs.values() if r["GroupId"] == group and r.get("Level") == 0), None
        )
        if not base or sum(
            specs.get(r["SpecId"], {}).get("GroupId") == group for r in rows
        ) >= base.get("BuildableCount", 0):
            raise ValueError("This building has reached its placement limit")
        if kind == "Monument" and group not in village["UnlockBuildings"]:
            raise ValueError("Unlock the monument first")
    inn = inn_spec(village, specs)
    if inn["Level"] < spec.get("InnLevel", 0):
        raise ValueError("Upgrade the inn before this building")
    if spec["UpgradeRequirement"]:
        effects = {k: 0 for k in ("Attractiveness", "Population", "BuildMonument")}
        effects["Population"] = constants["DefaultPopulation"]
        effects["BuildMonument"] = sum(
            specs.get(monument, {}).get("BuildingType") == "Monument"
            for monument in village["UnlockBuildings"]
        )
        for building in rows:
            completed = specs.get(building["SpecId"], {})
            for effect in completed.get("Effect", []):
                if effect["Type"] in ("Population", "Attractiveness"):
                    effects[effect["Type"]] += effect["Value"]
        # A deployed hero contributes its native summon-category bonus at an attraction.
        heroes = data.heroes
        roster = {r["Id"]: r for r in profile["User"]["Characters"]}
        for building in rows:
            if specs.get(building["SpecId"], {}).get("BuildingType") == "Attraction":
                for hero_id in building.get("DeployHeroes") or []:
                    hero = roster.get(hero_id, {})
                    category = heroes.get(hero.get("CharacterId"), {}).get("SummonCategory")
                    if category in ("Normal", "Story", "Unique"):
                        effects["Attractiveness"] += constants["RarityAttractivenessBonus"][
                            ("Normal", "Story", "Unique").index(category)
                        ]
        if any(effects.get(r["Type"], -1) < r["Value"] for r in spec["UpgradeRequirement"]):
            raise ValueError("Meet the inn upgrade requirements first")
    duration = spec.get("Time", 0)
    workers = next((a["Amount"] for a in profile["User"]["Assets"] if a["Id"] == WORKER), 0)
    if duration and village["WorkerUsingCount"] >= workers:
        raise ValueError("All village builders are busy")
    farm_state.pay(profile["User"], costs(spec))
    old = json.dumps(row)
    if row is None:
        row = {"Id": ident, "AssetIdx": 0, "DeployVillagers": None, "DeployHeroes": None}
        rows.append(row)
    row.update(
        SpecId=target, Status=1 if duration else 0, EndTime=now + duration if duration else 0
    )
    if duration:
        village["WorkerUsingCount"] += 1
        db.execute("INSERT INTO village_construction_jobs VALUES(?,?,?)", (ident, target, old))
    else:
        finish(row, spec, now)


def finish(row, spec, now):
    harvests = any(e["Type"] == "Item" and e.get("ProductionPeriod", 0) > 0 for e in spec["Effect"])
    row.update(
        SpecId=spec["Id"], Status=2 if harvests else 0, EndTime=now if harvests else 0, AssetIdx=0
    )


def update(db, profile, village, route, body, data):
    from .village_buildings import building

    now = int(time.time())
    ident = body["buildingId"]
    db.execute(
        "CREATE TABLE IF NOT EXISTS village_construction_jobs (id INTEGER PRIMARY KEY,target INTEGER NOT NULL,previous TEXT NOT NULL)"
    )
    if route == START:
        start(db, profile, village, ident, body["buildingSpecId"], data, now)
        return
    row = building(village, ident)
    if row["Status"] != 1 or village["WorkerUsingCount"] < 1:
        raise ValueError("This building has no active construction")
    job = db.execute(
        "SELECT target,previous FROM village_construction_jobs WHERE id=?", (ident,)
    ).fetchone()
    if job is None:
        raise ValueError("This imported construction does not contain its original job record")
    spec = data.buildings.get(job[0])
    if not spec or row["SpecId"] != job[0] or not 0 <= row["EndTime"] <= MAX_TIME:
        raise ValueError("The saved construction job and building disagree")
    if route == CANCEL:
        before = json.loads(job[1])
        if before is None:
            village["Buildings"].remove(row)
        else:
            row.clear()
            row.update(before)
        # Offline cancellation restores only the amounts this job actually charged.
        for cost in costs(spec):
            asset = next((a for a in profile["User"]["Assets"] if a["Id"] == cost["ItemId"]), None)
            if not asset or asset["Amount"] + cost["Amount"] > 0x7FFFFFFF:
                raise ValueError("Cannot refund that building cost")
            asset["Amount"] += cost["Amount"]
            asset["Spent"] -= cost["Amount"]
    else:
        seconds = row["EndTime"] - now
        if seconds > 0 and not body["quickComplete"]:
            raise ValueError("The builder has not finished")
        if seconds > 0:
            spend_gems(profile["User"], price(seconds))
        finish(row, spec, now)
    village["WorkerUsingCount"] -= 1
    db.execute("DELETE FROM village_construction_jobs WHERE id=?", (ident,))
