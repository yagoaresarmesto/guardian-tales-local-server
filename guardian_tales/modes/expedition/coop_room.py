# SPDX-License-Identifier: Apache-2.0
"""A private single-member Co-op Expedition lobby on the local game connection."""

import json
from functools import lru_cache
from hashlib import sha256

from guardian_tales.accounts import my_room
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.heroes.guardian_level import current_index
from guardian_tales.modes.expedition import coop_narratives, coop_practice, coop_presets
from guardian_tales.modes.guild.guild_menu import local_guild, saved_member
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.modes.solo_dungeons import available
from guardian_tales.runtime.protocol import Packet
from guardian_tales.settlement.village import INT_MAX, integer
from guardian_tales.teams.presets import GEAR_FIELDS, validate_members

CREATE = "/coop-expedition/create"
LOOKUP = "/coop-expedition/get-stage-id-by-room-id"
JOIN = "/coop-expedition/join"
RECHALLENGE = "/coop-expedition/rechallenge"
ROOM_LIST = "/coop-expedition/get-room-list"
CHARACTER = "/coop-expedition/select-character"
STAGE = "/coop-expedition/select-stage"
READY = "/coop-expedition/set-ready"
LEAVE = "/coop-expedition/leave"
CHAT = "/coop-expedition/chat"
ANIMATE = "/coop-expedition/animate"
SIGNALS = (CHAT, ANIMATE)
ROUTES = (CREATE, LOOKUP, JOIN, RECHALLENGE, ROOM_LIST, CHARACTER, STAGE, READY, LEAVE, *SIGNALS)
PUSH_ROOM = "/push/cooproom"
PUSH_CREATED = "/push/matching/create"
PUSH_JOINED = "/push/matching/join"
CLASSES = {1: "Dealer", 2: "Tanker", 3: "Healer"}


class RoomNotFound(ValueError):
    """The supplied room code does not refer to this player's private room."""


def saved_room(db, owner):
    table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='coop_private_room'"
    ).fetchone()
    if table:
        row = db.execute("SELECT state FROM coop_private_room WHERE owner=?", (owner,)).fetchone()
        if row:
            return json.loads(row[0])
    return None


@lru_cache(maxsize=1)
def catalog(path, stamp, size):
    tables = source_tables(path.read_bytes())
    if not {"coopexpedition", "stages", "items", "guardianlevel"} <= tables.keys():
        raise ValueError("A private Co-op room requires the matching Expedition reference")
    data = json.loads(tables["coopexpedition"][1])
    chapters = {r["Id"] for r in data["Chapters"] if available(r)}
    stages = {
        r["Id"]: r
        for r in json.loads(tables["stages"][1])
        if r.get("ChapterId") in chapters
        and any(s.startswith("CoopExpedition") for s in r.get("Event") or ())
        and available(r)
    }
    return (
        stages,
        data["Narratives"],
        sorted(json.loads(tables["guardianlevel"][1])["GuardianLevel"], key=lambda r: r["Level"]),
        {r["Id"]: r for r in json.loads(tables["items"][1])},
        (
            {r["Id"] for r in json.loads(tables["guildemojidata"][1])}
            if "guildemojidata" in tables
            else set()
        ),
    )


def definitions(account):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        raise ValueError("Co-op Expedition requires the installed game reference")
    stat = path.stat()
    return catalog(path, stat.st_mtime_ns, stat.st_size)


def select_stage(account, profile, ident, data, changing=False):
    stages, narratives, guardian_levels, _, _ = data
    stage = stages.get(ident) if integer(ident, minimum=1) else None
    if not stage:
        raise ValueError("Select an installed Co-op Expedition stage")
    saved = profile.get("UserCoopExpedition") or {}
    states = saved.get("StageStates") or {}
    state = states.get(str(ident), 0)
    if not integer(state) or not (stage.get("IsOpened") or state & 1):
        raise ValueError("This Co-op Expedition stage is locked")
    quest = stage.get("EntryClearedQuestId")
    if quest and not any(
        q["Id"] == quest and q["Grade"] >= 0 for q in profile["UserProgress"]["QuestProgresses"]
    ):
        raise ValueError("Complete the stage's prerequisite story quest")
    level = stage.get("EntryGuardianLevel", 0)
    if (
        level
        and guardian_levels[current_index(guardian_levels, profile["User"]["GuardianExperience"])][
            "Level"
        ]
        < level
    ):
        raise ValueError("This stage requires a higher Guardian Level")
    difficulty = stage["CoopExDifficulty"]
    if difficulty == "Normal":
        if changing:
            raise ValueError("The room stage picker offers challenge stages")
        return
    prior = {"Hard": "Normal", "SuperHard": "Hard"}.get(difficulty)
    if not prior:
        raise ValueError("Unknown Co-op Expedition difficulty")
    chapter = stage["ChapterId"]
    needed = [
        r for r in stages.values() if r["ChapterId"] == chapter and r["CoopExDifficulty"] == prior
    ]
    if not needed or not all(states.get(str(r["Id"]), 0) & 4 for r in needed):
        raise ValueError("Clear the preceding chapter difficulty")
    if difficulty == "Hard":
        viewed = set(saved.get("Narratives") or ()) | set(coop_narratives.viewed(account.db))
        if any(r["ChapterId"] == chapter and r["Id"] not in viewed for r in narratives):
            raise ValueError("View the chapter narratives before entering this challenge")


def role_number(role):
    if isinstance(role, str):
        return next((value for value, name in CLASSES.items() if name == role), None)
    return role


def selection(account, profile, role, slot):
    if not integer(role, 3, 1) or not integer(slot, 5):
        raise ValueError("Select a Co-op class and a preset slot from zero through five")
    member = coop_presets.slots(account.db).get(str(slot), {}).get(CLASSES[role])
    if not isinstance(member, dict):
        raise ValueError("Choose a populated Co-op Expedition preset")
    validate_members(profile, [member])
    return member


def packet(account, profile, room, data):
    user = profile["User"]
    member = selection(account, profile, room["role"], room["slot"])
    hero = dict(next(r for r in user["Characters"] if r["Id"] == member["Id"]))
    gear = {hero.get("Costume"), *(hero.get("EquipCostumes") or {}).values()}
    for field in GEAR_FIELDS:
        item = member.get(field) or None
        hero["Accessory1" if field == "Accessory" else field] = item
        gear.add(item)
    public = {
        key: user[key]
        for key in (
            "Id",
            "Name",
            "HashTag",
            "GuardianExperience",
            "GuardianMasteryLevel",
            "Options",
        )
        if key in user
    }
    public.update(
        Cas=0,
        Party={"Id": 0, "Characters": [hero["Id"]]},
        Characters=[hero],
        ItemWeapons=[r for r in user["ItemWeapons"] if r["Id"] in gear],
        ItemMiscs=[r for r in user["ItemMiscs"] if r["Id"] in gear],
        ItemStackables=[],
    )
    saved = profile.get("UserCoopExpedition") or {}
    cleared = [int(i) for i, flags in (saved.get("StageStates") or {}).items() if flags & 4]
    guild_member = saved_member(profile)
    entry = {
        "User": public,
        "UserArena": {"UserId": user["Id"], "EscapeParty": hero["Id"]},
        "GuildName": local_guild(guild_member, account.db)["Name"] if guild_member else "",
        "Avatar": my_room.choose_hero(user, hero["Id"], data[3]),
        "RandomMatch": False,
        "ClearedStageIds": cleared,
        "IsReady": room["ready"],
        "TeamId": 0,
        "CoopExpeditionClass": room["role"],
        "LikeCount": saved.get("LikeCount", 0),
    }
    state = {
        "RoomId": room["id"],
        "HostUserId": user["Id"],
        "Mode": 7,
        "StageId": room["stage"],
        "Slots": [entry, None, None, None],
        "Observers": [],
        "IsTestMode": room["test"],
        "IsPrivate": True,
        "IsBlindPick": False,
        "IsRecruiting": False,
        "IsStatSame": False,
        "ForceStartAt": None,
        "Cas": room["cas"],
    }
    return Packet(
        2,
        json.dumps(state, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode(),
        api=PUSH_ROOM,
        body_type=1,
    )


def change(account, profile, route, body, room, generation, data):
    if route == CREATE:
        if (
            not {"stageId", "class", "slotId", "isPrivate"} <= body.keys()
            or body.keys() - {"stageId", "class", "slotId", "isPrivate", "testMode"}
            or body["isPrivate"] is not True
        ):
            raise ValueError("Only a private local Co-op Expedition room can be created")
        if body.get("testMode") is not None and type(body["testMode"]) is not bool:
            raise ValueError("Co-op test mode must be a Boolean")
        select_stage(account, profile, body["stageId"], data)
        role = role_number(body["class"])
        selection(account, profile, role, body["slotId"])
        # Receipts survive leaving the lobby. Allocating under the same write
        # transaction keeps a late selection from matching a future room ID.
        next_code = account.db.execute(
            "SELECT COALESCE(MAX(rowid),0)+1 FROM coop_private_receipts"
        ).fetchone()[0]
        return dict(
            id=f"{next_code:06d}",
            generation=generation,
            stage=body["stageId"],
            role=role,
            slot=body["slotId"],
            test=body.get("testMode") is True,
            ready=False,
            cas=1,
        )
    if route == JOIN:
        if (
            not {"roomId", "class", "slotId", "byRecruiting", "stageId"} <= body.keys()
            or body.keys() - {"roomId", "class", "slotId", "byRecruiting", "stageId", "testMode"}
            or body["byRecruiting"] is not False
            or body.get("testMode") is not None
            and type(body["testMode"]) is not bool
        ):
            raise ValueError("Rejoin a saved private Co-op Expedition room by its code")
        if not room or body["roomId"] != room["id"] or body["stageId"] != room["stage"]:
            raise RoomNotFound()
        select_stage(account, profile, room["stage"], data)
        selection(account, profile, body["class"], body["slotId"])
        if not integer(room["cas"], INT_MAX - 1):
            raise ValueError("Co-op room reached its maximum revision")
        room.update(role=body["class"], slot=body["slotId"], ready=False, cas=room["cas"] + 1)
        return room
    if not room:
        raise ValueError("Create a private local Co-op Expedition room first")
    if route == LEAVE:
        if body:
            raise ValueError("Leaving the private Co-op room takes no arguments")
        return None
    if route == RECHALLENGE:
        if (
            body.keys() != {"roomId", "stageId", "class", "slotId"}
            or body["roomId"] != room["id"]
            or not integer(body["stageId"], minimum=1)
            or body["stageId"] != room["stage"]
            or not integer(body["slotId"], 5)
            or body["slotId"] != room["slot"]
            or not integer(role_number(body["class"]), 3, 1)
            or role_number(body["class"]) != room["role"]
            or not coop_practice.can_retry(account, profile["User"]["Id"], room)
        ):
            raise ValueError("Retry requires the finished private practice room, stage and preset")
        select_stage(account, profile, room["stage"], data)
        selection(account, profile, room["role"], room["slot"])
        if not integer(room["cas"], INT_MAX - 1):
            raise ValueError("Co-op room reached its maximum revision")
        revision = room["cas"] + 1
        room.update(generation=generation, ready=False, cas=revision, retry_revision=revision)
        return room
    fields = {
        CHARACTER: {"class", "slotId", "roomId"},
        STAGE: {"StageId", "RoomId"},
        READY: {"roomId", "ready"},
    }[route]
    if body.keys() != fields or body.get("roomId", body.get("RoomId")) != room["id"]:
        raise ValueError("Co-op Expedition selection does not match the host's private room")
    if route == CHARACTER:
        role = role_number(body["class"])
        selection(account, profile, role, body["slotId"])
        room.update(role=role, slot=body["slotId"], ready=False)
    elif route == STAGE:
        if data[0][room["stage"]]["CoopExDifficulty"] == "Normal":
            raise ValueError("Stage changes are available in challenge rooms")
        select_stage(account, profile, body["StageId"], data, changing=True)
        room.update(stage=body["StageId"], ready=False)
    else:
        if type(body["ready"]) is not bool:
            raise ValueError("A Co-op room ready flag must be Boolean")
        room["ready"] = body["ready"]
    if not integer(room["cas"], INT_MAX - 1):
        raise ValueError("Co-op room reached its maximum revision")
    room["cas"] += 1
    return room


def room_signal(route, body, owner, room, emoji_ids):
    if not room or body.get("roomId") != room["id"]:
        raise RoomNotFound()
    value = {"SenderUserId": owner}
    if route == CHAT:
        message = body.get("message")
        if (
            body.keys() != {"roomId", "message"}
            or not isinstance(message, str)
            or not 1 <= len(message) <= 512
            or not message.strip()
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in message)
        ):
            raise ValueError("Enter a Co-op room chat message")
        value["Message"] = message
        api = "/push/cooproom/chat"
    else:
        emoji, direction = body.get("emojiId"), body.get("direction")
        if (
            body.keys() != {"roomId", "emojiId", "direction"}
            or type(emoji) is not int
            or (emoji != -1 and emoji not in emoji_ids)
            or direction not in ("None", "Idle", "Left", "Right")
        ):
            raise ValueError("Select an installed Co-op room emoji or facing direction")
        value.update(EmojiId=emoji, Direction=direction)
        api = "/push/cooproom/animate"
    return Packet(2, json.dumps(value, separators=(",", ":")).encode(), api=api, body_type=1)


def respond(account, route, body, operation_id):
    if (
        route not in ROUTES
        or account.needs_prologue()
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
    ):
        raise ValueError("A signed Co-op Expedition request is required")
    if route == LEAVE and body is None:
        body = {}
    if not isinstance(body, dict):
        raise ValueError("Invalid Co-op Expedition room request")
    if route == ROOM_LIST:
        if body.keys() != {"stageId"} or not integer(body["stageId"], minimum=-1):
            raise ValueError("Co-op room search requires its stage filter")
        # The public search never reveals the sole account's private room.
        return {"RoomList": []}, ()
    db = account.db
    if route == LOOKUP:
        if body.keys() != {"roomId"} or not isinstance(body["roomId"], str):
            raise ValueError("A local Co-op Expedition room code is required")
        room = saved_room(db, account.profile()["User"]["Id"])
        if not room or body["roomId"] != room["id"]:
            raise RoomNotFound()
        return {"StageId": room["stage"]}, ()
    encoded = json.dumps([route, body], sort_keys=True, separators=(",", ":"))
    if route == CHAT:
        encoded = sha256(encoded.encode()).hexdigest()
    data = definitions(account)
    with hero_transaction(db):
        profile = account.profile()
        owner = profile["User"]["Id"]
        db.execute(
            "CREATE TABLE IF NOT EXISTS coop_private_room(owner INTEGER PRIMARY KEY, state TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS coop_private_receipts(owner INTEGER, operation TEXT, request TEXT NOT NULL, generation TEXT NOT NULL, PRIMARY KEY(owner,operation))"
        )
        room = saved_room(db, owner)
        receipt = db.execute(
            "SELECT request,generation FROM coop_private_receipts WHERE owner=? AND operation=?",
            (owner, operation_id),
        ).fetchone()
        if receipt:
            if receipt[0] != encoded:
                raise ValueError("Co-op room request conflicts with its earlier receipt")
            # A late packet must not reopen an old room or publish a stale selection.
            if not room or room["generation"] != receipt[1] or route in SIGNALS:
                return {}, ()
            if route == RECHALLENGE and room["cas"] != room.get("retry_revision"):
                return {}, ()
        else:
            generation = (
                operation_id if route in (CREATE, RECHALLENGE) or not room else room["generation"]
            )
            if route in SIGNALS:
                updated = room_signal(route, body, owner, room, data[4])
                db.execute(
                    "INSERT INTO coop_private_receipts VALUES(?,?,?,?)",
                    (owner, operation_id, encoded, generation),
                )
                return {}, (updated,)
            room = change(account, profile, route, body, room, generation, data)
            if room:
                db.execute(
                    "INSERT OR REPLACE INTO coop_private_room VALUES(?,?)",
                    (owner, json.dumps(room)),
                )
            else:
                db.execute("DELETE FROM coop_private_room WHERE owner=?", (owner,))
            db.execute(
                "INSERT INTO coop_private_receipts VALUES(?,?,?,?)",
                (owner, operation_id, encoded, generation),
            )
        # Leave's response callback exits the matching screen; there are no other
        # members to notify.
        if not room:
            return {}, ()
        updates = (packet(account, profile, room, data),)
        if route in (CREATE, JOIN, RECHALLENGE):
            # The normal response clears old room state. Populate the room before
            # CommitJoinRoom transitions from the expedition map to the host lobby.
            updates += (
                Packet(
                    2,
                    b'{"Mode":7,"Success":true,"Error":null}',
                    api=PUSH_CREATED if route == CREATE else PUSH_JOINED,
                    body_type=1,
                ),
            )
        elif route == READY and body["ready"] is True and room["ready"]:
            updates += coop_practice.offer(
                account, room, updates[0], operation_id, replay=bool(receipt)
            )
        return {}, updates
