# SPDX-License-Identifier: Apache-2.0
"""Unlock native Training Room boost options in their catalog order."""

import json
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import MAX_REVISION, integer

from . import training_room
from .characters import hero_transaction

ROUTE = "/training-room/unlock"
OPTIONS = (
    "EvolveAndMaxLevel",
    "Awakening",
    "LimitBreak",
    "WeaponOption",
    "MaxEvolve",
    "MaxLevel",
    "Blessing",
    "WeaponEngraving",
    "Myth",
)
FLAGS = dict(zip(OPTIONS, training_room.BOOST_FIELDS))


@lru_cache(maxsize=1)
def catalog(body):
    tables = source_tables(body)
    training = json.loads(tables["trainingroom"][1])
    return (
        training,
        {s["Id"]: s for s in json.loads(tables["heroes"][1])},
        json.loads(tables["exps2"][1])["Constants"]["MaxLimitBreak"],
        json.loads(tables["weaponenhance"][1])["LevelExps"],
    )


def qualified(profile, option, body):
    user, progress = profile["User"], profile["UserProgress"]
    condition, threshold = option["Type"], option["Value"]
    if condition == "QuestClear":
        return any(q["Id"] == threshold and q["Grade"] >= 0 for q in progress["QuestProgresses"])
    if condition == "ClearedStageId":
        return any(
            progress["StageStates"].get(str(s), 0) & 4
            for s in (option.get("Values") or [threshold])
        )
    training, heroes, limit, levels = catalog(body)
    if condition in ("FullLimitBreakCount", "FullBlessingCount"):
        unique = (
            h
            for h in user["Characters"]
            if heroes.get(h["CharacterId"], {}).get("SummonCategory") == "Unique"
        )
        if condition == "FullLimitBreakCount":
            return sum(h["LimitBreaks"] == limit for h in unique) >= threshold
        return (
            sum(h["BlessLevel"] >= training["Constants"]["RequiredBlessLevel"] for h in unique)
            >= threshold
        )
    specs = training_room.item_specs(body)
    if condition == "Merch5Count":
        return (
            sum(
                1
                for m in user["ItemMiscs"]
                if specs.get(m["ItemId"], {}).get("Type") == "merch"
                and specs[m["ItemId"]].get("Rarity") == 4
            )
            >= threshold
        )
    if condition == "WeaponItemLevel":
        if not 1 <= threshold <= len(levels):
            raise ValueError("Invalid Training Room weapon level requirement")
        return any(
            w["Experience"] >= levels[threshold - 1]["TotalExps"] for w in user["ItemWeapons"]
        )
    epic = [w for w in user["ItemWeapons"] if specs.get(w["ItemId"], {}).get("OriginRarity") == 4]
    if condition == "EpicWeaponLimitBreakSum":
        return sum(w.get("LimitBreaks", 0) for w in epic) >= threshold
    exclusive = [w for w in epic if specs[w["ItemId"]].get("ExclusiveCharacterId")]
    if condition == "EpicExclWeaponCounts":
        return len({w["ItemId"] for w in exclusive}) >= threshold
    if condition == "EpicEngravingWeaponSum":
        return sum(bool(w.get("EngraveOptions")) for w in exclusive) >= threshold
    raise ValueError("Unsupported Training Room option condition")


def unlock(account, request, operation_id):
    if (
        not isinstance(request, dict)
        or set(request) != {"OptionType", "SlotId"}
        or not integer(request["SlotId"], minimum=1)
        or not operation_id
        or account.needs_prologue()
    ):
        raise ValueError("Choose a Training Room option after completing the prologue")
    kind, slot_id = request["OptionType"], request["SlotId"]
    if integer(kind, len(OPTIONS) - 1):
        kind = OPTIONS[kind]
    if not isinstance(kind, str) or kind not in FLAGS:
        raise ValueError("Unknown Training Room option")
    body = account.references.read_bytes("static_data_get.bin")
    options = [opt for opt in catalog(body)[0]["SlotOptions"] if opt["SlotId"] == slot_id]
    option = next((opt for opt in options if opt["OptionType"] == kind), None)
    if option is None:
        raise ValueError("The Training Room slot does not provide this boost")
    encoded = json.dumps(
        {"OptionType": kind, "SlotId": slot_id}, sort_keys=True, separators=(",", ":")
    )
    with hero_transaction(account.db):
        profile = account.profile()
        user = profile["User"]
        slots = training_room.saved_slots(user)
        previous = account.db.execute(
            "SELECT request FROM training_room_requests WHERE operation_id=?", (operation_id,)
        ).fetchone()
        if previous:
            if previous[0] != encoded:
                raise ValueError("Training Room request identity reused for another action")
            return training_room.resource(user)
        slot = slots.get(str(slot_id), {"Id": slot_id, "CharacterId": 0, "ItemId": 0})
        if not slot.get(FLAGS[kind], False):
            previous_options = options[: options.index(option)]
            if not all(slot.get(FLAGS[p["OptionType"]]) for p in previous_options) or not qualified(
                profile, option, body
            ):
                raise ValueError(
                    "Meet this Training Room boost's requirements and unlock its preceding options"
                )
            if not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError("Training Room revision overflow")
            slot[FLAGS[kind]] = True
            slots[str(slot_id)] = slot
            user["Cas"] += 1
            save_profile(account, profile)
        account.db.execute(
            "INSERT INTO training_room_requests VALUES(?,?)", (operation_id, encoded)
        )
        return training_room.resource(user)
