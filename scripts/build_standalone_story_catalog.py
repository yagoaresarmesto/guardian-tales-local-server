# SPDX-License-Identifier: Apache-2.0
"""Index standalone story handles and exits from externally decoded KONG tilemaps."""

import argparse
import json
import re
import struct
from pathlib import Path

from guardian_tales.campaigns.story_data import parse
from guardian_tales.campaigns.story_handles import CATEGORIES, STANDALONE_CATALOG

HANDLE_KINDS = tuple(int(value) for value in CATEGORIES.values())
HANDLE_HEADER = re.compile(rb"\x0a\0\0\0\x01[\x01-\xff]\0\0\0\0")
TILE_PROP = re.compile(rb"\x11Tilemaps\.TileProp")


def read_string(data, offset, limit):
    length = 0
    for shift in range(0, 35, 7):
        byte = data[offset]
        offset += 1
        length |= (byte & 127) << shift
        if byte < 128:
            end = offset + length
            if end <= limit <= len(data):
                return data[offset:end].decode("utf-8"), end
            break
    raise ValueError("Invalid tilemap string")


def handle_names(data):
    # KONG maps carry an ordered indexed dictionary. Slot zero is reserved.
    matches = list(HANDLE_HEADER.finditer(data))
    if len(matches) != 1:
        raise ValueError("Expected one KONG tilemap handle table")
    offset = matches[0].start() + 4
    handles = {}
    for expected in HANDLE_KINDS:
        kind, count = struct.unpack_from("<BI", data, offset)
        if kind != expected or not 1 <= count <= 255:
            raise ValueError("Invalid KONG tilemap handle category")
        offset += 5
        names = {}
        for index in range(count):
            name, offset = read_string(data, offset, len(data))
            if index and name:
                if name in names:
                    raise ValueError("Duplicate KONG tilemap handle")
                names[name] = index
        handles[str(kind)] = names
    return handles


def tilemap_index(data):
    if not data.startswith(b"KONG"):
        raise ValueError("Expected a decoded KONG tilemap")
    handles = handle_names(data)
    exit_names = {index: name for name, index in handles["7"].items()}
    exits, inner_exits = {}, {}
    for match in TILE_PROP.finditer(data):
        offset = match.end()
        size, version, index = struct.unpack_from("<III", data, offset)
        if version not in (2, 3, 5) or not index:
            continue
        value, _ = read_string(data, offset + 12, offset + 4 + size)
        if not value:
            continue
        interaction = json.loads(value).get("Interactable")
        if not isinstance(interaction, dict):
            continue
        move = interaction.get("MoveStage") or {}
        target = move.get("OpenStageName")
        name = exit_names.get(index)
        if interaction.get("ClearExit") is True and name:
            exits[name] = target or None
        elif move.get("OpenWaypoint") and name and not target:
            inner_exits[name] = True
    return {
        "handles": handles,
        "events": {"exits": exits, "inner_exits": inner_exits},
    }


def build_catalog(reference_dir, tilemap_dir):
    _, stages, _ = parse(
        (reference_dir / "static_data_get.bin").read_bytes(), include_standalone=True
    )
    names = {stage["tilemap"] for stage in stages.values() if stage.get("standalone")}
    if not names:
        raise ValueError("No standalone stories in the matching static client tables")
    rows = {}
    for name in sorted(names):
        if not re.fullmatch(r"[a-zA-Z0-9_]+", name):
            raise ValueError("Invalid standalone tilemap basename")
        try:
            rows[name] = tilemap_index((tilemap_dir / (name + ".bytes")).read_bytes())
        except (ValueError, IndexError, struct.error) as error:
            raise ValueError(f"{name}: {error}") from error
    return {"tilemaps": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-dir", type=Path, required=True)
    parser.add_argument("--tilemap-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        output = build_catalog(args.reference_dir, args.tilemap_dir)
        path = args.reference_dir / STANDALONE_CATALOG
        with path.open("x", encoding="utf-8") as file:
            json.dump(output, file, separators=(",", ":"), ensure_ascii=False)
            file.write("\n")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Indexed {len(output['tilemaps'])} standalone tilemaps in {path}")


if __name__ == "__main__":
    main()
