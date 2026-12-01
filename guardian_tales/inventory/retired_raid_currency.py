# SPDX-License-Identifier: Apache-2.0
"""Exchange Huntsman's Mementos and Stellar Essence after the Global Boss Rush change."""

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import GOLD, INT_MAX, MAX_REVISION, integer
from guardian_tales.summons.summon_payment import spend_tickets

MEMENTO = "/exchange/boss-rush-token"
ESSENCE = "/exchange/hero-ascend-ticket"
ROUTES = (MEMENTO, ESSENCE)
MEMENTO_ITEM, ESSENCE_ITEM, HERO_CRYSTAL = 70026, 110012, 70009


def handle(account, route, body, operation_id):
    if (
        route not in ROUTES
        or body not in (None, {})
        or not operation_id
        or account.needs_prologue()
    ):
        raise ValueError("Boss Rush currency exchange accepts an empty signed-in request")
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS retired_raid_exchanges (operation TEXT PRIMARY KEY, route TEXT)"
        )
        prior = db.execute(
            "SELECT route FROM retired_raid_exchanges WHERE operation=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        response = {"User": user, "ExchangeItems": {}, "AddedItems": []}
        if prior:
            if prior != (route,):
                raise ValueError("Currency exchange identity belongs to another request")
            return response
        assets = {r["Id"]: r for r in user["Assets"]}
        if len(assets) != len(user["Assets"]):
            raise ValueError("Currency exchange requires unique asset balances")
        if route == MEMENTO:
            source, target = MEMENTO_ITEM, GOLD
            row = assets.get(source)
            amount = row["Amount"] if row else 0
            if not integer(amount) or (
                amount and not integer(row.get("Spent"), INT_MAX - amount, -INT_MAX - 1)
            ):
                raise ValueError("Invalid Huntsman's Memento balance")
            credit = amount * 10000
            if amount:
                row["Amount"] = 0
                row["Spent"] += amount
        else:
            source, target = ESSENCE_ITEM, HERO_CRYSTAL
            stacks = [r for r in user["ItemStackables"] if r["ItemId"] == source]
            if not all(integer(r["Amount"]) for r in stacks):
                raise ValueError("Invalid Stellar Essence balance")
            amount = sum(r["Amount"] for r in stacks)
            # The published conversion rounds up once on the combined balance of all stacks.
            credit = (5 * amount + 17) // 18
            if amount:
                spend_tickets(user, source, amount)
        if amount:
            if not integer(credit, minimum=1) or not integer(user.get("Cas"), MAX_REVISION - 1):
                raise ValueError("Currency exchange exceeds the supported balance or revision")
            if target not in assets:
                assets[target] = dict(Id=target, Amount=0, MaxAdj=0, NextCharge=None, Spent=0)
                user["Assets"].append(assets[target])
            response["AddedItems"].append(
                grant_reward(user, assets, {"item_id": target, "amount": credit})
            )
            response["ExchangeItems"][str(source)] = amount
            user["Cas"] += 1
            save_profile(account, profile)
        db.execute("INSERT INTO retired_raid_exchanges VALUES(?,?)", (operation_id, route))
        return response
