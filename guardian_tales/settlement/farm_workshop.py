# SPDX-License-Identifier: Apache-2.0
"""Use farm building variants and blueprints, cook fish and host home parties."""

from . import farm_fishing, farm_state
from .village import INT_MAX, integer

BASE = farm_fishing.BASE
POT = BASE + "craft-mysterypot-recipe"
PARTY = BASE + "summon-villager/v2"
SINGLE_PARTY = BASE + "summon-villager"
BLUEPRINT = BASE + "use-blueprint"
VARIANT = BASE + "change-building"
FIELDS = {
    POT: {"RecipeId", "MaterialIds"},
    PARTY: {"Count"},
    SINGLE_PARTY: set(),
    BLUEPRINT: set(),
    VARIANT: {"BuildingId", "ChangeBuildingSpecId"},
}


def craft(user, farm, rules, body):
    recipe = farm_state.by_id(rules["FarmRecipe"], body["RecipeId"])
    constants = rules["Constants"]
    ids = farm_state.ids(body["MaterialIds"])
    if (
        len(ids) > constants["RecipeMaterialLimit"]
        or recipe["Material"] != "Fish"
        or not farm_fishing.active_level(farm, rules, "MysteryPot")
        or recipe["RequiredRodRarity"] > farm_fishing.rod_rarity(user, rules)
    ):
        raise ValueError("This Mystery Pot recipe or selection is unavailable")
    points = 0
    for ident in ids:
        fish = farm_state.by_id(farm["FishInventory"], ident)
        if fish.get("Locked") or fish.get("Floor", 0):
            raise ValueError("Select unlocked icebox fish as ingredients")
        spec = farm_state.by_id(rules["FarmFish"], fish["SpecId"])
        points += recipe["RarityPoint"][spec["Rarity"]]
    rewards = []
    rng = farm_fishing.RNG
    if rng.random() < constants["RecipeAccidentRate"]:
        result = 1
        rewards.append({"ItemId": recipe["AccidentItemId"], "Amount": recipe["AccidentCount"]})
    elif rng.random() * 100 < points:
        result = 3 if rng.random() < constants["RecipeGreatSuccessRate"] else 2
        amount = recipe["Count"] * (constants["RecipeGreatSuccessFactor"] if result == 3 else 1)
        rewards.append({"ItemId": recipe["ItemId"], "Amount": amount})
    else:
        result = 0
    for reward in rewards:
        if (
            farm_fishing.owned(user, reward["ItemId"]) + reward["Amount"]
            > constants["FishingBaitLimit"]
        ):
            raise ValueError("Crafted bait would exceed the inventory limit")
    farm["FishInventory"] = [f for f in farm["FishInventory"] if f["Id"] not in ids]
    return {"CraftResult": result, "AddedItems": farm_state.grant(user, rewards)}, bool(rewards)


def party(user, farm, rules, count):
    if not integer(
        count, minimum=1, maximum=rules["PartyCountLimit"] or 1
    ) or not farm_fishing.active_level(farm, rules, "HomeParty"):
        raise ValueError("A home party requires its building and a valid hosting count")
    constants = rules["Constants"]
    farm_state.pay(
        user,
        [
            dict(ItemId=c["ItemId"], Amount=c["Amount"] * count)
            for c in constants["HomePartyHostCost"]
        ],
    )
    remaining = [
        s["Id"]
        for s in rules["FarmVillager"]
        if s["VillagerType"] == "Normal" and s["Id"] not in farm["Villagers"]
    ]
    rewards = []
    best = 2
    for _ in range(count):
        if farm.get("VillagerSummonCount", 0) >= constants["FarmVillagerSummonCeilingCount"]:
            tier = 0
        else:
            tier = farm_fishing.RNG.choices(range(3), constants["FarmVillagerRewardWeight"])[0]
        best = min(best, tier)
        if tier == 0:
            farm["VillagerSummonCount"] = 0
            if remaining:
                npc = farm_fishing.RNG.choice(remaining)
                remaining.remove(npc)
                farm["Villagers"].append(npc)
            else:
                rewards.append(farm_fishing.draw_reward(constants["FarmVillagerTier1SubReward"]))
        else:
            farm["VillagerSummonCount"] = farm.get("VillagerSummonCount", 0) + 1
            if tier == 1:
                rewards.append(farm_fishing.draw_reward(constants["FarmVillagerTier2Reward"]))
    return {"Tier": best, "AddedItems": farm_state.grant(user, rewards, rules["Currencies"])}, True


def blueprints(user, farm, rules):
    available = {s["Id"]: s for s in rules["FarmBlueprints"]}
    consumed = False
    for stack in user["ItemStackables"]:
        spec = available.get(stack["ItemId"])
        if not spec or stack.get("Locked") or stack["Amount"] < 1:
            continue
        group = str(spec["FarmBuildingGroupId"])
        count = (
            farm["ExtraBuildingCount"].get(group, 0)
            + stack["Amount"] * spec["AddFarmBuildableCount"]
        )
        if not integer(count, minimum=1, maximum=INT_MAX):
            raise ValueError("Invalid blueprint building allowance")
        farm["ExtraBuildingCount"][group] = count
        stack["Amount"] = 0
        consumed = True
    return {}, consumed


def apply(user, farm, rules, route, body):
    if route == POT:
        return craft(user, farm, rules, body)
    if route in (PARTY, SINGLE_PARTY):
        return party(user, farm, rules, body.get("Count", 1))
    if route == BLUEPRINT:
        return blueprints(user, farm, rules)
    building = farm_state.by_id(farm["Buildings"], body["BuildingId"])
    current = farm_state.by_id(rules["FarmBuilding"], building["SpecId"])
    target = farm_state.by_id(rules["FarmBuilding"], body["ChangeBuildingSpecId"])
    if (
        building["WorkType"]
        or current["GroupId"] != target["GroupId"]
        or current["Level"] != target["Level"]
    ):
        raise ValueError("The chosen variant does not belong to this building and level")
    building["SpecId"] = target["Id"]
    return {}, False
