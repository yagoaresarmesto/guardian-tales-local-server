# SPDX-License-Identifier: Apache-2.0
"""Settle expired Global Co-op Expedition season coins in the local save."""

import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer

ROUTE = "/user/exchange-coop-expedition-coin"
GOLD = 70001
REGION = "KakaoGlobal"


@lru_cache(maxsize=2)
def rules(body):
    tables = source_tables(body)
    try:
        coop = json.loads(tables["coopexpedition"][1])
        multiplier = coop["Constants"]["SeasonCoinExchangeMagnification"]
        dates = {row["Id"]: row for row in json.loads(tables["seasondate"][1])["EventPeriod"]}
        expiry = {}
        for season in coop["Seasons"]:
            coin = season["SeasonCoin"][REGION]
            period = dates[season["SeasonId"]]
            if period["From"][REGION] is None or coin == 0:
                continue
            until = datetime.fromisoformat(period["RewardUntil"][REGION])
            if not integer(coin, minimum=1) or coin == GOLD or until.utcoffset() is None:
                raise ValueError("Invalid Global Co-op Expedition season coin or expiry")
            # Some regional releases and event seasons share a coin with a later shop.
            expiry[coin] = max(expiry.get(coin, until), until)
    except (KeyError, TypeError) as error:
        raise ValueError("Co-op Expedition exchange needs matching Global season data") from error
    if not integer(multiplier, minimum=1):
        raise ValueError("Invalid Co-op Expedition coin exchange rate")
    return expiry, multiplier


def exchange(account, request):
    if request not in (None, {}):
        raise ValueError("Co-op Expedition coin exchange accepts no parameters")
    if account.needs_prologue():
        raise ValueError("Complete the prologue before exchanging Co-op Expedition coins")
    expiry, multiplier = rules(account.references.read_bytes("static_data_get.bin"))
    now = datetime.now(timezone.utc)
    expired = {coin for coin, until in expiry.items() if until < now}
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        user = profile["User"]
        rows = user["Assets"]
        assets = {row["Id"]: row for row in rows}
        if len(assets) != len(rows):
            raise ValueError("Co-op Expedition exchange requires unique asset IDs")
        amounts = {}
        for coin in expired & assets.keys():
            row = assets[coin]
            amount = row.get("Amount")
            if not integer(amount) or not integer(row.get("Spent"), maximum=INT_MAX - amount):
                raise ValueError("Invalid saved Co-op Expedition coin balance")
            if amount:
                amounts[coin] = amount

        added = []
        if amounts:
            gold = sum(amounts.values()) * multiplier
            if not integer(gold, minimum=1) or not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError(
                    "Co-op Expedition exchange exceeds the supported balance or revision"
                )
            added.append(grant_reward(user, assets, {"item_id": GOLD, "amount": gold}))
            for coin, amount in amounts.items():
                assets[coin]["Spent"] += amount
                assets[coin]["Amount"] = 0
            user["Cas"] += 1
            save_profile(account, profile)
        return {
            "User": {field: user[field] for field in ("Id", "Cas", "Assets")},
            "ExchangeItems": {str(coin): amount for coin, amount in sorted(amounts.items())},
            "AddedItems": added,
        }
