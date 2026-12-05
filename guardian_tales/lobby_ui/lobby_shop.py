# SPDX-License-Identifier: Apache-2.0
"""Display preserved main Shop offers and settle supported direct exchanges."""

import json

from guardian_tales.campaigns.story_handles import catalog
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.settlement.village import MAX_REVISION, integer
from guardian_tales.summons.summon_payment import spend_gems

from .shop_currency import name as currency_name

BUY = "/shop/buy-lobbyshop-item"
SALES_FILE = "lobby_shop_sales.json"
STORY_CHAPTER_BASE = 10_000
PURPLE_COIN_ASSET_BASE = 71_000
CURRENCIES = {
    "Gold": 70001,
    "StarPiece": 70005,
    "MagicMetal": 70008,
    "BattleMedal": 70015,
    "Shard": 70019,
    "BottleCap": 70020,
    "ArcaneStone": 70023,
    "BossRushToken": 70026,
    "CoopExpeditionHelpCoin": 70029,
    "GoodsCoin": 70031,
}


def client_offers(references):
    if references is None or not (references.directory / SALES_FILE).is_file():
        return []
    return validate_offers(references.json(SALES_FILE))


def validate_offers(rows):
    if not isinstance(rows, list):
        raise ValueError(f"{SALES_FILE} must contain the decoded Shop offer array")
    ids = set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or not integer(row.get("Id"), minimum=1)
            or row["Id"] in ids
            or not isinstance(row.get("Category"), str)
            or not isinstance(row.get("SortNum"), dict)
        ):
            raise ValueError(f"Invalid or duplicate Shop offer in {SALES_FILE}")
        ids.add(row["Id"])
    # Older local servers allocated these IDs for their generated inventory.
    return [row for row in rows if row["Id"] not in range(2_002_000_000, 2_002_000_036)]


def direct_price(offer):
    """Only settle unconditional, unlimited offers with a single item and flat price."""
    prices = offer.get("Prices")
    limit = offer.get("PurchasableLimitCount")
    if (
        not isinstance(prices, list)
        or len(prices) != 1
        or not integer(prices[0], minimum=1)
        or not isinstance(limit, dict)
        or limit.get("Default") != -1
        or not integer(offer["SortNum"].get("Default"))
        or offer.get("PurchasablePeriod") != 0
        or not integer(offer.get("ItemId"), minimum=1)
        or not integer(offer.get("Level"))
        or not integer(offer.get("Amount"), minimum=1)
    ):
        raise ValueError("This Shop offer has unsupported purchase terms")
    for key in ("VersionFrom", "SalesTimeFrom", "SalesTimeTo"):
        platforms = offer.get(key) or {}
        if (
            not isinstance(platforms, dict)
            or platforms.get("KakaoGlobal")
            or platforms.get("Default")
        ):
            raise ValueError("This Shop offer has version or time restrictions")
    if any(
        offer.get(key)
        for key in (
            "Package",
            "PackageId",
            "SubscribeId",
            "SubscribeItems",
            "CharacterId",
            "RequirementId",
            "PurchaseGroup",
            "StepFactor",
            "ExpeditionGrades",
            "DreamSpiritStoneBonus",
            "SeasonCoinId",
            "OpenedChapterId",
            "ClearedStageId",
            "CollaborationId",
            "EventId",
        )
    ):
        raise ValueError("This Shop offer requires additional purchase rules")
    return prices[0]


def handle(account, route, body, operation_id):
    if (
        account.needs_prologue()
        or route != BUY
        or not operation_id
        or not isinstance(body, dict)
        or not {"ShopItemId", "Amount"} <= body.keys()
        or body.keys() - {"ShopItemId", "Amount", "SelectedCustomPackageIds"}
        or body.get("SelectedCustomPackageIds") not in (None, [], {})
        or not integer(body["ShopItemId"], minimum=1)
        or not integer(body["Amount"], 100, 1)
    ):
        raise ValueError("Invalid local shop order")
    purchase = next(
        (row for row in client_offers(account.references) if row["Id"] == body["ShopItemId"]), None
    )
    if purchase is None:
        raise ValueError("The shop offer is unavailable offline")
    quantity = body["Amount"]
    db = account.db
    request = json.dumps([purchase["Id"], quantity])
    with hero_transaction(db):
        profile = account.profile()
        user = profile["User"]
        shop = profile["UserShop"]
        record = profile["UserRecord"]
        db.execute(
            "CREATE TABLE IF NOT EXISTS local_shop_receipts "
            "(id TEXT PRIMARY KEY, request TEXT NOT NULL, receipt TEXT NOT NULL)"
        )
        previous = db.execute(
            "SELECT request,receipt FROM local_shop_receipts WHERE id=?", (operation_id,)
        ).fetchone()
        if previous:
            if previous[0] != request:
                raise ValueError("Local shop request was reused for a different order")
            return {"User": user, "UserShop": shop, "UserRecord": record, **json.loads(previous[1])}
        if not integer(user.get("Cas"), MAX_REVISION - 1):
            raise ValueError("The account revision is invalid")
        cost = direct_price(purchase) * quantity
        currency = currency_name(purchase.get("Currency"))
        if not integer(cost) or not integer(purchase.get("Currency")):
            raise ValueError("Invalid Shop currency or total")
        kind = catalog(account.references)["items"].get(purchase["ItemId"], {}).get("Type")
        if kind not in {
            "goods",
            "weapon",
            "ticket",
            "material",
            "enhancehammer",
            "limitbreakhammer",
            "evolve_stone",
            "merchenhance",
        }:
            raise ValueError("This Shop reward requires additional grant rules")
        if currency == "Gem":
            spend_gems(user, cost)
        else:
            if currency == "PurpleCoin":
                chapter = purchase.get("PurpleCoinId")
                if not integer(chapter, STORY_CHAPTER_BASE + 22, STORY_CHAPTER_BASE + 1):
                    raise ValueError("Unknown Purple Coin chapter")
                asset_id = PURPLE_COIN_ASSET_BASE + chapter - STORY_CHAPTER_BASE
            elif currency in CURRENCIES:
                asset_id = CURRENCIES[currency]
            else:
                raise ValueError("Unsupported Shop currency")
            asset = next((row for row in user["Assets"] if row["Id"] == asset_id), None)
            if not asset or not integer(asset.get("Amount"), minimum=cost):
                raise ValueError("Insufficient shop currency")
            if not integer(asset.get("Spent", 0), MAX_REVISION - cost, -MAX_REVISION - 1):
                raise ValueError("Shop currency spending counter overflow")
            asset["Amount"] -= cost
            asset["Spent"] = asset.get("Spent", 0) + cost
        added = grant_item(
            account, user, purchase["ItemId"], purchase["Amount"] * quantity, purchase["Level"]
        )
        counts = shop.setdefault("Purchase", {})
        key = str(purchase["Id"])
        if not isinstance(counts, dict) or not integer(counts.get(key, 0), MAX_REVISION - quantity):
            raise ValueError("The Shop item's purchase count is invalid")
        counts[key] = counts.get(key, 0) + quantity
        user["Cas"] += 1
        if "Cas" in shop:
            if not integer(shop["Cas"], MAX_REVISION - 1):
                raise ValueError("The Shop revision is invalid")
            shop["Cas"] += 1
        count = record.get("BuyLobbyShopItemCount", 0)
        if not integer(count, MAX_REVISION - quantity) or not integer(
            record.get("Cas"), MAX_REVISION - 1
        ):
            raise ValueError("The shop purchase counter is invalid")
        record.update(BuyLobbyShopItemCount=count + quantity, Cas=record["Cas"] + 1)
        extra = {"AddedItems": added, "usedPrice": cost}
        save_profile(account, profile)
        db.execute(
            "INSERT INTO local_shop_receipts VALUES(?,?,?)",
            (operation_id, request, json.dumps(extra, separators=(",", ":"))),
        )
        return {"User": user, "UserShop": shop, "UserRecord": record, **extra}
