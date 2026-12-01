# SPDX-License-Identifier: Apache-2.0
"""Verify that the native minigame loaders can read their own distinct binary saves."""

import base64
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from guardian_tales.modes import mini_games
from guardian_tales.modes.guild import guild_arcade
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.protocol import PacketError, encode_packet, parse_packet
from tests.account.test_snapshots import request, synthetic_snapshot


class MinigameTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        rows = json.dumps([{"Id": 10, "Event": ["GuildArcadeMiniGame.lua"]}, {"Id": 11}])
        (root / "static_data_get.bin").write_bytes(
            compress(f"stages\n{rows}\n1\n{digest(rows.encode())}\n".encode())
        )
        self.store = GuestStore(db, root)
        snapshot = synthetic_snapshot()
        profile = snapshot["profile"]
        profile["GuildMember"] = {"UserId": profile["User"]["Id"], "GuildId": 9}
        with db:
            db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
            db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                ("test", "test", json.dumps(snapshot["startup_reads"]), "{}"),
            )
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True

    def send(self, route, payload, sequence):
        frame = request(route, payload)
        frame["sequence_id"] = sequence
        reply = parse_packet(encode_packet(self.session.handle(frame)))
        self.assertEqual(reply["sequence_id"], sequence)
        reply["body"] = bytes.fromhex(reply["body_hex"])
        return reply

    def test_binary_slots_survive_reconnect_and_stale_retries(self):
        blocks = [compress(bytes([i]) * 128) for i in range(1, 5)]
        bodies = [
            {"Type": kind, "Data": base64.b64encode(block).decode()}
            for kind, block in zip((1, 2, 3, 1), blocks)
        ]
        self.assertEqual(self.send(mini_games.LOAD, {"Type": 1}, 20)["body"], b"")
        for sequence, body in enumerate(bodies, 1):
            self.send(mini_games.SAVE, body, sequence)
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True
        self.send(mini_games.SAVE, bodies[0], 1)
        for slot, block in enumerate((blocks[-1], blocks[1], blocks[2]), 1):
            reply = self.send(mini_games.LOAD, {"Type": slot}, slot + 20)
            self.assertEqual((reply["body_type"], reply["body"]), (2, block))
        for invalid in [dict(bodies[0], Data="???"), dict(bodies[0], Type=True), bodies[2]]:
            with self.assertRaises(PacketError):
                self.send(mini_games.SAVE, invalid, 1)

    def test_arcade_best_requires_matching_run_and_survives_reentry(self):
        self.assertEqual(
            json.loads(self.send(guild_arcade.ENTER, {}, 1)["body"]), {"LeaderBoards": {}}
        )
        with self.assertRaises(PacketError):
            self.send(guild_arcade.START, {"StageId": 11}, 2)
        end = {"StageId": 10, "Score": 33.25}
        with self.assertRaises(PacketError):
            self.send(guild_arcade.END, end, 3)
        self.send(guild_arcade.START, {"StageId": 10}, 4)
        self.send(guild_arcade.END, end, 5)
        self.send(guild_arcade.START, {"StageId": 10}, 6)
        self.send(guild_arcade.END, end, 5)
        self.send(guild_arcade.END, dict(end, Score=12), 7)
        entries = json.loads(self.send(guild_arcade.ENTER, None, 8)["body"])["LeaderBoards"]["10"]
        self.assertEqual(
            [(e["UserId"], e["Ranking"], e["Value"]) for e in entries], [(9400, 1, 33.25)]
        )
