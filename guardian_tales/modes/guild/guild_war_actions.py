# SPDX-License-Identifier: Apache-2.0
"""Solo basic-course progress and local Fortress castle commands."""

import json
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.settlement.village import integer
from guardian_tales.teams.presets import owned_party_preset

from . import guild_war, guild_war_static
from .raid_static import source_tables

PREFIX = "/guild-war/"
START, END, MARK, GIVE_UP, OFFENSE, DEFENSE, MEMBER, CLAIM = (
    PREFIX + name
    for name in (
        "start-single-stage",
        "end-single-stage",
        "marking-castle",
        "give-up-castle",
        "upgrade-offense",
        "upgrade-defense",
        "get-member-battle-records",
        "claim-rewards",
    )
)
FIELDS = {
    START: {"stageId", "presetId"},
    END: {"isClear", "stageClearRank", "elapsedMilliseconds"},
    MARK: {"castleId"},
    GIVE_UP: set(),
    OFFENSE: {"buffIds"},
    DEFENSE: {"buffIds"},
    MEMBER: {"seasonId", "day", "userId"},
    CLAIM: set(),
}
ROUTES = tuple(FIELDS)
READS = (MEMBER, CLAIM)
GRADES = {0: 0, 1: 128, 2: 64, 3: 32}


@lru_cache(maxsize=2)
def rules(body):
    war = json.loads(source_tables(body)["guildwar"][1])
    single = next(
        (
            r
            for r in war["CastleStageSet"]
            if r["Id"] == war["Constants"]["SingleStageSetId"] and r["StageSetType"] == "Single"
        ),
        None,
    )
    if single is None:
        raise ValueError("The installed Guild War has no basic course")
    season = war["Seasons"][0]
    return (
        set(single["SiegeStageIds"] + single["DefenceStageIds"]),
        {
            r["Id"]: r
            for r in war.get("GuildBuffSet", [])
            if r["GroupId"] == season.get("GuildBuffGroupId")
        },
    )


def has_state(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='guild_war_actions'").fetchone()


def state(account, selection):
    db = account.db
    if has_state(db):
        row = db.execute(
            "SELECT state FROM guild_war_actions WHERE period=?", (selection["period"]["from"],)
        ).fetchone()
        if row:
            return json.loads(row[0])
    return {}


def active_castles(saved, selection):
    if saved.get("revision") == guild_war_static.selection_revision(selection):
        return saved.get("castles", {})
    return {}


def project(account, selection, view):
    saved = state(account, selection)
    info = view["GuildWarInfo"]
    info.update(active_castles(saved, selection))
    capture = account.profile().get("GuildWarInfo") or {}
    if (
        capture.get("SeasonId") == selection["season_id"]
        and capture.get("SeasonEnd") == info["SeasonEnd"]
        and integer(capture.get("GuildWarPoint"))
    ):
        info["GuildWarPoint"] = capture["GuildWarPoint"]
    info["GuildWarPoint"] = max(0, info["GuildWarPoint"] - saved.get("spent", 0))
    info["BuffIds"] = saved.get("offense", [])
    castle_buffs = saved.get("defense", {}).get(str(info["CapturedCastleId"]), [])
    if castle_buffs:
        view["CastleBuffIds"] = castle_buffs
    return view


def abandon_single(account):
    db = account.db
    if has_state(db):
        selection = guild_war_static.load_selection(account.references)
        with db:
            db.execute("BEGIN IMMEDIATE")
            saved = state(account, selection)
            if saved.pop("single", None) is not None:
                write(account, selection, saved)


def write(account, selection, saved):
    account.db.execute(
        "INSERT OR REPLACE INTO guild_war_actions VALUES(?,?)",
        (selection["period"]["from"], json.dumps(saved)),
    )


def single(account, selection, saved, route, body, stages):
    if not selection.get("basic_course"):
        raise ValueError("Enable Guild War with --basic-course to play the solo stages")
    profile = account.profile()
    if route == START:
        stage, preset = body["stageId"], body["presetId"]
        if not integer(stage, minimum=1) or stage not in stages:
            raise ValueError("Choose a stage from the enabled basic course")
        # SendGuildWarStartSingleStage takes Nullable<Int32> for the preset.
        if preset is not None:
            if not integer(preset, minimum=1):
                raise ValueError("Invalid Guild War preset")
            owned_party_preset(account.db, profile, preset)
        if saved.get("single") not in (None, body):
            raise ValueError("Finish or abandon the active basic-course stage")
        saved["single"] = body
        return {}
    if (
        type(body["isClear"]) is not bool
        or not integer(body["elapsedMilliseconds"])
        or not integer(body["stageClearRank"], maximum=3)
    ):
        raise ValueError("Invalid basic-course completion or rank")
    active = saved.pop("single", None)
    if not active or active["stageId"] not in stages:
        raise ValueError("Start a Guild War basic-course stage before finishing")
    if body["isClear"]:
        progress = profile["UserProgress"]
        key = str(active["stageId"])
        before = progress["StageStates"].get(key, 0)
        flags = before | 7 | GRADES[body["stageClearRank"]]
        if before != flags:
            progress["StageStates"][key] = flags
            progress["Cas"] += 1
            save_profile(account, profile)
    return {"Cancelled": False, "AddedItems": []}


def castle(account, selection, saved, info, route, body, buffs):
    if (account.profile().get("GuildMember") or {}).get("Type") not in (7, 10):
        raise ValueError("Castle commands require the guild master or submaster")
    phase = info["Phase"]
    if phase != (3 if route in (MARK, OFFENSE) else 4):
        raise ValueError("Select the matching Fortress offense or defense phase")
    if route in (MARK, GIVE_UP):
        value = body.get("castleId")
        if route == MARK and (
            not integer(value, minimum=1)
            or value not in guild_war_static.castle_specs(account.references, selection)
        ):
            raise ValueError("Choose a castle from the current deployment")
        if route == GIVE_UP and not info["CapturedCastleId"]:
            raise ValueError("The local guild has no captured castle to relinquish")
        saved["castles"] = dict(active_castles(saved, selection))
        saved["revision"] = guild_war_static.selection_revision(selection)
        key = "MarkedCastleId" if route == MARK else "CapturedCastleId"
        saved["castles"][key] = value if route == MARK else 0
        if route == GIVE_UP:
            saved.get("defense", {}).pop(str(info[key]), None)
        return
    ids = body["buffIds"]
    defense = route == DEFENSE
    target = "Defense" if defense else "Attack"
    if defense and not info["CapturedCastleId"]:
        raise ValueError("Castle defenses require a locally owned castle")
    if (
        not isinstance(ids, list)
        or not ids
        or not all(
            integer(i, minimum=1) and i in buffs and buffs[i]["Target"] == target for i in ids
        )
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Select distinct upgrades offered for this season and side")
    owned = (
        saved.setdefault("defense", {}).setdefault(str(info["CapturedCastleId"]), [])
        if defense
        else saved.setdefault("offense", [])
    )
    additions = [i for i in ids if i not in owned]
    cost = sum(buffs[i]["PointNeeded"] for i in additions)
    if cost > info["GuildWarPoint"]:
        raise ValueError("The guild has insufficient Fortress points for these upgrades")
    saved["spent"] = saved.get("spent", 0) + cost
    owned.extend(additions)


def handle(account, route, body, operation_id=None):
    body = {} if body is None else body
    if route not in ROUTES or not isinstance(body, dict) or set(body) != FIELDS[route]:
        raise ValueError("Unexpected Guild War request fields")
    selection = guild_war_static.load_selection(account.references)
    guild_war.enter(account, {"isPartial": True})
    if route == MEMBER:
        if (
            not integer(body["seasonId"])
            or body["seasonId"] != selection["season_id"]
            or not integer(body["day"], maximum=7)
            or not integer(body["userId"])
            or body["userId"] != account.profile()["User"]["Id"]
        ):
            raise ValueError("Choose the local member and an active season day")
        return {"MemberBattleRecords": []}
    if route == CLAIM:
        # Practice does not settle rankings or create phase entitlements.
        return {"CoinReward": 0, "BattleMedal": 0}
    if not operation_id:
        raise ValueError("Guild War changes require a packet identity")
    stages, buffs = rules(guild_war_static.prepared_body(account.references, selection))
    revision = guild_war_static.selection_revision(selection)
    request = json.dumps([revision, route, body], sort_keys=True)
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS guild_war_actions(period TEXT PRIMARY KEY,state TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS guild_war_receipts(operation TEXT PRIMARY KEY,request TEXT NOT NULL,result TEXT NOT NULL)"
        )
        receipt = db.execute(
            "SELECT request,result FROM guild_war_receipts WHERE operation=?", (operation_id,)
        ).fetchone()
        if receipt:
            if request != receipt[0]:
                raise ValueError("Guild War packet identity reused")
            result = json.loads(receipt[1])
        else:
            saved = state(account, selection)
            if route in (START, END):
                result = single(account, selection, saved, route, body, stages)
            else:
                fresh = guild_war.enter(account, {"isPartial": True})
                castle(account, selection, saved, fresh["GuildWarInfo"], route, body, buffs)
                result = {}
            write(account, selection, saved)
            db.execute(
                "INSERT INTO guild_war_receipts VALUES(?,?,?)",
                (operation_id, request, json.dumps(result)),
            )
        if route == END:
            progress = account.profile()["UserProgress"]
            result["UserProgress"] = {k: progress[k] for k in ("UserId", "Cas", "StageStates")}
        elif route != START:
            fresh = guild_war.enter(account, {"isPartial": True})
            result["GuildWarInfo"] = fresh["GuildWarInfo"]
            if route == DEFENSE:
                result["CastleBuffIds"] = fresh.get("CastleBuffIds", [])
        return result
