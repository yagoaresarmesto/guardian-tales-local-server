# SPDX-License-Identifier: Apache-2.0
"""Daily and guild attendance calendars, rewards and replay receipts."""

import json
import time
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import CLIENT, is_imported
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer

from .stamina_regen import TIMESTAMP

ROUTE = "/user/claim-daily-attendance"
GUILD_ROUTE = "/guild/claim-guild-daily-attendance"
MONTHLY = "Monthly"
GUILD = "Guild"


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS attendance_mock_requests "
        "(operation_id TEXT PRIMARY KEY, day TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS attendance_reward_requests "
        "(calendar TEXT NOT NULL, operation_id TEXT NOT NULL, day TEXT NOT NULL, "
        "added TEXT NOT NULL, PRIMARY KEY(calendar, operation_id))"
    )
    db.execute("CREATE TABLE IF NOT EXISTS guild_attendance_claims (day TEXT PRIMARY KEY)")


@lru_cache(maxsize=2)
def native_calendars(path, stamp, size):
    row = source_tables(path.read_bytes()).get("attendance")
    if row is None:
        return {}
    data = json.loads(row[1])
    calendars = {}
    for kind in (MONTHLY, GUILD):
        groups = {}
        for reward in data.get(kind, []):
            group, day, items = reward["GroupId"], reward["Day"], reward["Rewards"]
            if (
                not integer(group, (INT_MAX - 99) // 100, 1)
                or not integer(day, 99, 1)
                or not isinstance(items, list)
                or not items
                or day in groups.get(group, {})
            ):
                raise ValueError("Invalid native attendance reward calendar")
            groups.setdefault(group, {})[day] = items
        if any(set(days) != set(range(1, len(days) + 1)) for days in groups.values()):
            raise ValueError("Incomplete native attendance reward calendar")
        calendars[kind] = groups
    return calendars


def reward_schedule(account, kind):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        return None
    stat = path.stat()
    groups = native_calendars(path, stat.st_mtime_ns, stat.st_size).get(kind)
    if groups:
        return groups, min(groups), max(groups)
    return None


def clock(now=None):
    now = datetime.fromtimestamp(time.time(), timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("Attendance clock must have a timezone")
    return now.astimezone(timezone.utc)


def attendance_date(stamp):
    if not isinstance(stamp, str) or not TIMESTAMP.fullmatch(stamp):
        raise ValueError("Invalid saved attendance date")
    try:
        return datetime.fromisoformat(stamp).astimezone(timezone.utc).date()
    except (ValueError, OverflowError) as exc:
        raise ValueError("Invalid saved attendance date") from exc


def guild_attended_today(member, now=None):
    return bool(
        member
        and member.get("LastAttendanceAt")
        and attendance_date(member["LastAttendanceAt"]) == clock(now).date()
    )


def calendar_position(count, schedule):
    groups, origin, active = schedule
    if not integer(count):
        raise ValueError("Invalid saved attendance count")
    group, day = divmod(count, 100)
    group = group or (origin if day else active)
    if group not in groups or day > len(groups[group]):
        raise ValueError("Saved attendance count is outside the reward calendar")
    return group, day


def guild_member_view(account, member):
    count = member.get("AttendanceCount") if member is not None else None
    if type(count) is int and count % 100 == 7:
        schedule = reward_schedule(account, GUILD)
        if schedule:
            group, day = calendar_position(count, schedule)
            if day == len(schedule[0][group]):
                # The native guild lobby always looks up displayed day + 1.
                # Keep the last claim date so the day-one preview is still locked today.
                return dict(member, AttendanceCount=schedule[2] * 100)
    return member


def calendar_profile(account, profile):
    user = profile["User"]
    count = user.get("MonthlyLoginCount")
    if type(count) is int and count % 100 == 28:
        schedule = reward_schedule(account, MONTHLY)
        if schedule and attendance_date(user["LastAttendanceDate"]) < clock().date():
            profile = dict(profile, User=dict(user, MonthlyLoginCount=schedule[2] * 100))
    if "GuildMember" in profile:
        profile = dict(profile, GuildMember=guild_member_view(account, profile["GuildMember"]))
    return profile


def reward_response(account, profile, kind, added):
    if kind == MONTHLY:
        return dict(response(profile), AddedItems=added)
    member = guild_member_view(account, profile["GuildMember"])
    return {"User": profile["User"], "GuildMember": member, "AddedItems": added}


def claim_rewards(account, body, operation_id, kind, schedule, now=None):
    from guardian_tales.modes.guild.guild_menu import saved_member

    guild = kind == GUILD
    guest_daily = not guild and not is_imported(account.db)
    now = clock(now)
    day = now.date().isoformat()
    if guest_daily and operation_id is None:
        # Direct guest claims use the UTC day as their retry identity.
        operation_id = f"guest-daily:{day}"
    if (
        body not in (None, {})
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or (not guest_daily and account.needs_prologue())
    ):
        raise ValueError("Invalid attendance request or account state")
    with account.db:
        account.db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        user = profile["User"]
        member = saved_member(profile) if guild else user
        if member is None:
            raise ValueError("Guild attendance requires guild membership")
        replay = account.db.execute(
            "SELECT day, added FROM attendance_reward_requests WHERE calendar=? AND operation_id=?",
            (kind, operation_id),
        ).fetchone()
        if replay:
            return reward_response(
                account, profile, kind, json.loads(replay[1]) if replay[0] == day else []
            )
        if (
            not guild
            and account.db.execute(
                "SELECT 1 FROM attendance_mock_requests WHERE operation_id=?", (operation_id,)
            ).fetchone()
        ):
            return response(profile)

        stamp_key = "LastAttendanceAt" if guild else "LastAttendanceDate"
        count_key = "AttendanceCount" if guild else "MonthlyLoginCount"
        saved = member.get(stamp_key)
        last = attendance_date(saved) if saved is not None or not guild else None
        if last is not None and last > now.date():
            raise ValueError("Saved attendance date is in the future")
        calendar = "guild_attendance_claims" if guild else "attendance_claims"
        claimed = account.db.execute(f"SELECT 1 FROM {calendar} WHERE day=?", (day,)).fetchone()
        added = []
        if last != now.date() and not claimed:
            group, ordinal = calendar_position(member.get(count_key, 0), schedule)
            groups, _, active = schedule
            group, ordinal = (active, 1) if ordinal == len(groups[group]) else (group, ordinal + 1)
            counter = profile["UserRecord"] if not guild else member
            if not integer(user.get("Cas"), MAX_REVISION - 1) or not integer(
                counter.get("Cas", 0), MAX_REVISION - 1
            ):
                raise ValueError("Attendance revision limit reached")
            if not guild and (
                counter.get("UserId") != user["Id"]
                or not integer(counter.get("LoginDayCount"), INT_MAX - 1)
            ):
                raise ValueError("Invalid saved login record")
            for item in groups[group][ordinal]:
                added.extend(
                    grant_item(account, user, item["ItemId"], item["Amount"], item.get("Level", 0))
                )
            member[count_key] = group * 100 + ordinal
            member[stamp_key] = now.isoformat(timespec="microseconds")
            user["Cas"] += 1
            counter["Cas"] = counter.get("Cas", 0) + 1
            if guild:
                account.db.execute("INSERT INTO guild_attendance_claims VALUES(?)", (day,))
            else:
                counter["LoginDayCount"] += 1
                account.db.execute(
                    "INSERT INTO attendance_claims VALUES(?,?)", (day, member[count_key])
                )
            save_profile(account, profile)
        account.db.execute(
            "INSERT INTO attendance_reward_requests VALUES(?,?,?,?)",
            (kind, operation_id, day, json.dumps(added, separators=(",", ":"))),
        )
        return reward_response(account, profile, kind, added)


def claim_daily(account, body, operation_id, now=None):
    schedule = reward_schedule(account, MONTHLY)
    if not schedule:
        if is_imported(account.db):
            return claim(account, body, operation_id, now)
        catalog = account.references.json("attendance_catalog.json")
        groups = {
            int(group): {r["Day"]: r["Rewards"] for r in rows}
            for group, rows in catalog["groups"].items()
        }
        schedule = groups, catalog["origin_group"], catalog["active_group"]
    return claim_rewards(account, body, operation_id, MONTHLY, schedule, now)


def claim_guild(account, body, operation_id, now=None):
    schedule = reward_schedule(account, GUILD)
    if not schedule:
        if body not in (None, {}):
            raise ValueError("Guild attendance accepts no parameters")
        return {"AddedItems": []}
    return claim_rewards(account, body, operation_id, GUILD, schedule, now)


def response(profile):
    return {"User": profile["User"], "UserRecord": profile["UserRecord"], "AddedItems": []}


def load_catalog(references):
    path = references.directory / "attendance_mock_catalog.json"
    if not path.is_file() or path.stat().st_size > 4096:
        raise ValueError("Imported attendance requires an explicit no-reward mock catalog")
    catalog = references.json(path.name)
    if (
        not isinstance(catalog, dict)
        or set(catalog) != {"client", "origin_group", "active_group", "days"}
        or catalog["client"] != CLIENT
        or any(
            not integer(catalog[k], (INT_MAX - 28) // 100, 1)
            for k in ("origin_group", "active_group")
        )
        or type(catalog["days"]) is not int
        or catalog["days"] != 28
    ):
        raise ValueError("Invalid attendance mock catalog")
    return catalog


def claim(account, body, operation_id, now=None):
    if (
        body not in (None, {})
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or account.needs_prologue()
    ):
        raise ValueError("Attendance mock accepts no parameters after the prologue")
    profile = account.profile()
    if account.db.execute(
        "SELECT 1 FROM attendance_mock_requests WHERE operation_id=?", (operation_id,)
    ).fetchone():
        return response(profile)
    now = clock(now)
    day = now.date().isoformat()
    user, record = profile["User"], profile["UserRecord"]
    last = attendance_date(user.get("LastAttendanceDate"))
    if last > now.date():
        raise ValueError("Saved attendance date is in the future")
    saved_day = account.db.execute("SELECT 1 FROM attendance_claims WHERE day=?", (day,)).fetchone()
    eligible = last < now.date() and not saved_day
    if eligible:
        catalog = load_catalog(account.references)
        count = user.get("MonthlyLoginCount")
        if (
            not integer(count)
            or count % 100 > catalog["days"]
            or not integer(user.get("Cas"), MAX_REVISION - 1)
            or not integer(record.get("Cas"), MAX_REVISION - 1)
            or not integer(record.get("LoginDayCount"), INT_MAX - 1)
            or record.get("UserId") != user.get("Id")
        ):
            raise ValueError("Invalid saved attendance counters or owner")
        group = (
            (count // 100 if count >= 100 else catalog["origin_group"])
            if count
            else catalog["active_group"]
        )
        ordinal = count % 100 + 1
        if ordinal > catalog["days"]:
            group, ordinal = catalog["active_group"], 1
        # This opt-in mock deliberately never loads or parses any reward rows.
        # The claimed local day is skipped permanently, with no asset/item grant.
        user.update(
            MonthlyLoginCount=group * 100 + ordinal,
            LastAttendanceDate=now.isoformat(timespec="microseconds"),
        )
        user["Cas"] += 1
        record["LoginDayCount"] += 1
        record["Cas"] += 1
    with account.db:
        if eligible:
            account.db.execute(
                "INSERT INTO attendance_claims VALUES(?,?)", (day, user["MonthlyLoginCount"])
            )
            account.db.execute(
                "UPDATE local_account SET profile=? WHERE id=1",
                (json.dumps(profile, separators=(",", ":")),),
            )
        account.db.execute("INSERT INTO attendance_mock_requests VALUES(?,?)", (operation_id, day))
    return response(profile)
