# SPDX-License-Identifier: Apache-2.0
"""Ascend an owned rare hero to its installed Global form."""

import json
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer

from .characters import hero_resource, hero_transaction, owned_character
from .hero_catalog import growth_tables

ROUTE = "/user/ascend-character"


def ascended_form(specs, source, rank, categories):
    link = source.get("AscendTo") or {}
    ident = link.get("KakaoGlobal", link.get("Default"))
    target = specs.get(ident)
    if (
        target
        and target.get("Playable") is True
        and source.get("SummonCategory") in categories
        and source["SummonCategory"] == target.get("SummonCategory")
        and source["OriginId"] == target.get("OriginId")
        and source["Rank"] + 1 == rank == target["Rank"]
    ):
        return ident
    return None


@lru_cache(maxsize=1)
def rules(body):
    tables = growth_tables(body)
    try:
        rank = json.loads(tables["constants"])["AscentCharacterRank"]
        growth = json.loads(tables["exps2"])
        maximum = growth["Constants"]["MaxLimitBreak"]
        costs = {
            r["SummonCategory"]: r["Costs"] for r in growth["AscendCosts"] if r["Rank"] == rank
        }
        specs = {r["Id"]: r for r in json.loads(tables["heroes"]) if r.get("Playable") is True}
        forms = {}
        for ident, source in specs.items():
            target = ascended_form(specs, source, rank, costs)
            if target:
                price = costs[source["SummonCategory"]]
                if not price or any(
                    not integer(c["ItemId"], minimum=1) or not integer(c["Amount"], minimum=1)
                    for c in price
                ):
                    raise ValueError("Invalid hero ascension price")
                forms[ident] = target, price
        if not integer(maximum, minimum=1):
            raise ValueError("Missing hero ascension limit-break requirement")
        return forms, maximum
    except (KeyError, TypeError) as exc:
        raise ValueError("Missing hero ascension catalog") from exc


def handle(account, route, body, operation_id):
    if (
        route != ROUTE
        or not isinstance(body, dict)
        or set(body) != {"CharacterId"}
        or not integer(body["CharacterId"], minimum=1)
        or not operation_id
        or account.needs_prologue()
    ):
        raise ValueError("Select an owned hero to ascend")
    ident = body["CharacterId"]
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS hero_ascent_requests (operation TEXT PRIMARY KEY, hero INTEGER)"
        )
        prior = db.execute(
            "SELECT hero FROM hero_ascent_requests WHERE operation=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        if prior:
            if prior != (ident,):
                raise ValueError("Ascension request identity belongs to another hero")
            return {"User": hero_resource(user, "Assets")}
        hero = owned_character(user, ident)
        forms, maximum = rules(account.references.read_bytes("static_data_get.bin"))
        form = forms.get(hero["CharacterId"])
        if not form or hero.get("LimitBreaks") != maximum:
            raise ValueError("Fully limit break a hero with an available ascended form first")
        if any(s.get("CharacterId") == ident for s in user.get("TrainingSlots", {}).values()):
            raise ValueError("Remove this hero from the Training Room before ascending")
        if not integer(user.get("Cas"), MAX_REVISION - 1):
            raise ValueError("Invalid saved hero revision")
        target, costs = form
        for cost in costs:
            amount = cost["Amount"]
            balances = [v for v in user["Assets"] if v["Id"] == cost["ItemId"]]
            if (
                len(balances) != 1
                or not integer(balances[0]["Amount"], minimum=amount)
                or not integer(balances[0]["Spent"], INT_MAX - amount, -INT_MAX - 1)
            ):
                raise ValueError("Insufficient or invalid ascension currency")
            balances[0]["Amount"] -= amount
            balances[0]["Spent"] += amount
        hero.update(CharacterId=target, RankUpgrade=0)
        user["Cas"] += 1
        save_profile(account, profile)
        db.execute("INSERT INTO hero_ascent_requests VALUES(?,?)", (operation_id, ident))
        return {"User": hero_resource(user, "Assets")}
