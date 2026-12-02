# SPDX-License-Identifier: Apache-2.0
"""Manage buildings and feature portals on the pre-World 19 Heavenhold board."""

import json
import random
import time
from functools import lru_cache

from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import grant, save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.heroes.guardian_level import current_index
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.summons.summon_draw import load_draw_catalog
from guardian_tales.summons.summon_payment import spend_gems

from . import farm_state, legacy_heavenhold
from .village import MAX_REVISION, MAX_TIME, integer
from .village_construction import WORKER, costs, price

REMOVE = "/heavenhold/remove"
SWAP = "/heavenhold/swap-building"
START = "/heavenhold/upgrade-building"
CANCEL = "/heavenhold/upgrade-cancel"
COMPLETE = "/heavenhold/upgrade-complete"
UNLOCK = "/heavenhold/unlock-portal"
UPGRADE_PORTAL = "/heavenhold/upgrade-portal"
FIELDS = {
    REMOVE: {"DeployId"},
    SWAP: {"DeployId1", "DeployId2"},
    START: {"BuildingId", "BuildingSpecId"},
    CANCEL: {"BuildingId"},
    COMPLETE: {"BuildingId", "EndTime", "ServerTime", "QuickComplete"},
    UNLOCK: {"BuildingId"},
    UPGRADE_PORTAL: {"BuildingId"},
}
ROUTES = tuple(FIELDS)
LANDMARKS = {
    "Park",
    "Shop",
    "StatueSquare",
    "JemPond",
    "StaminaPlant",
    "TowerOfForce",
    "TowerOfWill",
}
PLOTS = {"BuildingSpot", "LandmarkSpot"}


@lru_cache(maxsize=1)
def catalog(data):
    tables = source_tables(data)
    specs = {r["Id"]: r for r in json.loads(tables["heavenholddeploydata"][1])}
    return dict(
        specs=specs,
        plots={r["Id"]: specs[r["SpecId"]] for r in json.loads(tables["heavenholdspot"][1])},
        levels={
            (r["GroupId"], r["Level"]): r
            for r in specs.values()
            if r.get("BuildingType") in LANDMARKS | {"Inn", "Manufacture"}
        },
        features={r["Id"]: r for r in json.loads(tables["unlockfeature"][1])},
        guardians=(
            sorted(
                json.loads(tables["guardianlevel"][1])["GuardianLevel"], key=lambda r: r["Level"]
            )
            if "guardianlevel" in tables
            else []
        ),
        drops=(
            json.loads(tables["lobbyvillage"][1])["Candidate"] if "lobbyvillage" in tables else []
        ),
        heroes=(
            {r["Id"]: r.get("OriginId", r["Id"]) for r in json.loads(tables["heroes"][1])}
            if "heroes" in tables
            else {}
        ),
    )


def plot_type(spec):
    kind = spec.get("BuildingType")
    if kind in LANDMARKS:
        return "LandmarkSpot"
    return "BuildingSpot" if kind == "Manufacture" else None


def build(state, row, spec, requested, data, user, now):
    target = data["specs"].get(requested, {})
    kind = spec.get("BuildingType")
    inn_level = max(
        (
            s["Level"]
            for r in state["DeployData"]
            if (s := data["specs"][r["SpecId"]]).get("BuildingType") == "Inn"
        ),
        default=0,
    )
    if kind in PLOTS:
        if target.get("Level") != 0 or plot_type(target) != kind:
            raise ValueError("Choose a level-zero blueprint for the selected plot")
        if inn_level < max(spec.get("InnLevel", 0), target.get("InnLevel", 0)):
            raise ValueError("Upgrade the inn before using this plot or blueprint")
        placed = sum(
            data["specs"][r["SpecId"]].get("GroupId") == target["GroupId"]
            for r in state["DeployData"]
        )
        if placed >= target.get("BuildableCount", 0):
            raise ValueError("This building has reached its placement limit")
        cost_spec = target
    else:
        if kind not in LANDMARKS | {"Manufacture", "Inn"} or target != data["levels"].get(
            (spec["GroupId"], spec["Level"] + 1)
        ):
            raise ValueError("Choose this building's next upgrade")
        if kind != "Inn" and target["Level"] > inn_level:
            raise ValueError("Upgrade the inn before this building")
        cost_spec = spec
    final = data["levels"].get((cost_spec["GroupId"], cost_spec["Level"] + 1))
    duration = cost_spec.get("Time", 0)
    if final is None or not integer(duration):
        raise ValueError("No construction schedule for the next level")
    if duration:
        worker = next((a["Amount"] for a in user["Assets"] if a["Id"] == WORKER), 0)
        if state["WorkerUsingCount"] >= worker:
            raise ValueError("All Heavenhold builders are busy")
    farm_state.pay(user, costs(cost_spec))
    row.update(
        SpecId=cost_spec["Id"] if duration else final["Id"],
        WorkType=int(bool(duration)),
        EndTime=now + duration if duration else 0,
    )
    state["WorkerUsingCount"] += int(bool(duration))


def finish(state, row, spec, body, data, user, cancel, now):
    if row["WorkType"] != 1 or state["WorkerUsingCount"] < 1:
        raise ValueError("This plot has no active construction")
    target = data["levels"].get((spec.get("GroupId"), spec.get("Level", -1) + 1))
    if target is None or not integer(row["EndTime"], MAX_TIME, 1):
        raise ValueError("The saved construction has no matching building or timer")
    if cancel:
        new_id = row["SpecId"] if spec["Level"] else data["plots"][row["Id"]]["Id"]
    else:
        if body["EndTime"] != row["EndTime"]:
            raise ValueError("The completion request belongs to a different construction timer")
        remaining = row["EndTime"] - now
        if remaining > 0:
            if not body["QuickComplete"]:
                raise ValueError("Construction is still in progress")
            spend_gems(user, price(remaining))
        new_id = target["Id"]
    row.update(SpecId=new_id, WorkType=0, EndTime=0)
    state["WorkerUsingCount"] -= 1


def swap(state, first, second, data):
    if first["Id"] == second["Id"] or second["WorkType"]:
        raise ValueError("Choose a distinct unoccupied worker location")
    a, b = (data["specs"][r["SpecId"]] for r in (first, second))
    source_plot = data["plots"][first["Id"]]
    dest_plot = data["plots"][second["Id"]]
    kind = plot_type(a)
    if not kind or source_plot.get("BuildingType") != kind or dest_plot.get("BuildingType") != kind:
        raise ValueError("These two building locations are incompatible")
    empty = b.get("BuildingType") in PLOTS
    if empty:
        inn = next(
            data["specs"][r["SpecId"]]
            for r in state["DeployData"]
            if data["specs"][r["SpecId"]].get("BuildingType") == "Inn"
        )
        if inn["Level"] < b.get("InnLevel", 0):
            raise ValueError("The target plot is still locked")
    elif plot_type(b) != kind:
        raise ValueError("This target cannot be moved")
    first["SpecId"], second["SpecId"] = (source_plot["Id"] if empty else b["Id"]), a["Id"]
    first["EndTime"], second["EndTime"] = (0 if empty else second["EndTime"]), first["EndTime"]


def portal(profile, row, spec, data, upgrade, now):
    required = data["features"].get(spec.get("UnlockFeatureId"), {})
    target = data["specs"].get(spec["Id"] + 1, {})
    if (
        spec.get("DeployType") != "Portal"
        or target.get("DeployType") != "Portal"
        or target.get("GroupId") != spec.get("GroupId")
    ):
        raise ValueError("This portal has no further unlock")
    region = required.get("Value", {})
    threshold = region.get("KakaoGlobal", region.get("Default"))
    if upgrade:
        levels = data["guardians"]
        if (
            spec.get("PopupType") != "GuardianBaseCamp"
            or required.get("Type") != "GuardianLevel"
            or not levels
            or levels[current_index(levels, profile["User"].get("GuardianExperience", 0))]["Level"]
            < threshold
        ):
            raise ValueError("The Base Camp requires the indicated Guardian Level")
    elif (
        spec.get("PortalType") != "Closed"
        or required.get("Type") != "QuestClear"
        or not any(
            q["Id"] == threshold and q["Grade"] >= 0
            for q in profile["UserProgress"]["QuestProgresses"]
        )
    ):
        raise ValueError("Clear this sealed portal's prerequisite quest first")
    row["SpecId"] = target["Id"]
    if not upgrade and target.get("PopupType") == "GuardianBaseCamp":
        row["EndTime"] = now


def remove(account, profile, row, spec, data):
    original = data["plots"][row["Id"]]
    kind = spec.get("BuildingType")
    added = []
    if spec.get("DeployType") == "Obstacle" and original.get("BuildingType") == "ObstacleSpot":
        farm_state.pay(profile["User"], costs(spec))
        reward, ident = spec.get("RewardType"), spec["RewardId"]
        if reward == "Hero":
            if any(
                data["heroes"].get(r["CharacterId"], r["CharacterId"]) == ident
                for r in profile["User"]["Characters"]
            ):
                draw = load_draw_catalog(account.references)
                category = draw["heroes"][str(ident)]["category"]
                currency = draw["hero_crystal_asset_id"]
                added = farm_state.grant(
                    profile["User"],
                    [dict(ItemId=currency, Amount=draw["duplicate_crystals"][category])],
                    {currency},
                )
            else:
                grant(account, profile, [{"CharacterId": ident, "Level": 1}])
        elif reward == "PopUpItem":
            added = grant_item(account, profile["User"], ident, spec["RewardAmount"])
        elif reward == "RandomItem":
            pool = [r for r in data["drops"] if r["GroupId"] == ident]
            if not pool or any(not 0 <= r["Probability"] <= 1 for r in pool):
                raise ValueError("The original obstacle's reward pool is unavailable")
            for candidate in pool:
                if random.random() < candidate["Probability"]:
                    added += grant_item(
                        account,
                        profile["User"],
                        candidate["ItemId"],
                        candidate["Amount"],
                        candidate.get("Level", 0),
                    )
        else:
            raise ValueError("Unknown legacy obstacle reward")
    elif not plot_type(spec) or kind == "Park" or original.get("BuildingType") != plot_type(spec):
        raise ValueError("This building cannot be demolished")
    row.update(SpecId=original["Id"], EndTime=0, WorkType=0)
    return added


def handle(account, route, body, operation_id):
    if (
        route not in FIELDS
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or not isinstance(body, dict)
        or set(body) != FIELDS[route]
        or not legacy_heavenhold.available(account)
        or any(
            not integer(v, MAX_TIME if k in {"EndTime", "ServerTime"} else 0x7FFFFFFF, 1)
            for k, v in body.items()
            if k != "QuickComplete"
        )
        or (route == COMPLETE and type(body["QuickComplete"]) is not bool)
    ):
        raise ValueError("Invalid or unavailable original Heavenhold building action")
    db = account.db
    encoded = json.dumps([route, body], sort_keys=True, separators=(",", ":"))
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS legacy_building_requests (id TEXT PRIMARY KEY, request TEXT NOT NULL)"
        )
        prior = db.execute(
            "SELECT request FROM legacy_building_requests WHERE id=?", (operation_id,)
        ).fetchone()
        state = legacy_heavenhold.current(account)
        profile = account.profile()
        user = profile["User"]
        ident = body.get("BuildingId", body.get("DeployId", body.get("DeployId1")))
        row = farm_state.by_id(state["DeployData"], ident)
        result = {
            legacy_heavenhold.RESOURCE: state,
            "User": user,
            "DeployData": row,
            "AddedItems": [],
        }
        if prior:
            if prior != (encoded,):
                raise ValueError("Building operation identity was reused for another request")
            return result
        data = catalog(account.references.read_bytes("static_data_get.bin"))
        spec = data["specs"].get(row["SpecId"], {})
        if (
            not spec
            or ident not in data["plots"]
            or row["WorkType"]
            and route not in (CANCEL, COMPLETE)
        ):
            raise ValueError("The selected Heavenhold location is unavailable")
        now = int(time.time())
        revision = user["Cas"]
        if route == START:
            build(state, row, spec, body["BuildingSpecId"], data, user, now)
        elif route in (CANCEL, COMPLETE):
            finish(state, row, spec, body, data, user, route == CANCEL, now)
        elif route == SWAP:
            swap(state, row, farm_state.by_id(state["DeployData"], body["DeployId2"]), data)
        elif route == REMOVE:
            result["AddedItems"] = remove(account, profile, row, spec, data)
        else:
            portal(profile, row, spec, data, route == UPGRADE_PORTAL, now)
        if not integer(revision, MAX_REVISION - 1):
            raise ValueError("Invalid legacy inventory revision")
        user["Cas"] = revision + 1
        save_profile(account, profile)
        legacy_heavenhold.write(db, state)
        db.execute("INSERT INTO legacy_building_requests VALUES(?,?)", (operation_id, encoded))
        return result
