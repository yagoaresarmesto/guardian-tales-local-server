# SPDX-License-Identifier: Apache-2.0
"""Migrate retired rare stones and exchange selected evolution materials."""

import json
from collections import Counter
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import MAX_REVISION, integer

from .jewel_upgrade import owned_inventory, target_row
from .retired_raid_currency import HERO_CRYSTAL

LEGACY = "/exchange/evolve-stones"
CRYSTALS = "/item/exchange-evolvestone"
ROUTES = (LEGACY, CRYSTALS)


@lru_cache(maxsize=2)
def rules(body):
    tables = source_tables(body)
    items = {r["Id"]: r for r in json.loads(tables["items"][1]) if r.get("Type") == "evolve_stone"}
    constants = json.loads(tables["constants"][1])
    rates = {
        1: constants.get("EvolveStoneExchangeCostStory"),
        2: constants.get("EvolveStoneExchangeCostUnique"),
        3: constants.get("MythStoneExchangeCost"),
    }
    (unified,) = (
        r["Id"]
        for r in items.values()
        if r.get("Name") == "evolve_stone_rare" and r.get("Rarity") == 1
    )
    if not all(integer(rate, minimum=1) for rate in rates.values()):
        raise ValueError("Invalid Evolution Stone exchange rates")
    # All 29 trade-ins in the Global migration are the personal rarity-1 stones.
    legacy = {key for key, row in items.items() if row.get("Rarity") == 1 and key != unified}
    rarities = {
        key: row["Rarity"]
        for key, row in items.items()
        if (
            row.get("StoneType") == "HeroEvolve"
            and row.get("Rarity") in (1, 2)
            or row.get("StoneType") == "HeroMyth"
            and row.get("Rarity") == 3
        )
    }
    return unified, legacy, rarities, rates


def selection(route, body):
    if route == LEGACY and body in (None, {}):
        return {}
    if route != CRYSTALS or not isinstance(body, dict) or set(body) != {"ExchangeStones"}:
        raise ValueError("Invalid Evolution Stone exchange request")
    amounts = body["ExchangeStones"]
    if (
        not isinstance(amounts, dict)
        or not amounts
        or any(
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or len(key) > 10
            or key[0] == "0"
            or not integer(int(key), minimum=1)
            or not integer(count, minimum=1)
            for key, count in amounts.items()
        )
    ):
        raise ValueError("Select owned Evolution Stone stacks and positive quantities")
    return {int(key): count for key, count in amounts.items()}


def convert(user, selections, rarities, rates):
    inventory = owned_inventory(user)
    totals = Counter()
    for ident, count in selections.items():
        stack = target_row(user, inventory, ident, "ItemStackables")
        rarity = rarities.get(stack["ItemId"])
        if rarity is None or stack["Locked"] or stack["Amount"] < count:
            raise ValueError("Only available Evolution or Myth Stones can be exchanged")
        stack["Amount"] -= count
        totals[rarity] += count
    if any(total % rates[rarity] for rarity, total in totals.items()):
        raise ValueError("Select a whole number of Hero Crystals for each stone rarity")
    user["ItemStackables"] = [
        row for row in user["ItemStackables"] if row["Id"] not in selections or row["Amount"]
    ]
    return sum(total // rates[rarity] for rarity, total in totals.items())


def migrate(user, legacy):
    retired = [row for row in user["ItemStackables"] if row["ItemId"] in legacy]
    if any(not integer(row.get("Amount")) for row in retired):
        raise ValueError("Invalid retired Evolution Stone balance")
    amount = sum(row["Amount"] for row in retired)
    if amount:
        user["ItemStackables"] = [
            row for row in user["ItemStackables"] if row["ItemId"] not in legacy
        ]
    return amount


def handle(account, route, body, operation_id):
    requested = selection(route, body)
    if not operation_id or account.needs_prologue():
        raise ValueError("Exchange stones after the prologue")
    encoded = json.dumps(requested, sort_keys=True, separators=(",", ":"))
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS evolution_stone_exchanges "
            "(operation_id TEXT PRIMARY KEY, route TEXT NOT NULL, selection TEXT NOT NULL)"
        )
        previous = db.execute(
            "SELECT route, selection FROM evolution_stone_exchanges WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        if previous:
            if previous != (route, encoded):
                raise ValueError("Stone exchange identity belongs to another operation")
            return {"User": user, "AddedItems": []}
        unified, legacy, rarities, rates = rules(
            account.references.read_bytes("static_data_get.bin")
        )
        assets = {row["Id"]: row for row in user["Assets"]}
        added = []
        if route == LEGACY:
            amount = migrate(user, legacy)
            reward = {"item_id": unified, "amount": amount, "storage": "stackable"}
        else:
            amount = convert(user, requested, rarities, rates)
            if HERO_CRYSTAL not in assets:
                assets[HERO_CRYSTAL] = dict(
                    Id=HERO_CRYSTAL, Amount=0, MaxAdj=0, NextCharge=None, Spent=0
                )
                user["Assets"].append(assets[HERO_CRYSTAL])
            reward = {"item_id": HERO_CRYSTAL, "amount": amount}
        if amount:
            if not integer(amount, minimum=1) or not integer(user.get("Cas"), MAX_REVISION - 1):
                raise ValueError("Stone exchange exceeds the supported balance or revision")
            if len(assets) != len(user["Assets"]):
                raise ValueError("Stone exchange requires unambiguous asset balances")
            added.append(grant_reward(user, assets, reward))
            user["Cas"] += 1
            save_profile(account, profile)
        db.execute(
            "INSERT INTO evolution_stone_exchanges VALUES(?,?,?)", (operation_id, route, encoded)
        )
        return {"User": user, "AddedItems": added}
