# SPDX-License-Identifier: Apache-2.0
"""Handle the statue, arrivals, adoptions and donations using installed Pasture data."""

import secrets
from datetime import datetime, timedelta, timezone

from . import farm_state
from .village import INT_MAX, integer

PRAY = "/pasture/pray-monster/v2"
VISIT = "/pasture/visit-monster"
RELEASE = "/pasture/release-monster"
GIVEAWAY = "/pasture/giveaway-monster"
DONATE = "/pasture/donate"
INTERACT = "/pasture/interact-observation-building"
FIELDS = {
    PRAY: {"PrayRarity"},
    VISIT: {"MonsterId"},
    RELEASE: {"MonsterId"},
    GIVEAWAY: {"MonsterIds"},
    DONATE: {"ItemId", "Amount"},
    INTERACT: {"BuildingSpecId"},
}


def monster_row(ident, spec):
    return {
        "Id": ident,
        "SpecId": spec,
        "Accessory": 0,
        "Affinity": 0,
        "IsRewarded": False,
        "LastAffinityTime": "0001-01-01T00:00:00Z",
    }


def pray(user, saved, rules, rarity):
    if (
        type(rarity) is not int
        or rarity not in (0, 1)
        or not saved["IsTutorial"]
        or saved["WaitingMonsters"]
    ):
        raise ValueError("The pasture statue is unavailable")
    constants = rules["Constants"]
    prefix = "MonsterStatue"
    if not integer(saved["IdCounter"], maximum=INT_MAX - 1):
        raise ValueError("Invalid pasture ID counter")
    farm_state.pay(user, constants[prefix + ("SuperPrayCost" if rarity else "PrayCost")])
    weights = constants[prefix + ("SuperRewardWeight" if rarity else "NormalRewardWeight")]
    tier = secrets.SystemRandom().choices(range(len(weights)), weights=weights, k=1)[0]
    count = saved["PrayCount"]
    if not rarity and count >= constants[prefix + "PrayCeilingCount"]:
        tier = len(weights) - 1
    if not rarity:
        saved["PrayCount"] = 0 if tier == len(weights) - 1 else count + 1
    options = [r for r in rules["PastureMonster"] if r["Rarity"] == tier]
    if not options:
        raise ValueError("Missing pasture monster tier")
    wait = constants[prefix + ("SuperWaitTime" if rarity else "WaitTime")]
    saved["IdCounter"] += 1
    saved["WaitingMonsters"].append(
        {
            "Id": saved["IdCounter"],
            "SpecId": secrets.choice(options)["Id"],
            "PrayRarity": rarity,
            "VisitTime": (datetime.now(timezone.utc) + timedelta(seconds=wait)).isoformat(),
        }
    )
    return {}, True


def apply(user, saved, rules, route, body):
    if route == PRAY:
        return pray(user, saved, rules, body["PrayRarity"])
    if route == VISIT:
        visitor = farm_state.by_id(saved["WaitingMonsters"], body["MonsterId"])
        house = next(
            (
                r
                for r in rules["PastureBuilding"]
                if r["BuildingType"] == "MonsterHouse" and r["Level"] == saved["HouseLevel"]
            ),
            None,
        )
        arrival = datetime.fromisoformat(visitor["VisitTime"].replace("Z", "+00:00"))
        if (
            arrival.tzinfo is None
            or arrival > datetime.now(timezone.utc)
            or not house
            or len(saved["Monsters"]) >= house["StorageAmount"]
        ):
            raise ValueError("Monster has not arrived or the house is full")
        saved["WaitingMonsters"].remove(visitor)
        saved["Monsters"].append(monster_row(visitor["Id"], visitor["SpecId"]))
    elif route == RELEASE:
        saved["Monsters"].remove(farm_state.by_id(saved["Monsters"], body["MonsterId"]))
    elif route == GIVEAWAY:
        ids = farm_state.ids(body["MonsterIds"])
        monsters = [farm_state.by_id(saved["Monsters"], i) for i in ids]
        box = rules["GiveawayBox"]
        candidate = (box or {}).get("DropItems", {}).get("Candidate", {})
        items = candidate.get("Items", [])
        if not items or candidate.get("MinCount") != 1 or candidate.get("MaxCount") != 1:
            raise ValueError("Missing pasture giveaway drop table")
        rewards = secrets.SystemRandom().choices(
            [r["Item"] for r in items], weights=[r["Probability"] for r in items], k=len(monsters)
        )
        for monster in monsters:
            saved["Monsters"].remove(monster)
        return {"AddedItems": farm_state.grant(user, rewards)}, True
    elif route == DONATE:
        if (
            body["ItemId"] not in rules["Constants"]["DonationItem"]
            or body["Amount"] != rules["Constants"]["DonationItemCount"]
        ):
            raise ValueError("Invalid donation")
        farm_state.pay(user, [body])
        return {}, True
    elif route == INTERACT:
        if body["BuildingSpecId"] not in saved["ObservationBuilding"]:
            raise ValueError("Observation building is not placed")
        farm_state.pay(
            user, [{"ItemId": 70027, "Amount": rules["Constants"]["PastureInteractiveActionCost"]}]
        )
        return {}, True
    return {}, False
