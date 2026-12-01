# SPDX-License-Identifier: Apache-2.0
"""Handle farm crops, material crafting and building timers."""

import secrets
import time

from guardian_tales.campaigns.campaign import CHARGED_STAMINA, RESERVE_STAMINA
from guardian_tales.summons.summon_payment import spend_gems

from . import farm_state
from .village import INT_MAX, integer

PLANT = "/heavenholdfarm/plant"
MULTI_PLANT = "/heavenholdfarm/multi-plant"
HARVEST = "/heavenholdfarm/harvest"
CRAFT = "/heavenholdfarm/evolve-material"
UPGRADE = "/heavenholdfarm/upgrade-building"
COMPLETE = "/heavenholdfarm/upgrade-complete"
CANCEL = "/heavenholdfarm/upgrade-cancel"
FIELDS = {
    PLANT: {"GardenId", "SeedSpecId"},
    MULTI_PLANT: {"GardenIds", "SeedSpecId"},
    HARVEST: {"GardenIds"},
    CRAFT: {"TargetSpecId", "Amount"},
    UPGRADE: {"BuildingId"},
    COMPLETE: {"BuildingId", "QuickComplete"},
    CANCEL: {"BuildingId"},
}


def crops(user, farm, rules, route, body):
    ids = farm_state.ids([body["GardenId"]] if route == PLANT else body["GardenIds"])
    beds = [farm_state.by_id(farm["Buildings"], i) for i in ids]
    for bed in beds:
        if farm_state.by_id(rules["FarmBuilding"], bed["SpecId"])["BuildingType"] != "Garden":
            raise ValueError("Select farm garden plots")
    # FarmBuildingData.CanHarvest reads the difference between User.UsedStamina
    # (charged + reserve spending) and the counter the plot saved at planting.
    used = sum(a["Spent"] for a in user["Assets"] if a["Id"] in (CHARGED_STAMINA, RESERVE_STAMINA))
    if route == HARVEST:
        rewards = []
        for bed in beds:
            seed = farm_state.by_id(rules["Seeds"], bed["SeedSpecId"])
            if used - bed["CumulativeUsedStamina"] < seed["NeedStamina"]:
                raise ValueError("The crop is still growing")
            rewards.extend(seed["Rewards"])
            bed.update(SeedSpecId=0, CumulativeUsedStamina=0, WorkType=0)
        return {"AddedItems": farm_state.grant(user, rewards, rules["Currencies"])}, True
    seed = farm_state.by_id(rules["Seeds"], body["SeedSpecId"])
    if any(b["SeedSpecId"] or b["WorkType"] for b in beds):
        raise ValueError("The selected plot is occupied")
    farm_state.pay(user, [{"ItemId": seed["Id"], "Amount": len(beds)}])
    for bed in beds:
        planted = seed["Id"]
        if seed.get("SuperSeedItemId"):
            count = farm.get("SuperSeedBonusCount", 0)
            if (
                count >= rules["Constants"]["SuperSeedMaxBonusCount"]
                or secrets.SystemRandom().random() < seed["SuperSeedProbability"]
            ):
                planted = seed["SuperSeedItemId"]
                farm["SuperSeedBonusCount"] = 0
            else:
                farm["SuperSeedBonusCount"] = count + 1
        bed.update(SeedSpecId=planted, CumulativeUsedStamina=used, WorkType=3)
    return {}, True


def building(user, farm, rules, route, body):
    row = farm_state.by_id(farm["Buildings"], body["BuildingId"])
    specs = rules["FarmBuilding"]
    current = farm_state.by_id(specs, row["SpecId"])
    group = [s for s in specs if s["GroupId"] == current["GroupId"]]
    now = int(time.time())
    if route == UPGRADE:
        if row["WorkType"] or row["SeedSpecId"]:
            raise ValueError("This building is already busy")
        target = farm_state.by_id(group, current["Level"] + 1, "Level")
        farm_state.pay(user, target["ResourceCost"])
        duration = target["ConstructTime"]
        # FarmBuildingData.Apply derives the displayed previous level from SpecId.
        row.update(
            SpecId=target["Id"],
            WorkType=1 if duration else 0,
            EndTime=now + duration if duration else 0,
        )
        return {}, bool(target["ResourceCost"])
    if row["WorkType"] != 1:
        raise ValueError("There is no building upgrade in progress")
    if route == CANCEL:
        previous = farm_state.by_id(group, current["Level"] - 1, "Level")
        row.update(SpecId=previous["Id"], WorkType=0, EndTime=0)
        return {
            "AddedItems": farm_state.grant(user, current["ResourceCost"], rules["Currencies"])
        }, bool(current["ResourceCost"])
    if type(body["QuickComplete"]) is not bool:
        raise ValueError("QuickComplete must be a Boolean")
    remaining = max(0, row["EndTime"] - now)
    if remaining and not body["QuickComplete"]:
        raise ValueError("The building upgrade is still in progress")
    if remaining:
        rate = rules["Constants"]["FarmSecPerGem"]
        price = (remaining + rate - 1) // rate
        spend_gems(user, price)
    row.update(WorkType=0, EndTime=0)
    return {}, bool(remaining)


def apply(user, farm, rules, route, body):
    if route in (PLANT, MULTI_PLANT, HARVEST):
        return crops(user, farm, rules, route, body)
    if route != CRAFT:
        return building(user, farm, rules, route, body)
    material = farm_state.by_id(rules["FarmMaterials"], body["TargetSpecId"])
    craft = [s for s in rules["FarmBuilding"] if s["BuildingType"] == "CraftTable"]
    usable = {b["SpecId"] for b in farm["Buildings"] if not b["WorkType"]}
    if not material["ResourceCost"] or not any(
        s["Id"] in usable and s["Level"] >= material["CraftTableLevel"] for s in craft
    ):
        raise ValueError("This material cannot be crafted at the current workshop level")
    amount = body["Amount"]
    if not integer(amount, minimum=1, maximum=INT_MAX):
        raise ValueError("Invalid craft quantity")
    costs = [
        dict(ItemId=r["ItemId"], Amount=r["Amount"] * amount) for r in material["ResourceCost"]
    ]
    farm_state.pay(user, costs)
    return {
        "AddedItems": farm_state.grant(user, [{"ItemId": material["Id"], "Amount": amount}])
    }, True
