# SPDX-License-Identifier: Apache-2.0
"""Shared Heavenhold resources and atomic offline farm/pasture operations."""

import json
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer


@lru_cache(maxsize=1)
def catalog(body):
    tables = source_tables(body)
    if "heavenholddata" not in tables:
        raise ValueError("The Heavenhold tables are missing from the installed content")
    data = json.loads(tables["heavenholddata"][1])
    items = json.loads(tables.get("items", (None, "[]"))[1])
    data["PastureFood"] = [r for r in items if r.get("Type") == "pasturefood"]
    data["Seeds"] = [r for r in items if r.get("Type") == "seed"]
    data["FarmMaterials"] = [r for r in items if r.get("Type") == "farmmaterial"]
    data["FishingTools"] = [r for r in items if r.get("Type") == "fishingtool"]
    data["FarmBlueprints"] = [r for r in items if r.get("Type") == "farmblueprint"]
    data["PartyCountLimit"] = json.loads(tables.get("constants", (None, "{}"))[1]).get(
        "NumSlideMaxCount"
    )
    data["Currencies"] = {r["Id"] for r in items if r.get("Type") == "goods"}
    data["MaterialStorage"] = {
        r["Id"]: r["FarmMaterialStorage"] for r in items if r.get("FarmMaterialStorage")
    }
    giveaway = data["Constants"].get("MonsterGiveAwayReward")
    data["GiveawayBox"] = next((r for r in items if r["Id"] == giveaway), None)
    return data


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS farm_cast "
        "(id INTEGER PRIMARY KEY CHECK(id=1), last_id INTEGER NOT NULL, candidates TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS farm_fish_collection (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS farm_obstacle_regrowth (slot INTEGER PRIMARY KEY, due INTEGER NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS heavenhold_requests "
        "(operation_id TEXT PRIMARY KEY, route TEXT, body TEXT, extras TEXT, inventory INTEGER)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS pasture_collection (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)"
    )


def by_id(rows, ident, field="Id"):
    match = next((r for r in rows if r[field] == ident), None)
    if match is None:
        raise ValueError(f"Unknown Heavenhold {field} {ident}")
    return match


def ids(values):
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= 1024
        or not all(integer(value, minimum=1) for value in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError("Select distinct, positive IDs")
    return values


def pay(user, costs):
    for cost in costs:
        ident, amount = cost["ItemId"], cost["Amount"]
        if not integer(amount, minimum=1):
            raise ValueError("Invalid Heavenhold cost")
        currency = next((r for r in user["Assets"] if r["Id"] == ident), None)
        if currency is not None:
            if not integer(currency["Amount"], minimum=amount) or not integer(
                currency["Spent"], minimum=-INT_MAX - 1, maximum=INT_MAX - amount
            ):
                raise ValueError("Insufficient Heavenhold currency or invalid spending counter")
            currency["Amount"] -= amount
            currency["Spent"] += amount
            continue
        stacks = [r for r in user["ItemStackables"] if r["ItemId"] == ident and r["Amount"]]
        if (
            len(stacks) != 1
            or stacks[0].get("Locked")
            or not integer(stacks[0]["Amount"], minimum=amount)
        ):
            raise ValueError(f"Insufficient available material {ident}")
        stacks[0]["Amount"] -= amount


def grant(user, rewards, currencies=()):
    assets = {r["Id"]: r for r in user["Assets"]}
    for reward in rewards:
        key = reward["ItemId"]
        if key in currencies and key not in assets:
            assets[key] = {"Id": key, "Amount": 0, "Spent": 0, "MaxAdj": 0, "NextCharge": None}
            user["Assets"].append(assets[key])
    return [
        grant_reward(
            user,
            assets,
            {
                "item_id": r["ItemId"],
                "amount": r["Amount"],
                "storage": "asset" if r["ItemId"] in assets else "stackable",
            },
        )
        for r in rewards
    ]


def transaction(account, route, body, operation_id, resource, initial, apply):
    if account.needs_prologue():
        raise ValueError("Complete the prologue before visiting Heavenhold")
    if not isinstance(operation_id, str) or not 1 <= len(operation_id) <= 200:
        raise ValueError("Missing Heavenhold operation identity")
    db = account.db
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"))
    rules = catalog(account.references.read_bytes("static_data_get.bin"))
    with db:
        db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        user = profile["User"]
        saved = profile.get(resource)
        if saved is None:
            saved = initial(user["Id"], rules)
        if not isinstance(saved, dict) or saved.get("UserId") != user["Id"]:
            raise ValueError("Invalid saved Heavenhold owner")
        receipt = db.execute(
            "SELECT route,body,extras,inventory FROM heavenhold_requests WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        if receipt:
            if receipt[:2] != (route, encoded):
                raise ValueError("Heavenhold request identity was reused with different data")
            extras, inventory = json.loads(receipt[2]), receipt[3]
        else:
            extras, inventory = apply(user, saved, rules, route, body)
            if inventory:
                if not integer(user["Cas"], maximum=MAX_REVISION - 1):
                    raise ValueError("Heavenhold inventory revision overflow")
                user["Cas"] += 1
            profile[resource] = saved
            save_profile(account, profile)
            db.execute(
                "INSERT INTO heavenhold_requests VALUES(?,?,?,?,?)",
                (operation_id, route, encoded, json.dumps(extras), inventory),
            )
        result = {resource: saved, **extras}
        if inventory:
            result["User"] = {
                k: user[k] for k in ("Id", "Cas", "Assets", "ItemIdCounter", "ItemStackables")
            }
        return result


def read(account, body, resource, initial, rules=None):
    if (
        account.needs_prologue()
        or not isinstance(body, dict)
        or set(body) != {"IsPartial"}
        or type(body["IsPartial"]) is not bool
    ):
        raise ValueError("Heavenhold entry requires a local account and Boolean IsPartial")
    profile = account.profile()
    user_id = profile["User"]["Id"]
    saved = profile.get(resource)
    if saved is None:
        saved = initial(user_id, rules)
    if not isinstance(saved, dict) or saved.get("UserId") != user_id:
        raise ValueError("Invalid saved Heavenhold owner")
    return {"IsPartial": False, resource: saved}
