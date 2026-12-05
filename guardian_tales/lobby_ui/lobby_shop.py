# SPDX-License-Identifier: Apache-2.0
"""Stock and purchase supported local-currency offers for the main Shop."""

import json

from guardian_tales.campaigns.story_handles import catalog
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.settlement.village import MAX_REVISION, integer
from guardian_tales.summons.summon_payment import spend_gems

from .shop_currency import wire_offer

BUY = "/shop/buy-lobbyshop-item"
FIRST_LOCAL_ID = 2_002_000_000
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
GROUPS = {
    "Package": 1,
    "Resource": 2,
    "HeroGrowth": 3,
    "Equipment": 4,
    "PurpleCoin": 8,
    "Mileage": 9,
    "BattleMedal": 12,
    "Mirror": 13,
    "BottleCap": 15,
    "Relic": 18,
    "BossRushToken": 23,
    "CoopExpedition": 27,
    "RogueChess": 29,
}
# Category, subcategory, currency, price, reward ID, reward amount.
STOCK = (
    ("Resource", "", "StarPiece", 1, 70004, 25_000),
    ("Resource", "", "StarPiece", 1, 70001, 20_000),
    ("HeroGrowth", "", "StarPiece", 4, 70009, 3),
    ("Equipment", "Equipment", "Gold", 30_000, 100040, 1),
    ("Equipment", "Equipment", "Gold", 100_000, 100041, 1),
    ("Mileage", "MileageGeneral", "MagicMetal", 300, 120004, 1),
    ("BattleMedal", "", "BattleMedal", 20, 70001, 20_000),
    ("Mirror", "", "Shard", 30, 70004, 20_000),
    ("BottleCap", "", "BottleCap", 25, 100040, 1),
    ("Relic", "", "ArcaneStone", 10, 70024, 1),
    ("BossRushToken", "", "BossRushToken", 20, 100040, 1),
    ("CoopExpedition", "CoopExNormal", "CoopExpeditionHelpCoin", 5, 70032, 30),
    ("RogueChess", "RogueChessGoods", "GoodsCoin", 5, 70001, 10_000),
)


def offers(references):
    if references is None or not (references.directory / "static_data_get.bin").is_file():
        return []
    items = catalog(references).get("items", {})
    if not {70001, 70005, 70032, 100040} <= items.keys():
        return []
    stock = [
        (category, subcategory, currency, price, item, amount, 0)
        for category, subcategory, currency, price, item, amount in STOCK
    ]
    stock.extend(
        (
            "PurpleCoin",
            f"PurpleCoinS{season}",
            "PurpleCoin",
            10,
            70032,
            30,
            STORY_CHAPTER_BASE + chapter,
        )
        for season, chapters in enumerate((range(1, 12), range(12, 19), range(19, 23)), start=1)
        for chapter in chapters
        if PURPLE_COIN_ASSET_BASE + chapter in items
    )
    result = []
    for index, (category, subcategory, currency, price, item, amount, purple) in enumerate(stock):
        if item not in items:
            continue
        result.append(
            {
                "Id": FIRST_LOCAL_ID + index,
                "Category": category,
                "SubCategory": subcategory,
                "SortNum": index,
                "Currency": currency,
                "Prices": [price],
                "ItemId": item,
                "Amount": amount,
                "Level": 0,
                "PurpleCoinId": purple,
            }
        )
    bundle_id = FIRST_LOCAL_ID + len(stock)
    rewards = [
        {"ItemId": 70032, "Amount": 100, "Level": 0},
        {"ItemId": 100040, "Amount": 2, "Level": 0},
    ]
    result.append(
        {
            "Id": bundle_id,
            "Name": "Local Supply Pack",
            "DisplayName": "Local Supply Pack",
            "Category": "Package",
            "SubCategory": "Always-onPackage",
            "SortNum": 0,
            "Currency": "Gem",
            "Prices": [300],
            "Amount": 1,
            "PackageId": bundle_id,
            "Package": {
                "Id": bundle_id,
                "Items": rewards,
                "BannerItemsPreview": True,
                "ButtonPosition": [0.0, 0.0],
            },
        }
    )
    return result


def client_offers(references):
    # Android skips offers whose platform sort value resolves to -1. It also
    # reads the purchase limit per platform, with -1 meaning unlimited.
    return [
        dict(
            wire_offer(offer),
            GroupId=GROUPS[offer["Category"]],
            SortNum={"Default": offer["SortNum"]},
            PurchasableLimitCount={"Default": -1},
            PurchasablePeriod=0,
            SalesTimeFrom={"KakaoGlobal": "2000-01-01T00:00:00+00:00"},
            SalesTimeTo={"KakaoGlobal": "2099-12-31T23:59:59+00:00"},
            HideTimer=True,
        )
        for offer in offers(references)
    ]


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
        (row for row in offers(account.references) if row["Id"] == body["ShopItemId"]), None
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
        currency = purchase["Currency"]
        cost = purchase["Prices"][0] * quantity
        if currency == "Gem":
            spend_gems(user, cost)
        else:
            asset_id = (
                PURPLE_COIN_ASSET_BASE + (purchase["PurpleCoinId"] - STORY_CHAPTER_BASE)
                if currency == "PurpleCoin"
                else CURRENCIES[currency]
            )
            asset = next((row for row in user["Assets"] if row["Id"] == asset_id), None)
            if not asset or not integer(asset.get("Amount"), minimum=cost):
                raise ValueError("Insufficient shop currency")
            if not integer(asset.get("Spent", 0), MAX_REVISION - cost, -MAX_REVISION - 1):
                raise ValueError("Shop currency spending counter overflow")
            asset["Amount"] -= cost
            asset["Spent"] = asset.get("Spent", 0) + cost
        drops = purchase["Package"]["Items"] if "Package" in purchase else [purchase]
        added = [
            item
            for drop in drops
            for item in grant_item(account, user, drop["ItemId"], drop["Amount"] * quantity)
        ]
        user["Cas"] += 1
        if "Cas" in shop:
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
