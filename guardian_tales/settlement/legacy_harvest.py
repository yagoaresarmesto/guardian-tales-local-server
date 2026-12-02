# SPDX-License-Identifier: Apache-2.0
"""Harvest old Heavenhold's Inn and facilities on their separate production clocks."""

import json
from collections import Counter
from ctypes import c_float
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables

from . import farm_state, legacy_heavenhold
from .village import GOLD, MAX_REVISION, SOUL_POINTS, integer
from .village_tickets import INN_TICKET, notice

ALL = "/heavenhold/harvests/all/v2"
TICKET = "/heavenhold/harvests/use-ticket"
ROUTES = (ALL, TICKET)
FACTORS = ("Food", "Drinks", "Game")


@lru_cache(maxsize=2)
def catalog(data):
    tables = source_tables(data)
    if "heavenholddata" not in tables or "heavenholddeploydata" not in tables:
        raise ValueError("Missing Legacy Heavenhold production tables")
    specs = {row["Id"]: row for row in json.loads(tables["heavenholddeploydata"][1])}
    rule = json.loads(tables["heavenholddata"][1])["Constants"]
    limit = json.loads(tables["constants"][1])["NumSlideMaxCount"]
    return specs, rule, limit


def f32(n):
    return c_float(n).value


def production(state, specs, rule, soul_seconds, gold_seconds):
    built = [specs.get(row["SpecId"], {}) for row in state["DeployData"] if row["WorkType"] == 0]
    inns = [r for r in built if r.get("BuildingType") == "Inn"]
    if len(inns) != 1:
        raise ValueError("Legacy production requires one working Inn")
    inn = inns[0]
    level = inn["Level"] - 1
    guests = rule["InnHeroMaxCount"][level]
    factors = Counter()
    for spec in built:
        factors[spec.get("FactorType")] += spec.get("FactorValue", 0)
    least = min(factors[f] for f in FACTORS) + factors["All"]
    rate = min(rule["MaxSPGeneration"], f32(f32(rule["SPBonus"] * guests) + f32(least / guests)))
    per_slot = int(f32(f32(soul_seconds / rule["CircuitTime"]) * rate))
    slots = guests + rule["SuperSoulPointMaxCountV2"][level] * rule["SuperSoulPointScale"]
    soul = min(inn["RewardAmount"], per_slot) * slots
    gold = 0
    if gold_seconds >= rule["ResourceRewardTime"]:
        gold = sum(
            min(spec["RewardAmount"], round(f32(f32(spec["RewardProduction"]) * f32(gold_seconds))))
            for spec in built
            if spec.get("RewardId") == GOLD
        )
    return soul, gold, per_slot


def elapsed(timestamp, now):
    if (
        not isinstance(timestamp, str)
        or (last := datetime.fromisoformat(timestamp)).utcoffset() is None
    ):
        raise ValueError("Invalid Legacy Heavenhold harvest clock")
    return max(0, int(now.timestamp()) - int(last.timestamp()))


def handle(account, route, body, operation_id):
    if not operation_id or route not in ROUTES or not legacy_heavenhold.available(account):
        raise ValueError("Legacy Heavenhold harvest requires its signed story state")
    count = 1
    if route == TICKET:
        if (
            not isinstance(body, dict)
            or set(body) != {"count", "clientFinalSoulPointGen"}
            or not integer(body["count"], minimum=1)
            or not integer(body["clientFinalSoulPointGen"])
        ):
            raise ValueError("Select a ticket count and the current Inn preview")
        count = body["count"]
    elif body not in (None, {}):
        raise ValueError("Collect Legacy Heavenhold production without parameters")
    request = json.dumps(body or {}, sort_keys=True, separators=(",", ":"))
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS legacy_harvest_requests "
            "(id TEXT PRIMARY KEY, route TEXT NOT NULL, request TEXT NOT NULL)"
        )
        previous = db.execute(
            "SELECT route, request FROM legacy_harvest_requests WHERE id=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        state = legacy_heavenhold.current(account)
        reply = {"User": user, legacy_heavenhold.RESOURCE: state, "AddedItems": []}
        if previous:
            if previous != (route, request):
                raise ValueError("Legacy harvest request identity reused for another operation")
            return reply
        specs, rule, limit = catalog(account.references.read_bytes("static_data_get.bin"))
        now = datetime.now(timezone.utc)
        clocks = state["LastHarvestTime"]
        if route == ALL:
            soul_seconds = elapsed(clocks["SoulPoint"], now)
            gold_seconds = elapsed(clocks["Building"], now)
        else:
            if count > limit:
                raise ValueError("The Inn ticket selection exceeds the installed slider limit")
            soul_seconds = gold_seconds = 3600
        soul, gold, per_slot = production(state, specs, rule, soul_seconds, gold_seconds)
        balance = next((r for r in user["Assets"] if r["Id"] == SOUL_POINTS), None)
        if not balance or not integer(balance.get("MaxAdj")) or not integer(balance.get("Amount")):
            raise ValueError("Legacy Heavenhold requires a valid saved Soul Point wallet")
        room = max(0, rule["DefaultMaxSP"] + balance["MaxAdj"] - balance["Amount"])
        if route == TICKET:
            if body["clientFinalSoulPointGen"] != per_slot:
                raise ValueError("The Inn production preview changed. Reopen the ticket popup")
            if soul * count > room:
                raise ValueError("The ticket production exceeds your Soul Point capacity")
            farm_state.pay(user, [notice(INN_TICKET, count)])
        else:
            soul = min(room, soul) if soul_seconds >= rule["ResourceRewardTime"] else 0
            if soul:
                clocks["SoulPoint"] = now.isoformat()
            if gold:
                clocks["Building"] = now.isoformat()
        rewards = [notice(k, v * count) for k, v in ((SOUL_POINTS, soul), (GOLD, gold)) if v]
        if rewards or route == TICKET:
            if not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError("Legacy Heavenhold harvest revision overflow")
            reply["AddedItems"] = farm_state.grant(user, rewards, {SOUL_POINTS, GOLD})
            user["Cas"] += 1
            save_profile(account, profile)
        legacy_heavenhold.write(db, state)
        db.execute(
            "INSERT INTO legacy_harvest_requests VALUES(?,?,?)", (operation_id, route, request)
        )
        return reply
