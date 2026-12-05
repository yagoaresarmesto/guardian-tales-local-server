# SPDX-License-Identifier: Apache-2.0
"""Buy preserved Secret Shop offers using the village's current stock and daily counts."""

import json
from datetime import datetime, timezone

from guardian_tales.campaigns.story_handles import catalog as item_catalog
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.lobby_ui.lobby import village_shop
from guardian_tales.lobby_ui.shop_currency import name as currency_name
from guardian_tales.summons.summon_payment import spend_gems

from .village import MAX_REVISION, integer
from .village_buildings import catalog, spend_sp

ROUTE = "/lobby-village/buy-shop"


def buy(account, user, shop, ident, quantity):
    village = shop["UserLobbyVillage"]
    product_ids = village.get("SaleProductIds") or []
    matches = [r for r in shop["LobbyVillageShopItems"] if r.get("Id") == ident]
    if not isinstance(product_ids, list) or product_ids.count(ident) != 1 or len(matches) != 1:
        raise ValueError("This Secret Shop offer is absent from the saved stock")
    offer = matches[0]
    currency = currency_name(offer.get("Currency"))
    prices = offer.get("Prices")
    limit = offer.get("DailyPurchasableCount")
    if (
        not integer(limit, minimum=1)
        or not isinstance(prices, list)
        or not prices
        or not all(integer(p) for p in prices)
        or not integer(offer.get("ItemId"), minimum=1)
        or not integer(offer.get("Amount"), minimum=1)
        or not integer(offer.get("Level", 0))
        or currency not in ("Gem", "SoulPoint")
        or any(offer.get(k) for k in ("CharacterId", "ClearedStageId", "OpenedChapterId"))
    ):
        raise ValueError("Incomplete or unsupported Secret Shop offer")
    buildings = catalog(account.references.read_bytes("static_data_get.bin")).buildings
    available_slots = max(
        (
            effect["Value"]
            for row in village["Buildings"]
            if row["Status"] in (0, 2)
            for effect in buildings.get(row["SpecId"], {}).get("Effect", [])
            if effect["Type"] == "Shop"
        ),
        default=0,
    )
    if product_ids.index(ident) >= available_slots:
        raise ValueError("Upgrade the village shop to unlock this slot")
    counts = village.setdefault("PurchasedShopItemCount", {})
    if not isinstance(counts, dict):
        raise ValueError("Invalid village purchase counters")
    prior = counts.get(str(ident), 0)
    if not integer(prior, limit) or quantity > limit - prior:
        raise ValueError("This purchase exceeds the remaining daily stock")
    # LobbyVillageItemPurchasePopupState.GetTotalPrice advances the price index per unit.
    end = prior + quantity
    cost = sum(prices[prior:end]) + prices[-1] * max(0, end - max(prior, len(prices)))
    if not integer(cost):
        raise ValueError("Village shop price exceeds the supported balance")
    spec_id = offer["ItemId"]
    amount = offer["Amount"] * quantity
    item = item_catalog(account.references)["items"].get(spec_id)
    if not item or not integer(amount, minimum=1):
        raise ValueError("Invalid or unknown village shop reward")
    if item["Type"] in {"costume", "equipcostume", "artifact", "orb"} and (
        amount != 1 or any(row["ItemId"] == spec_id for row in user["ItemMiscs"])
    ):
        raise ValueError("A unique village shop item can only be acquired once")
    if currency == "Gem":
        spend_gems(user, cost)
    else:
        spend_sp(user, cost)
    added = grant_item(account, user, spec_id, amount, offer.get("Level", 0))
    counts[str(ident)] = end
    return {"AddedItems": added, "usedPrice": cost}


def handle(account, route, body, operation_id):
    if (
        not operation_id
        or account.needs_prologue()
        or not isinstance(body, dict)
        or set(body) != {"shopItemId", "amount"}
        or not all(integer(v, minimum=1) for v in body.values())
    ):
        raise ValueError("Invalid village shop purchase")
    ident, quantity = body["shopItemId"], body["amount"]
    db = account.db
    with hero_transaction(db):
        profile = account.profile()
        user = profile["User"]
        shop = village_shop(db, None, datetime.now(timezone.utc), account.references)
        village = shop["UserLobbyVillage"]
        if village.get("UserId") != user["Id"]:
            raise ValueError("The shop belongs to a different village")
        db.execute(
            "CREATE TABLE IF NOT EXISTS village_shop_purchases "
            "(id TEXT PRIMARY KEY, product INTEGER, quantity INTEGER, result TEXT)"
        )
        previous = db.execute(
            "SELECT product,quantity,result FROM village_shop_purchases WHERE id=?",
            (operation_id,),
        ).fetchone()
        if previous:
            if previous[:2] != (ident, quantity):
                raise ValueError("Village purchase identity was used for a different order")
            return {"User": user, "UserLobbyVillage": village, **json.loads(previous[2])}
        extra = buy(account, user, shop, ident, quantity)
        for state in (user, village):
            if not integer(state["Cas"], MAX_REVISION - 1):
                raise ValueError("Village shop revision overflow")
            state["Cas"] += 1
        save_profile(account, profile)
        db.execute(
            "INSERT INTO village_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
            (json.dumps(village, separators=(",", ":")),),
        )
        db.execute(
            "INSERT INTO village_shop_purchases VALUES(?,?,?,?)",
            (operation_id, ident, quantity, json.dumps(extra, separators=(",", ":"))),
        )
        return {"User": user, "UserLobbyVillage": village, **extra}
