# SPDX-License-Identifier: Apache-2.0
"""Saved single-player dungeon runs and the Tower stage protocol."""

import json
from functools import lru_cache

from guardian_tales.campaigns.story_quests import grant, save_profile
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import integer

TOWER = "/tower/"
TOWER_ROUTES = tuple(
    TOWER + path for path in ("enter", "open-stage", "start-stage", "clear-stage/v3", "end-stage")
)


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS solo_dungeon_active "
        "(mode TEXT PRIMARY KEY, stage INTEGER NOT NULL, state TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS solo_dungeon_receipts "
        "(operation_id TEXT PRIMARY KEY, request TEXT NOT NULL, result TEXT NOT NULL)"
    )


def region(value):
    if isinstance(value, dict):
        return value.get("KakaoGlobal", value.get("Default"))
    return value


def available(row):
    version = region(row.get("VersionFrom"))
    if version and tuple(int(part) for part in version.lstrip("v").split(".")) > (3, 57, 0):
        return False
    return region(row.get("IsBlocked ", row.get("IsBlocked", False))) is not True


@lru_cache(maxsize=2)
def _stages(path, stamp, size):
    tables = source_tables(path.read_bytes())
    rows = json.loads(tables["stages"][1])
    towers = json.loads(tables["tower2"][1]) if "tower2" in tables else {}
    caps = {}
    for family, offset in (("Towers", 20000), ("ElementalTowers", 23000), ("HeroTowers", 29000)):
        for row in towers.get(family, []):
            if available(row):
                caps[offset + row["ChapterId"]] = region(
                    row.get("Floors", row.get("TotalFloors", row.get("TotalFloor")))
                )
    return {
        row["Id"]: row
        for row in rows
        if available(row)
        and (
            "Tower" in (row.get("Event") or [])
            and 1 <= row["StageNo"] <= (caps.get(row["Id"] // 10000) or 0)
            or any(str(evt).startswith("Rift") for evt in row.get("Event") or [])
        )
    }


def stages(account):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        raise ValueError("Dungeon stages require the matching client static data")
    stat = path.stat()
    return _stages(path, stat.st_mtime_ns, stat.st_size)


def save_run(db, mode, stage, state):
    db.execute(
        "INSERT INTO solo_dungeon_active VALUES(?,?,?) ON CONFLICT(mode) "
        "DO UPDATE SET stage=excluded.stage, state=excluded.state",
        (mode, stage, json.dumps(state)),
    )


def active(db, mode, stage):
    row = db.execute("SELECT stage,state FROM solo_dungeon_active WHERE mode=?", (mode,)).fetchone()
    return json.loads(row[1]) if row and row[0] == stage else None


def tower(account, route, body, operation_id=None):
    if account.needs_prologue():
        raise ValueError("Complete the prologue before playing Tower")
    if route == TOWER + "enter":
        if body not in (None, {}):
            raise ValueError("Tower entry accepts no arguments")
        return {"UserProgress": account.profile()["UserProgress"]}
    if not isinstance(body, dict) or not integer(body.get("StageId"), minimum=1):
        raise ValueError("Tower requires a catalogued StageId")
    ident = body["StageId"]
    if route == TOWER + "clear-stage/v3":
        if set(body) != {"StageId", "StageCustom"} or not isinstance(
            body["StageCustom"], (dict, type(None))
        ):
            raise ValueError("Invalid Tower clear payload")
        if isinstance(body["StageCustom"], dict) and body["StageCustom"].get("StageId") not in (
            None,
            ident,
        ):
            raise ValueError("Tower result refers to another stage")
    elif route not in TOWER_ROUTES or set(body) != {"StageId"}:
        raise ValueError("Invalid Tower stage request")
    spec = stages(account).get(ident)
    if not spec or "Tower" not in (spec.get("Event") or []):
        raise ValueError("Unknown Tower stage")
    return transact(account, route, body, operation_id, tower_action, spec)


def transact(account, route, body, operation_id, apply, spec):
    if not isinstance(operation_id, str) or not 1 <= len(operation_id) <= 200:
        raise ValueError("Dungeon actions require a request identity")
    request = json.dumps([route, body], sort_keys=True, separators=(",", ":"))
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        prior = db.execute(
            "SELECT request,result FROM solo_dungeon_receipts WHERE operation_id=?", (operation_id,)
        ).fetchone()
        if prior:
            if prior[0] != request:
                raise ValueError("Dungeon request conflicts with its earlier receipt")
            result = json.loads(prior[1])
        else:
            result = apply(account, profile, route, body, spec)
            db.execute(
                "INSERT INTO solo_dungeon_receipts VALUES(?,?,?)",
                (operation_id, request, json.dumps(result, separators=(",", ":"))),
            )
        # Receipts hold result deltas. Send current resource versions on a late retry.
        for key in (
            "User",
            "UserProgress",
            "UserDaily",
            "UserEvent",
            "UserRecord",
            "UserMission",
            "UserAchievement",
            "UserFriend",
            "GuildMember",
            "UserHeavenHoldFarm",
            "UserStickerPacks",
        ):
            if result.get(key) is True:
                result[key] = profile[key]
        return result


def tower_action(account, profile, route, body, spec):
    ident = spec["Id"]
    key = str(ident // 10000)
    floor = spec["StageNo"]
    progress = profile["UserProgress"]
    towers = progress.setdefault("Towers", {})
    state = towers.get(key, {"Floor": 1, "Unlocked": False, "Cleared": False})
    if not (
        isinstance(state, dict)
        and integer(state.get("Floor"))
        and all(type(state.get(k)) is bool for k in ("Unlocked", "Cleared"))
    ):
        raise ValueError("Invalid saved Tower state")
    highest = max(1, state["Floor"])
    if floor > highest + int(state["Cleared"]):
        raise ValueError("Clear the preceding Tower floor first")
    run = active(account.db, "tower", ident)
    result = {"UserProgress": True}
    if route == TOWER + "end-stage":
        if run:
            account.db.execute("DELETE FROM solo_dungeon_active WHERE mode='tower'")
        return result
    if route == TOWER + "clear-stage/v3" and run is None:
        raise ValueError("Start this Tower floor before clearing it")
    before = dict(state)
    if floor > highest or floor == highest and not state["Unlocked"]:
        state = {"Floor": floor, "Unlocked": True, "Cleared": False}
    if route == TOWER + "clear-stage/v3":
        added = []
        if floor == state["Floor"] and not state["Cleared"]:
            drops = region(spec.get("Rewards")) or []
            added = grant(account, profile, drops)["AddedItems"]
            state["Cleared"] = True
        result.update(AddedItems=added, DropGold=0, DropExp=0)
        if added:
            result["User"] = True
        account.db.execute("DELETE FROM solo_dungeon_active WHERE mode='tower'")
    else:
        save_run(account.db, "tower", ident, {"started": True})
    if before != state:
        towers[key] = state
        progress["Cas"] = progress.get("Cas", 0) + 1
        save_profile(account, profile)
    return result
