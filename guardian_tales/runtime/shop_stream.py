# SPDX-License-Identifier: Apache-2.0
"""Extract the main Shop sale list from one ordered application-level connection."""

import json
import struct

from .packet_reader import MAX_PACKET, PacketError, lz4_block
from .protocol import decode_frame, frame_length

SHOP_ROUTE = "/shop/get-sales-lobbyshop"
VERSION = b"3.57.0".ljust(16, b"\0")


class ShopStream:
    """Feed each TLS application data chunk in capture order, starting at login."""

    def __init__(self):
        self.buffers = {True: bytearray(), False: bytearray()}
        self.version_seen = False
        self.counters = {}
        self.pending = set()

    def feed(self, from_client: bool, data: bytes) -> list[dict] | None:
        buffer = self.buffers[from_client]
        result = None
        # A caller may deliver several complete frames at once. Bound internal
        # buffering independently of the size of that delivery.
        for offset in range(0, len(data), 65536):
            buffer.extend(data[offset : offset + 65536])
            if from_client and not self.version_seen:
                prefix = buffer[: len(VERSION)]
                if not VERSION.startswith(prefix):
                    raise PacketError("Missing Guardian Tales 3.57.0 connection handshake")
                if len(prefix) == len(VERSION):
                    self.version_seen = True
                    del buffer[: len(VERSION)]
            if not from_client and not self.counters and len(buffer) >= 4:
                seed = struct.unpack_from("<I", buffer)[0]
                self.counters = {True: seed, False: seed}
                del buffer[:4]

            if self.version_seen and self.counters:
                for direction in (True, False):
                    for rows in self._frames(direction):
                        if rows:
                            return rows
                        result = rows
            elif len(buffer) > MAX_PACKET + 8:
                raise PacketError("Incomplete Guardian Tales connection handshake")
        return result

    def _frames(self, from_client):
        buffer = self.buffers[from_client]
        while len(buffer) >= 8:
            counter = self.counters[from_client]
            size = frame_length(buffer[:8], counter, limit=MAX_PACKET + 8)
            if len(buffer) < size:
                break
            packet = decode_frame(buffer[:size], counter)
            del buffer[:size]
            self.counters[from_client] = (counter + (1 if from_client else -1)) & 0xFFFFFFFF

            sequence = packet["sequence_id"]
            if from_client and packet["packet_type"] == 0:
                if packet["api"] == SHOP_ROUTE:
                    self.pending.add(sequence)
                    if len(self.pending) > 1024:
                        raise PacketError("Too many unanswered Shop requests")
                else:
                    self.pending.discard(sequence)
            elif not from_client and packet["packet_type"] == 1 and sequence in self.pending:
                self.pending.remove(sequence)
                if packet["result_type"] == 0 and not packet["api"]:
                    yield self._sale_rows(packet)

    @staticmethod
    def _sale_rows(packet):
        body = bytes.fromhex(packet["body_hex"])
        if packet["body_type"] != 2 or len(body) < 5:
            raise PacketError("Expected a compressed Shop response")
        expected = struct.unpack_from("<I", body, len(body) - 4)[0]
        raw = lz4_block(body[:-4], expected)
        try:
            rows = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, RecursionError) as error:
            raise PacketError("Invalid Shop response JSON") from error
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise PacketError("Expected the Shop response to contain an array of offers")
        return rows
