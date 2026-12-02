# SPDX-License-Identifier: Apache-2.0
"""Opt-in unranked Arena matches using the client's bot controller."""

import json
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache

from guardian_tales.accounts import my_room
from guardian_tales.modes import solo_dungeons as dungeons
from guardian_tales.modes.expedition.coop_practice import PUSH, RESULTS
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.modes.multiplayer_rosters import bot_party, host_party, roster_data
from guardian_tales.runtime.protocol import Packet
from guardian_tales.settlement.village import integer
from guardian_tales.teams.presets import current_group, validate_members

MARKER = "arena_bot_practice.enabled"
SEASON = 360
ENTER = "/arena/enter"
RANK = "/arena/get-my-ranking"
RANKINGS = "/arena/get-rankings"
BATTLE_INFOS = "/arena/get-battle-infos"
MATCH = "/arena/request-matching"
CANCEL = "/arena/cancel-matching"
START = "/arena/start-stage"
END = "/arena/end-stage"
ROUTES = (ENTER, RANK, RANKINGS, BATTLE_INFOS, MATCH, CANCEL, START, END)


def now_utc():
    return datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def catalog(path, stamp, size):
    tables = source_tables(path.read_bytes())

    def table(name):
        if name not in tables:
            raise ValueError("Arena practice requires the matching stock reference")
        return json.loads(tables[name][1])

    arena = table("arena")
    season = next(
        (r for r in arena["Seasons"] if r["SeasonId"] == SEASON and dungeons.region(r["IsOpened"])),
        None,
    )
    maps = {
        r["Id"]
        for r in table("stages")
        if "Arena" in (r.get("Event") or []) and dungeons.available(r)
    }
    if not season or dungeons.region(season["MapId"]) not in maps:
        raise ValueError("The archived Arena practice map is unavailable")
    return dict(
        **roster_data(tables),
        stage=dungeons.region(season["MapId"]),
        windows=[
            (time.fromisoformat(r["ValidFrom"]), time.fromisoformat(r["ValidTo"]))
            for r in arena["OpenTime"]
            if r["Region"] == "Europe"
        ],
    )


def definitions(account):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        raise ValueError("Arena practice requires installed game data")
    stat = path.stat()
    return catalog(path, stat.st_mtime_ns, stat.st_size)


def selected(account, profile):
    key = (profile["User"].get("SelectedPresetId") or {}).get("Arena")
    if not integer(key, 1099, 1000):
        return []
    presets = current_group(account.db, allow_fresh=True)["Presets"]
    row = next((r for r in presets if r["Id"] == key), None)
    members = row.get("Characters") if row else None
    if not members:
        return []
    validate_members(profile, members, limit=3)
    return members


def arena_resource(profile, members, now):
    stored = profile.get("UserArena") or {}
    ticket = {
        "Type": 2,
        "PlayCount": 0,
        "RefillCount": 0,
        "NextCharge": None,
        "PlayLimitUpgradeExpireTime": None,
        "NextDailyReset": (now + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .isoformat(),
    }
    return {
        **stored,
        "UserId": profile["User"]["Id"],
        "SeasonId": SEASON,
        "Ticket": ticket,
        "Trophy": 0,
        "Streak": 0,
        "PvpParty": [m["Id"] for m in members],
    }


def entry(user, data, team):
    ids = user["Party"]["Characters"]
    return {
        "User": user,
        "UserArena": {"UserId": user["Id"], "PvpParty": ids},
        "GuildName": "",
        "Avatar": my_room.choose_hero(user, ids[0], data["items"]),
        "IsReady": True,
        "RandomMatch": True,
        "TeamId": team,
        "ClearedStageIds": [],
        "LikeCount": 0,
    }


def valid_request(route, body):
    if route == ENTER:
        return set(body) in (set(), {"IsPartial"}) and type(body.get("IsPartial", False)) is bool
    if route in (RANK, RANKINGS, CANCEL):
        return not body
    if route == BATTLE_INFOS:
        return (
            set(body) == {"Tier", "SeasonId"}
            and integer(body["SeasonId"])
            and integer(body["Tier"], minimum=-0x80000000)
        )
    if route == MATCH:
        return (
            not body.keys() - {"TestMode", "Mcc", "Mnc", "GeoCountryCode", "CountryCode"}
            and type(body.get("TestMode", False)) is bool
            and all(
                v is None or type(v) is int or (type(v) is str and len(v) <= 32)
                for k, v in body.items()
                if k != "TestMode"
            )
        )
    if not integer(body.get("CoopId"), minimum=1):
        return False
    if route == START:
        return set(body) == {"CoopId"}
    result = body.get("Result")
    if isinstance(result, str):
        result = RESULTS.get(result)
    damages = body.get("Damages")
    return (
        set(body) == {"CoopId", "Result", "Damages", "HighestDamage"}
        and integer(result, 4, 1)
        and isinstance(damages, list)
        and 1 <= len(damages) <= 4
        and all(integer(v) for v in damages)
        and integer(body["HighestDamage"])
    )


def action(account, profile, route, body, args):
    data, now = args
    owner = profile["User"]["Id"]
    db = account.db
    db.execute(
        "CREATE TABLE IF NOT EXISTS arena_bot_matches(id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "owner INTEGER NOT NULL, status TEXT NOT NULL, descriptor TEXT, report TEXT)"
    )
    if route == MATCH:
        if not any(
            start <= now.time().replace(microsecond=0) <= end for start, end in data["windows"]
        ):
            raise ValueError("Arena practice opens during the client's Europe sessions")
        members = selected(account, profile)
        host = host_party(profile, members)
        db.execute(
            "UPDATE arena_bot_matches SET status='expired' WHERE owner=? AND status IN ('offered','started')",
            (owner,),
        )
        ident = db.execute(
            "INSERT INTO arena_bot_matches(owner,status) VALUES(?,'offered')", (owner,)
        ).lastrowid
        if not integer(ident, minimum=1):
            raise ValueError("Arena practice match IDs exhausted")
        opponent = bot_party(data["groups"][(ident - 1) % len(data["groups"])], data, owner)
        descriptor = {
            "HostUserId": owner,
            "CoopId": ident,
            "Mode": 2,
            "IsBotMatch": True,
            "StageId": data["stage"],
            "Secret": 0,
            "CoopServerAddr": None,
            "Slots": [entry(host, data, 0), entry(opponent, data, 1)],
            "Observers": [],
        }
        db.execute(
            "UPDATE arena_bot_matches SET descriptor=? WHERE id=?",
            (json.dumps(descriptor, separators=(",", ":")), ident),
        )
        return {"match": ident}
    if route == CANCEL:
        db.execute(
            "UPDATE arena_bot_matches SET status='cancelled' WHERE owner=? AND status='offered'",
            (owner,),
        )
        return {}
    ident = body["CoopId"]
    row = db.execute(
        "SELECT status,report FROM arena_bot_matches WHERE owner=? AND id=?", (owner, ident)
    ).fetchone()
    if not row:
        raise ValueError("Unknown Arena practice match")
    if route == START:
        if row[0] not in ("offered", "started"):
            raise ValueError("This practice match has already ended")
        db.execute("UPDATE arena_bot_matches SET status='started' WHERE id=?", (ident,))
        return {}
    report = json.dumps(body, sort_keys=True, separators=(",", ":"))
    if row[0] == "started":
        db.execute(
            "UPDATE arena_bot_matches SET status='finished',report=? WHERE id=?", (report, ident)
        )
    elif row != ("finished", report):
        raise ValueError("The Arena result requires a started match and a consistent report")
    return {"AddedTrophy": 0, "AddedTrophyWinningStreakBonus": 0, "AddedItems": []}


def respond(account, route, body, operation_id):
    if (
        route not in ROUTES
        or account.needs_prologue()
        or not (account.references.directory / MARKER).is_file()
    ):
        raise ValueError("Local Arena bot practice is disabled")
    if body is None and route in (RANK, RANKINGS, CANCEL, ENTER):
        body = {}
    if not isinstance(body, dict) or not valid_request(route, body):
        raise ValueError("Invalid Arena practice request")
    data = definitions(account)
    now = now_utc()
    if route == RANK:
        return {"Ranking": None}, ()
    if route == RANKINGS:
        return {"Rankings": []}, ()
    if route == BATTLE_INFOS:
        return {"Infos": []}, ()
    if route == ENTER:
        profile = account.profile()
        return {
            "IsPartial": False,
            "UserArena": arena_resource(profile, selected(account, profile), now),
        }, ()
    if route == MATCH:
        # A local bot needs no carrier or geolocation data in its stored receipt.
        body = {"TestMode": body.get("TestMode", False)}
    result = dungeons.transact(account, route, body, operation_id, action, (data, now))
    if route == MATCH:
        row = account.db.execute(
            "SELECT descriptor FROM arena_bot_matches WHERE id=? AND status='offered'",
            (result["match"],),
        ).fetchone()
        return {}, (Packet(2, row[0].encode(), api=PUSH, body_type=1),) if row else ()
    return result, ()
