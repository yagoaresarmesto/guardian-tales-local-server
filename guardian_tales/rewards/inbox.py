# SPDX-License-Identifier: Apache-2.0
"""List and collect the local account's preserved ordinary game mail."""

import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import new_character
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import MAX_REVISION, integer

from .challenges import grant_reward

LIST = "/inbox/list"
OPEN = "/inbox/open"
ALL = "/inbox/open-all"
ROUTES = (LIST, OPEN, ALL)


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Invalid mailbox timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("A preserved mailbox timestamp needs a timezone")
    return parsed


def available(db, user, source):
    has_claims = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='inbox_opened'"
    ).fetchone()
    opened = {i for (i,) in db.execute("SELECT id FROM inbox_opened")} if has_claims else set()
    now = datetime.now(timezone.utc)
    letters = {}
    for row in source.get("InboxItems", []):
        if not isinstance(row, dict) or not integer(row.get("Id"), minimum=1):
            raise ValueError("Invalid saved mailbox entry")
        key = row["Id"]
        if key in opened or row.get("UserId") != user["Id"]:
            continue
        if not timestamp(row.get("CreatedAt")) <= now < timestamp(row.get("ExpireAt")):
            continue
        if key in letters:
            raise ValueError("Duplicate letter in the saved inbox")
        letters[key] = row
    return letters


@lru_cache(maxsize=1)
def attachments_data(body):
    tables = source_tables(body)

    def data(name, default):
        return json.loads(tables[name][1]) if name in tables else default

    items = {r["Id"]: r for r in data("items", [])}
    heroes = {r["Id"]: r for r in data("heroes", [])}
    levels = [r["TotalExps"] for r in data("exps2", {}).get("LevelExps", [])]
    crystals = next((r["Id"] for r in items.values() if r.get("Name") == "herocrystal"), None)
    return items, heroes, levels, crystals, data("constants", {})


def grant_hero(account, user, key, level, rules):
    _, heroes, levels, crystal, constants = rules
    hero = heroes.get(key)
    if not hero or not integer(hero.get("OriginId"), minimum=1) or not integer(level, len(levels)):
        raise ValueError("Missing or invalid inbox hero definition")
    for saved in user["Characters"]:
        spec = heroes.get(saved["CharacterId"])
        if not spec:
            raise ValueError("Cannot verify owned hero origins")
        if spec["OriginId"] == hero["OriginId"]:
            amount = constants.get("SummonDuplicated" + hero["SummonCategory"] + "Character")
            if not integer(amount, minimum=1) or not crystal:
                raise ValueError("Missing duplicate hero compensation")
            return grant_item(account, user, crystal, amount), []
    current = user.get("CharacterIdCounter")
    if not integer(current, maximum=2**31 - 2) or any(
        row["Id"] > current for row in user["Characters"]
    ):
        raise ValueError("Invalid inbox hero inventory counter")
    user["CharacterIdCounter"] = current + 1
    character = new_character(current + 1, key)
    character["Experience"] = levels[level - 1] if level else 0
    user["Characters"].append(character)
    return [], [character.copy()]


def collect(account, user, letters):
    added, heroes = [], []
    rules = None
    for letter in letters:
        attachments = letter.get("Items")
        if attachments is None:
            continue
        if not isinstance(attachments, list):
            raise ValueError("Invalid saved inbox attachments")
        for attachment in attachments:
            if not isinstance(attachment, dict) or attachment.get("EventId") is not None:
                raise ValueError("Unsupported event-specific inbox attachment")
            item = attachment.get("ItemId", 0)
            hero = attachment.get("CharacterId", 0)
            amount = attachment.get("Amount")
            level = attachment.get("Level", 0)
            if (
                not integer(item)
                or not integer(hero)
                or bool(item) == bool(hero)
                or not integer(amount, minimum=1)
                or not integer(level)
            ):
                raise ValueError("Invalid saved mail reward")
            if item and any(asset["Id"] == item for asset in user["Assets"]):
                added.extend(grant_item(account, user, item, amount))
                continue
            if rules is None:
                rules = attachments_data(account.references.read_bytes("static_data_get.bin"))
            if hero:
                if amount != 1:
                    raise ValueError("Invalid inbox hero quantity")
                bonuses, characters = grant_hero(account, user, hero, level, rules)
                added.extend(bonuses)
                heroes.extend(characters)
            elif rules[0].get(item, {}).get("Type") == "selectionbox":
                added.append(
                    grant_reward(user, {}, dict(item_id=item, amount=amount, storage="stackable"))
                )
            else:
                added.extend(grant_item(account, user, item, amount, level))
    return {"AddedItems": added, "AddedCharacters": heroes}


def native_body(route, body):
    value = {} if body is None else body
    if isinstance(value, dict):
        if route == ALL and not value:
            return value
        if (
            route == OPEN
            and value.keys() == {"InboxItemId"}
            and integer(value["InboxItemId"], minimum=1)
        ):
            return value
        if route == LIST and value.keys() <= {"LastInboxItemId"}:
            after = value.get("LastInboxItemId")
            if after is None or integer(after):
                return value
    raise ValueError("Invalid mailbox request parameters")


def handle(account, route, body, operation_id=None):
    body = native_body(route, body)
    if account.needs_prologue():
        if route == LIST:
            return {"InboxItems": []}
        raise ValueError("Finish the prologue before collecting game mail")
    db = account.db
    if route == LIST:
        source = preserved_read(db, LIST) or {}
        rows = available(db, account.profile()["User"], source)
        cursor = body.get("LastInboxItemId")
        return {
            **source,
            "InboxItems": [rows[i] for i in sorted(rows, reverse=True) if not cursor or i < cursor],
        }
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS inbox_opened(id INTEGER PRIMARY KEY)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS inbox_actions(operation TEXT PRIMARY KEY,request TEXT NOT NULL,result TEXT NOT NULL)"
        )
        profile = account.profile()
        user = profile["User"]
        if not operation_id:
            raise ValueError("Inbox collection needs a packet identity")
        request = json.dumps([route, body], sort_keys=True)
        receipt = db.execute(
            "SELECT request,result FROM inbox_actions WHERE operation=?", (operation_id,)
        ).fetchone()
        if receipt:
            if request != receipt[0]:
                raise ValueError("Inbox operation reused for a different letter")
            return dict(json.loads(receipt[1]), User=user)
        rows = available(db, user, preserved_read(db, LIST) or {})
        if route == OPEN:
            item = body["InboxItemId"]
            if (
                item not in rows
                and not db.execute("SELECT 1 FROM inbox_opened WHERE id=?", (item,)).fetchone()
            ):
                raise ValueError("This letter is unavailable or expired")
            letters = [rows[item]] if item in rows else []
            if letters and letters[0].get("IsAdInboxType"):
                raise ValueError("Advertising rewards use the advertising mailbox")
        else:
            letters = [r for r in rows.values() if not r.get("IsAdInboxType")]
        result = collect(account, user, letters)
        if result["AddedItems"] or result["AddedCharacters"]:
            if not integer(user.get("Cas"), MAX_REVISION - 1):
                raise ValueError("Inbox inventory revision exhausted")
            user["Cas"] += 1
            save_profile(account, profile)
        db.executemany("INSERT INTO inbox_opened VALUES(?)", ((r["Id"],) for r in letters))
        db.execute(
            "INSERT INTO inbox_actions VALUES(?,?,?)", (operation_id, request, json.dumps(result))
        )
        return dict(result, User=user)
