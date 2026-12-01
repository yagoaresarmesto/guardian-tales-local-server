# SPDX-License-Identifier: Apache-2.0
"""Bag sales and batch conversion of retired World Exploration resources."""

import json
from bisect import bisect_right
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.inventory_panel.owned_copies import detach_presets
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import GOLD, INT_MAX, MAX_REVISION, integer

from .item_sell import remove_owned_items
from .jewel_upgrade import owned_inventory
from .merch_enhance import level_thresholds
from .weapon_enhance import decimal_id
from .weapon_options import encode

SELL = "/merch/sell/v2"
EXCHANGE = "/exchange/merch"
ROUTES = (SELL, EXCHANGE)


@lru_cache(maxsize=1)
def rules(source):
    tables = source_tables(source)
    try:
        merch = json.loads(tables["merch"][1])
        items = json.loads(tables["items"][1])
        constants = merch["Constants"]
        kinds = {"blueprint": "BluePrint", "merchmaterial": "Material"}
        special = {"princess_edict": "Edict", "craft_skip_ticket": "Accelerator", "skein": "Thread"}
        rates = {}
        tradable = {}
        for item in items:
            category = special.get(item["Name"], kinds.get(item["Type"]))
            if category:
                rates[item["Id"]] = (item["Type"] == "goods", constants["ExchangeRate" + category])
            if item["Type"] in {"merch", "merchenhance"}:
                tradable[item["Id"]] = item
        levels = merch["MerchLevels"]
        return (
            tradable,
            levels,
            level_thresholds(levels),
            merch["MerchEvolves"],
            constants["MerchRetailRate"],
            rates,
            constants["ExchangeOutput"],
        )
    except (KeyError, TypeError) as error:
        raise ValueError(
            "The installed merch pricing and World Exploration exchange tables are required"
        ) from error


def sale_price(row, spec, levels, thresholds, evolves, rate):
    if spec["Type"] == "merchenhance":
        value = spec["GoldNeeded"]
    else:
        origin, rarity = spec["OriginRarity"], spec["Rarity"]
        if (
            not integer(origin, len(thresholds) - 1)
            or not integer(rarity, len(evolves) - 1, origin)
            or not integer(row.get("Experience"))
            or row["Amount"] != 1
        ):
            raise ValueError("Invalid owned merch level or rarity")
        level = bisect_right(thresholds[origin], row["Experience"]) - 1
        # The client charges row zero for a fresh copy; higher levels accumulate prior rows.
        value = sum(r["GoldNeeded"][origin] for r in levels[: max(1, level)])
        value += sum(r["GoldNeeded"][origin] for r in evolves[origin:rarity])
    if not integer(value) or type(rate) not in (int, float) or not 0 < rate <= 1:
        raise ValueError("Invalid merch sale price")
    return round(value * rate)


def sale(items, owned, quantities, levels, thresholds, evolves, rate):
    total = 0
    for key, amount in quantities.items():
        kind, row = owned.get(int(key), (None, {}))
        spec = items.get(row.get("ItemId"))
        if not spec or kind != ("ItemMiscs" if spec["Type"] == "merch" else "ItemStackables"):
            raise ValueError("Select owned merch or merch upgraders from the bag")
        total += amount * sale_price(row, spec, levels, thresholds, evolves, rate)
    return GOLD, total


def exchange(owned, assets, rates, output):
    if (
        not integer(output, minimum=1)
        or output in rates
        or any(not integer(rate, minimum=1) for _, rate in rates.values())
    ):
        raise ValueError("Invalid World Exploration exchange rates")
    quantities = {}
    total = 0
    for ident, (kind, row) in owned.items():
        rule = rates.get(row.get("ItemId"))
        if not rule:
            continue
        is_asset, rate = rule
        if is_asset or kind == "ItemWeapons" or not integer(row.get("Amount")):
            raise ValueError("Invalid saved World Exploration resources")
        if row["Amount"]:
            quantities[str(ident)] = row["Amount"]
            total += row["Amount"] * rate
    for ident, asset in assets.items():
        if ident not in rates:
            continue
        amount = asset["Amount"]
        is_asset, rate = rates[ident]
        if (
            not is_asset
            or not integer(amount)
            or not integer(asset.get("Spent"), INT_MAX - amount, -INT_MAX - 1)
        ):
            raise ValueError("Invalid saved World Exploration balance")
        asset["Amount"] = 0
        asset["Spent"] += amount
        total += amount * rate
    return quantities, output, total


def handle(account, route, body, operation_id=None):
    if (
        account.needs_prologue()
        or route not in ROUTES
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
    ):
        raise ValueError("Invalid merch trade request")
    if route == SELL:
        if not isinstance(body, dict) or set(body) != {"items"}:
            raise ValueError("Select merch inventory IDs and quantities to sell")
        quantities = body["items"]
        if (
            not isinstance(quantities, dict)
            or not quantities
            or any(not decimal_id(k) or not integer(v, minimum=1) for k, v in quantities.items())
        ):
            raise ValueError("Select positive quantities of owned merch")
    elif body not in (None, {}):
        raise ValueError("World Exploration converts the eligible resources in one batch")
    request = encode([route, body or {}])
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS merch_trade_requests(operation TEXT PRIMARY KEY, request TEXT NOT NULL)"
        )
        profile = account.profile()
        user = profile["User"]
        receipt = db.execute(
            "SELECT request FROM merch_trade_requests WHERE operation=?", (operation_id,)
        ).fetchone()
        if receipt:
            if receipt != (request,):
                raise ValueError("Merch trade identity reused with another selection")
            return {"User": user, "AddedItems": []} if route == EXCHANGE else {"User": user}
        inventory = owned_inventory(user)
        owned = {
            r["Id"]: (k, r) for k in ("ItemWeapons", "ItemMiscs", "ItemStackables") for r in user[k]
        }
        assets = {asset["Id"]: asset for asset in user["Assets"]}
        if (
            not integer(user.get("Cas"), MAX_REVISION - 1)
            or len(assets) != len(user["Assets"])
            or len(owned) != len(inventory)
        ):
            raise ValueError("Invalid merch trade revision or asset balances")
        items, levels, thresholds, evolves, rate, rates, output = rules(
            account.references.read_bytes("static_data_get.bin")
        )
        if route == SELL:
            output, total = sale(items, owned, quantities, levels, thresholds, evolves, rate)
            # The bag asks for confirmation before selling equipped and preset copies.
            detach_presets(db, {int(key) for key in quantities})
        else:
            quantities, output, total = exchange(owned, assets, rates, output)
        added = []
        if total:
            if not integer(total):
                raise ValueError("Merch proceeds exceed the supported balance")
            if output not in assets:
                asset = dict(Id=output, Amount=0, MaxAdj=0, NextCharge=None, Spent=0)
                user["Assets"].append(asset)
                assets[output] = asset
            added.append(grant_reward(user, assets, dict(item_id=output, amount=total)))
        if quantities:
            remove_owned_items(db, profile, quantities)
        elif total:
            user["Cas"] += 1
            save_profile(account, profile)
        db.execute("INSERT INTO merch_trade_requests VALUES(?,?)", (operation_id, request))
    return {"User": user, "AddedItems": added} if route == EXCHANGE else {"User": user}
