# SPDX-License-Identifier: Apache-2.0
"""Create and manage the local player's one-member guild."""

import json
import secrets
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.solo_dungeons import transact
from guardian_tales.settlement.village import GOLD, MAX_REVISION, integer
from guardian_tales.summons.summon_payment import PAID_GEMS

from .guild_menu import GUILD_MASTER, local_guild, own_guild, saved_member
from .raid_static import source_tables

CHECK = "/guild/check-name"
CREATE = "/guild/create"
INFORMATION = "/guild/change-information"
RENAME = "/guild/rename"
NOTICE = "/guild/change-notice"
NOTICES = "/guild/change-notice/v2"
LEAVE = "/guild/leave"
DISBAND = "/guild/disband"
CANCEL_APPLICATION = "/guild/cancel-request-join"
ACK_EXPULSION = "/guild/commit-expelled"
APPLICANT = -5
APPLICATION_CANCELLED = -7
EXPELLED = -1
EXPULSION_ACKNOWLEDGED = -2
MEMBERSHIP_EXIT = (LEAVE, DISBAND, CANCEL_APPLICATION, ACK_EXPULSION)
INFO_FIELDS = {"Introduce", "Emblem", "IsPublic"}
FIELDS = {
    CHECK: {"Name"},
    CREATE: INFO_FIELDS | {"Name", "MinLevel"},
    INFORMATION: INFO_FIELDS,
    RENAME: {"Name"},
    NOTICE: {"Notice"},
    NOTICES: {"Notices"},
    **dict.fromkeys(MEMBERSHIP_EXIT, set()),
}
ROUTES = tuple(FIELDS)


@lru_cache(maxsize=1)
def rules(source):
    tables = source_tables(source)
    if "constants" not in tables:
        raise ValueError("Guild management needs the matching constants table")
    values = json.loads(tables["constants"][1])
    keys = ("GuildCreationCost", "ChangeGuildNameCost", "GuildNoticeCount")
    if not all(integer(values.get(k), minimum=1) for k in keys):
        raise ValueError("Invalid guild cost or notice definitions")
    return tuple(values[k] for k in keys)


def valid_text(value, lower, upper):
    if not isinstance(value, str) or any(ord(c) < 32 and c != "\n" for c in value):
        return False
    try:
        return lower <= len(value.encode("utf-16le")) // 2 <= upper
    except UnicodeError:
        return False


def validate_name(name):
    if not valid_text(name, 3, 20) or name.strip() != name or "\n" in name:
        raise ValueError("A guild name must contain 3 to 20 UTF-16 units")


def update_metadata(db, guild, body):
    details = {
        key: guild[key]
        for key in ("Name", "CreatedAt", "Emblem", "IsPublic", "Introduce", "Notice", "Notices")
    }
    if "MinLevel" in guild:
        details["MinLevel"] = guild["MinLevel"]
    details.update(body)
    db.execute(
        "CREATE TABLE IF NOT EXISTS local_guild_details "
        "(guild_id INTEGER PRIMARY KEY, value TEXT NOT NULL)"
    )
    db.execute(
        "INSERT INTO local_guild_details VALUES(?,?) ON CONFLICT(guild_id) "
        "DO UPDATE SET value=excluded.value",
        (guild["Id"], json.dumps(details, separators=(",", ":"), ensure_ascii=False)),
    )


def create_member(profile, guild_id, now):
    user, old = profile["User"], profile.get("GuildMember") or {}
    if not integer(old.get("Cas", 0), MAX_REVISION - 1):
        raise ValueError("Guild membership revision exhausted")
    rep = user.get("RepresentativeCharacterId") or next(
        (i for i in user.get("Party", {}).get("Characters", ()) if i), 0
    )
    character = next((r for r in user["Characters"] if r["Id"] == rep), {})
    return {
        "GuildId": guild_id,
        "UserId": user["Id"],
        "Name": user["Name"],
        "HashTag": user.get("HashTag", ""),
        "Type": GUILD_MASTER,
        "Cas": old.get("Cas", 0) + 1,
        "JoinAt": now,
        "TypeAt": now,
        "LastActiveAt": now,
        "LastAttendanceAt": "2000-01-01T00:00:00+00:00",
        "AttendanceCount": 0,
        "GuardianExperience": user.get("GuardianExperience", 0),
        "GuardianMasteryLevel": user.get("GuardianMasteryLevel", 0),
        "CrystalPoint": 0,
        "Avatar": {
            "CharacterId": character.get("CharacterId", 1),
            "FrameId": user.get("PortraitFrameId", 0),
            "SpriteRank": character.get("SpriteRank"),
            "SuperCostumeId": character.get("SuperCostumeId"),
        },
        "UserRecords": {},
        "Achievement": {"Id": 0, "Points": 0, "Rewarded": 0},
    }


def spend(user, currency, amount):
    rows = [row for row in user["Assets"] if row["Id"] == currency]
    if (
        len(rows) != 1
        or not integer(rows[0].get("Amount"), minimum=amount)
        or not integer(rows[0].get("Spent"), MAX_REVISION - amount, -MAX_REVISION - 1)
        or not integer(user.get("Cas"), MAX_REVISION - 1)
    ):
        raise ValueError("Insufficient guild balance or invalid account revision")
    rows[0]["Amount"] -= amount
    rows[0]["Spent"] += amount
    user["Cas"] += 1


def action(account, profile, route, body, args):
    (create_cost, change_cost, notice_limit), now = args
    user = profile["User"]
    member = saved_member(profile)
    if route == CREATE:
        if member:
            raise ValueError("Leave the current guild before creating a local guild")
        if not integer(body["MinLevel"]):
            raise ValueError("Invalid minimum guild entry level")
        spend(user, GOLD, create_cost)
        member = create_member(profile, secrets.randbelow(2_000_000_000) + 1, now)
        profile["GuildMember"] = member
        update_metadata(account.db, local_guild(member, account.db), {**body, "CreatedAt": now})
        save_profile(account, profile)
    elif route in (CANCEL_APPLICATION, ACK_EXPULSION):
        member = profile.get("GuildMember")
        kind = (member or {}).get("Type")
        required, resulting = (
            (APPLICANT, APPLICATION_CANCELLED)
            if route == CANCEL_APPLICATION
            else (EXPELLED, EXPULSION_ACKNOWLEDGED)
        )
        if kind != resulting:
            if (
                kind != required
                or member.get("UserId") != user["Id"]
                or not integer(member.get("Cas"), MAX_REVISION - 1)
            ):
                raise ValueError("No matching guild application or expulsion on this save")
            member.update(Type=resulting, GuildId=0, Cas=member["Cas"] + 1)
            if route == CANCEL_APPLICATION:
                member["TypeAt"] = now
            save_profile(account, profile)
    elif route in (LEAVE, DISBAND):
        if member:
            if (route == DISBAND) != (member.get("Type") == GUILD_MASTER):
                raise ValueError("Guild masters disband their one-member guild")
            if not integer(member.get("Cas"), MAX_REVISION - 1):
                raise ValueError("Guild membership revision exhausted")
            if account.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_guild_details'"
            ).fetchone():
                account.db.execute(
                    "DELETE FROM local_guild_details WHERE guild_id=?", (member["GuildId"],)
                )
            member.update(Type=0, TypeAt=now, GuildId=0, Cas=member["Cas"] + 1)
            save_profile(account, profile)
    else:
        if not member or member.get("Type") != GUILD_MASTER:
            raise ValueError("Only the master of the local guild can edit its information")
        guild = local_guild(member, account.db)
        if route == RENAME and guild["Name"] != body["Name"]:
            spend(user, PAID_GEMS, change_cost)
            save_profile(account, profile)
        if route == NOTICES:
            notices = body["Notices"]
            if (
                not isinstance(notices, dict)
                or set(notices) != {"Notice", "RepresentativeNotice"}
                or not isinstance(notices["Notice"], list)
                or len(notices["Notice"]) > notice_limit
                or not all(valid_text(value, 0, 1000) for value in notices["Notice"])
                or not integer(notices["RepresentativeNotice"], len(notices["Notice"]), -1)
            ):
                raise ValueError("Invalid guild notices or representative notice")
        update_metadata(account.db, guild, body)
    return {"User": True, "GuildMember": True}


def handle(account, route, body, operation_id, now=None):
    if body is None and route in MEMBERSHIP_EXIT:
        body = {}
    if (
        route not in FIELDS
        or account.needs_prologue()
        or not isinstance(body, dict)
        or set(body) != FIELDS[route]
    ):
        raise ValueError("Invalid local guild action")
    if "Name" in body:
        validate_name(body["Name"])
    if "Introduce" in body and (
        not valid_text(body["Introduce"], 0, 200)
        or type(body["IsPublic"]) is not bool
        or not integer(body["Emblem"])
    ):
        raise ValueError("Invalid local guild introduction, emblem or privacy")
    if route == NOTICE and not valid_text(body["Notice"], 0, 1000):
        raise ValueError("Invalid local guild notice")
    if route == CHECK:
        current = own_guild(account, None)["Guild"]
        if current and current["Name"].casefold() == body["Name"].casefold():
            raise ValueError("This name already belongs to the local guild")
        return {}
    costs = (0, 0, 0)
    if route in (CREATE, RENAME, NOTICES):
        costs = rules(account.references.read_bytes("static_data_get.bin"))
    clock = (now or datetime.now(timezone.utc)).isoformat()
    result = transact(account, route, body, operation_id, action, (costs, clock))
    result["Guild"] = own_guild(account, None)["Guild"]
    return result
