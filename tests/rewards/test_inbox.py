# SPDX-License-Identifier: Apache-2.0
"""Exercise ordinary game mail through import, signed lobby reads and claims."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from guardian_tales.accounts.snapshots import import_snapshot
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards.inbox import ALL, LIST, OPEN
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import PacketError, parse_packet
from guardian_tales.runtime.protocol import encode_packet
from tests.account.test_snapshots import request, synthetic_snapshot


def letter(ident, **patch):
    row = dict(
        Id=ident,
        UserId=9400,
        SenderId=0,
        SenderName="Fixture",
        Title={},
        Message={},
        CreatedAt="2001-01-01T00:00:00Z",
        ExpireAt="2099-12-31T23:59:59Z",
        ShopItemId=0,
        Items=[dict(ItemId=70001, CharacterId=0, Amount=ident * 10, Level=0, EventId=None)],
    )
    return dict(row, **patch)


class GameMailTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.ref = root / "references"
        self.ref.mkdir()
        self.snapshot = synthetic_snapshot()
        origin = self.snapshot["profile"]["User"]["Characters"][0]["CharacterId"]
        rows = [
            letter(1),
            letter(2),
            letter(3, ExpireAt="2001-02-01T00:00:00Z"),
            letter(4, UserId=1),
            letter(5, IsAdInboxType=True),
            letter(6, Items=[dict(ItemId=0, CharacterId=999, Amount=1, Level=1, EventId=None)]),
            letter(7, Items=[dict(ItemId=0, CharacterId=origin, Amount=1, Level=0, EventId=None)]),
        ]
        self.snapshot["startup_reads"][LIST] = dict(body_type=1, value={"InboxItems": rows})
        source = root / "snapshot.json"
        source.write_text(json.dumps(self.snapshot))
        data = root / "imported"
        import_snapshot(source, data)
        self.db = sqlite3.connect(data / "server.sqlite3")
        self.addCleanup(self.db.close)
        tables = {
            "items": [
                dict(Id=70001, Type="goods", Name="gold"),
                dict(Id=70009, Type="goods", Name="herocrystal"),
            ],
            "heroes": [
                dict(Id=origin, OriginId=origin, SummonCategory="Normal"),
                dict(Id=999, OriginId=999, SummonCategory="Unique"),
            ],
            "constants": {"SummonDuplicatedNormalCharacter": 1},
            "exps2": {"LevelExps": [{"TotalExps": 37}]},
        }
        parts = []
        for key, value in tables.items():
            content = json.dumps(value)
            parts.append(f"{key}\n{content}\n1\n{digest(content.encode())}\n")
        (self.ref / "static_data_get.bin").write_bytes(compress("".join(parts).encode()))
        self.store = GuestStore(self.db, self.ref)
        self.session = BootstrapSession(self.store)
        self.call("/auth/sign-in", {"AuthKind": 0, "AccessToken": "test", "Reconnect": False}, 1)

    def call(self, route, body=None, seq=71):
        packet = request(route, body)
        packet["sequence_id"] = seq
        return read_json_body(parse_packet(encode_packet(self.session.handle(packet))))

    def test_list_is_readonly_paginated_and_never_lists_foreign_or_expired_mail(self):
        before = list(self.db.iterdump())
        self.assertEqual([r["Id"] for r in self.call(LIST)["InboxItems"]], [7, 6, 5, 2, 1])
        self.assertEqual(
            [r["Id"] for r in self.call(LIST, {"LastInboxItemId": 5})["InboxItems"]], [2, 1]
        )
        self.assertEqual(list(self.db.iterdump()), before)
        for i in [3, 4, 5, 5000]:
            with self.assertRaises(PacketError):
                self.call(OPEN, {"InboxItemId": i})
        self.assertEqual(list(self.db.iterdump()), before)

    def test_single_and_all_grant_rewards_once_on_reconnect_and_fresh_operations(self):
        before = self.store.account.profile()
        first = self.call(OPEN, {"InboxItemId": 1})
        self.assertEqual([(i["ItemId"], i["Amount"]) for i in first["AddedItems"]], [(70001, 10)])
        self.session = BootstrapSession(self.store)
        self.call("/auth/sign-in", {"AuthKind": 0, "AccessToken": "test", "Reconnect": True}, 1)
        self.assertEqual(self.call(OPEN, {"InboxItemId": 1}), first)
        self.assertEqual(self.call(OPEN, {"InboxItemId": 1}, 72)["AddedItems"], [])
        more = self.call(ALL, {}, 73)
        self.assertEqual(
            [(i["ItemId"], i["Amount"]) for i in more["AddedItems"]], [(70001, 20), (70009, 1)]
        )
        self.assertEqual(
            [(c["CharacterId"], c["Experience"]) for c in more["AddedCharacters"]], [(999, 37)]
        )
        self.assertEqual(self.call(ALL, {}, 73), more)
        self.assertEqual(self.call(ALL, {}, 74)["AddedItems"], [])
        self.assertEqual([r["Id"] for r in self.call(LIST)["InboxItems"]], [5])
        self.assertEqual(self.store.account.profile()["User"]["Cas"], before["User"]["Cas"] + 2)
        with self.assertRaises(PacketError):
            self.call(OPEN, {"InboxItemId": 2}, 71)

    def test_invalid_attachment_rolls_back_whole_batch(self):
        reads = self.snapshot["startup_reads"]
        reads[LIST]["value"]["InboxItems"].append(
            letter(9, Items=[dict(ItemId=0, CharacterId=0, Amount=1)])
        )
        with self.db:
            self.db.execute("UPDATE imported_account SET startup_reads=?", (json.dumps(reads),))
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.call(ALL, {})
        self.assertEqual(list(self.db.iterdump()), before)

    def test_new_guest_has_an_empty_inbox(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.store = GuestStore(db, self.ref)
        self.session = BootstrapSession(self.store)
        self.call("/auth/sign-in", {"AuthKind": 0, "AccessToken": "test", "Reconnect": False}, 1)
        self.assertEqual(self.call(LIST), {"InboxItems": []})
        self.store.account.complete_prologue(
            "test",
            dict(
                IsMale=True,
                VoiceType=1,
                Weapon1ItemId=9010010,
                Weapon2ItemId=9080010,
                BobLindaQuestGrade=0,
            ),
        )
        before = self.store.account.profile()
        self.assertEqual(self.call(ALL, {})["AddedItems"], [])
        self.assertEqual(self.store.account.profile(), before)
