# SPDX-License-Identifier: Apache-2.0
"""Handle signed Civil Affairs Center actions on an owned modern Heavenhold."""

import json
import time
from datetime import datetime, timedelta, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.inventory.weapon_options import encode

from . import complaint_board as board
from . import farm_state
from .village import MAX_REVISION, current_village, integer

PREFIX = "/lobby-village/"
ACCEPT, REFUSE, INTERACT, CLAIM, SERVICE, REFRESH, CHARGE = (
    PREFIX + suffix
    for suffix in (
        "accept-complaints",
        "refuse-complaints",
        "add-interaction-count",
        "claim-complete-complaints",
        "claim-service-point-rewards",
        "refresh-complaints",
        "charge-refuse-count",
    )
)
ROUTES = (ACCEPT, REFUSE, INTERACT, CLAIM, SERVICE, REFRESH, CHARGE)


def selection(route, body):
    if route in (ACCEPT, REFUSE, CLAIM):
        ids = body.get("complaintIds")
        if (
            set(body) != {"complaintIds"}
            or not isinstance(ids, list)
            or not 1 <= len(ids) <= 4
            or any(not integer(i, minimum=1) for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Select distinct complaints from the current board")
        return ids
    if route == INTERACT:
        if (
            set(body)
            not in (
                {"complaintId", "conditionKey", "eventChoiceId"},
                {"complaintId", "conditionKey"},
            )
            or any(not integer(body[k], minimum=1) for k in ("complaintId", "conditionKey"))
            or body.get("eventChoiceId") is not None
            and not integer(body["eventChoiceId"], minimum=1)
        ):
            raise ValueError("Invalid Civil Affairs objective")
        return [body["complaintId"]]
    if body:
        raise ValueError("This Civil Affairs action takes no parameters")
    return []


def advance(profile, state, data, route, body, ids, now):
    user = profile["User"]
    level = max(
        (data["centers"].get(r["SpecId"], 0) for r in state["Buildings"] if r["Status"] in (0, 2)),
        default=0,
    )
    if not level:
        raise ValueError("Open the Civil Affairs Center first")
    rows = state.get("Complaints") or []
    offers = {r["SpecId"]: r for r in rows}
    if len(offers) != len(rows):
        raise ValueError("Invalid duplicate saved complaint")
    until = state.get("ComplaintDailyResetTime")
    refreshed = not rows or not until or board.deadline(until) <= now
    if refreshed:
        state["Complaints"] = board.pick(data, level, set(), 4, now)
        state.update(ServicePoint=0, ServicePointRewardStep=0)
        tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        state["ComplaintDailyResetTime"] = tomorrow.isoformat()
    board.charge(state, data, now)
    rewards = []
    if refreshed or route in (CHARGE, REFRESH):
        return rewards, refreshed
    if any(i not in offers or i not in data["complaints"] for i in ids):
        raise ValueError("The selected complaint is not on today's board")
    if route == ACCEPT:
        for i in ids:
            if offers[i]["Status"] != board.NEW:
                raise ValueError("Only a new complaint can be accepted")
            offers[i]["Status"] = board.ACCEPTED
    elif route == REFUSE:
        if any(offers[i]["Status"] not in (board.NEW, board.ACCEPTED) for i in ids):
            raise ValueError("Completed complaints cannot be replaced")
        board.charge(state, data, now, len(ids))
        replacements = dict(zip(ids, board.pick(data, level, offers.keys(), len(ids), now)))
        state["Complaints"] = [replacements.get(r["SpecId"], r) for r in rows]
    elif route == INTERACT:
        i = ids[0]
        rewards = board.interact(
            user,
            offers[i],
            data["complaints"][i],
            data,
            body["conditionKey"],
            body.get("eventChoiceId"),
        )
    elif route == CLAIM:
        for i in ids:
            row, spec = offers[i], data["complaints"][i]
            if row["Status"] != board.ACCEPTED or any(
                row["Interaction"].get(str(c["Key"]), 0) < c["Value"]
                for c in spec["ClearConditions"]
            ):
                raise ValueError("Complete every objective on the selected complaint first")
            row["Status"] = board.COMPLETE
            rewards.extend(spec["Rewards"])
            state["ServicePoint"] += spec.get("ServicePoints", 1)
        record = profile["UserRecord"]
        misc = record["Misc"]
        if not integer(
            misc.get("ComplaintClear", 0), maximum=2**31 - 1 - len(ids)
        ) or not integer(record["Cas"], MAX_REVISION - 1):
            raise ValueError("Invalid complaint mission counter")
        misc["ComplaintClear"] = misc.get("ComplaintClear", 0) + len(ids)
        record["Cas"] += 1
    else:
        claimed = state["ServicePointRewardStep"]
        eligible = sum(state["ServicePoint"] >= t for t in data["thresholds"])
        if not integer(claimed, len(data["service"])) or claimed >= eligible:
            raise ValueError("No outstanding Civil Affairs milestone")
        rewards = data["service"][claimed:eligible]
        state["ServicePointRewardStep"] = eligible
    return rewards, refreshed


def handle(account, route, body, operation_id):
    if body is None and route in (SERVICE, REFRESH, CHARGE):
        body = {}
    if (
        account.needs_prologue()
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or route not in ROUTES
        or not isinstance(body, dict)
    ):
        raise ValueError("Invalid Civil Affairs Center request")
    ids = selection(route, body)
    request = encode([route, body])
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS village_complaint_requests "
            "(operation TEXT PRIMARY KEY, request TEXT NOT NULL, extras TEXT NOT NULL)"
        )
        prior = db.execute(
            "SELECT request,extras FROM village_complaint_requests WHERE operation=?",
            (operation_id,),
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        state = current_village(db)
        if state["UserId"] != user["Id"]:
            raise ValueError("The Civil Affairs Center belongs to another account")
        if prior:
            if prior[0] != request:
                raise ValueError("Civil Affairs request identity reused for another operation")
            extras = json.loads(prior[1])
        else:
            data = board.catalog(account.references.read_bytes("static_data_get.bin"))
            now = datetime.fromtimestamp(time.time(), timezone.utc)
            before = encode(state)
            before_inventory = encode([user["Assets"], user["ItemStackables"]])
            rewards, refreshed = advance(profile, state, data, route, body, ids, now)
            assets = {r["ItemId"] for r in rewards if data["items"][r["ItemId"]]["Type"] == "goods"}
            added = farm_state.grant(user, rewards, assets)
            balance_changed = bool(added) or before_inventory != encode(
                [user["Assets"], user["ItemStackables"]]
            )
            if balance_changed:
                if not integer(user["Cas"], MAX_REVISION - 1):
                    raise ValueError("Invalid Civil Affairs balance revision")
                user["Cas"] += 1
            if balance_changed or (route == CLAIM and not refreshed):
                save_profile(account, profile)
            if before != encode(state):
                if not integer(state["Cas"], MAX_REVISION - 1):
                    raise ValueError("Invalid Civil Affairs village revision")
                state["Cas"] += 1
                db.execute(
                    "INSERT INTO village_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
                    (encode(state),),
                )
            extras = dict(AddedItems=added, RefreshComplaints=refreshed)
            db.execute(
                "INSERT INTO village_complaint_requests VALUES(?,?,?)",
                (operation_id, request, encode(extras)),
            )
        return dict(User=user, UserRecord=profile["UserRecord"], UserLobbyVillage=state, **extras)
