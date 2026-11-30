# SPDX-License-Identifier: Apache-2.0
"""Local Co-op Expedition coin exchange protects live seasons and saved balances."""

import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from guardian_tales.modes.expedition.coop_coins import GOLD, ROUTE
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import Packet, PacketError, encode_packet
from guardian_tales.settlement.village import INT_MAX
from tests.account.test_snapshots import request, synthetic_snapshot


class CoopCoinsTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.session = BootstrapSession(GuestStore(self.db, folder))
        self.account = self.session.store.account
        starts = "2019-01-01T00:00:00+09"
        ended = "2020-01-01T00:00:00+09"
        open_shop = "2099-01-01T00:00:00+09"
        seasons = [
            (76001, starts, ended),
            (76002, starts, ended),
            (76002, starts, open_shop),
            (76003, starts, open_shop),
            (76004, None, None),
        ]
        tables = {
            "coopexpedition": {
                "Constants": {"SeasonCoinExchangeMagnification": 2000},
                "Seasons": [
                    {"SeasonId": i, "SeasonCoin": {"KakaoGlobal": coin}}
                    for i, (coin, _, _) in enumerate(seasons, 1)
                ],
            },
            "seasondate": {
                "EventPeriod": [
                    {
                        "Id": i,
                        "From": {"KakaoGlobal": start},
                        "To": {"KakaoGlobal": ended},
                        "RewardUntil": {"KakaoGlobal": stop, "KakaoKorea": ended},
                    }
                    for i, (_, start, stop) in enumerate(seasons, 1)
                ],
            },
        }
        source = []
        for key, value in tables.items():
            data = json.dumps(value)
            source.append(f"{key}\n{data}\n3\n{digest(data.encode())}\n")
        (folder / "static_data_get.bin").write_bytes(compress("".join(source).encode()))
        snapshot = synthetic_snapshot()
        self.profile = snapshot["profile"]
        for asset in self.profile["User"]["Assets"]:
            if asset["Id"] in (70029, 76001, 76002, 76003, 76004, 76005):
                asset.update(Amount=3, Spent=2)
        self.save()
        with self.db:
            self.db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)",
                ("0" * 64, "synthetic", json.dumps(snapshot["startup_reads"]), "{}"),
            )
        self.session.handle(
            request(
                "/auth/sign-in", {"AuthKind": 0, "AccessToken": "synthetic", "Reconnect": False}
            )
        )

    def save(self):
        with self.db:
            self.db.execute(
                "UPDATE local_account SET profile=? WHERE id=1", (json.dumps(self.profile),)
            )

    def test_no_body_exchange_is_atomic_and_retry_preserves_other_assets(self):
        packet = parse_packet(
            encode_packet(Packet(0, b"", body_type=0, api=ROUTE, sequence_id=2102))
        )
        reply = json.loads(self.session.handle(packet).body)
        expected = copy.deepcopy(self.profile)
        user = expected["User"]
        assets = {row["Id"]: row for row in user["Assets"]}
        user["Cas"] += 1
        assets[76001].update(Amount=0, Spent=5)
        assets[GOLD]["Amount"] += 6000
        self.assertEqual(self.account.profile(), expected)
        self.assertEqual(
            reply,
            {
                "User": {k: user[k] for k in ("Id", "Cas", "Assets")},
                "ExchangeItems": {"76001": 3},
                "AddedItems": [{"Id": 0, "ItemId": GOLD, "Amount": 6000}],
            },
        )
        changes = self.db.total_changes
        for retry in (packet, request(ROUTE, {}), request(ROUTE)):
            again = json.loads(self.session.handle(retry).body)
            self.assertEqual(again, dict(reply, ExchangeItems={}, AddedItems=[]))
        self.assertEqual(self.db.total_changes, changes)
        self.assertEqual(self.account.profile(), expected)

    def test_rejection_for_untrusted_amounts_and_gold_overflow_preserves_coins(self):
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.session.handle(request(ROUTE, {"Amount": 100}))
        self.assertEqual(list(self.db.iterdump()), before)
        asset = next(a for a in self.profile["User"]["Assets"] if a["Id"] == GOLD)
        asset["Amount"] = INT_MAX - 5999
        self.save()
        before = list(self.db.iterdump())
        with self.assertRaisesRegex(PacketError, "balance overflow"):
            self.session.handle(request(ROUTE))
        self.assertEqual(list(self.db.iterdump()), before)
        self.session.signed_in = False
        with self.assertRaises(PacketError):
            self.session.handle(request(ROUTE))
        self.assertEqual(list(self.db.iterdump()), before)
