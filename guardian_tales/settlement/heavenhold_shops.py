# SPDX-License-Identifier: Apache-2.0
"""Serve preserved Heavenhold and Farm stock and settle local purchases."""

import json
from datetime import datetime, timedelta, timezone

from guardian_tales.accounts.snapshots import CLIENT, preserved_read
from guardian_tales.campaigns.story_handles import catalog as item_catalog
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.summons.summon_payment import spend_gems

from . import farm_state, heavenhold_farm, legacy_heavenhold
from .village import GOLD, INT_MAX, MAX_REVISION, SOUL_POINTS, integer

ENTER = "/shop/enter-heavenholdshop"
FARM = "/shop/enter-heavenholdfarmshop"
BUY = "/shop/buy-heavenholdshop-item"
BUY_FARM = "/shop/buy-heavenholdfarmshop-item"
READS = (ENTER, FARM)
ROUTES = (*READS, BUY, BUY_FARM)
STOCK = "heavenhold_shop_stock.json"
OFFER_KEYS = {ENTER: "SaleHeavenHoldShopItems", FARM: "SaleHeavenHoldFarmShopItems"}
RESOURCES = {ENTER: "UserHeavenHold", FARM: heavenhold_farm.RESOURCE}
# Native currency values paid from User.Assets by the two shops.
CURRENCIES = {"Gold": GOLD, "SoulPoint": SOUL_POINTS, "FishCoin": 70025, "PastureCoin": 70027}
FARM_STACKABLES = {"farmblueprint", "farmmaterial", "fishingtool", "pasturefood", "seed"}


def validate_stock(entry, rows):
    if not isinstance(rows, list) or not rows or len(rows) > 1024:
        raise ValueError(f"{OFFER_KEYS[entry]} requires a nonempty captured offer list")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not integer(row.get("Id"), minimum=1) or row["Id"] in seen:
            raise ValueError("Invalid or repeated shop offer ID")
        seen.add(row["Id"])
        if (
            not isinstance(row.get("Prices"), list)
            or not row["Prices"]
            or not all(integer(value) for value in row["Prices"])
            or not integer(row.get("DailyPurchasableCount"))
            or not isinstance(row.get("Currency"), str)
        ):
            raise ValueError("Captured offer is missing its prices, currency or daily limit")


def captured_stock(account, entry):
    offer_key = OFFER_KEYS[entry]
    saved = preserved_read(account.db, entry)
    if saved is not None:
        rows = saved.get(offer_key)
        validate_stock(entry, rows)
        return rows, saved.get(RESOURCES[entry], {})
    if not (account.references.directory / STOCK).is_file():
        raise ValueError(f"No captured {offer_key}. Supply it in the account snapshot or {STOCK}")
    external = account.references.json(STOCK)
    if not isinstance(external, dict) or external.get("client") != CLIENT:
        raise ValueError("Shop stock must match the installed client version and region")
    rows = external.get(offer_key)
    validate_stock(entry, rows)
    return rows, {}


def current(account, profile, entry):
    if entry == ENTER:
        return legacy_heavenhold.current(account)
    farm = profile.get(heavenhold_farm.RESOURCE)
    if farm is None:
        rules = farm_state.catalog(account.references.read_bytes("static_data_get.bin"))
        farm = heavenhold_farm.initial(profile["User"]["Id"], rules)
    return farm


def stock(account, profile, entry):
    if entry == ENTER and not legacy_heavenhold.available(account):
        raise ValueError("Legacy Heavenhold shop is available between its two story gates")
    rows, captured = captured_stock(account, entry)
    state = current(account, profile, entry)
    if not isinstance(state, dict):
        raise ValueError("Invalid saved Heavenhold shop resource")
    state = state.copy()
    if (
        not isinstance(captured, dict)
        or captured.get("UserId", profile["User"]["Id"]) != profile["User"]["Id"]
    ):
        raise ValueError("The captured shop belongs to a different account")
    if state.get("UserId", profile["User"]["Id"]) != profile["User"]["Id"]:
        raise ValueError("The saved shop belongs to a different account")
    if not state.get("SaleProductIds"):
        for field in ("SaleProductIds", "PurchasedShopItemCount", "NextShopRefreshTime"):
            if field in captured:
                state[field] = captured[field]
    by_id = {r["Id"]: r for r in rows}
    offered = state.get("SaleProductIds") or list(by_id)
    if (
        not isinstance(offered, list)
        or not all(integer(i, minimum=1) and i in by_id for i in offered)
        or len(set(offered)) != len(offered)
    ):
        raise ValueError("Saved sale product IDs cannot be resolved from the captured offers")
    state["SaleProductIds"] = offered
    counts = state.get("PurchasedShopItemCount", {})
    if not isinstance(counts, dict) or any(
        not isinstance(k, str) or not k.isdecimal() or not integer(v) for k, v in counts.items()
    ):
        raise ValueError("Invalid Heavenhold purchase counters")
    state["PurchasedShopItemCount"] = counts.copy()
    now = datetime.now(timezone.utc)
    refresh = state.get("NextShopRefreshTime")
    deadline = datetime.fromisoformat(refresh) if isinstance(refresh, str) else None
    if deadline and deadline.utcoffset() is None:
        raise ValueError("Invalid Heavenhold shop refresh time")
    if deadline is None or deadline <= now:
        if deadline is not None:
            state["PurchasedShopItemCount"] = {}
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        state["NextShopRefreshTime"] = midnight.isoformat()
    return [by_id[i] for i in offered], state


def open_slots(account, entry, state):
    body = account.references.read_bytes("static_data_get.bin")
    if entry == FARM:
        specs = farm_state.catalog(body)["FarmBuilding"]
        placed = state.get("Buildings", [])
        size = "StorageAmount"
    else:
        tables = source_tables(body)
        specs = json.loads(tables.get("heavenholddeploydata", (None, "[]"))[1])
        placed = state.get("DeployData", [])
        size = "RewardAmount"
    if not isinstance(placed, list) or not all(
        isinstance(r, dict) and integer(r.get("SpecId"), minimum=1) for r in placed
    ):
        raise ValueError("Invalid saved shop building list")
    built = {r["SpecId"] for r in placed if not r.get("WorkType")}
    return max(
        (s[size] for s in specs if s["Id"] in built and s.get("BuildingType") == "Shop"),
        default=0,
    )


def purchase(account, user, entry, rows, state, ident, quantity):
    if ident not in state["SaleProductIds"][: open_slots(account, entry, state)]:
        raise ValueError("This offer is absent or its shop slot is locked")
    row = next(r for r in rows if r["Id"] == ident)
    counts = state["PurchasedShopItemCount"]
    prior = counts.get(str(ident), 0)
    end = prior + quantity
    if end > row["DailyPurchasableCount"]:
        raise ValueError("This order exceeds the remaining daily stock")
    if any(
        row.get(k)
        for k in (
            "CharacterId",
            "ClearedStageId",
            "OpenedChapterId",
            "CollaborationId",
            "SeasonCoinId",
            "PurpleCoinId",
        )
    ):
        raise ValueError("This offer requires a separate reward or unlock rule")
    prices = row["Prices"]
    cost = sum(prices[prior:end]) + prices[-1] * max(0, end - max(prior, len(prices)))
    currency = row["Currency"]
    if not integer(cost) or currency not in (*CURRENCIES, "Gem"):
        raise ValueError("Unsupported shop currency or price")
    item = row.get("ItemId")
    if not integer(item, minimum=1) or not integer(row.get("Amount"), INT_MAX // quantity, 1):
        raise ValueError("Invalid shop reward or amount")
    amount = row["Amount"] * quantity
    spec = item_catalog(account.references).get("items", {}).get(item)
    if not spec:
        raise ValueError("Missing shop reward definition")
    if spec["Type"] in {"costume", "equipcostume", "artifact", "orb"} and (
        amount != 1 or any(r["ItemId"] == item for r in user["ItemMiscs"])
    ):
        raise ValueError("This unique shop item can only be obtained once")
    if currency == "Gem":
        spend_gems(user, cost)
    elif cost:
        asset = CURRENCIES[currency]
        if sum(r["Id"] == asset for r in user["Assets"]) != 1:
            raise ValueError("The required shop currency is unavailable")
        farm_state.pay(user, [{"ItemId": asset, "Amount": cost}])
    if spec["Type"] in FARM_STACKABLES:
        added = farm_state.grant(user, [{"ItemId": item, "Amount": amount}])
    else:
        added = grant_item(account, user, item, amount, row.get("Level", 0))
    counts[str(ident)] = end
    return {"AddedItems": added, "usedPrice": cost}


def handle(account, route, body, operation_id):
    if account.needs_prologue():
        raise ValueError("Complete the prologue before visiting the shop")
    if route in READS:
        if body not in (None, {}):
            raise ValueError("Shop entry takes no parameters")
        rows, state = stock(account, account.profile(), route)
        return {OFFER_KEYS[route]: rows, RESOURCES[route]: state}
    if route not in (BUY, BUY_FARM) or not isinstance(operation_id, str) or not operation_id:
        raise ValueError("Invalid shop purchase")
    entry, quantity_key = (ENTER, "Amount") if route == BUY else (FARM, "Count")
    if (
        not isinstance(body, dict)
        or set(body) != {"ShopItemId", quantity_key}
        or not all(integer(value, minimum=1) for value in body.values())
    ):
        raise ValueError("Invalid shop order")
    ident, quantity = body["ShopItemId"], body[quantity_key]
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS heavenhold_shop_orders "
            "(id TEXT PRIMARY KEY, route TEXT, product INTEGER, count INTEGER, result TEXT)"
        )
        profile = account.profile()
        user = profile["User"]
        prior = db.execute(
            "SELECT route,product,count,result FROM heavenhold_shop_orders WHERE id=?",
            (operation_id,),
        ).fetchone()
        if prior:
            if prior[:3] != (route, ident, quantity):
                raise ValueError("Shop request identity reused for another order")
            return {
                "User": user,
                RESOURCES[entry]: current(account, profile, entry),
                **json.loads(prior[3]),
            }
        rows, state = stock(account, profile, entry)
        extra = purchase(account, user, entry, rows, state, ident, quantity)
        if not integer(user["Cas"], MAX_REVISION - 1):
            raise ValueError("Inventory revision overflow")
        user["Cas"] += 1
        if entry == FARM:
            profile[RESOURCES[entry]] = state
        else:
            legacy_heavenhold.write(db, state)
        save_profile(account, profile)
        db.execute(
            "INSERT INTO heavenhold_shop_orders VALUES(?,?,?,?,?)",
            (operation_id, route, ident, quantity, json.dumps(extra, separators=(",", ":"))),
        )
        return {"User": user, RESOURCES[entry]: state, **extra}
