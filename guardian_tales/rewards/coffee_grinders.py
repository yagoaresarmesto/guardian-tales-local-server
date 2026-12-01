# SPDX-License-Identifier: Apache-2.0
"""Exchange five Coffee Grinders for stamina capacity or the capped reserve refill."""

import json
from functools import lru_cache

from guardian_tales.campaigns.campaign import CHARGED_STAMINA, RESERVE_STAMINA
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer

ROUTE = "/user/use-stamina-pieces"
PIECES = 70010


@lru_cache(maxsize=1)
def rules(raw):
    constants = json.loads(source_tables(raw)["constants"][1])
    return tuple(
        constants[k]
        for k in (
            "MaxStaminaDefault",
            "MaxStaminaLimit",
            "MaxStaminaIncrementAmountByStaminaPieces",
            "StaminaPiecesForMaxStaminaIncrement",
            "MaxStaminaLimitChargeStamina",
            "MaxStamina",
        )
    )


def handle(account, route, body, operation_id):
    if route != ROUTE or body not in (None, {}) or not operation_id or account.needs_prologue():
        raise ValueError("Coffee Grinder exchange accepts no parameters after the prologue")
    db = account.db
    with hero_transaction(db):
        db.execute("CREATE TABLE IF NOT EXISTS coffee_grinder_requests(operation TEXT PRIMARY KEY)")
        profile = account.profile()
        user = profile["User"]
        if not db.execute(
            "SELECT 1 FROM coffee_grinder_requests WHERE operation=?", (operation_id,)
        ).fetchone():
            assets = {r["Id"]: r for r in user["Assets"]}
            if not {PIECES, CHARGED_STAMINA, RESERVE_STAMINA} <= assets.keys() or len(
                assets
            ) != len(user["Assets"]):
                raise ValueError("Missing or duplicate stamina assets")
            grinders, coffee, reserve = (
                assets[i] for i in (PIECES, CHARGED_STAMINA, RESERVE_STAMINA)
            )
            base, cap, increment, cost, capped_refill, storage = rules(
                account.references.read_bytes("static_data_get.bin")
            )
            if (
                not all(
                    integer(n, minimum=1)
                    for n in (base, cap, increment, cost, capped_refill, storage)
                )
                or base > cap
            ):
                raise ValueError("Invalid Coffee Grinder rule in client catalog")
            if not integer(coffee["MaxAdj"]) or not integer(user["Cas"], maximum=MAX_REVISION - 1):
                raise ValueError("Invalid capacity or account revision")
            if not integer(grinders["Amount"], minimum=cost) or not integer(
                grinders["Spent"], maximum=INT_MAX - cost
            ):
                raise ValueError("Insufficient Coffee Grinders or spending counter is full")
            maximum = base + coffee["MaxAdj"]
            gain = min(increment, max(0, cap - maximum))
            refill = maximum + gain if gain else capped_refill
            if not integer(reserve["Amount"], maximum=storage - refill):
                raise ValueError("Insufficient space for the reserve stamina refill")
            grinders["Amount"] -= cost
            grinders["Spent"] += cost
            coffee["MaxAdj"] += gain
            reserve["Amount"] += refill
            user["Cas"] += 1
            save_profile(account, profile)
            db.execute("INSERT INTO coffee_grinder_requests VALUES(?)", (operation_id,))
        return {"User": {k: user[k] for k in ("Id", "Cas", "Assets")}}
