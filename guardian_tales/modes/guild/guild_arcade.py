# SPDX-License-Identifier: Apache-2.0
"""Play the Guild Arcade cabinets and keep local guild high scores."""

import json
import math
from functools import lru_cache

from guardian_tales.modes.guild.guild_menu import saved_member
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import integer

ENTER = "/guild-arcade/enter"
START = "/guild-arcade/start-stage"
END = "/guild-arcade/end-stage"
ROUTES = (ENTER, START, END)


@lru_cache(maxsize=1)
def stages(source):
    table = source_tables(source).get("stages")
    if table is None:
        raise ValueError("Guild Arcade requires the installed stage catalog")
    rows = json.loads(table[1])
    return {r["Id"] for r in rows if "GuildArcadeMiniGame.lua" in (r.get("Event") or [])}


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS guild_arcade_run (id INTEGER PRIMARY KEY CHECK(id=1), guild INTEGER, stage INTEGER)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS guild_arcade_scores (guild INTEGER, stage INTEGER, score REAL NOT NULL, PRIMARY KEY(guild,stage))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS guild_arcade_requests (op TEXT PRIMARY KEY, request TEXT NOT NULL)"
    )


def handle(account, route, body, operation_id):
    profile = account.profile()
    member = saved_member(profile)
    if account.needs_prologue() or not member:
        raise ValueError("Guild Arcade requires local guild membership")
    db = account.db
    guild = member["GuildId"]
    if route == ENTER:
        if body not in (None, {}):
            raise ValueError("Guild Arcade entry accepts no arguments")
        # ReprocessRankings looks up each RankingEntry.UserId in the guild roster.
        rows = db.execute("SELECT stage,score FROM guild_arcade_scores WHERE guild=?", (guild,))
        entries = {
            str(stage): [
                {
                    "UserId": member["UserId"],
                    "UserName": profile["User"]["Name"],
                    "Ranking": 1,
                    "Value": score,
                    "Avatar": member.get("Avatar"),
                }
            ]
            for stage, score in rows
        }
        return {"LeaderBoards": entries}
    fields = {"StageId"} if route == START else {"StageId", "Score"}
    if not isinstance(body, dict) or set(body) != fields or not integer(body["StageId"], minimum=1):
        raise ValueError("Invalid Guild Arcade request")
    stage = body["StageId"]
    if stage not in stages(account.references.read_bytes("static_data_get.bin")):
        raise ValueError("Unknown Guild Arcade stage")
    if route == END and (
        type(body["Score"]) not in (float, int)
        or not 0 <= body["Score"] <= 2**53 - 1
        or not math.isfinite(body["Score"])
    ):
        raise ValueError("Invalid Guild Arcade score")
    encoded = json.dumps([guild, route, body], sort_keys=True)
    with db:
        db.execute("BEGIN IMMEDIATE")
        receipt = db.execute(
            "SELECT request FROM guild_arcade_requests WHERE op=?", (operation_id,)
        ).fetchone()
        if receipt:
            if receipt[0] != encoded:
                raise ValueError("Guild Arcade request identity reused")
            return {}
        if route == START:
            db.execute("INSERT OR REPLACE INTO guild_arcade_run VALUES(1,?,?)", (guild, stage))
        else:
            run = db.execute("SELECT guild,stage FROM guild_arcade_run WHERE id=1").fetchone()
            if run != (guild, stage):
                raise ValueError("Start this cabinet before submitting a score")
            db.execute(
                "INSERT INTO guild_arcade_scores VALUES(?,?,?) ON CONFLICT(guild,stage) DO UPDATE SET score=max(score,excluded.score)",
                (guild, stage, body["Score"]),
            )
            db.execute("DELETE FROM guild_arcade_run WHERE id=1")
        db.execute("INSERT INTO guild_arcade_requests VALUES(?,?)", (operation_id, encoded))
    return {}
