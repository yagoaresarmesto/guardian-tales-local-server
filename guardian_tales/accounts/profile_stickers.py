# SPDX-License-Identifier: Apache-2.0
"""Persist board and sticker selections for earned local sticker packs."""

import json
from functools import lru_cache

from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import integer

OPEN = "/user/open-profile-sticker-pack"
BOARD = "/user/set-profile-board"
STICKERS = "/user/set-profile-stickers"
ROUTES = (OPEN, BOARD, STICKERS)
INT_FIELDS = {"SpecId", "X", "Y", "Z", "Rotate", "Reverse", "Depth"}


def owned_packs(profile):
    packs = profile.get("UserStickerPacks", [])
    if packs is None:
        return []
    if not isinstance(packs, list) or not all(integer(i, minimum=1) for i in packs):
        raise ValueError("Invalid owned profile sticker packs")
    return packs


def saved(db):
    state = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='profile_sticker_state'"
    ).fetchone()
    if state:
        row = db.execute("SELECT board, stickers FROM profile_sticker_state WHERE id=1").fetchone()
        if row:
            return row[0], json.loads(row[1])
    return None, []


@lru_cache(maxsize=2)
def catalog(data):
    tables = source_tables(data)
    if "stickers" not in tables:
        raise ValueError("Profile customization requires the matching sticker catalog")
    source = json.loads(tables["stickers"][1])
    return (
        {row["Id"]: row for row in source["Boards"]},
        {row["Id"]: row for row in source["Stickers"]},
        source["Constants"],
    )


def validate_stickers(rows, available, limits):
    if not isinstance(rows, list) or len(rows) > limits["MaxStickers"]:
        raise ValueError("The design exceeds the maximum number of profile stickers")
    text_count = 0
    for row in rows:
        if (
            not isinstance(row, dict)
            or INT_FIELDS - row.keys()
            or row.keys() - INT_FIELDS - {"Text"}
            or any(not integer(row[key], minimum=-(2**31)) for key in INT_FIELDS)
            or row["SpecId"] not in available
        ):
            raise ValueError("Select owned stickers with valid coordinates and depth")
        text = row.get("Text")
        if available[row["SpecId"]]["Type"] == "Text":
            text_count += 1
            if text is not None and not isinstance(text, str):
                raise ValueError("Invalid profile text sticker")
        elif text not in (None, ""):
            raise ValueError("Only text stickers can contain text")
    if text_count > limits["MaxTextStickers"]:
        raise ValueError("The design exceeds the maximum number of text stickers")


def handle(account, route, body, operation_id=None):
    if route == OPEN:
        if body not in (None, {}):
            raise ValueError("Open the owned sticker packs without a selection")
        return {"UserStickerPacks": owned_packs(account.profile())}
    field = "boardId" if route == BOARD else "stickers"
    if (
        route not in (BOARD, STICKERS)
        or not operation_id
        or not isinstance(body, dict)
        or set(body) != {field}
    ):
        raise ValueError("Invalid profile sticker save request")
    request = json.dumps(body, separators=(",", ":"), sort_keys=True)
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS profile_sticker_requests "
            "(operation_id TEXT PRIMARY KEY, route TEXT NOT NULL, request TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS profile_sticker_state "
            "(id INTEGER PRIMARY KEY CHECK(id=1), board INTEGER, stickers TEXT NOT NULL)"
        )
        previous = db.execute(
            "SELECT route, request FROM profile_sticker_requests WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        board, stickers = saved(db)
        if previous:
            if previous != (route, request):
                raise ValueError(
                    "Profile sticker request identity already belongs to another action"
                )
            return {"SelectedBoard": board, "AttachedStickers": stickers}
        packs = set(owned_packs(account.profile()))
        boards, specs, limits = catalog(account.references.read_bytes("static_data_get.bin"))
        if route == BOARD:
            selected = body[field]
            if (
                not integer(selected, minimum=1)
                or boards.get(selected, {}).get("Pack") not in packs
            ):
                raise ValueError("Select an owned profile board")
            board = selected
        else:
            stickers = body[field]
            available = {key: spec for key, spec in specs.items() if spec["Pack"] in packs}
            validate_stickers(stickers, available, limits)
        db.execute(
            "INSERT INTO profile_sticker_state VALUES(1,?,?) "
            "ON CONFLICT(id) DO UPDATE SET board=excluded.board, stickers=excluded.stickers",
            (board, json.dumps(stickers, separators=(",", ":"))),
        )
        db.execute(
            "INSERT INTO profile_sticker_requests VALUES(?,?,?)",
            (operation_id, route, request),
        )
        return {"SelectedBoard": board, "AttachedStickers": stickers}
