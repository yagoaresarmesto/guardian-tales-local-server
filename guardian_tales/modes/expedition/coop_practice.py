# SPDX-License-Identifier: Apache-2.0
"""One-host, reward-free matches using the client's native solo Expedition path."""

import json

from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.runtime.protocol import Packet
from guardian_tales.settlement.village import INT_MAX, integer

START = "/coop-expedition/start-stage"
END = "/coop-expedition/end-stage"
ROUTES = (START, END)
MARKER = "coop_expedition_solo_practice.enabled"
PUSH = "/push/coop"
RESULTS = {"Victory": 1, "Draw": 2, "Defeated": 3, "Timeout": 4}


def can_retry(account, owner, room):
    if not room["test"] and not (account.references.directory / MARKER).is_file():
        return False
    db = account.db
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='coop_solo_runs' AND type='table'"
    ).fetchone():
        return False
    return (
        db.execute(
            "SELECT 1 FROM coop_solo_runs WHERE owner=? AND generation=? AND revision=? AND status='finished'",
            (owner, room["generation"], room["cas"]),
        ).fetchone()
        is not None
    )


def offer(account, room, roster, operation_id, replay):
    """Issue once in the private room's transaction; retry only an unstarted offer."""
    db = account.db
    owner = account.profile()["User"]["Id"]
    if not room["test"] and not (account.references.directory / MARKER).is_file():
        return ()
    db.execute(
        "CREATE TABLE IF NOT EXISTS coop_solo_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "owner INTEGER NOT NULL, generation TEXT NOT NULL, offer_operation TEXT NOT NULL, "
        "revision INTEGER NOT NULL, status TEXT NOT NULL, descriptor TEXT, "
        "end_request TEXT, UNIQUE(owner,offer_operation))"
    )
    existing = db.execute(
        "SELECT status,descriptor,revision FROM coop_solo_runs "
        "WHERE owner=? AND generation=? AND offer_operation=?",
        (owner, room["generation"], operation_id),
    ).fetchone()
    if existing:
        if existing[0] != "offered" or existing[2] != room["cas"]:
            return ()
        value = existing[1]
    else:
        if (
            replay
            or db.execute(
                "SELECT 1 FROM coop_solo_runs WHERE owner=? AND generation=? AND status IN ('started','finished')",
                (owner, room["generation"]),
            ).fetchone()
        ):
            return ()
        state = json.loads(roster.body)
        if not (
            state["IsPrivate"]
            and state["HostUserId"] == owner
            and state["Mode"] == 7
            and len(state["Slots"]) == 4
            and state["Slots"][0]["User"]["Id"] == owner
            and state["Slots"][0]["IsReady"]
            and not any(state["Slots"][1:])
            and not state["Observers"]
        ):
            raise ValueError("A solo Expedition match needs one ready host and no observers")
        # A newer room supersedes an unplayed offer. A signed run can still
        # finish after a reconnect, using its own issued ID and result receipt.
        db.execute(
            "UPDATE coop_solo_runs SET status='expired' WHERE owner=? AND status='offered'",
            (owner,),
        )
        run = db.execute(
            "INSERT INTO coop_solo_runs(owner,generation,offer_operation,revision,status) "
            "VALUES(?,?,?,?,'offered')",
            (owner, room["generation"], operation_id, room["cas"]),
        ).lastrowid
        if not integer(run, INT_MAX, 1):
            raise ValueError("Co-op Expedition practice IDs exhausted")
        match = {key: state[key] for key in ("Slots", "Observers", "HostUserId", "Mode", "StageId")}
        match.update(CoopId=run, IsBotMatch=False, Secret=0, CoopServerAddr=None)
        value = json.dumps(match, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        db.execute("UPDATE coop_solo_runs SET descriptor=? WHERE id=?", (value, run))
    return (Packet(2, value.encode(), api=PUSH, body_type=1),)


def checked_result(body, owner):
    if set(body) != {"coopId", "result", "coopExpeditionResult", "elapsedMilliseconds"}:
        raise ValueError("Invalid solo Expedition result fields")
    result = body["result"]
    if isinstance(result, str):
        result = RESULTS.get(result)
    if not integer(result, 4, 1) or not integer(body["elapsedMilliseconds"]):
        raise ValueError("Invalid solo Expedition outcome or duration")
    report = body["coopExpeditionResult"]
    if not isinstance(report, dict) or report.keys() - {
        "MvpUserId",
        "GroggyCount",
        "UseSkillCount",
        "Slots",
    }:
        raise ValueError("Invalid solo Expedition stage report")
    mvp = report.get("MvpUserId", 0)
    if (
        type(mvp) is not int
        or mvp not in (-1, 0, owner)
        or not all(integer(report.get(key, 0)) for key in ("GroggyCount", "UseSkillCount"))
    ):
        raise ValueError("Invalid solo Expedition player results")
    slots = report.get("Slots")
    if not isinstance(slots, list) or len(slots) != 4:
        raise ValueError("The Expedition result must match the four issued slots")
    for stats in slots:
        if (
            not isinstance(stats, dict)
            or stats.keys() - {"Score", "ClearRank"}
            or not all(integer(stats.get(key, 0), minimum=-1) for key in ("Score", "ClearRank"))
        ):
            raise ValueError("Invalid solo Expedition slot result")
    return json.dumps(
        [result, body["elapsedMilliseconds"], report], sort_keys=True, separators=(",", ":")
    )


def handle(account, route, body, operation_id):
    if (
        route not in ROUTES
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
    ):
        raise ValueError("A signed Co-op Expedition practice request is required")
    if not isinstance(body, dict) or not integer(body.get("coopId"), minimum=1):
        raise ValueError("The server-issued solo match ID is required")
    db = account.db
    with hero_transaction(db):
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='coop_solo_runs' AND type='table'"
        ).fetchone():
            raise ValueError("No Co-op Expedition practice match has been issued")
        owner = account.profile()["User"]["Id"]
        row = db.execute(
            "SELECT status,generation,end_request,revision FROM coop_solo_runs WHERE id=? AND owner=?",
            (body["coopId"], owner),
        ).fetchone()
        if row is None:
            raise ValueError("Unknown solo Expedition match")
        db.execute(
            "CREATE TABLE IF NOT EXISTS coop_solo_receipts(owner INTEGER, operation TEXT, request TEXT NOT NULL, "
            "PRIMARY KEY(owner,operation))"
        )
        requested = json.dumps([route, body], sort_keys=True, separators=(",", ":"))
        prior = db.execute(
            "SELECT request FROM coop_solo_receipts WHERE owner=? AND operation=?",
            (owner, operation_id),
        ).fetchone()
        if prior and prior[0] != requested:
            raise ValueError("Co-op Expedition request conflicts with its earlier receipt")
        if route == START:
            if set(body) != {"coopId"}:
                raise ValueError("Starting solo Expedition expects only its match ID")
            if row[0] == "offered":
                current = db.execute(
                    "SELECT state FROM coop_private_room WHERE owner=?", (owner,)
                ).fetchone()
                room = json.loads(current[0]) if current else {}
                if room.get("generation") != row[1] or room["cas"] != row[3] or not room["ready"]:
                    raise ValueError("The originating private room is no longer ready")
                db.execute(
                    "UPDATE coop_solo_runs SET status='started' WHERE id=?", (body["coopId"],)
                )
            elif row[0] != "started" and not prior:
                raise ValueError("This practice match has already ended or expired")
            response = {}
        else:
            report = checked_result(body, owner)
            if row[0] == "started":
                db.execute(
                    "UPDATE coop_solo_runs SET status='finished',end_request=? WHERE id=?",
                    (report, body["coopId"]),
                )
            elif row[0] != "finished" or row[2] != report:
                raise ValueError(
                    "Practice settlement needs a started match and a consistent result"
                )
            response = {"RewardState": 0, "AddedCoopPoint": 0, "AddedItems": []}
        if not prior:
            db.execute(
                "INSERT INTO coop_solo_receipts VALUES(?,?,?)", (owner, operation_id, requested)
            )
        return response
