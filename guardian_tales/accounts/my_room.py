# SPDX-License-Identifier: Apache-2.0
"""Load and personalize the Backroom using media from the local client catalog."""

import json
import math
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import decode, records
from guardian_tales.settlement.village import MAX_REVISION, integer
from guardian_tales.summons.summon_payment import spend_gems

ROUTE = "/my-room/enter"
CHANGE = "/my-room/changes"
BUY = "/my-room/buy-item"
FAVORITE = "/my-room/mark-favorites-music"
ACTIONS = (CHANGE, BUY, FAVORITE)


@lru_cache(maxsize=2)
def catalog(body):
    _, tables = records(decode(body))
    if "items" not in tables:
        raise ValueError("Backroom entry requires the matching external items table")
    items = json.loads(tables["items"][1])
    if (
        not isinstance(items, list)
        or not 1 <= len(items) <= 100000
        or any(
            not isinstance(row, dict)
            or not integer(row.get("Id"), minimum=1)
            or not isinstance(row.get("Type"), str)
            for row in items
        )
        or len({row["Id"] for row in items}) != len(items)
    ):
        raise ValueError("Invalid Backroom item definitions")
    defaults = {"Wallpaper": [], "Music": []}
    for row in items:
        if row["Type"] != "MyRoomMedia" or row.get("GetMethod") != "Default":
            continue
        kind = row.get("MediaType")
        if kind not in defaults or type(row.get("Price")) is not int or row["Price"] != 0:
            raise ValueError("Backroom defaults must be free wallpaper or music definitions")
        defaults[kind].append(row["Id"])
    if any(len(values) != 1 for values in defaults.values()):
        raise ValueError("Backroom entry requires one default wallpaper and one default music item")
    return defaults["Wallpaper"][0], defaults["Music"][0], {row["Id"]: row for row in items}


def enter(account, request):
    if (
        not isinstance(request, dict)
        or set(request) != {"IsPartial"}
        or type(request["IsPartial"]) is not bool
        or account.needs_prologue()
    ):
        raise ValueError("Backroom entry requires Boolean IsPartial and a completed prologue")
    user = account.profile()["User"]
    characters = user.get("Characters")
    if (
        not integer(user.get("Id"), minimum=1)
        or not isinstance(characters, list)
        or not characters
        or any(
            not isinstance(row, dict) or not integer(row.get("Id"), minimum=1) for row in characters
        )
    ):
        raise ValueError("Backroom entry requires a valid saved owner and owned character roster")
    owned = {row["Id"] for row in characters}
    representative = user.get("RepresentativeCharacterId")
    if len(owned) != len(characters) or (
        representative is not None
        and (not integer(representative) or representative != 0 and representative not in owned)
    ):
        raise ValueError("Invalid saved Backroom representative character")
    wallpaper, music, specs = catalog(account.references.read_bytes("static_data_get.bin"))
    # UserMyRoom is a separate native singleton, absent from the imported profile.
    # Null Hero uses the current representative and costume. Wallpaper zero keeps
    # the bundled background, without downloading uncaptured standalone media.
    room = {
        "Used": [wallpaper, music],
        "Hero": None,
        "X": 0.0,
        "Y": 0.0,
        "WallPaper": 0,
        "Music": music,
        "Favorites": [],
    }
    db = account.db
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='my_room_state'").fetchone():
        saved = db.execute("SELECT room FROM my_room_state WHERE owner=?", (user["Id"],)).fetchone()
        if saved:
            room = json.loads(saved[0])
    for item in user.get("ItemMiscs", []):
        ident = item["ItemId"]
        if specs.get(ident, {}).get("Type") == "MyRoomMedia" and ident not in room["Used"]:
            room["Used"].append(ident)
    return {"UserMyRoom": room, "NewGetItems": []}


def choose_hero(user, ident, specs):
    if not integer(ident):
        raise ValueError("Invalid Backroom hero")
    if ident == 0:
        return None
    matches = [r for r in user["Characters"] if ident in (r["Id"], r["CharacterId"])]
    if len(matches) != 1:
        raise ValueError("Choose an owned Backroom hero")
    hero = matches[0]
    costume = next(
        (r["ItemId"] for r in user.get("ItemMiscs", []) if r["Id"] == hero.get("Costume")), 0
    )
    return {
        "CharacterId": hero["CharacterId"],
        "FrameId": 0,
        "SpriteRank": hero.get("SpriteRank"),
        "SuperCostumeId": costume if specs.get(costume, {}).get("Type") == "supercostume" else 0,
    }


def customize(user, room, body, specs):
    if not body or body.keys() - {"characterId", "x", "y", "wallpaperSpecId", "musicSpecId"}:
        raise ValueError("Unknown Backroom customization")
    for key in ("x", "y"):
        value = body.get(key)
        if value is not None:
            if (
                type(value) not in (int, float)
                or not -3.4e38 <= value <= 3.4e38
                or not math.isfinite(value)
            ):
                raise ValueError("Invalid Backroom position")
            room[key.upper()] = value
    if body.get("characterId") is not None:
        room["Hero"] = choose_hero(user, body["characterId"], specs)
    for key, field, kind in (
        ("musicSpecId", "Music", "Music"),
        ("wallpaperSpecId", "WallPaper", "Wallpaper"),
    ):
        ident = body.get(key)
        if ident is not None:
            if (
                not integer(ident)
                or ident
                and (ident not in room["Used"] or specs.get(ident, {}).get("MediaType") != kind)
            ):
                raise ValueError("Choose an owned Backroom media item of the matching type")
            room[field] = ident


def handle(account, route, body, operation_id):
    if route not in ACTIONS or not isinstance(body, dict) or not operation_id:
        raise ValueError("Invalid Backroom request")
    db = account.db
    with hero_transaction(db):
        room = enter(account, {"IsPartial": True})["UserMyRoom"]
        profile = account.profile()
        user = profile["User"]
        _, _, specs = catalog(account.references.read_bytes("static_data_get.bin"))
        db.execute(
            "CREATE TABLE IF NOT EXISTS my_room_state (owner INTEGER PRIMARY KEY, room TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS my_room_actions (owner INTEGER, operation TEXT, request TEXT NOT NULL, PRIMARY KEY(owner,operation))"
        )
        key = (user["Id"], operation_id)
        request = json.dumps([route, body], sort_keys=True, separators=(",", ":"))
        done = db.execute(
            "SELECT request FROM my_room_actions WHERE owner=? AND operation=?", key
        ).fetchone()
        if done and done[0] != request:
            raise ValueError("Backroom operation was previously used for another request")
        if not done:
            if route == CHANGE:
                customize(user, room, body, specs)
            else:
                fields = {"itemSpecId", "mark"} if route == FAVORITE else {"itemSpecId"}
                ident = body.get("itemSpecId")
                if set(body) != fields or not integer(ident, minimum=1):
                    raise ValueError("Invalid Backroom media request")
                spec = specs.get(ident, {})
                if route == BUY:
                    if (
                        spec.get("Type") != "MyRoomMedia"
                        or spec.get("GetMethod") != "Sell"
                        or not integer(spec.get("Price"), minimum=1)
                    ):
                        raise ValueError("This Backroom item is unavailable for purchase")
                    if ident not in room["Used"]:
                        if not integer(user["Cas"], maximum=MAX_REVISION - 1):
                            raise ValueError("Backroom purchase exceeds the save revision limit")
                        spend_gems(user, spec["Price"])
                        user["Cas"] += 1
                        save_profile(account, profile)
                        room["Used"].append(ident)
                elif (
                    type(body["mark"]) is not bool
                    or ident not in room["Used"]
                    or spec.get("MediaType") != "Music"
                ):
                    raise ValueError("Favorites require an owned music track and a Boolean mark")
                elif body["mark"] and ident not in room["Favorites"]:
                    room["Favorites"].append(ident)
                elif not body["mark"] and ident in room["Favorites"]:
                    room["Favorites"].remove(ident)
            db.execute(
                "INSERT OR REPLACE INTO my_room_state VALUES(?,?)", (user["Id"], json.dumps(room))
            )
            db.execute("INSERT INTO my_room_actions VALUES(?,?,?)", (*key, request))
        result = {"UserMyRoom": room}
        if route == BUY:
            result["User"] = {k: user[k] for k in ("Id", "Cas", "Assets")}
        return result
