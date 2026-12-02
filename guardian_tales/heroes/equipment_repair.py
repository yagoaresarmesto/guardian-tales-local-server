# SPDX-License-Identifier: Apache-2.0
"""Reconcile unresolved inventory instance IDs reported during account loading."""

import json

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.inventory.jewel_upgrade import owned_inventory
from guardian_tales.settlement.village import MAX_REVISION, integer

from .characters import hero_resource
from .hero_equipment import SLOTS

REPAIR = "/user/fix-character-equipments"
ROUTES = (REPAIR,)


def index_by_id(rows):
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not integer(row.get("Id"), minimum=1) for row in rows
    ):
        raise ValueError("Equipment repair requires valid inventory and hero instance IDs")
    indexed = {row["Id"]: row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("Equipment repair requires unambiguous inventory and hero instance IDs")
    return indexed


def repair_hero(hero, owned):
    # ApplyEquipment resolves numeric values in User.Items. Null and embedded
    # item objects have separate client paths and cannot indicate this lookup failure.
    changed = False
    for slot in SLOTS:
        value = hero.get(slot)
        if type(value) is int and value not in owned:
            hero[slot] = None
            changed = True
    costumes = hero.get("EquipCostumes")
    if isinstance(costumes, dict):
        missing = [k for k, v in costumes.items() if type(v) is int and v not in owned]
        for key in missing:
            del costumes[key]
        changed |= bool(missing)
    return changed


def handle(account, route, body, operation_id=None):
    if (
        route != REPAIR
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or not isinstance(body, dict)
        or set(body) != {"characterIds"}
    ):
        raise ValueError("Equipment repair requires a list of owned hero instance IDs")
    ids = body["characterIds"]
    if (
        not isinstance(ids, list)
        or not ids
        or any(not integer(i, minimum=1) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Select distinct owned heroes for equipment repair")
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"))
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT route,request FROM hero_equipment_requests WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        if previous:
            if previous != (route, encoded):
                raise ValueError("Equipment request identity reused for another operation")
            return {"User": hero_resource(user)}
        roster = index_by_id(user.get("Characters"))
        if not set(ids) <= roster.keys():
            raise ValueError("Only owned hero instances can report unresolved equipment")
        owned = index_by_id(owned_inventory(user))
        changed = False
        for ident in ids:
            changed |= repair_hero(roster[ident], owned)
        if changed:
            if not integer(user.get("Cas"), MAX_REVISION - 1):
                raise ValueError("Invalid account revision for equipment repair")
            user["Cas"] += 1
            save_profile(account, profile)
        db.execute(
            "INSERT INTO hero_equipment_requests VALUES(?,?,?)", (operation_id, route, encoded)
        )
        return {"User": hero_resource(user)}
