# SPDX-License-Identifier: Apache-2.0
"""Session-scoped practice for the preserved Fire Co-op Defense stage."""

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.settlement.village import integer

ENTRY = "/escape/enter"
SELECT = "/escape/select-characters"
CREATE = "/escape/request-create"
START = "/escape/start-stage"
END = "/escape/end-stage/v2"
LEAVE = "/stage/end-stage"
ROUTES = (ENTRY, SELECT, CREATE, START, END)
STAGE_ID = 303050001
MARKER = "classic_coop_trial.enabled"


def arena_resource(profile):
    arena = profile.get("UserArena", {})
    if not isinstance(arena, dict):
        raise ValueError("Invalid saved Arena profile")
    party = profile["User"].get("Party") or {}
    roster = party.get("Characters") or []
    return {
        "EscapeParty": arena.get("EscapeParty", roster[0] if roster else 0),
        "EscapeClearedStages": arena.get("EscapeClearedStages", []),
        "EscapeRewards": arena.get("EscapeRewards", {"HeroStageIds": {}}),
    }


def select_character(account, body, operation_id):
    # The native pre-room selector defaults the string RoomId argument to null.
    if (
        set(body) != {"CharacterId", "RoomId"}
        or body["RoomId"] is not None
        or not integer(body["CharacterId"], minimum=1)
        or not operation_id
    ):
        raise ValueError("Select an owned Classic Co-op character before joining a room")
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        db.execute(
            "CREATE TABLE IF NOT EXISTS classic_coop_selections "
            "(operation_id TEXT PRIMARY KEY, character_id INTEGER NOT NULL)"
        )
        receipt = db.execute(
            "SELECT character_id FROM classic_coop_selections " "WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        hero = body["CharacterId"]
        if receipt is not None:
            if receipt[0] != hero:
                raise ValueError("Classic Co-op selection identity reused for another hero")
        else:
            if not any(row["Id"] == hero for row in profile["User"]["Characters"]):
                raise ValueError("Choose a character from the local inventory")
            arena_resource(profile)
            profile.setdefault("UserArena", {})["EscapeParty"] = hero
            save_profile(account, profile)
            db.execute("INSERT INTO classic_coop_selections VALUES(?,?)", (operation_id, hero))
    return {"UserArena": arena_resource(profile)}


def leave(account):
    if not (account.references.directory / MARKER).is_file():
        raise ValueError("Classic Co-op practice is disabled")
    # The generic lobby transition can send this on a fresh connection.
    # Acknowledge either result without treating it as a campaign clear.
    states = account.profile()["UserProgress"]["StageStates"]
    return {
        "AddedItems": [],
        "StageState": states.get(str(STAGE_ID), 0),
        "StageProgress": account.stage_progress(STAGE_ID),
    }


class Practice:
    def __init__(self):
        self.created = False
        self.finished = False

    def respond(self, account, route, body, operation_id=None):
        if not (account.references.directory / MARKER).is_file():
            raise ValueError("Classic Co-op practice is disabled")
        if not isinstance(body, dict):
            raise ValueError("Classic Co-op requires a JSON request")
        if route == ENTRY:
            if set(body) != {"IsPartial"} or type(body["IsPartial"]) is not bool:
                raise ValueError("Classic Co-op entry requires Boolean IsPartial")
            return {"IsPartial": False, "UserArena": arena_resource(account.profile())}
        if route == SELECT:
            return select_character(account, body, operation_id)
        if route == CREATE:
            if (
                set(body) != {"StageId", "TestMode"}
                or type(body["StageId"]) is not int
                or body["StageId"] != STAGE_ID
                or body["TestMode"] is not True
            ):
                raise ValueError("Classic Co-op supports Fire Defense on Easy in practice mode")
            self.created = True
            self.finished = False
            return {"CoopId": STAGE_ID}
        coop_id = body.get("CoopId")
        if not self.created or type(coop_id) is not int or coop_id != STAGE_ID:
            raise ValueError("Classic Co-op requires a local practice match")
        if route == START:
            if set(body) != {"CoopId"} or self.finished:
                raise ValueError("Invalid Classic Co-op start request")
            return {}
        if route != END or set(body) != {"CoopId", "RaidResult", "Result"}:
            raise ValueError("Invalid Classic Co-op result request")
        self.finished = True
        return {"RewardItems": [], "AddedItems": []}
