# SPDX-License-Identifier: Apache-2.0
"""Read saved slots and manage local Training Room assignments."""

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.inventory.weapon_enhance import decimal_id
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import MAX_REVISION, integer

from .characters import hero_transaction, owned_character

ROUTE = "/training-room/enter"
JOIN = "/training-room/join/v2"
LEAVE = "/training-room/leave"
REACTIVATE = "/training-room/reactivate"
REACTIVATE_V2 = "/training-room/reactivate/v2"
SLOT_RULES = {
    "Hero": ("CharacterId", "ItemId", "ReactivateSec"),
    "Weapon": ("ItemId", "CharacterId", "ReactivateWeaponSec"),
    "Merch": ("ItemId", "CharacterId", "ReactivateMerchSec"),
}
BOOST_FIELDS = (
    "IsEvolve",
    "IsAwakening",
    "IsLimitBreak",
    "IsWeaponOption",
    "IsEvolveOnly",
    "IsLevel",
    "IsBlessing",
    "IsEngraving",
    "IsMyth",
)


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS training_room_requests "
        "(operation_id TEXT PRIMARY KEY, request TEXT NOT NULL)"
    )


def saved_slots(user):
    slots = user.get("TrainingSlots")
    if (
        not integer(user.get("Id"), minimum=1)
        or not integer(user.get("Cas"), MAX_REVISION)
        or not isinstance(slots, dict)
    ):
        raise ValueError("Invalid saved Training Room owner, revision or slot map")
    for key, slot in slots.items():
        if (
            not decimal_id(key)
            or not isinstance(slot, dict)
            or not integer(slot.get("Id"), minimum=1)
            or str(slot["Id"]) != key
            or not integer(slot.get("CharacterId", 0))
            or not integer(slot.get("ItemId", 0))
            or any(name in slot and type(slot[name]) is not bool for name in BOOST_FIELDS)
        ):
            raise ValueError("Invalid saved Training Room slot or assignment")
        stamp = slot.get("NextReactivateTime")
        if stamp is not None:
            try:
                if not isinstance(stamp, str) or datetime.fromisoformat(stamp).utcoffset() is None:
                    raise ValueError("Training Room cooldown must have an explicit timezone")
            except (ValueError, TypeError, OverflowError) as error:
                raise ValueError("Invalid saved Training Room cooldown") from error
    return slots


def resource(user):
    return {"User": {key: user[key] for key in ("Id", "Cas", "TrainingSlots")}}


def enter(account, request):
    if request is not None and (not isinstance(request, dict) or request):
        raise ValueError("Training Room entry accepts no parameters")
    if account.needs_prologue():
        raise ValueError("Complete the prologue before entering the Training Room")
    user = account.profile()["User"]
    saved_slots(user)
    # The native callback only opens the scene. Shared User.Apply refreshes this
    # slot map, retaining absent inventory/equipment and other account fields.
    # Expired cooldowns, active assignments and future fields are returned verbatim.
    return resource(user)


@lru_cache(maxsize=2)
def slot_catalog(body):
    record = source_tables(body).get("trainingroom")
    if record is None:
        raise ValueError("Training requires the matching Training Room catalog")
    table = json.loads(record[1])
    constants = table["Constants"]
    options = table["SlotOptions"]
    if not isinstance(options, list):
        raise ValueError("Invalid Training Room catalog")
    slots = {}
    minimum_levels = {}
    for option in options:
        slot_id, kind = option["SlotId"], option["SlotType"]
        if not integer(slot_id, minimum=1) or kind not in SLOT_RULES:
            raise ValueError("Invalid Training Room slot definition")
        duration = constants.get(SLOT_RULES[kind][2])
        if not integer(duration, minimum=1) or slots.setdefault(slot_id, (kind, duration)) != (
            kind,
            duration,
        ):
            raise ValueError("Conflicting Training Room slot types")
        if kind == "Weapon" and option.get("Type") == "WeaponItemLevel":
            level = option.get("Value")
            if not integer(level) or minimum_levels.setdefault(slot_id, level) != level:
                raise ValueError("Invalid Training Room weapon level requirement")
    return slots, minimum_levels


@lru_cache(maxsize=2)
def item_specs(body):
    record = source_tables(body).get("items")
    if record is None:
        raise ValueError("Item training requires the matching item catalog")
    return {row["Id"]: row for row in json.loads(record[1])}


def validate_item(user, body, kind, ident, minimum_level):
    inventory = "ItemWeapons" if kind == "Weapon" else "ItemMiscs"
    rows = user.get(inventory)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Invalid saved Training Room item inventory")
    matches = [row for row in rows if row.get("Id") == ident]
    if (
        len(matches) != 1
        or not integer(matches[0].get("Id"), minimum=1)
        or not integer(matches[0].get("ItemId"), minimum=1)
        or not integer(matches[0].get("Amount"), 1, 1)
    ):
        raise ValueError("Select one owned item for the Training Room")
    item = matches[0]
    spec = item_specs(body).get(item.get("ItemId"), {})
    if spec.get("Type") != kind.lower():
        raise ValueError("Select an item matching the Training Room slot")
    if kind == "Weapon":
        if not integer(spec.get("ExclusiveCharacterId"), minimum=1):
            raise ValueError("Training requires an exclusive weapon")
        if minimum_level:
            record = source_tables(body).get("weaponenhance")
            levels = json.loads(record[1]).get("LevelExps", []) if record else []
            # The slot's level is zero-based. The previous XP threshold unlocks it.
            if len(levels) < minimum_level or not integer(
                item.get("Experience"), minimum=levels[minimum_level - 1]["TotalExps"]
            ):
                raise ValueError(
                    f"Training requires an exclusive weapon at level {minimum_level + 1}"
                )


def join(account, request, operation_id):
    if (
        not isinstance(request, dict)
        or request.keys() != {"SlotId", "SlotType", "Id"}
        or not integer(request["Id"], minimum=1)
        or not (integer(request["SlotType"]) or request["SlotType"] in ("Hero", "Weapon", "Merch"))
    ):
        raise ValueError("Choose an owned hero or item and a Training Room slot")
    return update_slot(account, request, operation_id, assignment_id=request["Id"])


def leave(account, request, operation_id):
    if not isinstance(request, dict) or request.keys() != {"SlotId"}:
        raise ValueError("Choose the Training Room slot to leave")
    return update_slot(account, request, operation_id, assignment_id=0)


def reactivate_legacy(account, request, operation_id):
    if not isinstance(request, dict) or request.keys() != {"SlotId"}:
        raise ValueError("Choose the Training Room slot to reactivate")
    return reactivate(account, {**request, "UseTicket": False}, operation_id)


def reactivate(account, request, operation_id):
    if (
        not isinstance(request, dict)
        or request.keys() != {"SlotId", "UseTicket"}
        or type(request["UseTicket"]) is not bool
    ):
        raise ValueError("Choose a Training Room slot and reactivation method")
    return update_slot(account, request, operation_id)


def cooling_down(slot, now):
    stamp = slot.get("NextReactivateTime")
    return stamp is not None and datetime.fromisoformat(stamp) > now


def update_slot(account, request, operation_id, *, assignment_id=None):
    slot_id = request["SlotId"]
    if not integer(slot_id, minimum=1) or account.needs_prologue():
        raise ValueError("Select a saved Training Room slot after completing the prologue")
    encoded = json.dumps(request, sort_keys=True, separators=(",", ":"))
    db = account.db
    with hero_transaction(db):
        profile = account.profile()
        user = profile["User"]
        slots = saved_slots(user)
        previous = db.execute(
            "SELECT request FROM training_room_requests WHERE operation_id=?", (operation_id,)
        ).fetchone()
        if previous:
            if previous[0] != encoded:
                raise ValueError("Training Room request identity was used for a different action")
            return resource(user)

        # The slot catalog determines which inventory applies to a numeric wire enum.
        body = account.references.read_bytes("static_data_get.bin")
        catalog, minimum_levels = slot_catalog(body)
        slot = slots.get(str(slot_id))
        if slot is None or slot_id not in catalog:
            raise ValueError("Choose an unlocked Training Room slot")
        kind, cooldown = catalog[slot_id]
        field, other_field, _ = SLOT_RULES[kind]
        declared_type = request.get("SlotType")
        if slot.get(other_field, 0) or (isinstance(declared_type, str) and declared_type != kind):
            raise ValueError("The assignment does not match the Training Room slot")
        now = datetime.now(timezone.utc)
        current = slot.get(field, 0)
        changes = {}
        if assignment_id is None:
            if current:
                raise ValueError("Remove the current assignment before reactivating the slot")
            # Both native payment choices clear cooldowns for free on the local server.
            if cooling_down(slot, now):
                changes["NextReactivateTime"] = now.replace(microsecond=0).isoformat()
        elif current != assignment_id:
            if assignment_id:
                if kind == "Hero":
                    owned_character(user, assignment_id)
                else:
                    validate_item(user, body, kind, assignment_id, minimum_levels.get(slot_id))
                if current or any(s.get(field) == assignment_id for s in slots.values()):
                    raise ValueError(
                        "The slot is occupied or the selected hero or item is already training"
                    )
                if cooling_down(slot, now):
                    raise ValueError("The Training Room slot is still cooling down")
            else:
                changes["NextReactivateTime"] = (
                    now.replace(microsecond=0) + timedelta(seconds=cooldown)
                ).isoformat()
            changes[field] = assignment_id
        if changes:
            if not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError("Training Room revision overflow")
            slot.update(changes)
            user["Cas"] += 1
            db.execute(
                "UPDATE local_account SET profile=? WHERE id=1",
                (json.dumps(profile, separators=(",", ":")),),
            )
        db.execute("INSERT INTO training_room_requests VALUES(?,?)", (operation_id, encoded))
        return resource(user)
