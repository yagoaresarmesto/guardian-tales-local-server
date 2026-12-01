# SPDX-License-Identifier: Apache-2.0
"""Local guild evolution-stone requests and their refresh response."""

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.settlement.village import integer

from .guild_menu import saved_member
from .raid_static import source_tables

CREATE = "/guild/request-item"
LIST = "/guild/list-item-request"
ROUTES = (CREATE, LIST)


@lru_cache(maxsize=1)
def rules(source):
    tables = source_tables(source)
    try:
        data = json.loads(tables["guilditemrequest"][1])
        limits = {r["Rarity"]: r["LimitTotal"] for r in data["EvolveStone"]}
        amounts = {
            r["Id"]: limits[r["Rarity"]]
            for r in json.loads(tables["items"][1])
            if r.get("Type") == "evolve_stone" and r.get("Rarity") in limits
        }
        return amounts, data["Constants"]
    except (KeyError, TypeError) as error:
        raise ValueError("Missing guild evolution-stone request rules") from error


def existing(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='guild_stone_requests'"
    ).fetchone()


def listing(account, now):
    db = account.db
    result = preserved_read(db, LIST) or {"Requests": []}
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    result.setdefault("ItemsSent", {"Date": midnight.isoformat(), "Sent": []})
    result.setdefault("LastRequestedTime", None)
    if not existing(db):
        return result
    member = saved_member(account.profile())
    if not member:
        return result
    latest = db.execute(
        "SELECT entry,visible_until FROM guild_stone_requests "
        "WHERE guild=? AND user=? ORDER BY id DESC LIMIT 1",
        (member["GuildId"], member["UserId"]),
    ).fetchone()
    if latest:
        entry = json.loads(latest[0])
        if now < datetime.fromisoformat(latest[1]):
            result["Requests"] = [entry, *result.get("Requests", [])]
        result["LastRequestedTime"] = entry["DateCreated"]
    return result


def handle(account, route, body, operation_id=None, now=None):
    now = now or datetime.now(timezone.utc)
    if route == LIST:
        if body not in (None, {}):
            raise ValueError("Guild item requests list accepts no parameters")
        return listing(account, now)
    if route != CREATE or not isinstance(body, dict) or set(body) != {"itemId", "amount"}:
        raise ValueError("Guild item requests require itemId and amount")
    if not operation_id:
        raise ValueError("Guild item requests require a packet identity")
    item, amount = body["itemId"], body["amount"]
    if not integer(item, minimum=1) or not integer(amount, minimum=1):
        raise ValueError("Invalid guild stone request")
    limits, constants = rules(account.references.read_bytes("static_data_get.bin"))
    if item not in limits or amount > limits[item]:
        raise ValueError("Choose a guild-requestable evolution stone and quantity")
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        member = saved_member(profile)
        if not member:
            raise ValueError("Join a guild before requesting evolution stones")
        db.execute(
            "CREATE TABLE IF NOT EXISTS guild_stone_requests (id INTEGER PRIMARY KEY, "
            "guild INTEGER NOT NULL,user INTEGER NOT NULL,operation TEXT UNIQUE NOT NULL, "
            "entry TEXT NOT NULL,visible_until TEXT NOT NULL)"
        )
        saved = db.execute(
            "SELECT entry FROM guild_stone_requests WHERE operation=?", (operation_id,)
        ).fetchone()
        if saved:
            row = json.loads(saved[0])
            if (row["ItemId"], row["Requested"], row["GuildId"], row["UserId"]) != (
                item,
                amount,
                member["GuildId"],
                member["UserId"],
            ):
                raise ValueError("Guild stone request identity reused")
            return {"GuildItemRequest": row}
        current = listing(account, now)
        timestamps = [
            r["DateCreated"]
            for r in current["Requests"]
            if r.get("UserId") == member["UserId"] and r.get("DateCreated")
        ]
        if current.get("LastRequestedTime"):
            timestamps.append(current["LastRequestedTime"])
        if (
            timestamps
            and max(datetime.fromisoformat(t) for t in timestamps)
            + timedelta(minutes=constants["RequestCreateMinute"])
            > now
        ):
            raise ValueError("Wait for the guild stone request cooldown")
        max_local = db.execute("SELECT COALESCE(MAX(id),0) FROM guild_stone_requests").fetchone()[0]
        ident = max([max_local] + [r["Id"] for r in current["Requests"]]) + 1
        user = profile["User"]
        hero = next(
            (h for h in user["Characters"] if h["Id"] == user.get("RepresentativeCharacterId")), {}
        )
        avatar = member.get("Avatar") or {}
        row = dict(
            Id=ident,
            GuildId=member["GuildId"],
            UserId=user["Id"],
            ItemId=item,
            Requested=amount,
            Received=0,
            Detail={},
            DateCreated=now.isoformat(),
            Avatar=member.get("Avatar"),
            RepresentativeCharacterSpecId=hero.get("CharacterId", avatar.get("CharacterId", 0)),
            RepresentativeCharacterSuperCostumeSpecId=avatar.get("SuperCostumeId", 0),
            Name=user["Name"],
            HashTag=user.get("HashTag", ""),
        )
        until = now + timedelta(minutes=constants["RequestAliveMinute"])
        db.execute(
            "INSERT INTO guild_stone_requests VALUES(?,?,?,?,?,?)",
            (
                ident,
                member["GuildId"],
                member["UserId"],
                operation_id,
                json.dumps(row),
                until.isoformat(),
            ),
        )
        return {"GuildItemRequest": row}
