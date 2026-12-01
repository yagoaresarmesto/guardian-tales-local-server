# SPDX-License-Identifier: Apache-2.0
"""Awakening Dungeon entry, phase rewards, ticket refills and sweeps."""

import json
from collections import Counter
from datetime import datetime, timedelta, timezone

from guardian_tales.campaigns.story_quests import grant, save_profile
from guardian_tales.settlement.village import integer
from guardian_tales.summons.summon_payment import spend_gems

from .garage_rewards import catalog, collect, prepare_run

BASE = "/garage/"
OPEN, START, LOSS, CLEAR, END, SWEEP, REFILL = (
    BASE + suffix
    for suffix in (
        "open-stage",
        "start-stage",
        "add-loss-time",
        "clear-stage",
        "end-stage",
        "sweep-stage",
        "reset-playcount",
    )
)
FIELDS = {
    OPEN: {"StageId"},
    START: {"StageId"},
    LOSS: {"StageId", "LossTime"},
    CLEAR: {"StageId", "PhaseCleared", "IsAuto"},
    END: {"StageId"},
    SWEEP: {"StageId", "Count"},
    REFILL: set(),
}
ROUTES = tuple(FIELDS)


def refresh_ticket(user, now):
    ticket = user["GarageTicket"]
    if not integer(ticket.get("PlayCount")) or not integer(ticket.get("RefillCount")):
        raise ValueError("Invalid saved Awakening Dungeon ticket counter")
    deadline = (
        datetime.fromisoformat(ticket["NextDailyReset"]) if ticket.get("NextDailyReset") else None
    )
    if deadline and deadline.utcoffset() is None:
        raise ValueError("Invalid Awakening Dungeon reset date")
    if not deadline or deadline <= now:
        tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        ticket.update(PlayCount=0, RefillCount=0, NextDailyReset=tomorrow.isoformat())
    return ticket


def refill(user, ticket, spec, count):
    if count > spec["RefillLimit"] - ticket["RefillCount"] or count > ticket["PlayCount"]:
        raise ValueError("Awakening Dungeon ticket refill limit reached")
    costs = spec["RefillCost"]
    cost = sum(
        costs[min(i, len(costs) - 1)]
        for i in range(ticket["RefillCount"], ticket["RefillCount"] + count)
    )
    spend_gems(user, cost)
    ticket["RefillCount"] += count
    ticket["PlayCount"] -= count * spec["RefillAmount"]


def award(account, profile, totals):
    return grant(
        account, profile, [{"ItemId": key, "Amount": value} for key, value in totals.items()]
    )["AddedItems"]


def record_clear(profile, stage, count):
    record = profile["UserRecord"]
    record["GarageClearCount"] += count
    # The stock Myth Compass objective specifies a level 110+ Awakening Dungeon.
    if stage.get("StageNo", 0) >= 110:
        misc = record.setdefault("Misc", {})
        misc["UpperGarageCount"] = misc.get("UpperGarageCount", 0) + count
    record["Cas"] += 1


def perform(account, profile, route, body, now, stages, ticket_spec, chance):
    db = account.db
    ticket = refresh_ticket(profile["User"], now)
    if route == REFILL:
        refill(profile["User"], ticket, ticket_spec, 1)
        return {}
    ident = body["StageId"]
    if not integer(ident, minimum=1) or ident not in stages:
        raise ValueError("Unknown Awakening Dungeon stage")
    stage = stages[ident]
    states = profile["UserProgress"]["StageStates"]
    state = states.get(str(ident), 0)
    row = db.execute("SELECT stage,started,run FROM garage_session WHERE id=1").fetchone()
    same = row is not None and row[0] == ident
    remaining = ticket_spec["PlayLimit"] - ticket["PlayCount"]
    if route == OPEN:
        if (
            not state
            and not stage.get("IsOpened")
            and not any(
                prev["ChapterId"] == stage["ChapterId"]
                and prev["OrderId"] == stage["OrderId"] - 1
                and states.get(str(prev["Id"]), 0) & 4
                for prev in stages.values()
            )
        ):
            raise ValueError("Clear the preceding Awakening Dungeon first")
        # A fresh entry after an interrupted fight replaces the abandoned preview.
        run = prepare_run(stage, chance)
        db.execute(
            "INSERT OR REPLACE INTO garage_session VALUES(1,?,0,?)", (ident, json.dumps(run))
        )
        return run
    if route == END:
        if same:
            db.execute("DELETE FROM garage_session WHERE id=1")
        return {}
    if route == SWEEP:
        count = body["Count"]
        if not state & 128 or not integer(
            count, maximum=ticket_spec["PlayLimit"] + ticket_spec["RefillLimit"], minimum=1
        ):
            raise ValueError("Sweep requires a gold clear and a valid run count")
        extra = max(0, count - remaining)
        if extra > ticket_spec["RefillLimit"] - ticket["RefillCount"]:
            raise ValueError("Awakening Dungeon daily refill limit reached")
        # The sweep confirmation quotes the gem cost for entries beyond today's allowance.
        ticket["PlayCount"] += count
        if extra:
            refill(profile["User"], ticket, ticket_spec, extra)
        # A sweep starts a new visit even if the app closed during a previous fight.
        db.execute("DELETE FROM garage_session WHERE id=1")
        totals = Counter()
        for _ in range(count):
            run = prepare_run(stage, chance)
            flags = {
                phase: int(index < run["GoldenCarCount"])
                for index, phase in enumerate(stage["Phase"])
            }
            _, drops = collect(run, stage, flags)
            totals.update(drops)
        record_clear(profile, stage, count)
        return {"AddedItems": award(account, profile, totals)}
    if not same:
        raise ValueError("Open the Awakening Dungeon before reporting this run")
    if route == START:
        if remaining <= 0:
            raise ValueError("No Awakening Dungeon tickets remain")
        run = json.loads(row[2])
        if not row[1]:
            run["StartedAt"] = now.isoformat()
            db.execute("UPDATE garage_session SET started=1,run=? WHERE id=1", (json.dumps(run),))
        return {"Now": run["StartedAt"]}
    if not row[1]:
        raise ValueError("Start this Awakening Dungeon before reporting progress")
    if route == LOSS:
        if not integer(body["LossTime"]):
            raise ValueError("Invalid Awakening Dungeon timer adjustment")
        run = json.loads(row[2])
        run["LossTime"] = run.get("LossTime", 0) + body["LossTime"]
        if not integer(run["LossTime"]):
            raise ValueError("Accumulated Awakening Dungeon timer adjustment is too large")
        db.execute("UPDATE garage_session SET run=? WHERE id=1", (json.dumps(run),))
        return {}
    flags = body["PhaseCleared"]
    if (
        type(body["IsAuto"]) is not bool
        or not isinstance(flags, dict)
        or not flags.keys() <= {str(phase) for phase in stage["Phase"]}
        or not all(type(v) in (bool, int) and v in (0, 1) for v in flags.values())
    ):
        raise ValueError("Invalid Awakening Dungeon phase results")
    (rank, grade), totals = collect(json.loads(row[2]), stage, flags)
    if state & 4 or not grade:
        ticket["PlayCount"] += 1
    if grade:
        states[str(ident)] = state | grade | 4
        if body["IsAuto"] and grade == 128:
            states[str(ident)] |= 256
        for next_stage in stages.values():
            if (
                next_stage["ChapterId"] == stage["ChapterId"]
                and next_stage["OrderId"] == stage["OrderId"] + 1
            ):
                key = str(next_stage["Id"])
                states[key] = states.get(key, 0) | 1
        profile["UserProgress"]["Cas"] += 1
        record_clear(profile, stage, 1)
    db.execute("DELETE FROM garage_session WHERE id=1")
    return {"Rank": rank, "AddedItems": award(account, profile, totals)}


def handle(account, route, body, operation_id, now=None):
    if body is None and route == REFILL:
        body = {}
    if route not in FIELDS or not isinstance(body, dict) or set(body) != FIELDS[route]:
        raise ValueError("Unexpected Awakening Dungeon request fields")
    if account.needs_prologue():
        raise ValueError("Complete the prologue before playing the Awakening Dungeon")
    stages, spec, chance = catalog(account.references.read_bytes("static_data_get.bin"))
    request = json.dumps([route, body], sort_keys=True, separators=(",", ":"))
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS garage_session (id INTEGER PRIMARY KEY CHECK(id=1), stage INTEGER, started INTEGER, run TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS garage_requests (operation TEXT PRIMARY KEY, request TEXT, result TEXT)"
        )
        receipt = db.execute(
            "SELECT request,result FROM garage_requests WHERE operation=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        if receipt:
            if receipt[0] != request:
                raise ValueError("Awakening Dungeon request identity reused")
            result = json.loads(receipt[1])
        else:
            before = json.dumps(profile["User"], separators=(",", ":"))
            result = perform(
                account,
                profile,
                route,
                body,
                now or datetime.now(timezone.utc),
                stages,
                spec,
                chance,
            )
            user_changed = json.dumps(profile["User"], separators=(",", ":")) != before
            if user_changed:
                profile["User"]["Cas"] += 1
            if route in (CLEAR, SWEEP, REFILL) or user_changed:
                save_profile(account, profile)
            db.execute(
                "INSERT INTO garage_requests VALUES(?,?,?)",
                (operation_id, request, json.dumps(result)),
            )
        user = profile["User"]
        return dict(
            result,
            User={
                k: user[k]
                for k in ("Id", "Cas", "GarageTicket", "Assets", "ItemStackables", "ItemIdCounter")
            },
            UserProgress={k: profile["UserProgress"][k] for k in ("UserId", "Cas", "StageStates")},
            UserRecord={
                k: profile["UserRecord"][k]
                for k in ("UserId", "Cas", "GarageClearCount", "Misc")
                if k in profile["UserRecord"]
            },
        )
