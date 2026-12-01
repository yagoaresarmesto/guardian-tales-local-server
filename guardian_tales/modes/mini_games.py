# SPDX-License-Identifier: Apache-2.0
"""Store the separate binary saves for Succubus Café and both Survival games."""

import base64
import binascii
import hashlib
import struct

from guardian_tales.runtime.packet_reader import read_lz4_sequences
from guardian_tales.runtime.protocol import Packet, PacketError

LOAD = "/mini-game/load"
SAVE = "/mini-game/save"
ROUTES = (LOAD, SAVE)


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS mini_game_saves (kind INTEGER PRIMARY KEY, data BLOB NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS mini_game_requests (operation TEXT PRIMARY KEY, kind INTEGER NOT NULL, digest BLOB NOT NULL)"
    )


def respond(account, request, body, operation):
    if account.needs_prologue():
        raise ValueError("Complete the prologue before playing minigames")
    saving = request["api"] == SAVE
    fields = {"Type", "Data"} if saving else {"Type"}
    if not isinstance(body, dict) or set(body) != fields:
        raise ValueError("Invalid minigame request fields")
    kind = body["Type"]
    if type(kind) is not int or kind not in (1, 2, 3):
        raise ValueError("Unknown minigame save type")
    db = account.db
    if not saving:
        saved = db.execute("SELECT data FROM mini_game_saves WHERE kind=?", (kind,)).fetchone()
        return Packet(
            packet_type=1,
            sequence_id=request["sequence_id"],
            body_type=2 if saved else 0,
            body=saved[0] if saved else b"",
        )
    try:
        if not isinstance(body["Data"], str):
            raise ValueError("Minigame save data must be base64")
        data = base64.b64decode(body["Data"], validate=True)
        if len(data) < 5:
            raise ValueError("Truncated minigame save")
        size = struct.unpack_from("<I", data, len(data) - 4)[0]
        if size == 0:
            raise ValueError("Invalid minigame save size")
        read_lz4_sequences(data[:-4], size, limit=1024 * 1024)
    except (binascii.Error, PacketError) as exc:
        raise ValueError("Invalid compressed minigame save") from exc
    digest = hashlib.sha256(data).digest()
    with db:
        db.execute("BEGIN IMMEDIATE")
        receipt = db.execute(
            "SELECT kind,digest FROM mini_game_requests WHERE operation=?", (operation,)
        ).fetchone()
        if receipt is None:
            db.execute(
                "INSERT INTO mini_game_saves VALUES(?,?) ON CONFLICT(kind) DO UPDATE SET data=excluded.data",
                (kind, data),
            )
            db.execute("INSERT INTO mini_game_requests VALUES(?,?,?)", (operation, kind, digest))
        elif receipt != (kind, digest):
            raise ValueError("Minigame save identity was reused with different data")
    return Packet(packet_type=1, sequence_id=request["sequence_id"], body_type=1, body=b"{}")
