# SPDX-License-Identifier: Apache-2.0
"""Local equipment knowledge, collection sets and item mastery for the native Book."""

import json
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import CLIENT, preserved_read
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.content.release import available_in_client
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import MAX_REVISION, integer

BASE = "/collection/"
ALL, NEW, CHECK, ITEMS, SET, SETS, MASTERY, HERO = (
    BASE + suffix
    for suffix in (
        "list-all",
        "list-new",
        "check-new-item",
        "claim-new-item-all",
        "claim-new-collection",
        "claim-new-collection-all",
        "claim-item-mastery",
        "claim-hero-knowledge",
    )
)
READS = (ALL, NEW, CHECK)
ROUTES = (*READS, ITEMS, SET, SETS, MASTERY, HERO)
PENDING = ("NewItems", "NewCustomCollections", "NewItemMastery")
VERSION = tuple(map(int, CLIENT["version"].split(".")))
# Numeric values of CollectibleItemType in the matching Android metadata.
KINDS = {
    1: "OnehandSword",
    2: "TwohandSword",
    3: "AssaultRifle",
    4: "Bow",
    5: "Basket",
    6: "Staff",
    7: "Gauntlet",
    8: "Shield",
    10: "Claw",
    11: "Accessory",
    10000: "HeroCostume",
    20000: "SuperCostume",
    40000: "Orb",
    50000: "Jewel",
    130000: "EquipCostume",
    150000: "Merch",
    190000: "Relic",
}


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS equipment_book (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS equipment_book_requests (operation TEXT PRIMARY KEY, request TEXT NOT NULL, result TEXT NOT NULL)"
    )


@lru_cache(maxsize=2)
def catalog(path, version, today):
    tables = source_tables(path.read_bytes())
    if not {"items", "knowledgecollection", "constants", "weaponenhance"} <= tables.keys():
        return None
    knowledge = json.loads(tables["knowledgecollection"][1])
    constants = json.loads(tables["constants"][1])
    thresholds = json.loads(tables["weaponenhance"][1])["LevelExps"]
    names = {name.lower(): name for name in KINDS.values()}
    names["costume"] = "HeroCostume"
    specs = {}
    for spec in json.loads(tables["items"][1]):
        kind = names.get(spec.get("WeaponType", spec["Type"]).lower())
        if kind and spec.get("SortingNumber") != -1 and available_in_client(spec, VERSION, today):
            eligible = not (spec.get("Limited") or spec.get("IsSpecial"))
            specs[spec["Id"]] = (kind, spec.get("Rarity", 0), eligible)
    sets = {
        row["Id"]: row
        for row in knowledge["Collection"]
        if available_in_client(row, VERSION, today)
    }
    return (
        specs,
        sets,
        knowledge["ItemMastery"],
        [r["TotalExps"] for r in thresholds],
        constants["CollectionRegisterItemReward"],
        constants["CollectionRegisterItemRewardAmountByRank"],
        {r["Type"].lower(): r["OptionId"] for r in knowledge.get("ItemMasteryBuff", [])},
    )


def selected_rules(account):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        return None
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return catalog(path, path.stat().st_mtime_ns, today)


def sync(book, user, rules):
    specs, sets, thresholds, experience = rules[:4]
    collected = book["ItemCollections"]
    new_items = set(book["NewItems"])
    for group in ("ItemWeapons", "ItemMiscs", "ItemStackables"):
        for item in user.get(group, ()):
            spec = item["ItemId"]
            if spec not in specs or item["Amount"] <= 0:
                continue
            key = str(spec)
            level = (
                min(bisect_right(experience, item["Experience"]), len(experience) - 1)
                if group == "ItemWeapons"
                else 0
            )
            if collected.get(key, -1) < 0:
                new_items.add(spec)
            collected[key] = max(collected.get(key, -1), level)
    book["NewItems"] = sorted(new_items)
    claimed = set(book["CustomCollections"])
    book["NewCustomCollections"] = sorted(
        ident
        for ident, row in sets.items()
        if ident not in claimed
        and all(
            collected.get(str(item), -1) >= level
            for item, level in zip(row["ItemId"], row["ItemLevel"], strict=True)
        )
    )
    points = Counter()
    for key, level in collected.items():
        entry = specs.get(int(key))
        if entry and level >= 0 and entry[2]:
            points[entry[0]] += 10 * (entry[1] + 1)
    earned = {kind: bisect_right(goals, points[kind]) - 1 for kind, goals in thresholds.items()}
    book["NewItemMastery"] = [
        index
        for index, kind in KINDS.items()
        if earned.get(kind, -1) > book["ItemMastery"].get(kind, -1)
    ]
    return earned


def initial(db):
    saved = preserved_read(db, ALL)
    return (
        saved
        if saved is not None
        else {
            "ItemCollections": {},
            "CustomCollections": [],
            "ItemMastery": {},
            "NewItems": [],
            "NewCustomCollections": [],
            "NewItemMastery": [],
        }
    )


def claims(body, field, multiple):
    if not isinstance(body, dict) or set(body) != {field}:
        raise ValueError("Invalid collection claim fields")
    values = body[field] if multiple else [body[field]]
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= 8192
        or any(type(v) is not int or v <= 0 for v in values)
    ):
        raise ValueError("Invalid collection identifiers")
    return set(values)


def apply(profile, book, earned, rules, route, body):
    specs, sets, _, _, reward, amounts, _ = rules
    if route == MASTERY:
        if (
            not isinstance(body, dict)
            or set(body) != {"ItemType"}
            or type(body["ItemType"]) not in (str, int)
        ):
            raise ValueError("Invalid item mastery category")
        kind = KINDS.get(body["ItemType"], body["ItemType"])
        if kind not in earned:
            raise ValueError("Unknown item mastery category")
        level = max(book["ItemMastery"].get(kind, -1), earned[kind])
        if level < 0:
            raise ValueError("First item mastery threshold has not been reached")
        book["ItemMastery"][kind] = level
        book["NewItemMastery"] = [i for i in book["NewItemMastery"] if KINDS[i] != kind]
        return {"Level": level}
    if route in (SET, SETS):
        selected = claims(body, "CollectionId" if route == SET else "collectionIds", route == SETS)
        already = set(book["CustomCollections"])
        if not selected <= sets.keys() or not selected <= already.union(
            book["NewCustomCollections"]
        ):
            raise ValueError("Missing items or levels for collection")
        book["CustomCollections"] = sorted(already | selected)
        book["NewCustomCollections"] = sorted(set(book["NewCustomCollections"]) - selected)
        return {}
    selected = claims(body, "itemSpecIds", True)
    if any(i not in specs or book["ItemCollections"].get(str(i), -1) < 0 for i in selected):
        raise ValueError("Cannot claim an undiscovered item")
    pending = set(book["NewItems"])
    amount = sum(amounts[specs[i][1]] for i in selected & pending)
    book["NewItems"] = sorted(pending - selected)
    if not amount:
        return {"AddedItems": []}
    user = profile["User"]
    wallet = next((a for a in user["Assets"] if a["Id"] == reward), None)
    if wallet is None or not 0 <= wallet["Amount"] <= 0x7FFFFFFF - amount:
        raise ValueError("Invalid collection reward balance")
    wallet["Amount"] += amount
    user["Cas"] += 1
    return {"AddedItems": [{"Id": 0, "ItemId": reward, "Amount": amount}]}


def update_options(user, book, rules):
    levels = Counter()
    for ident in book["CustomCollections"]:
        entry = rules[1].get(ident)
        if entry:
            levels[entry["OptionId"]] += entry["Level"]
    for kind, level in book["ItemMastery"].items():
        option = rules[6].get(kind.lower())
        if option is not None:
            levels[option] += level
    saved = user["Options"]["ItemCollection"]
    existing = {r["OptionId"]: r for r in saved}
    changed = False
    for option, level in levels.items():
        if option in existing:
            if level > existing[option]["Level"]:
                existing[option]["Level"] = level
                changed = True
        else:
            saved.append(dict(OptionId=option, Level=level, Locked=False, OptionSource=0))
            changed = True
    if changed:
        if not integer(user["Cas"], maximum=MAX_REVISION - 1):
            raise ValueError("Invalid collection bonus revision")
        user["Cas"] += 1
    return changed


def handle(account, route, body, operation_id=None):
    if route == HERO:
        if (
            not isinstance(body, dict)
            or set(body) != {"CharacterId", "SpecId"}
            or type(body["SpecId"]) is not int
        ):
            raise ValueError("Individual hero knowledge requires a hero and an objective")
        return account.claim_hero_knowledge(
            {"CharacterIds": [body["CharacterId"]]}, operation_id, body["SpecId"]
        )
    reading = route in READS
    if reading and body not in (None, {}):
        raise ValueError("The collection read takes no arguments")
    if not reading and (
        account.needs_prologue()
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
    ):
        raise ValueError("Missing collection owner or request identity")
    db = account.db
    rules = selected_rules(account)
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM equipment_book WHERE id=1").fetchone()
        book = json.loads(row[0]) if row else initial(db)
        before = json.dumps(book, separators=(",", ":"))
        profile = account.profile()
        earned = sync(book, profile["User"], rules) if rules else {}
        if reading:
            if route == CHECK:
                result = {"Result": any(book[k] for k in PENDING)}
            elif route == NEW:
                result = {k: book[k] for k in PENDING}
            else:
                result = book
        else:
            if not rules:
                raise ValueError(
                    "Collection claims require the installed item and knowledge tables"
                )
            request = json.dumps([route, body], sort_keys=True, separators=(",", ":"))
            receipt = db.execute(
                "SELECT request,result FROM equipment_book_requests WHERE operation=?",
                (operation_id,),
            ).fetchone()
            if receipt:
                if receipt[0] != request:
                    raise ValueError("Collection request identity already used")
                result = json.loads(receipt[1])
                if route == MASTERY:
                    kind = KINDS.get(body["ItemType"], body["ItemType"])
                    result["Level"] = book["ItemMastery"][kind]
            else:
                result = apply(profile, book, earned, rules, route, body)
                updated = route in (SET, SETS, MASTERY) and update_options(
                    profile["User"], book, rules
                )
                if updated or result.get("AddedItems"):
                    save_profile(account, profile)
                db.execute(
                    "INSERT INTO equipment_book_requests VALUES(?,?,?)",
                    (operation_id, request, json.dumps(result)),
                )
            if route == ITEMS:
                user = profile["User"]
                result["User"] = {k: user[k] for k in ("Id", "Cas", "Assets")}
            elif route in (SET, SETS, MASTERY):
                result["User"] = {k: profile["User"][k] for k in ("Id", "Cas", "Options")}
        after = json.dumps(book, separators=(",", ":"))
        if after != before:
            db.execute("INSERT OR REPLACE INTO equipment_book VALUES(1,?)", (after,))
        return result
