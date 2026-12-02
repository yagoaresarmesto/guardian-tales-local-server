# SPDX-License-Identifier: Apache-2.0
"""Modern village party edits, instant production tickets and visiting airships."""

import json
import random
import time
from ctypes import c_float

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction

from . import basecamp_parties, farm_state, village
from .village import GOLD, MAX_REVISION, MAX_TIME, SOUL_POINTS, integer

PREFIX = "/lobby-village/"
CHANGE, UNLOCK = PREFIX + "change-basecamp-party", PREFIX + "unlock-basecamp-party"
CAMP, INN, VISITOR = (
    PREFIX + s for s in ("harvest-basecamp-ticket", "harvest-inn-ticket", "harvest-visitor")
)
FIELDS = {
    CHANGE: {"partyId", "characterIds"},
    UNLOCK: {"partyId"},
    CAMP: {"itemId", "count"},
    INN: {"count"},
    VISITOR: set(),
}
ROUTES = tuple(FIELDS)
INN_TICKET = 110301
CAMP_TICKETS = (110102, 110106, 110112, 110124)


def notice(ident, amount):
    return {"ItemId": ident, "Amount": amount}


def camp_ticket(user, state, data, body):
    count = body["count"]
    ticket = next((r for r in user["ItemStackables"] if r["Id"] == body["itemId"]), None)
    if (
        not ticket
        or ticket["ItemId"] not in CAMP_TICKETS
        or ticket.get("Locked")
        or not integer(ticket["Amount"], minimum=count)
    ):
        raise ValueError("Select an owned Guardian Point ticket with sufficient quantity")
    spec = data.items.get(ticket["ItemId"], {})
    hours = spec.get("Level")
    if spec.get("Type") != "ticket" or not integer(hours, 24, 1):
        raise ValueError("This ticket has no Guardian Point duration")
    score = basecamp_parties.hourly_score(user, state, data) * count * hours
    if not integer(score, minimum=1):
        raise ValueError("Assign a scoring Base Camp party before using a ticket")
    ticket["Amount"] -= count
    return camp_rewards(user, data, score, round_up=True)


def camp_rewards(user, data, score, *, round_up=False):
    point = data.guardian["GuardianPointItemId"]
    bank = next((row["Amount"] for row in user["Assets"] if row["Id"] == point), 0)
    final = data.levels[-1]
    cap = final["TotalExp"] - final["NeedExp"]
    remaining = max(0, cap - user.get("GuardianExperience", 0) - bank)
    points = min(remaining, score)
    # The capped ticket preview rounds conversion up, including a partial gold unit.
    ratio = data.guardian["PointToGoldRatio"]
    gold = (score - points + (ratio - 1 if round_up else 0)) // ratio
    return [notice(k, v) for k, v in ((point, points), (GOLD, gold)) if v]


def inn_ticket(account, user, state, data, count):
    if count > data.slide_limit:
        raise ValueError("This exceeds the inn ticket slider limit")
    rule = data.items.get(INN_TICKET, {})
    if rule.get("Type") != "ticket" or rule.get("Level") != 1:
        raise ValueError("The hourly Heavenhold harvest ticket is unavailable")
    catalog = village.load_catalog(account.references)
    sp, gold, facilities = village.production(state, catalog, 0, ticket_seconds=3600)
    totals = {SOUL_POINTS: sp, GOLD: gold}
    for _, ident, amount in facilities:
        totals[ident] += amount
    balance = next((r for r in user["Assets"] if r["Id"] == SOUL_POINTS), None)
    if (
        balance is None
        or totals[SOUL_POINTS] * count + balance["Amount"]
        > catalog["sp_base_max"] + balance["MaxAdj"]
    ):
        raise ValueError("The ticket production exceeds your Soul Point capacity")
    rewards = [notice(k, v * count) for k, v in totals.items() if v]
    if not rewards or any(not integer(r["Amount"], minimum=1) for r in rewards):
        raise ValueError("The inn has no valid hourly ticket production")
    farm_state.pay(user, [notice(INN_TICKET, count)])
    return rewards


def airship(account, user, state, data, now):
    visitor = state.get("Airship") or {}
    deadline = visitor.get("NextVisitTime")
    enhanced = visitor.get("NextSuperSoulPoint")
    if not integer(deadline, MAX_TIME, 1) or now < deadline or type(enhanced) is not bool:
        raise ValueError("The visiting airship is not ready")
    tiers = state.get("Manufacture") or []
    if (
        len(tiers) != 3
        or {t["Type"] for t in tiers} != {1, 2, 3}
        or any(not integer(t["Level"], minimum=1) for t in tiers)
    ):
        raise ValueError("Invalid village manufacture levels")
    constants = data.village
    average = c_float(sum(t["Level"] for t in tiers) / len(tiers)).value
    scaled = c_float(average * constants["InnFactorLevelMigrationValue"]).value
    amount = c_float(scaled * constants["VisitFollowerSPAdjustment"]).value
    if enhanced:
        amount = c_float(amount * constants["SuperSoulPointScale"]).value
    base = village.load_catalog(account.references)["sp_base_max"]
    wallet = next((r for r in user["Assets"] if r["Id"] == SOUL_POINTS), None)
    if wallet is None:
        raise ValueError("The village has no saved Soul Point balance")
    amount = min(int(amount), max(0, base + wallet["MaxAdj"] - wallet["Amount"]))
    visitor["NextVisitTime"] = now + constants["VisitFollowerInterval"]
    visitor["NextSuperSoulPoint"] = random.random() < constants["SuperSoulPointProbability"]
    return [notice(SOUL_POINTS, amount)] if amount else []


def handle(account, route, body, operation_id):
    if body is None and route == VISITOR:
        body = {}
    if (
        not operation_id
        or account.needs_prologue()
        or not isinstance(body, dict)
        or body.keys() != FIELDS[route]
        or any(not integer(v, minimum=1) for k, v in body.items() if k != "characterIds")
    ):
        raise ValueError("Invalid village action or parameters")
    encoded = json.dumps(body, separators=(",", ":"), sort_keys=True)
    db = account.db
    with hero_transaction(db):
        profile = account.profile()
        user = profile["User"]
        state = village.current_village(db)
        if state.get("UserId") != user["Id"]:
            raise ValueError("The village belongs to another account")
        db.execute(
            "CREATE TABLE IF NOT EXISTS village_party_ticket_requests (id TEXT PRIMARY KEY, route TEXT, body TEXT, added TEXT)"
        )
        prior = db.execute(
            "SELECT route,body,added FROM village_party_ticket_requests WHERE id=?", (operation_id,)
        ).fetchone()
        if prior:
            if prior[:2] != (route, encoded):
                raise ValueError("Village request identity reused for another action")
            return {"User": user, "UserLobbyVillage": state, "AddedItems": json.loads(prior[2])}
        data = basecamp_parties.catalog(account.references.read_bytes("static_data_get.bin"))
        before = json.dumps(state)
        rewards = []
        if route in (CHANGE, UNLOCK, CAMP):
            if not any(
                r["SpecId"] in data.camp_ids and r["Status"] in (0, 2) for r in state["Buildings"]
            ):
                raise ValueError("Open the Guardian Base Camp first")
            if route == CAMP:
                rewards = camp_ticket(user, state, data, body)
            else:
                basecamp_parties.update_party(user, state, data, body, route == CHANGE)
        elif route == INN:
            rewards = inn_ticket(account, user, state, data, body["count"])
        else:
            rewards = airship(account, user, state, data, int(time.time()))
        added = []
        if rewards:
            if not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError("Village reward revision overflow")
            added = farm_state.grant(
                user, rewards, {SOUL_POINTS, GOLD, data.guardian["GuardianPointItemId"]}
            )
            user["Cas"] += 1
            save_profile(account, profile)
        if before != json.dumps(state):
            if not integer(state["Cas"], MAX_REVISION - 1):
                raise ValueError("Village revision overflow")
            state["Cas"] += 1
            db.execute(
                "INSERT INTO village_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
                (json.dumps(state, separators=(",", ":")),),
            )
        db.execute(
            "INSERT INTO village_party_ticket_requests VALUES(?,?,?,?)",
            (operation_id, route, encoded, json.dumps(added)),
        )
        return {"User": user, "UserLobbyVillage": state, "AddedItems": added}
