# SPDX-License-Identifier: Apache-2.0
"""Give legacy Orbital enemies a private copy of their armor with Colony growth."""

import json

from guardian_tales.modes.guild.raid_custom import append_binary_monsters

TABLES = ("items", "monsters", "monsters-bin", "infinitytowermonsters")
# Keep the native custom-weapon category and epic rarity digit in the local IDs.
ARMOR_IDS = {9090024: 9099904, 9090214: 9099914, 9090294: 9099924}
COLONY_ARMOR = 9094254


def armor_updates(tables, floors):
    if not set(TABLES) <= tables.keys():
        raise ValueError(
            "Legacy armor growth requires the matching Orbital monster and item tables."
        )
    items = json.loads(tables["items"][1])
    monsters = json.loads(tables["monsters"][1])
    roster = json.loads(tables["infinitytowermonsters"][1])
    equipment = {row["Id"]: row for row in items}
    models = {row["Id"]: row for row in monsters}
    rate = equipment.get(COLONY_ARMOR, {}).get("StatGrowthRate")
    if rate != 1.005 or any(
        equipment.get(old, {}).get("StatGrowthRate") != 1.02 or new in equipment
        for old, new in ARMOR_IDS.items()
    ):
        raise ValueError("The matching 3.57.0 Orbital armor definitions are required.")

    for old, new in ARMOR_IDS.items():
        armor = equipment[old]
        name = "orbital_" + armor["NameWithoutRarity"]
        items.append(
            dict(armor, Id=new, Name=name + "_epic", NameWithoutRarity=name, StatGrowthRate=rate)
        )

    # Classify from the original roster, before applying player formations.
    legacy = {
        unit["MonsterId"]
        for floor in floors
        if floor["Floor"] <= 1000
        for unit in floor["Monsters"]
    }
    variants = []
    for entry in roster:
        if entry["MonsterId"] not in legacy:
            continue
        model = models.get(entry["SpecId"], {})
        armor_id = ARMOR_IDS.get(model.get("DefaultWeapon2"))
        ident = 799000 + entry["MonsterId"]
        if armor_id is None or ident in models:
            raise ValueError("Cannot isolate this legacy Orbital monster's armor.")
        variants.append(
            dict(
                model,
                Id=ident,
                Name=model["Name"] + "_orbital_armor",
                VisualName=model.get("VisualName") or model["Name"],
                DefaultWeapon2=armor_id,
            )
        )
        entry["SpecId"] = ident
    if len(variants) != len(legacy) or not variants:
        raise ValueError("The legacy Orbital monster roster is incomplete.")
    updated = {"items": items, "monsters": monsters + variants, "infinitytowermonsters": roster}
    return {
        **{k: json.dumps(v, ensure_ascii=False, separators=(",", ":")) for k, v in updated.items()},
        "monsters-bin": append_binary_monsters(tables["monsters-bin"][1], variants),
    }
