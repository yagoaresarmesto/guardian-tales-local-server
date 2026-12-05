# SPDX-License-Identifier: Apache-2.0
"""Save the Shop offer list from one Guardian Tales 3.57.0 TLS session."""

import argparse
import json
import os
import tempfile
from collections import OrderedDict
from contextlib import closing
from pathlib import Path

from guardian_tales.lobby_ui.lobby_shop import SALES_FILE, validate_offers

from . import shop_capture_tls
from .packet_reader import PacketError
from .shop_stream import ShopStream


def catalog_from(chunks):
    streams = OrderedDict()
    saw_data = saw_invalid_stream = saw_empty_shop = False
    for stream_id, from_client, data in chunks:
        saw_data = True
        if stream_id not in streams:
            if len(streams) >= 32:
                streams.popitem(last=False)
            streams[stream_id] = ShopStream()
        streams.move_to_end(stream_id)
        stream = streams[stream_id]
        if stream is None:
            continue
        try:
            rows = stream.feed(from_client, data)
        except PacketError:
            streams[stream_id] = None
            saw_invalid_stream = True
            continue
        if rows is None:
            continue
        if not rows:
            saw_empty_shop = True
            continue
        if len(validate_offers(rows)) != len(rows):
            raise ValueError("This response includes retired local Shop offers.")
        if not any(
            type(row.get("Currency")) is int and isinstance(row.get("Prices"), list) for row in rows
        ):
            raise ValueError("The Shop response contains no recognizable sale terms.")
        return rows
    if saw_empty_shop:
        raise ValueError("The Shop returned an empty offer list. No catalog was saved.")
    if not saw_data:
        raise ValueError(
            "No decoded game traffic. Check the interface, the initial TLS handshake, "
            "and the matching TLS session keys."
        )
    if saw_invalid_stream:
        raise ValueError(
            "No complete Shop exchange. Start recording before the 3.57.0 client connects "
            "and include both directions."
        )
    raise ValueError("No matching Shop response was recorded. Open Shop during the recording.")


def save_catalog(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, pending = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(rows, output, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            output.write("\n")
        # Publish only a complete catalog, even if another recorder finishes first.
        os.link(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--interface", help="network interface name or number from dumpcap -D")
    source.add_argument("--pcap", type=Path, help="existing pcap or pcapng including the handshake")
    parser.add_argument("--key-log", type=Path, help="TLS key log exported by a session endpoint")
    parser.add_argument("--seconds", type=int, default=120, help="live recording duration")
    parser.add_argument("--tshark", type=Path, help="path to the Wireshark tshark executable")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("local/client-data/reference") / SALES_FILE,
        help="new catalog file (defaults to the local game reference directory)",
    )
    args = parser.parse_args(argv)
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    if args.output.exists():
        parser.error(f"{args.output} already exists. Choose a new --output path.")
    if args.interface and args.key_log is None:
        parser.error("Live capture needs --key-log from the client or server for this session.")
    if args.interface:
        print(f"Waiting up to {args.seconds}s for the Shop on {args.interface} ...", flush=True)
    try:
        with closing(
            shop_capture_tls.chunks(
                pcap=args.pcap,
                interface=args.interface,
                key_log=args.key_log,
                seconds=args.seconds,
                tshark=args.tshark,
            )
        ) as chunks:
            rows = catalog_from(chunks)
        save_catalog(args.output, rows)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Shop capture: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Shop capture interrupted.\n")
    print(f"Saved {len(rows)} Shop offers to {args.output}")
