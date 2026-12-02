# SPDX-License-Identifier: Apache-2.0
"""Opt-in six-slot Free-for-All practice on the installed Death Match map."""

import json
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache

from guardian_tales.accounts import my_room
from guardian_tales.modes import multiplayer_rosters, solo_dungeons
from guardian_tales.modes.expedition.coop_practice import PUSH, RESULTS
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.runtime.protocol import Packet
from guardian_tales.settlement.village import INT_MAX, integer
from guardian_tales.teams.presets import current_group, validate_members

MARKER = "deathmatch_bot_practice.enabled"
SEASON = 327
ENTER = "/deathmatch/enter"
RANK = "/deathmatch/get-my-ranking"
RANKINGS = "/deathmatch/get-rankings"
MATCH = "/deathmatch/request-matching"
CANCEL = "/deathmatch/cancel-matching"
PREPARE = "/deathmatch/prepare-stage"
START = "/deathmatch/start-stage"
END = "/deathmatch/end-stage/v2"
ROUTES = (ENTER, RANK, RANKINGS, MATCH, CANCEL, PREPARE, START, END)
OUTCOME = {"AddedTrophy": 0, "AddedTrophyWinningStreakBonus": 0, "AddedItems": []}


def now_utc():
    return datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def catalog(path, stamp, size):
    tables = source_tables(path.read_bytes())
    if "deathmatch" not in tables or "stages" not in tables:
        raise ValueError("Install the matching Death Match reference")
    data = json.loads(tables["deathmatch"][1])
    constants = data["Constants"]
    first = solo_dungeons.region(constants["RotationStartSeasonId"])
    rotation = constants["RotationMapModeId"]
    if not rotation or first is None or SEASON < first:
        raise ValueError("Death Match's archived rotation is unavailable")
    row = rotation[(SEASON - first) % len(rotation)]
    stage = row["MapId"]
    if not (
        row["OpenedMode"] == "FreeForAll"
        and any(s["ModeType"] == "FreeForAll" and s["IsSoloMode"] for s in data["ModeSpec"])
        and any(
            s["Id"] == stage
            and "DeathMatch" in (s.get("Event") or [])
            and solo_dungeons.available(s)
            for s in json.loads(tables["stages"][1])
        )
    ):
        raise ValueError("The archived Free-for-All map is unavailable")
    roster = multiplayer_rosters.roster_data(tables)
    if len(roster["groups"]) < 5:
        raise ValueError("Five complete stock bot squads are required")
    windows = [
        tuple(time.fromisoformat(r[key].zfill(8)) for key in ("ValidFrom", "ValidTo"))
        for r in data["OpenTime"]
        if r["Region"] == "Europe"
    ]
    return dict(roster, stage=stage, windows=windows)


def definitions(account):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        raise ValueError("Install the matching Death Match reference")
    stat = path.stat()
    return catalog(path, stat.st_mtime_ns, stat.st_size)


def selected(account, profile):
    ident = (profile["User"].get("SelectedPresetId") or {}).get("DeathMatch")
    if not integer(ident, 1199, 1100):
        return []
    rows = current_group(account.db, allow_fresh=True)["Presets"]
    members = next((r.get("Characters") for r in rows if r["Id"] == ident), None)
    if not members:
        return []
    validate_members(profile, members, limit=3)
    return members


def entry(user, items, team):
    ids = user["Party"]["Characters"]
    return {
        "User": user,
        "UserArena": {"UserId": user["Id"], "DeathMatchParty": ids},
        "GuildName": "",
        "Avatar": my_room.choose_hero(user, ids[0], items),
        "IsReady": True,
        "RandomMatch": True,
        "TeamId": team,
        "ClearedStageIds": [],
    }


def offer(account, profile, data, now):
    if not any(start <= now.time().replace(microsecond=0) <= end for start, end in data["windows"]):
        raise ValueError("Death Match is outside its Europe entry hours")
    host = multiplayer_rosters.host_party(profile, selected(account, profile))
    owner = host["Id"]
    db = account.db
    db.execute(
        "UPDATE deathmatch_bot_runs SET status='expired' WHERE owner=? AND status IN ('offered','prepared','started')",
        (owner,),
    )
    ident = db.execute(
        "INSERT INTO deathmatch_bot_runs(owner,status) VALUES(?,'offered')", (owner,)
    ).lastrowid
    if not integer(ident, minimum=1):
        raise ValueError("Death Match practice IDs exhausted")
    public = [host]
    bot_ids = (i for i in range(INT_MAX, INT_MAX - 6, -1) if i != owner)
    groups = data["groups"]
    for offset in range(5):
        bot = multiplayer_rosters.bot_party(groups[(ident - 1 + offset) % len(groups)], data, owner)
        bot["Id"] = next(bot_ids)
        public.append(bot)
    descriptor = {
        "HostUserId": owner,
        "CoopId": ident,
        "Mode": 6,
        "IsBotMatch": True,
        "StageId": data["stage"],
        "Secret": 0,
        "CoopServerAddr": None,
        "Observers": [],
        "Slots": [entry(user, data["items"], index) for index, user in enumerate(public)],
    }
    db.execute(
        "UPDATE deathmatch_bot_runs SET descriptor=? WHERE id=?",
        (json.dumps(descriptor, separators=(",", ":")), ident),
    )
    return {"match": ident}


def end_report(body):
    fields = ("Kill", "Death", "Damages", "Damaged")
    result = body.get("Result")
    if isinstance(result, str):
        result = RESULTS.get(result)
    if (
        set(body) != {"CoopId", "Result", "Ranking", "HighestDamage", *fields}
        or not integer(result, 4, 1)
        or not integer(body["Ranking"], 6, -1)
        or not integer(body["HighestDamage"])
        or any(
            not isinstance(body[k], list)
            or len(body[k]) != 6
            or not all(integer(value) for value in body[k])
            for k in fields
        )
    ):
        raise ValueError("Invalid six-player Death Match result")
    return json.dumps(dict(body, Result=result), separators=(",", ":"), sort_keys=True)


def action(account, profile, route, body, args):
    db = account.db
    db.execute(
        "CREATE TABLE IF NOT EXISTS deathmatch_bot_runs(id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "owner INTEGER NOT NULL, status TEXT NOT NULL, descriptor TEXT, report TEXT)"
    )
    owner = profile["User"]["Id"]
    if route == MATCH:
        return offer(account, profile, *args)
    if route == CANCEL:
        if body:
            raise ValueError("Cancelling matchmaking takes no parameters")
        db.execute(
            "UPDATE deathmatch_bot_runs SET status='cancelled' WHERE owner=? AND status IN ('offered','prepared')",
            (owner,),
        )
        return {}
    ident = body.get("CoopId")
    if not integer(ident, minimum=1) or route != END and set(body) != {"CoopId"}:
        raise ValueError("A server-issued Death Match practice ID is required")
    row = db.execute(
        "SELECT status,report FROM deathmatch_bot_runs WHERE id=? AND owner=?", (ident, owner)
    ).fetchone()
    if not row:
        raise ValueError("Unknown Death Match practice match")
    if route == END:
        report = end_report(body)
        if row[0] == "started":
            db.execute(
                "UPDATE deathmatch_bot_runs SET status='finished', report=? WHERE id=?",
                (report, ident),
            )
        elif row[0] != "finished" or row[1] != report:
            raise ValueError("Ending practice requires a started match and a consistent result")
        return OUTCOME
    before, after = ("offered", "prepared") if route == PREPARE else ("prepared", "started")
    if row[0] == before:
        db.execute("UPDATE deathmatch_bot_runs SET status=? WHERE id=?", (after, ident))
    elif row[0] != after:
        raise ValueError("Invalid Death Match practice transition")
    return {}


def respond(account, route, body, operation_id):
    if (
        route not in ROUTES
        or account.needs_prologue()
        or not (account.references.directory / MARKER).is_file()
    ):
        raise ValueError("Local Death Match bot practice is disabled")
    if body is None and route in (RANK, RANKINGS, CANCEL):
        body = {}
    if not isinstance(body, dict):
        raise ValueError("Expected a Death Match request")
    data = definitions(account)
    now = now_utc()
    if route in (RANK, RANKINGS):
        if body:
            raise ValueError("Death Match ranking lookups take no parameters")
        return ({"Ranking": None} if route == RANK else {"Rankings": []}), ()
    if route == ENTER:
        if set(body) != {"IsPartial"} or type(body["IsPartial"]) is not bool:
            raise ValueError("Invalid Death Match entry")
        profile = account.profile()
        ticket = {
            "Type": 11,
            "PlayCount": 0,
            "RefillCount": 0,
            "NextCharge": None,
            "PlayLimitUpgradeExpireTime": None,
            "NextDailyReset": (now + timedelta(days=1))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .isoformat(),
        }
        resource = dict(
            profile.get("UserArena") or {},
            UserId=profile["User"]["Id"],
            DeathMatchParty=[m["Id"] for m in selected(account, profile)],
            DeathMatchSeasonId=SEASON,
            DeathMatchTicket=ticket,
            DeathMatchTrophy=0,
            DeathMatchRanking=None,
        )
        return {"IsPartial": False, "UserArena": resource}, ()
    if route == MATCH:
        if (
            body.keys() - {"Mcc", "Mnc", "GeoCountryCode", "CountryCode", "TestMode"}
            or type(body.get("TestMode", False)) is not bool
            or any(
                v is not None and type(v) is not int and not (isinstance(v, str) and len(v) <= 32)
                for k, v in body.items()
                if k != "TestMode"
            )
        ):
            raise ValueError("Invalid Death Match matching request")
        # A local match receipt only needs the requested mode.
        body = {"TestMode": body.get("TestMode", False)}
    response = solo_dungeons.transact(account, route, body, operation_id, action, (data, now))
    if route != MATCH:
        return response, ()
    row = account.db.execute(
        "SELECT descriptor FROM deathmatch_bot_runs WHERE id=? AND status='offered'",
        (response["match"],),
    ).fetchone()
    return {}, (Packet(2, row[0].encode(), api=PUSH, body_type=1),) if row else ()
