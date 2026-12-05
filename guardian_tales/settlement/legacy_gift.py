# SPDX-License-Identifier: Apache-2.0
"""Collect the Little Princess's scheduled gift on the original Heavenhold board."""

import json
import math
import random
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.stamina_regen import TIMESTAMP

from . import farm_state, legacy_heavenhold
from .village import MAX_REVISION, integer

ROUTE = "/heavenhold/recv-gift"


@lru_cache(maxsize=1)
def catalog(data):
    tables = source_tables(data)
    if "lobbyvillage" not in tables or "heavenholddata" not in tables:
        raise ValueError("The original Princess gift catalog is missing")
    return pool(
        json.loads(tables["heavenholddata"][1])["Constants"],
        json.loads(tables["lobbyvillage"][1])["Candidate"],
    )


def pool(rules, candidates):
    group = rules.get("PrincessPresentCandidate")
    minutes = rules.get("PrincessPresentInterval")
    rows = [r for r in candidates if r["GroupId"] == group]
    if (
        not integer(group, minimum=1)
        or not integer(minutes, 365 * 24 * 60, 1)
        or not rows
        or any(
            r["ItemId"] not in (70001, 70003, 70005)
            or not integer(r["Amount"], minimum=1)
            or type(r["Probability"]) not in (float, int)
            or not 0 < r["Probability"] <= 1
            for r in rows
        )
        or not math.isclose(sum(r["Probability"] for r in rows), 1)
    ):
        raise ValueError("Incomplete Princess gift pool or interval")
    return timedelta(minutes=minutes), rows


def receive(account, route, body, operation_id):
    if (
        route != ROUTE
        or body not in (None, {})
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or not legacy_heavenhold.available(account)
    ):
        raise ValueError("Original Heavenhold gift requires an eligible account and no arguments")
    db = account.db
    with hero_transaction(db):
        db.execute("CREATE TABLE IF NOT EXISTS legacy_princess_gifts (id TEXT PRIMARY KEY)")
        profile = account.profile()
        user = profile["User"]
        state = legacy_heavenhold.current(account)
        reply = {legacy_heavenhold.RESOURCE: state, "User": user}
        if not db.execute(
            "INSERT OR IGNORE INTO legacy_princess_gifts VALUES(?)", (operation_id,)
        ).rowcount:
            return reply
        stamp = state.get("NextGiftTime")
        if stamp is None:
            return reply
        match = TIMESTAMP.fullmatch(stamp) if isinstance(stamp, str) else None
        if not match:
            raise ValueError("Invalid original Heavenhold gift timestamp")
        due = datetime.fromisoformat(stamp)
        fraction = match.group(1) or ""
        if len(fraction) == 7 and fraction[-1] != "0":
            due += timedelta(microseconds=1)
        now = datetime.fromtimestamp(time.time(), timezone.utc)
        if now < due:
            return reply
        interval, rows = catalog(account.references.read_bytes("static_data_get.bin"))
        reward = random.choices(rows, weights=[r["Probability"] for r in rows])[0]
        if not integer(user["Cas"], MAX_REVISION - 1):
            raise ValueError("Invalid Princess gift inventory revision")
        reply["AddedItems"] = farm_state.grant(user, [reward], {reward["ItemId"]})
        state["NextGiftTime"] = (now + interval).isoformat()
        user["Cas"] += 1
        save_profile(account, profile)
        legacy_heavenhold.write(db, state)
        return reply
