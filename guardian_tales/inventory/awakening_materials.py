# SPDX-License-Identifier: Apache-2.0
"""Awakening Stone synthesis, same-grade swaps and the Season 3 inventory migration."""

import json
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.farm_state import pay
from guardian_tales.settlement.village import GOLD, MAX_REVISION, integer

from .jewel_upgrade import owned_inventory, target_row
from .weapon_options import encode

EVOLVE = "/item/evolve-material"
SWAP = "/item/exchange-material"
CONSOLIDATE = "/exchange/material"
ROUTES = (EVOLVE, SWAP, CONSOLIDATE)
LEGACY_GRADES = {old: 60014 + (old - 60001) // 3 for old in range(60001, 60010)}
FEATURE = 35


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)
    materials = {s["Id"]: s for s in json.loads(tables["items"][1]) if s.get("Type") == "material"}
    feature = next((f for f in json.loads(tables["unlockfeature"][1]) if f["Id"] == FEATURE), {})
    region = feature.get("Value", {})
    quest = region.get("KakaoGlobal", region.get("Default"))
    if feature.get("Type") != "QuestClear" or not integer(quest, minimum=1):
        raise ValueError("Missing Material Conversion unlock quest")
    return materials, quest


def use_limit(user, operation, target, amount):
    maximum = target[operation + "LimitCount"]
    if not integer(maximum, minimum=amount):
        raise ValueError("The target material does not allow this quantity")
    rows = user.setdefault("Material" + operation + "Limiters", [])
    matches = [r for r in rows if r["Id"] == target["Id"]]
    if len(matches) > 1:
        raise ValueError("Duplicate Awakening Stone limiters")
    row = matches[0] if matches else {}
    now = datetime.fromtimestamp(time.time(), timezone.utc)
    reset = row.get("NextResetTime")
    used = 0
    if reset:
        reset = datetime.fromisoformat(reset)
        if reset.tzinfo is None:
            raise ValueError("Missing Awakening Stone reset time zone")
        if reset > now:
            used = row["Amount"]
    if not integer(used, maximum - amount):
        raise ValueError("Weekly Awakening Stone limit reached")
    if not reset or reset <= now:
        reset = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
            days=7 - now.weekday()
        )
    row.update(Id=target["Id"], Amount=used + amount, NextResetTime=reset.isoformat())
    if not matches:
        rows.append(row)


def convert(user, route, body, materials, assets):
    operation = "Evolve" if route == EVOLVE else "Exchange"
    count = body[operation + "Amount"]
    owned = target_row(user, owned_inventory(user), body["SourceItemId"], "ItemStackables")
    source = materials.get(owned["ItemId"])
    if not source or owned["Locked"]:
        raise ValueError("Select an available Awakening Stone stack")
    target_id = source["EvolveTo"] if route == EVOLVE else body["ExchangeItemSpecId"]
    target = materials.get(target_id)
    if not target or target_id == source["Id"]:
        raise ValueError("Invalid Awakening Stone target")
    if route == EVOLVE:
        cost = source["EvolveRequiredAmount"]
    else:
        if source["Rarity"] != target["Rarity"]:
            raise ValueError("Select two distinct Awakening Stones of the same grade")
        cost = target["ExchangeRequiredAmount"]
        gold = target["ExchangeRequiredGold"] * count
        if GOLD not in assets or not integer(gold, minimum=1):
            raise ValueError("Invalid Awakening Stone exchange price")
        pay(user, [dict(ItemId=GOLD, Amount=gold)])
    if not integer(cost, minimum=1) or owned["Amount"] < cost * count:
        raise ValueError("Insufficient Awakening Stones for this conversion")
    use_limit(user, operation, target, count)
    owned["Amount"] -= cost * count
    if not owned["Amount"]:
        user["ItemStackables"].remove(owned)
    return {target_id: count}


def consolidate(user, materials):
    counts = Counter()
    stacks = user["ItemStackables"]
    for row in stacks:
        target = LEGACY_GRADES.get(row["ItemId"])
        if target:
            if target not in materials or not integer(row.get("Amount")):
                raise ValueError("Invalid retired Awakening Stone or missing replacement material")
            counts[target] += row["Amount"]
    if any(counts.values()):
        user["ItemStackables"] = [s for s in stacks if s["ItemId"] not in LEGACY_GRADES]
    return {k: v for k, v in counts.items() if v}


def handle(account, route, body, operation_id):
    fields = {
        EVOLVE: {"SourceItemId", "EvolveAmount"},
        SWAP: {"SourceItemId", "ExchangeItemSpecId", "ExchangeAmount"},
        CONSOLIDATE: set(),
    }
    if body is None and route == CONSOLIDATE:
        body = {}
    if (
        account.needs_prologue()
        or route not in fields
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or not isinstance(body, dict)
        or set(body) != fields[route]
        or any(not integer(v, minimum=1) for v in body.values())
        or any(v > 100 for k, v in body.items() if k.endswith("Amount"))
    ):
        raise ValueError("Invalid Awakening Stone conversion request")
    request = encode([route, body])
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS awakening_material_requests "
            "(operation TEXT PRIMARY KEY, request TEXT NOT NULL)"
        )
        previous = db.execute(
            "SELECT request FROM awakening_material_requests WHERE operation=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        if previous:
            if previous != (request,):
                raise ValueError("Awakening Stone identity reused with different materials")
            return {"User": user, "AddedItems": []}
        materials, quest = catalog(account.references.read_bytes("static_data_get.bin"))
        assets = {r["Id"]: r for r in user["Assets"]}
        if len(assets) != len(user["Assets"]):
            raise ValueError("Duplicate Awakening Stone currency balances")
        if route == CONSOLIDATE:
            counts = consolidate(user, materials)
        else:
            if not any(
                q["Id"] == quest and q["Grade"] >= 0
                for q in profile["UserProgress"]["QuestProgresses"]
            ):
                raise ValueError("Complete the Material Conversion unlock quest first")
            counts = convert(user, route, body, materials, assets)
        added = []
        for item, amount in sorted(counts.items()):
            if not integer(amount, minimum=1):
                raise ValueError("Awakening Stone total exceeds the supported balance")
            added.append(
                grant_reward(user, assets, dict(storage="stackable", item_id=item, amount=amount))
            )
        if added:
            if not integer(user.get("Cas"), MAX_REVISION - 1):
                raise ValueError("Invalid Awakening Stone revision")
            user["Cas"] += 1
            save_profile(account, profile)
        db.execute("INSERT INTO awakening_material_requests VALUES(?,?)", (operation_id, request))
        return {"User": user, "AddedItems": added}
