# SPDX-License-Identifier: Apache-2.0
"""Forge a guarded engraving preview and keep or discard it across reconnects."""

import json
from bisect import bisect_right
from datetime import datetime, timezone
from functools import lru_cache
from secrets import randbelow

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import GOLD, INT_MAX, MAX_REVISION, integer

from .item_sell import remove_owned_items
from .jewel_upgrade import owned_inventory, target_row
from .weapon_engrave import load_catalog as free_catalog
from .weapon_engrave import saved_option_pair, valid_option
from .weapon_enhance import decimal_id
from .weapon_options import encode

CHANGE = "/item/change-engrave-options"
APPLY = "/item/apply-engrave-options"
ROUTES = (CHANGE, APPLY)


@lru_cache(maxsize=2)
def catalog(source):
    tables = source_tables(source)
    try:
        forge = json.loads(tables["weaponenhance"][1])
        items = {r["Id"]: r for r in json.loads(tables["items"][1])}
        levels = forge["LevelExps"]
        thresholds = [r["TotalExps"] for r in levels]
        weights = {}
        for r in forge["WeaponEngraveOptionProbability"]:
            chances = r["OptionWeights"]
            if not all(integer(n) for n in chances) or not any(chances):
                raise ValueError("Invalid engraving probability weights")
            weights.setdefault(r["CeilingCount"], {})[r["WeaponExp"]] = chances
        constants = forge["Constants"]
        gate = thresholds[constants["WeaponEngravingLevelRequirement"] - 1]
    except (KeyError, TypeError, IndexError) as error:
        raise ValueError("Matching engraving and equipment tables are required") from error
    return items, levels, thresholds, weights, constants, gate, forge.get("DiscountEvents", [])


def gold_price(constants, events):
    now = datetime.now(timezone.utc)
    for event in events:
        if event.get("Category") != "Engrave":
            continue
        start, end = [event.get(k, {}).get("KakaoGlobal") for k in ("From", "To")]
        if start and end and datetime.fromisoformat(start) <= now <= datetime.fromisoformat(end):
            return constants["WeaponEngravingDiscountGoldCost"]
    return constants["WeaponEngravingGoldCost"]


def stage_fingerprint(target):
    return encode([target["ItemId"], target.get("EngraveOptions"), target.get("EngraveCeiling")])


def last_evolution(items, spec):
    seen = set()
    while (spec.get("EvolveTo") or {}).get("Default"):
        if spec["Id"] in seen:
            raise ValueError("Invalid engraving material evolution chain")
        seen.add(spec["Id"])
        spec = items.get(spec["EvolveTo"]["Default"], {})
        if not spec:
            raise ValueError("Engraving material evolution is missing from this catalog")
    return spec["Id"]


def selected_materials(target, material, sources, owned, rules):
    items, levels, thresholds = rules[:3]
    direct = {str(material): 1, **sources}
    if target["Id"] == material or str(material) in sources or str(target["Id"]) in sources:
        raise ValueError("The target, main material and extra materials must be distinct")
    target_spec = items[target["ItemId"]]
    xp = 0
    for key, count in direct.items():
        row = owned.get(int(key), {})
        spec = items.get(row.get("ItemId"), {})
        kind = spec.get("Type")
        if row.get("Locked") is not False or not integer(row.get("Amount"), minimum=count):
            raise ValueError("Select sufficient unlocked engraving materials")
        if kind == "weapon" and (
            row.get("LimitBreaks", 0) != 0
            or row.get("EngraveOptions")
            or spec.get("Rarity") == 5
            or row["Amount"] != 1
        ):
            raise ValueError("Use an ordinary material weapon without upgrades requiring refunds")
        if int(key) == material:
            hammer = (
                kind == "limitbreakhammer" and spec.get("Rarity") == target_spec["OriginRarity"]
            )
            duplicate = kind == "weapon" and last_evolution(items, spec) == last_evolution(
                items, target_spec
            )
            if not (hammer or duplicate):
                raise ValueError("Choose a matching limit break hammer or a duplicate weapon")
            continue
        if kind == "enhancehammer":
            level = spec.get("Level")
        elif kind == "weapon" and integer(row.get("Experience")):
            level = min(bisect_right(thresholds, row["Experience"]), len(levels) - 1)
        else:
            raise ValueError("Extra materials must be enhancement hammers or equipment")
        if not integer(level, len(levels) - 1):
            raise ValueError("Invalid engraving material level")
        xp += count * levels[level][f"MaterialExp{spec['Rarity']}"]
    return direct, xp


def preview(account, profile, target, request):
    source = account.references.read_bytes("static_data_get.bin")
    rules = catalog(source)
    items, _, _, chances, constants, gate, events = rules
    user = profile["User"]
    spec = items.get(target["ItemId"], {})
    options = spec.get("EngraveRandomOptions")
    ceiling = target.get("EngraveCeiling")
    previous = target.get("EngraveOptions")
    if (
        spec.get("Type") != "weapon"
        or not spec.get("ExclusiveCharacterId")
        or spec.get("Rarity", -1) < 4
        or not options
        or not all(valid_option(o) for o in options)
        or not integer(target.get("Experience"), minimum=gate)
        or target.get("LimitBreaks") != constants["WeaponMaxLimitBreak"]
        or not integer(ceiling, constants["WeaponEngravingCeiling"] - 1, 1)
        or not isinstance(previous, list)
        or len(previous) != 1
        or saved_option_pair(previous[0]) not in options[1:]
    ):
        raise ValueError("Choose an eligible engraved weapon below its maximum option")
    rows = owned_inventory(user)
    owned = {r["Id"]: r for r in rows}
    if len(owned) != len(rows):
        raise ValueError("Ambiguous owned material IDs")
    direct, xp = selected_materials(
        target, request["MaterialWeaponId"], request["SourceItems"], owned, rules
    )
    brackets = chances.get(ceiling, {})
    threshold = max((minimum for minimum in brackets if minimum <= xp), default=None)
    if threshold is None or len(brackets[threshold]) != len(options):
        raise ValueError("No matching engraving probability bracket")
    weights = brackets[threshold]
    ticket = randbelow(sum(weights))
    for index, weight in enumerate(weights):
        if ticket < weight:
            break
        ticket -= weight
    free = (account.references.directory / "weapon_engrave_mock_catalog.json").is_file()
    if free:
        policy = free_catalog(account.references)
        if str(target["ItemId"]) not in policy["weapons"]:
            raise ValueError("The free engraving catalog does not cover this weapon")
        user["Cas"] += 1
    else:
        cost = gold_price(constants, events)
        gold = next((r for r in user["Assets"] if r["Id"] == GOLD), {})
        if (
            not integer(cost, minimum=1)
            or not integer(gold.get("Amount"), minimum=cost)
            or not integer(gold.get("Spent"), INT_MAX - cost, -INT_MAX - 1)
        ):
            raise ValueError("Insufficient gold or invalid spending total for engraving")
        gold["Amount"] -= cost
        gold["Spent"] += cost
        remove_owned_items(account.db, profile, direct)
    target["EngraveCeiling"] = ceiling + 1
    option = dict(previous[0], **options[index])
    if index == 0:
        target["EngraveOptions"] = [option]
    save_profile(account, profile)
    return {"NewOption": options[index], "IsMaxOption": index == 0, "AddedItems": []}, option


def handle(account, route, body, operation_id=None):
    if (
        not operation_id
        or account.needs_prologue()
        or not isinstance(body, dict)
        or route not in ROUTES
        or not integer(body.get("TargetWeaponId"), minimum=1)
    ):
        raise ValueError("Select an owned engraving target")
    item = body["TargetWeaponId"]
    if route == APPLY:
        if set(body) != {"TargetWeaponId", "Apply"} or type(body["Apply"]) is not bool:
            raise ValueError("Choose whether to apply the engraving preview")
    else:
        sources = body.get("SourceItems")
        if (
            set(body) != {"TargetWeaponId", "MaterialWeaponId", "SourceItems"}
            or not integer(body["MaterialWeaponId"], minimum=1)
            or not isinstance(sources, dict)
            or len(sources) > 256
            or any(not decimal_id(k) or not integer(n, minimum=1) for k, n in sources.items())
        ):
            raise ValueError("Expected the selected material and optional inventory counts")
    request = encode([route, body])
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS engraving_previews(item INTEGER PRIMARY KEY, request TEXT, fingerprint TEXT, rolled TEXT, result TEXT, applied INTEGER)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS engraving_actions(operation TEXT PRIMARY KEY, request TEXT, result TEXT)"
        )
        profile = account.profile()
        user = profile["User"]
        receipt = db.execute(
            "SELECT request,result FROM engraving_actions WHERE operation=?", (operation_id,)
        ).fetchone()
        pending = db.execute(
            "SELECT request,fingerprint,rolled,result,applied FROM engraving_previews WHERE item=?",
            (item,),
        ).fetchone()
        if receipt:
            if receipt[0] != request:
                raise ValueError("Engraving identity reused with another selection")
            # A delayed preview packet must not show an older roll over a new pending choice.
            response = pending[3] if route == CHANGE and pending else receipt[1]
            return dict(json.loads(response), User=user)
        target = target_row(user, owned_inventory(user), item, "ItemWeapons")
        if not integer(user.get("Cas"), MAX_REVISION - 1):
            raise ValueError("Engraving revision overflow")
        result = {}
        if route == APPLY:
            if not pending or pending[1] != stage_fingerprint(target):
                raise ValueError("No matching engraving preview on this weapon")
            if body["Apply"] and not pending[4]:
                target["EngraveOptions"] = [json.loads(pending[2])]
                user["Cas"] += 1
                save_profile(account, profile)
            db.execute("DELETE FROM engraving_previews WHERE item=?", (item,))
        elif pending and pending[1] == stage_fingerprint(target):
            if request != pending[0]:
                raise ValueError("Finish the previous engraving selection first")
            result = json.loads(pending[3])
        else:
            result, option = preview(account, profile, target, body)
            db.execute(
                "INSERT OR REPLACE INTO engraving_previews VALUES(?,?,?,?,?,?)",
                (
                    item,
                    request,
                    stage_fingerprint(target),
                    encode(option),
                    encode(result),
                    result["IsMaxOption"],
                ),
            )
        db.execute(
            "INSERT INTO engraving_actions VALUES(?,?,?)", (operation_id, request, encode(result))
        )
        return dict(result, User=user)
