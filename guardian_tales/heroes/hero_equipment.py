# SPDX-License-Identifier: Apache-2.0
"""Atomic owned-hero equipment changes with persistent retry identities."""

import json
from functools import lru_cache

from guardian_tales.administration.head_hunter_static import active_spec as head_hunter_spec
from guardian_tales.administration.test_item_static import active_specs
from guardian_tales.modes.guild.raid_static import decode, records
from guardian_tales.settlement.village import MAX_REVISION, integer
from guardian_tales.teams.presets import GEAR_FIELDS, validate_members

from .characters import hero_resource as resource

EQUIP_COSTUME = "/user/change-equip-costume"
EQUIP_PARTY = "/user/change-characters-equipments"
# The character's EquipCostumes map uses the numeric client weapon type as its key.
COSTUME_WEAPON_TYPES = {
    1: "onehandsword",
    2: "twohandsword",
    3: "assaultrifle",
    4: "bow",
    5: "basket",
    6: "staff",
    7: "gauntlet",
    8: "shield",
    10: "claw",
}
ROUTES = {
    "/user/change-weapons": ("Weapon1", "Weapon2"),
    "/user/change-accessory": ("Accessory1",),
    "/user/change-costume": ("Costume",),
    EQUIP_COSTUME: ("EquipCostume", "WeaponType"),
    "/user/change-orb": ("Orb", "Slot"),
    "/user/change-merch": ("Merch",),
    "/user/change-relic": ("Relic",),
}
SLOTS = ("Weapon1", "Weapon2", "Accessory1", "Orb1", "Orb2", "Merch", "Relic", "Costume")
ALL_ROUTES = (*ROUTES, EQUIP_PARTY)


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS hero_equipment_requests "
        "(operation_id TEXT PRIMARY KEY, route TEXT NOT NULL, request TEXT NOT NULL)"
    )


@lru_cache(maxsize=2)
def catalog(body):
    tables = records(decode(body))[1]
    result = []
    for name in ("heroes", "items"):
        rows = json.loads(tables.get(name, (0, "null", 0))[1])
        if (
            not isinstance(rows, list)
            or not 1 <= len(rows) <= 100000
            or any(not isinstance(r, dict) or not integer(r.get("Id"), minimum=1) for r in rows)
            or len({r["Id"] for r in rows}) != len(rows)
        ):
            raise ValueError("Hero equipment requires matching unambiguous hero/item tables")
        result.append({r["Id"]: r for r in rows})
    return tuple(result)


def selection(route, body):
    if (
        route not in ROUTES
        or not isinstance(body, dict)
        or set(body) != {"CharacterId", *ROUTES[route]}
        or not integer(body["CharacterId"], minimum=1)
    ):
        raise ValueError("Invalid hero equipment request")
    fields = ROUTES[route]
    if route == "/user/change-orb":
        if not integer(body["Slot"], 2, 1):
            raise ValueError("Select card slot one or two")
        changes = {"Orb" + str(body["Slot"]): body["Orb"]}
    elif route == EQUIP_COSTUME:
        if not integer(body["WeaponType"]) or body["WeaponType"] not in COSTUME_WEAPON_TYPES:
            raise ValueError("Select a weapon type with equipment costumes")
        changes = {"EquipCostume": body["EquipCostume"]}
    else:
        changes = {field: body[field] for field in fields}
    if any(value is not None and not integer(value) for value in changes.values()):
        raise ValueError("Equipment references must be nullable owned inventory IDs")
    changes = {key: value or None for key, value in changes.items()}
    selected = [value for value in changes.values() if value is not None]
    if len(set(selected)) != len(selected):
        raise ValueError("One equipment instance cannot occupy two slots")
    return changes


def validate_item(field, row, kind, item, hero, costume_weapon_type=None):
    if not integer(row.get("Amount"), minimum=1):
        raise ValueError("Equip an available owned item")
    expected = "ItemWeapons" if field in ("Weapon1", "Weapon2", "Accessory1") else "ItemMiscs"
    if kind != expected:
        raise ValueError("Equipment is in the wrong inventory")
    item_type = item.get("Type")
    compatible = hero.get("CompatibleWeapons")
    allowed = compatible.get("default") if isinstance(compatible, dict) else None
    if field in ("Weapon1", "Weapon2", "Accessory1"):
        weapon_type = item.get("WeaponType")
        if item_type != "weapon" or not isinstance(weapon_type, str):
            raise ValueError("Select an owned weapon or accessory for this slot")
        if field == "Accessory1":
            if weapon_type != "accessory":
                raise ValueError("The accessory slot requires an accessory")
            return
        if (
            not isinstance(allowed, list)
            or weapon_type not in allowed
            or field == "Weapon1"
            and weapon_type in ("accessory", "shield", "enhance", "custom")
            or field == "Weapon2"
            and weapon_type != "shield"
        ):
            raise ValueError("Weapon type is incompatible with this hero or hand")
    elif field == "EquipCostume":
        if (
            item_type != "equipcostume"
            or item.get("TargetWeaponType") != costume_weapon_type
            or not isinstance(allowed, list)
            or costume_weapon_type not in allowed
        ):
            raise ValueError("Choose a skin for a compatible weapon type")
    elif field == "Costume":
        targets = item.get("TargetCharacterIds")
        origin = hero.get("OriginId", hero["Id"])
        if (
            item_type not in ("costume", "supercostume")
            or not isinstance(targets, list)
            or not integer(origin, minimum=1)
            or not all(integer(ident, minimum=1) for ident in targets)
            or origin not in targets
        ):
            raise ValueError("Select an owned character costume compatible with this hero")
    elif item_type != ("orb" if field.startswith("Orb") else field.lower()):
        raise ValueError("Equipment type does not match the selected slot")


def set_weapon_costume(characters, target, weapon_type, costume):
    key = str(weapon_type)
    changed = False
    for character in characters:
        slots = character.get("EquipCostumes")
        if slots is None:
            slots = {}
        if not isinstance(slots, dict):
            raise ValueError("Invalid saved weapon costume slots")
        if character is target and costume is not None:
            if slots.get(key) == costume:
                continue
            slots[key] = costume
        elif key in slots and (
            character is target or costume is not None and slots[key] == costume
        ):
            del slots[key]
        else:
            continue
        character["EquipCostumes"] = slots
        changed = True
    return changed


def set_equipment_slots(characters, target, changes):
    selected = {ident for ident in changes.values() if ident is not None}
    changed = False
    for character in characters:
        for field in SLOTS:
            if character.get(field) in selected and not (
                character is target and changes.get(field) == character[field]
            ):
                character[field] = None
                changed = True
    for field, ident in changes.items():
        if field not in target or target[field] != ident:
            target[field] = ident
            changed = True
    return changed


def change(account, body, operation_id, route):
    # Serialize transfers and their receipts, including retries from another connection.
    with account.db:
        account.db.execute("BEGIN IMMEDIATE")
        return _change_in_transaction(account, body, operation_id, route)


def requested_changes(route, body, profile):
    if route != EQUIP_PARTY:
        changes = selection(route, body)
        return {body["CharacterId"]: changes}
    if not isinstance(body, dict) or set(body) != {"equipInfos"}:
        raise ValueError("Provide the party's equipment selections")
    members = body["equipInfos"]
    validate_members(profile, members)
    assignments = {}
    seen_items = set()
    for member in members:
        if set(member) - {"Id", *GEAR_FIELDS}:
            raise ValueError("Unexpected party equipment field")
        changes = {}
        for field in GEAR_FIELDS:
            item = member.get(field) or None
            if item is not None:
                if item in seen_items:
                    raise ValueError("One item cannot occupy two party slots")
                seen_items.add(item)
            changes["Accessory1" if field == "Accessory" else field] = item
        assignments[member["Id"]] = changes
    return assignments


def _change_in_transaction(account, body, operation_id, route):
    if (
        not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or account.needs_prologue()
    ):
        raise ValueError("Change equipment after the prologue with a valid request identity")
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"))
    profile = account.profile()
    user = profile["User"]
    previous = account.db.execute(
        "SELECT route,request FROM hero_equipment_requests WHERE operation_id=?", (operation_id,)
    ).fetchone()
    if previous:
        if tuple(previous) != (route, encoded):
            raise ValueError("Equipment request identity was reused for another selection or route")
        return {"User": resource(user)}
    characters = user.get("Characters")
    if (
        not integer(user.get("Id"), minimum=1)
        or not integer(user.get("Cas"), MAX_REVISION)
        or not isinstance(characters, list)
        or any(not isinstance(c, dict) or not integer(c.get("Id"), minimum=1) for c in characters)
        or len({c["Id"] for c in characters}) != len(characters)
        or any(
            c.get(field) is not None and not integer(c[field])
            for c in characters
            for field in SLOTS
        )
    ):
        raise ValueError("Invalid saved hero roster, equipment references or revision")
    roster = {character["Id"]: character for character in characters}
    owned = {}
    for kind in ("ItemWeapons", "ItemMiscs", "ItemStackables"):
        rows = user.get(kind)
        if not isinstance(rows, list):
            raise ValueError("Invalid saved equipment inventory")
        for row in rows:
            if (
                not isinstance(row, dict)
                or not integer(row.get("Id"), minimum=1)
                or row["Id"] in owned
            ):
                raise ValueError("Owned inventory IDs must be unambiguous")
            owned[row["Id"]] = kind, row
    assignments = requested_changes(route, body, profile)
    heroes, originals = catalog(account.references.read_bytes("static_data_get.bin"))
    items = dict(originals)
    for encoded_spec in active_specs(account.db):
        spec = json.loads(encoded_spec)
        if spec["Id"] in items:
            raise ValueError("Test equipment collides with the original catalog")
        items[spec["Id"]] = spec
    head_hunter = head_hunter_spec(account.db, account.references)
    if head_hunter is not None:
        spec = json.loads(head_hunter)
        if spec["Id"] in items:
            raise ValueError("Head Hunter trial collides with the original catalog")
        items[spec["Id"]] = spec
    changed = False
    for character_id, changes in assignments.items():
        target = roster.get(character_id)
        hero = (
            heroes.get(target["CharacterId"])
            if target and integer(target.get("CharacterId"), minimum=1)
            else None
        )
        if hero is None:
            raise ValueError("Missing owned hero or hero specification")
        for field, ident in changes.items():
            if ident is None:
                continue
            kind, row = owned.get(ident, (None, {}))
            if not integer(row.get("ItemId"), minimum=1):
                raise ValueError("Invalid owned equipment specification")
            spec = items.get(row["ItemId"])
            if spec is None:
                raise ValueError("Equipment must identify an owned catalog item")
            validate_item(
                field, row, kind, spec, hero, COSTUME_WEAPON_TYPES.get(body.get("WeaponType"))
            )
        if route == EQUIP_COSTUME:
            changed |= set_weapon_costume(
                characters, target, body["WeaponType"], changes["EquipCostume"]
            )
        else:
            changed |= set_equipment_slots(characters, target, changes)
    if changed:
        if user["Cas"] == MAX_REVISION:
            raise ValueError("Hero equipment revision overflow")
        user["Cas"] += 1
        account.db.execute(
            "UPDATE local_account SET profile=? WHERE id=1",
            (json.dumps(profile, separators=(",", ":")),),
        )
    account.db.execute(
        "INSERT INTO hero_equipment_requests VALUES(?,?,?)", (operation_id, route, encoded)
    )
    return {"User": resource(user)}
