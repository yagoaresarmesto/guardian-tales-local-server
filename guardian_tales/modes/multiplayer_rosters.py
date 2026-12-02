# SPDX-License-Identifier: Apache-2.0
"""Build transient three-hero rosters for the native local multiplayer bot controller."""

import json

from guardian_tales.heroes.characters import new_character
from guardian_tales.inventory.items import inventory_item
from guardian_tales.settlement.village import INT_MAX, integer
from guardian_tales.teams.presets import GEAR_FIELDS


def roster_data(tables):
    def table(name):
        if name not in tables:
            raise ValueError("Missing stock multiplayer bot reference")
        return json.loads(tables[name][1])

    arena = table("arena")
    groups = {}
    for row in arena["Bot"]:
        groups.setdefault(row["PartyId"], []).append(row)
    groups = [
        sorted(rows, key=lambda r: r["Id"]) for _, rows in sorted(groups.items()) if len(rows) == 3
    ]
    if not groups:
        raise ValueError("The client has no complete Arena bot teams")
    return dict(
        groups=groups,
        heroes={r["Id"] for r in table("heroes")},
        items={r["Id"]: r for r in table("items")},
        levels=[r["TotalExps"] for r in table("exps2")["LevelExps"]],
        gear_levels=[r["TotalExps"] for r in table("weaponenhance")["LevelExps"]],
    )


def host_party(profile, members):
    if len(members) != 3:
        raise ValueError("Equip three heroes in the selected three-hero party preset")
    source = profile["User"]
    heroes = {r["Id"]: r for r in source["Characters"]}
    public = {
        k: source[k]
        for k in (
            "Id",
            "Name",
            "HashTag",
            "GuardianExperience",
            "GuardianMasteryLevel",
            "Options",
            "Unlocked",
        )
        if k in source
    }
    party = []
    gear = set()
    for member in members:
        hero = dict(heroes[member["Id"]])
        for field in GEAR_FIELDS:
            item = member.get(field) or None
            hero["Accessory1" if field == "Accessory" else field] = item
            gear.add(item)
        gear.add(hero.get("Costume"))
        gear.update((hero.get("EquipCostumes") or {}).values())
        party.append(hero)
    public.update(
        Cas=0,
        Party={"Id": 0, "Characters": [c["Id"] for c in party]},
        Characters=party,
        ItemWeapons=[r for r in source["ItemWeapons"] if r["Id"] in gear],
        ItemMiscs=[r for r in source["ItemMiscs"] if r["Id"] in gear],
        ItemStackables=[],
    )
    return public


def experience(level, totals):
    if not integer(level, len(totals), 1):
        raise ValueError("Invalid Arena bot level")
    return totals[level - 1]


def bot_party(rows, data, owner):
    party = []
    gear = []
    for slot, spec in enumerate(rows, 1):
        if spec["CharacterId"] not in data["heroes"]:
            raise ValueError("Missing stock Arena bot hero")
        hero = new_character(slot, spec["CharacterId"])
        hero["Experience"] = experience(spec["CharacterLevel"], data["levels"])
        for field in ("Weapon1", "Weapon2", "Accessory1"):
            item = spec[field]
            if item:
                if data["items"].get(item, {}).get("Type") != "weapon":
                    raise ValueError("Missing stock Arena bot equipment")
                weapon = inventory_item(len(gear) + 1, item)
                weapon["Experience"] = experience(spec[field + "Level"], data["gear_levels"])
                gear.append(weapon)
                hero[field] = weapon["Id"]
        party.append(hero)
    return {
        "Id": INT_MAX if owner != INT_MAX else INT_MAX - 1,
        "Cas": 0,
        "Name": rows[0]["Name"],
        "Party": {"Id": 0, "Characters": [c["Id"] for c in party]},
        "Characters": party,
        "ItemWeapons": gear,
        "ItemMiscs": [],
        "ItemStackables": [],
        "Options": {},
    }
