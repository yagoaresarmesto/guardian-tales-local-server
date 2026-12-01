# SPDX-License-Identifier: Apache-2.0
"""Reconstruct the native summon log from completed local draw receipts."""

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import integer

ROUTE = "/summon/history"


@lru_cache(maxsize=2)
def limits(path, revision):
    constants = json.loads(source_tables(path.read_bytes())["constants"][1])
    return constants["SummonLogDay"], constants["SummonLogCount"]


def read(account, route, body, operation_id=None):
    if route != ROUTE or body not in (None, {}):
        raise ValueError("Summon history accepts no parameters")
    response = {}
    source = account.references.directory / "static_data_get.bin"
    days, count = limits(source, source.stat().st_mtime_ns) if source.is_file() else (7, 30)
    if not integer(days, maximum=3650, minimum=1) or not integer(count, maximum=10000, minimum=1):
        raise ValueError("Invalid summon history limits")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    for key, table in (
        ("CharacterHistories", "character_summon_requests"),
        ("WeaponHistories", "weapon_summon_requests"),
    ):
        rows = account.db.execute(
            f"SELECT request, results, created_at FROM {table} WHERE created_at >= ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (cutoff, count),
        )
        history = []
        for request, results, created in rows:
            draw = json.loads(request)
            # The native converter reads spec, result state and crystal amount from each int array.
            history.append(
                {
                    "Summoned": created,
                    "SummonKind": 2 if "IsPickUp" in draw else 3,
                    "SummonCostType": draw["SummonCostType"],
                    "PickUpSpecId": None,
                    "Results": [
                        [r["SpecId"], r["State"], r["StateValue"]] for r in json.loads(results)
                    ],
                }
            )
        response[key] = history
    return response
