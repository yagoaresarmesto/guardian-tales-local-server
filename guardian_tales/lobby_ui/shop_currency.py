# SPDX-License-Identifier: Apache-2.0
"""Currency numbers consumed by the Android 3.57 ShopItem parser."""

CURRENCIES = (
    "None",
    "Gem",
    "Gold",
    "StarPiece",
    "PurpleCoin",
    "Usd",
    "GuildCredit",
    "SoulPoint",
    "HeroCrystal",
    "SpiritStone",
    "PaidGem",
    "BattleMedal",
    "Shard",
    "MagicMetal",
    "BottleCap",
    "Capsule",
    "MysticSkein",
    "Ruby",
    "ArcaneStone",
    "GoldenPetal",
    "DreamSpiritStone",
    "FishCoin",
    "SuperiorArcaneStone",
    "BossRushToken",
    "PastureCoin",
    "CoopExpeditionCoin",
    "CoopExpeditionHelpCoin",
    "ExchangeCoin",
    "RogueChessCoin",
    "GoodsCoin",
    "Advertisement",
    "GuildWarCoin",
    "Stamina",
    "StaminaStorage",
    "CoopExpeditionCarryOverCoin",
)
CODES = {name: index for index, name in enumerate(CURRENCIES)}


def name(value):
    if type(value) is int and 0 <= value < len(CURRENCIES):
        return CURRENCIES[value]
    return value


def wire_offer(offer):
    currency = offer.get("Currency")
    if isinstance(currency, str) and currency in CODES:
        return dict(offer, Currency=CODES[currency])
    return offer
