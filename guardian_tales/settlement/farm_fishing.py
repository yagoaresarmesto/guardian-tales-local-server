# SPDX-License-Identifier: Apache-2.0
"""Heavenhold Farm fishing casts, aquarium storage and collection rewards."""

import json
import random
from collections import Counter

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.campaigns.campaign import FREE_GEMS

from . import farm_state
from .village import INT_MAX, integer

BASE = "/heavenholdfarm/"
CAST = BASE + "use-bait"
CATCH = BASE + "catch-fish"
MOVE = BASE + "move-fish"
DISPOSE = BASE + "dispose-fish"
THEME = BASE + "change-aquarium-theme"
ALL = BASE + "collection-all"
UPDATED = BASE + "collection-updated"
CLAIM = BASE + "collection-claim-fishes"
FIELDS = {
    CAST: {"ItemId"},
    CATCH: {"Fish"},
    MOVE: {"MoveFishes"},
    THEME: {"Floor", "ItemId"},
    DISPOSE: {"FishIds", "IsSell"},
    CLAIM: {"FishSpecIds", "IsMax"},
}
FISH_COIN = 70025
RNG = random.SystemRandom()


def collection(db):
    row = db.execute("SELECT data FROM farm_fish_collection WHERE id=1").fetchone()
    if row:
        return json.loads(row[0])
    return preserved_read(db, ALL) or {"FishCollections": {}, "NewFishes": [], "MaxFishes": []}


def save_collection(db, book):
    db.execute("INSERT OR REPLACE INTO farm_fish_collection VALUES(1,?)", (json.dumps(book),))


def owned(user, item):
    return sum(s["Amount"] for s in user["ItemStackables"] if s["ItemId"] == item)


def rod_rarity(user, rules):
    return max(
        (
            r["Rarity"]
            for r in rules["FishingTools"]
            if r["FishingToolType"] == "Rod" and owned(user, r["Id"])
        ),
        default=-1,
    )


def active_level(farm, rules, kind):
    usable = {b["SpecId"] for b in farm["Buildings"] if not b.get("WorkType")}
    return max(
        (
            r["Level"]
            for r in rules["FarmBuilding"]
            if r["BuildingType"] == kind and r["Id"] in usable
        ),
        default=0,
    )


def icebox_space(farm, constants):
    return (
        len(farm["FishInventory"]) < constants["FishingInventoryLimit"]
        and sum(f.get("Floor", 0) == 0 for f in farm["FishInventory"])
        < constants["IceboxInventoryLimit"]
    )


def candidate(rules, bait):
    species = [s for s in rules["FarmFish"] if s["Habitat"] == "Farm"]
    if RNG.random() < rules["Constants"]["FishingFailWeight"]:
        pool = [s for s in species if s["FishType"] == "Fail"]
        if pool:
            return RNG.choice(pool)
    buckets = []
    weights = []
    for rarity, weight in enumerate(bait["FishRate"]):
        fish = [
            s
            for s in species
            if s["FishType"] == "Fish" and s["EatNormal"] and s["Rarity"] == rarity
        ]
        if fish and weight > 0:
            buckets.append(fish)
            weights.append(weight)
    special = [s for s in species if s["Id"] in (bait.get("SpecialFishIds") or ())]
    if special and bait["SpecialRate"] > 0:
        buckets.append(special)
        weights.append(bait["SpecialRate"])
    if not buckets:
        raise ValueError("This bait has no catchable species")
    spec = RNG.choice(RNG.choices(buckets, weights)[0])
    if spec["EatNormal"] and RNG.random() < bait.get("IrregularRate", 0):
        variants = [s for s in species if s["GroupId"] == spec["GroupId"] and s["Id"] != spec["Id"]]
        if variants:
            spec = RNG.choice(variants)
    return spec


def cast(db, user, farm, rules, item):
    bait = farm_state.by_id(rules["FishingTools"], item)
    if bait["FishingToolType"] != "Bait" or bait["Rarity"] > rod_rarity(user, rules):
        raise ValueError("This bait requires an available fishing rod of sufficient rarity")
    if not icebox_space(farm, rules["Constants"]):
        raise ValueError("The icebox is full")
    farm_state.pay(user, [{"ItemId": item, "Amount": 1}])
    # A new cast replaces missed bites. Never reuse their IDs for a later cast.
    last = db.execute("SELECT last_id FROM farm_cast WHERE id=1").fetchone()
    first = max([last[0] if last else 0, *(f["Id"] for f in farm["FishInventory"])]) + 1
    if first > INT_MAX - 4:
        raise ValueError("Farm fish ID space is exhausted")
    offered = []
    for ident in range(first, first + 5):
        spec = candidate(rules, bait)
        offered.append(
            {
                "Id": ident,
                "SpecId": spec["Id"],
                "Size": RNG.randint(spec["MinLength"], spec["MaxLength"]),
                "Floor": 0,
                "Locked": False,
            }
        )
    db.execute(
        "INSERT OR REPLACE INTO farm_cast VALUES(1,?,?)", (offered[-1]["Id"], json.dumps(offered))
    )
    return {"Fishes": offered}, True


def catch(db, farm, rules, submitted):
    if not isinstance(submitted, dict) or not integer(submitted.get("Id"), minimum=1):
        raise ValueError("Invalid fish")
    row = db.execute("SELECT candidates FROM farm_cast WHERE id=1").fetchone()
    fish = farm_state.by_id(json.loads(row[0]) if row else [], submitted["Id"])
    if not all(integer(submitted.get(k)) and fish[k] == submitted[k] for k in ("SpecId", "Size")):
        raise ValueError("Fish does not match the current cast")
    spec = farm_state.by_id(rules["FarmFish"], fish["SpecId"])
    if spec["FishType"] != "Fish" or not icebox_space(farm, rules["Constants"]):
        raise ValueError("This fish cannot be added to the icebox")
    db.execute("UPDATE farm_cast SET candidates='[]' WHERE id=1")
    farm["FishInventory"].append(fish)
    if spec.get("KnowledgeVisible"):
        book = collection(db)
        entries = book["FishCollections"]
        group = spec["GroupId"]
        previous = entries.get(str(group), -1)
        for key in (group, spec["Id"]):
            entries[str(key)] = max(previous, fish["Size"], entries.get(str(key), -1))
        if previous == -1:
            book.setdefault("NewFishes", []).append(group)
        if previous < spec["MaxLength"] == fish["Size"]:
            book.setdefault("MaxFishes", []).append(group)
        save_collection(db, book)
    return {}, False


def move(farm, rules, moves):
    if not isinstance(moves, dict) or not moves:
        raise ValueError("Expected aquarium floors and fish IDs")
    max_floor = active_level(farm, rules, "Aquarium")
    changed = {}
    for floor, ids in moves.items():
        if not isinstance(floor, str) or floor not in {str(i) for i in range(max_floor + 1)}:
            raise ValueError("Aquarium floor is unavailable")
        for ident in farm_state.ids(ids):
            if ident in changed:
                raise ValueError("Fish was moved twice")
            fish = farm_state.by_id(farm["FishInventory"], ident)
            fish["Floor"] = int(floor)
            changed[ident] = fish
    constants = rules["Constants"]
    for floor, count in Counter(f["Floor"] for f in farm["FishInventory"]).items():
        cap = constants["AquariumInvenCount"] if floor else constants["IceboxInventoryLimit"]
        if count > cap:
            raise ValueError("The destination floor is full")
    return {"Fishes": list(changed.values())}, False


def draw_reward(table):
    options = table["Candidate"]["Items"]
    return RNG.choices([r["Item"] for r in options], [r["Probability"] for r in options])[0]


def dispose(user, farm, rules, ids, sell):
    if type(sell) is not bool:
        raise ValueError("IsSell must be a Boolean")
    constants = rules["Constants"]
    ids = farm_state.ids(ids)
    if len(ids) > constants["FishSellLimit" if sell else "FishReleaseLimit"]:
        raise ValueError("Too many fish selected")
    fish = [farm_state.by_id(farm["FishInventory"], i) for i in ids]
    if any(f.get("Locked") for f in fish):
        raise ValueError("Unlock the selected fish first")
    if sell:
        coins = sum(farm_state.by_id(rules["FarmFish"], f["SpecId"])["Price"] for f in fish)
        wallet = next((a["Amount"] for a in user["Assets"] if a["Id"] == FISH_COIN), 0)
        if wallet + coins > constants["FishingCoinLimit"]:
            raise ValueError("Fishing coin capacity would be exceeded")
        rewards = [{"ItemId": FISH_COIN, "Amount": coins}] if coins else []
    else:
        rewards = [draw_reward(constants["FishReleaseReward"]) for _ in fish]
    added = farm_state.grant(user, rewards, rules["Currencies"])
    farm["FishInventory"] = [f for f in farm["FishInventory"] if f["Id"] not in ids]
    return {"AddedItems": added}, bool(added)


def claim(db, user, rules, body):
    ids = farm_state.ids(body["FishSpecIds"])
    if type(body["IsMax"]) is not bool:
        raise ValueError("IsMax must be a Boolean")
    book = collection(db)
    pending = book["MaxFishes" if body["IsMax"] else "NewFishes"]
    if not set(ids) <= set(pending):
        raise ValueError("This fish book reward is unavailable")
    field = "MaximumSizeReward" if body["IsMax"] else "AcquiredReward"
    gems = sum(farm_state.by_id(rules["FarmFish"], i).get(field, 0) for i in ids)
    pending[:] = [i for i in pending if i not in ids]
    save_collection(db, book)
    rewards = [{"ItemId": FREE_GEMS, "Amount": gems}] if gems else []
    return {"AddedItems": farm_state.grant(user, rewards, rules["Currencies"])}, bool(rewards)


def apply(db, user, farm, rules, route, body):
    if route == CAST:
        return cast(db, user, farm, rules, body["ItemId"])
    if route == CATCH:
        return catch(db, farm, rules, body["Fish"])
    if route == MOVE:
        return move(farm, rules, body["MoveFishes"])
    if route == DISPOSE:
        return dispose(user, farm, rules, body["FishIds"], body["IsSell"])
    if route == CLAIM:
        return claim(db, user, rules, body)
    item = farm_state.by_id(rules["FishingTools"], body["ItemId"])
    floor = body["Floor"]
    if (
        item["FishingToolType"] != "Theme"
        or not integer(floor, minimum=1, maximum=active_level(farm, rules, "Aquarium"))
        or (item.get("Name") != "aquarium_theme_default" and not owned(user, item["Id"]))
    ):
        raise ValueError("This aquarium theme or floor is unavailable")
    themes = [r for r in farm["Aquariums"] if r["Id"] != floor]
    farm["Aquariums"] = [*themes, {"Id": floor, "ThemeSpecId": item["Id"]}]
    return {}, False
