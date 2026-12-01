# SPDX-License-Identifier: Apache-2.0
"""Published Guardian Base Camp party slots, eligible heroes and hourly point scores."""

import json
from collections import Counter
from functools import lru_cache
from typing import NamedTuple

from guardian_tales.heroes.guardian_level import current_index
from guardian_tales.modes.guild.raid_static import source_tables

from .village import integer


class CampCatalog(NamedTuple):
    slots: dict
    levels: list
    camp_ids: set
    heroes: dict
    items: dict
    classes: dict
    hero_scores: dict
    weapon_scores: dict
    guardian: dict
    village: dict
    slide_limit: int


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)
    rules = json.loads(tables["guardianlevel"][1])
    village = json.loads(tables["lobbyvillage"][1])
    return CampCatalog(
        {r["Id"]: r for r in rules["OpenPartySlot"]},
        sorted(rules["GuardianLevel"], key=lambda r: r["Level"]),
        {
            r["Id"]
            for r in village["LobbyBuildings"]
            if r.get("PortalType") == "GuardianBaseCamp" and r["IsOpened"]
        },
        {r["Id"]: r for r in json.loads(tables["heroes"][1])},
        {r["Id"]: r for r in json.loads(tables["items"][1])},
        {r["Name"]: r["Weapon1"] for r in json.loads(tables["battlestyles"][1])["BattleClasses"]},
        {
            (r["SummonCategory"], r["Rank"], r["LimitBreaks"]): r["Score"]
            for r in rules["HeroScoring"]
        },
        {
            (r["CharacterSummonCategory"], r["LimitBreaks"]): r["Score"]
            for r in rules["ExclusiveWeaponScoring"]
        },
        rules["Constants"],
        village["Constants"],
        json.loads(tables["constants"][1])["NumSlideMaxCount"],
    )


def matches(hero, role, data):
    element = {"None": "Basic", "Darkness": "Dark"}.get(
        hero["ElementalType"], hero["ElementalType"]
    )
    if role in ("None", element) or role.lower() == hero["CoopClass"].lower():
        return True
    classes = hero["BattleClass"]
    styles = classes.get("KakaoGlobal", classes.get("default", []))
    return any(data.classes.get(style) == role.lower() for style in styles)


def update_party(user, village, data, body, change):
    ident = body["partyId"]
    slot = data.slots.get(ident)
    level = data.levels[current_index(data.levels, user.get("GuardianExperience", 0))]["Level"]
    if slot is None or level < slot["Level"]:
        raise ValueError("This Base Camp party is unavailable at the current Guardian Level")
    parties = village.setdefault("BaseCampParties", [])
    row = next((p for p in parties if p["Id"] == ident), None)
    if not change:
        if row is None:
            parties.append({"Id": ident, "Characters": []})
        return
    if row is None:
        raise ValueError("Unlock the Base Camp party before assigning heroes")
    members = body["characterIds"]
    if (
        not isinstance(members, list)
        or len(members) > 4
        or any(not integer(i, minimum=1) for i in members)
    ):
        raise ValueError("Select up to four owned Base Camp heroes")
    owned = {h["Id"]: data.heroes.get(h["CharacterId"]) for h in user["Characters"]}
    if len(set(members)) != len(members) or any(
        not owned.get(i) or not matches(owned[i], slot["PartySlotType"], data) for i in members
    ):
        raise ValueError("Select distinct heroes who match the Base Camp party's specialty")
    row["Characters"] = members


def origin(spec_id, data):
    ident = data.heroes.get(spec_id, {}).get("OriginId", spec_id)
    return 1 if ident == 2 else ident  # Both Knight genders share exclusive weapons.


def hourly_score(user, village, data):
    assigned = Counter(i for party in village["BaseCampParties"] for i in party["Characters"] if i)
    roster = {r["Id"]: r for r in user["Characters"]}
    exclusive = {}
    for row in user["ItemWeapons"]:
        weapon = data.items.get(row["ItemId"], {})
        target = weapon.get("ExclusiveCharacterId")
        if target and row.get("Amount", 1) > 0:
            exclusive.setdefault(origin(target, data), []).append(row)
    score = 0
    for ident, times in assigned.items():
        hero = roster.get(ident)
        if not hero or (spec := data.heroes.get(hero["CharacterId"])) is None:
            raise ValueError("An assigned Base Camp hero is unavailable")
        category = spec["SummonCategory"]
        base = data.hero_scores.get((category, spec["Rank"], hero.get("LimitBreaks", 0)), 0)
        best = max(
            (
                data.weapon_scores.get((category, w.get("LimitBreaks", 0)), 0)
                + (120 if w.get("EngraveOptions") else 0)
                for w in exclusive.get(origin(hero["CharacterId"], data), [])
            ),
            default=0,
        )
        score += times * (base + best + 20 * hero.get("BlessLevel", 0))
    return score
