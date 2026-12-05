# SPDX-License-Identifier: Apache-2.0
"""Verify Shop-only extraction from a synthetic game session."""

import json
import os
import shutil
import ssl
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from guardian_tales.modes.guild.raid_static import compress
from guardian_tales.runtime.client_cert import openssl_path
from guardian_tales.runtime.protocol import Packet, encode_wire
from guardian_tales.runtime.shop_capture import catalog_from
from guardian_tales.runtime.shop_stream import ShopStream

ROUTE = "/shop/get-sales-lobbyshop"
VERSION = b"3.57.0".ljust(16, b"\0")
SEED = 1
# Test-only IDs and values are kept outside the production catalog.
ROWS = [
    {
        "Id": 81,
        "Category": "Resource",
        "GroupId": 2,
        "SortNum": {"Default": 8},
        "ItemId": 70001,
        "Amount": 7,
        "Currency": 4,
        "Prices": [9],
        "PurchasableLimitCount": {"Default": -1},
        "PurchasablePeriod": 0,
        "Level": 0,
    }
]


def shop_session():
    unrelated = Packet(0, body_type=1, api="/shop/enter", sequence_id=18, body=b"{}")
    shop = Packet(0, body_type=1, api=ROUTE, sequence_id=19, body=b"{}")
    ignore = Packet(1, body_type=1, sequence_id=18, body=b'{"unrelated":"MUST_NOT_BE_EXPORTED"}')
    result = Packet(1, body_type=2, sequence_id=19, body=compress(json.dumps(ROWS).encode()))
    return [
        (True, VERSION),
        (False, struct.pack("<I", SEED)),
        (True, encode_wire(unrelated, SEED) + encode_wire(shop, SEED + 1)),
        (False, encode_wire(ignore, SEED) + encode_wire(result, SEED - 1)),
    ]


def wireshark_tool(name):
    executable = shutil.which(name)
    if not executable:
        bundled = (
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Wireshark" / (name + ".exe")
        )
        if bundled.is_file():
            return str(bundled)
    return executable


def encrypted_fixture(root, text2pcap, openssl):
    """Write TLS application data to a pcapng without opening a network socket."""
    cert = root / "test-cert.pem"
    key = root / "test-key.pem"
    keylog = root / "test-keys.log"
    capture = root / "test.pcapng"
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-subj",
            "/CN=localhost",
            "-days",
            "1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.load_verify_locations(cafile=cert)
    client.keylog_filename = str(keylog)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    client_in, client_out, server_in, server_out = (ssl.MemoryBIO() for _ in range(4))
    client_conn = client.wrap_bio(client_in, client_out, server_hostname="localhost")
    server_conn = server.wrap_bio(server_in, server_out, server_side=True)
    hexdump = []

    def transfer(outgoing, incoming, direction):
        data = outgoing.read()
        if data:
            incoming.write(data)
            lines = [f"{i:04x} {data[i:i+16].hex(' ')}" for i in range(0, len(data), 16)]
            hexdump.append(direction + " " + "\n".join(lines))

    for _ in range(10):
        for connection in (client_conn, server_conn):
            try:
                connection.do_handshake()
            except ssl.SSLWantReadError:
                pass
        transfer(client_out, server_in, "I")
        transfer(server_out, client_in, "O")
        if client_conn.version() and server_conn.version():
            break
    else:
        raise AssertionError("Synthetic TLS handshake did not finish")
    for from_client, chunk in shop_session():
        connection = client_conn if from_client else server_conn
        # Two TLS records in one TCP segment. Each record is only part of the game data.
        connection.write(chunk[:2])
        connection.write(chunk[2:])
        if from_client:
            transfer(client_out, server_in, "I")
        else:
            transfer(server_out, client_in, "O")
    subprocess.run(
        [text2pcap, "-q", "-D", "-T", "49152,10100", "-", str(capture)],
        input="\n\n".join(hexdump) + "\n\n",
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    return capture, keylog


class ShopCaptureTests(unittest.TestCase):
    def test_fragmented_headers_and_interleaved_requests(self):
        stream = ShopStream()
        found = []
        for client, data in shop_session():
            for byte in data:
                value = stream.feed(client, bytes([byte]))
                if value is not None:
                    found.append(value)
        self.assertEqual(found, [ROWS])

    def test_shop_response_must_match_a_request_on_the_same_connection(self):
        other = Packet(0, body_type=1, api="/shop/enter", sequence_id=19, body=b"{}")
        response = Packet(1, body_type=2, sequence_id=19, body=compress(json.dumps(ROWS).encode()))
        chunks = [
            (stream, client, data) for stream in (1, 2) for client, data in shop_session()[:2]
        ]
        chunks.extend(
            [
                (1, True, shop_session()[2][1]),
                (2, True, encode_wire(other, SEED)),
                (2, False, encode_wire(response, SEED)),
            ]
        )
        with self.assertRaises(ValueError):
            catalog_from(chunks)
        chunks.append((1, False, shop_session()[-1][1]))
        self.assertEqual(catalog_from(chunks), ROWS)

    def test_empty_response_does_not_hide_valid_list_in_same_chunk(self):
        first = Packet(0, body_type=1, api=ROUTE, sequence_id=3, body=b"{}")
        next_request = Packet(0, body_type=1, api=ROUTE, sequence_id=4, body=b"{}")
        empty = Packet(1, body_type=2, sequence_id=3, body=compress(b"[]"))
        full = Packet(1, body_type=2, sequence_id=4, body=compress(json.dumps(ROWS).encode()))
        session = shop_session()[:2] + [
            (True, encode_wire(first, SEED) + encode_wire(next_request, SEED + 1)),
            (False, encode_wire(empty, SEED) + encode_wire(full, SEED - 1)),
        ]
        self.assertEqual(catalog_from((1, direction, data) for direction, data in session), ROWS)

    def test_cli_with_encrypted_capture(self):
        text2pcap = wireshark_tool("text2pcap")
        if not (text2pcap and wireshark_tool("tshark")):
            self.skipTest("TShark and text2pcap are needed for encrypted capture verification")
        try:
            openssl = openssl_path()
        except ValueError as exc:
            self.skipTest(str(exc))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            capture, keylog = encrypted_fixture(root, text2pcap, openssl)
            output = root / "shop.json"
            command = [
                sys.executable,
                "-m",
                "guardian_tales",
                "shop-capture",
                "--pcap",
                str(capture),
                "--output",
                str(output),
            ]

            def run(args):
                return subprocess.run(args, capture_output=True, text=True, timeout=30)

            self.assertNotEqual(run(command).returncode, 0)
            self.assertFalse(output.exists())
            editcap = wireshark_tool("editcap")
            if editcap:
                embedded = root / "embedded.pcapng"
                subprocess.run(
                    [
                        editcap,
                        "--inject-secrets",
                        "tls," + str(keylog),
                        str(capture),
                        str(embedded),
                    ],
                    capture_output=True,
                    check=True,
                    timeout=30,
                )
                embedded_output = root / "embedded.json"
                result = run(
                    command[:-4] + ["--pcap", str(embedded), "--output", str(embedded_output)]
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(embedded_output.read_text(encoding="utf-8")), ROWS)
            command += ["--key-log", str(keylog)]
            result = run(command)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), ROWS)
            self.assertNotIn("MUST_NOT_BE_EXPORTED", result.stdout + result.stderr)
            output.write_text("existing catalog", encoding="utf-8")
            self.assertNotEqual(run(command).returncode, 0)
            self.assertEqual(output.read_text(encoding="utf-8"), "existing catalog")
