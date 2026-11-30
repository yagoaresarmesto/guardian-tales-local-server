# SPDX-License-Identifier: Apache-2.0
"""Read saved slots and manage local Training Room hero assignments."""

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
def hero_slots(body):
    record = source_tables(body).get("trainingroom")
    if record is None:
        raise ValueError("Hero training requires the matching Training Room catalog")
    table = json.loads(record[1])
    duration = table["Constants"]["ReactivateSec"]
    options = table["SlotOptions"]
    if not integer(duration, minimum=1) or not isinstance(options, list):
        raise ValueError("Invalid Training Room catalog")
    kinds = {}
    for option in options:
        slot_id, kind = option["SlotId"], option["SlotType"]
        if not integer(slot_id, minimum=1) or kind not in ("Hero", "Weapon", "Merch"):
            raise ValueError("Invalid Training Room slot definition")
        if kinds.setdefault(slot_id, kind) != kind:
            raise ValueError("Conflicting Training Room slot types")
    return frozenset(slot for slot, kind in kinds.items() if kind == "Hero"), duration


def join(account, request, operation_id):
    if (
        not isinstance(request, dict)
        or request.keys() != {"SlotId", "SlotType", "Id"}
        or not integer(request["Id"], minimum=1)
        or not (request["SlotType"] == "Hero" or integer(request["SlotType"]))
    ):
        raise ValueError("Choose an owned hero and a Training Room slot")
    return update_assignment(account, request, operation_id, request["Id"])


def leave(account, request, operation_id):
    if not isinstance(request, dict) or request.keys() != {"SlotId"}:
        raise ValueError("Choose the hero slot to leave")
    return update_assignment(account, request, operation_id, 0)


def update_assignment(account, request, operation_id, character_id):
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

        # The static catalog classifies the slot. A wire enum cannot turn a
        # weapon or merch slot into a hero slot, even if owned IDs overlap.
        valid_slots, cooldown = hero_slots(account.references.read_bytes("static_data_get.bin"))
        slot = slots.get(str(slot_id))
        if slot_id not in valid_slots or slot is None or slot.get("ItemId", 0):
            raise ValueError("Choose an unlocked Training Room hero slot")
        current = slot.get("CharacterId", 0)
        if character_id and current != character_id:
            owned_character(user, character_id)
            if current or any(s.get("CharacterId") == character_id for s in slots.values()):
                raise ValueError("The slot is occupied or the hero is already training")
            stamp = slot.get("NextReactivateTime")
            if stamp is not None and datetime.fromisoformat(stamp) > datetime.now(timezone.utc):
                raise ValueError("The Training Room slot is still cooling down")
        if current != character_id:
            if not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError("Training Room revision overflow")
            slot["CharacterId"] = character_id
            if character_id == 0:
                slot["NextReactivateTime"] = (
                    datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=cooldown)
                ).isoformat()
            user["Cas"] += 1
            db.execute(
                "UPDATE local_account SET profile=? WHERE id=1",
                (json.dumps(profile, separators=(",", ":")),),
            )
        db.execute("INSERT INTO training_room_requests VALUES(?,?)", (operation_id, encoded))
        return resource(user)
