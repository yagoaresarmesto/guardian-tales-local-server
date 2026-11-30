# SPDX-License-Identifier: Apache-2.0
"""Serve Orbital Lift enemy levels, formations and armor settings."""

import json
from functools import lru_cache

from guardian_tales.modes.guild.punchking_static import atomic_write
from guardian_tales.modes.guild.raid_static import compress, decode, digest, record_bytes, records
from guardian_tales.runtime.state_lock import StateLock
from guardian_tales.settlement.village import integer

from .orbital import LAST_SELECTABLE_FLOOR
from .orbital_armor import TABLES as ARMOR_TABLES
from .orbital_armor import armor_updates

SELECTION = "orbital_enemy_level.json"
TABLE = "infinitytowerfloors"


class LevelChanged(ValueError):
    pass


def settings(references):
    path = references.directory / SELECTION
    if not path.exists():
        return {"level": None, "revision": 0, "boards": {}}
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Invalid Orbital Lift enemy level settings.")
    data = json.loads(path.read_bytes())
    if (
        not isinstance(data, dict)
        or not {"level", "revision"}
        <= data.keys()
        <= {"level", "revision", "boards", "colonyArmor"}
        or not isinstance(data.get("colonyArmor", False), bool)
        or not isinstance(data.get("boards", {}), dict)
        or not integer(data["revision"], minimum=1)
        or data["level"] is not None
        and not integer(data["level"], minimum=1)
    ):
        raise ValueError("Invalid Orbital Lift enemy level settings.")
    data.setdefault("boards", {})
    return data


def selection(references):
    data = settings(references)
    return data["level"], data["revision"]


def bootstrap_selection(references):
    data = settings(references)
    return (
        data["level"],
        json.dumps(data["boards"], sort_keys=True) if data["boards"] else "",
        data.get("colonyArmor"),
    ), data["revision"]


def prepare_selection(source, value, revision):
    return prepare(source, value[0], revision, value[1], value[2])


def floor_data(tables):
    if not {TABLE, "exps2", "__checksum__"} <= tables.keys():
        raise ValueError("The Orbital Lift floor and experience tables are required.")
    floors = json.loads(tables[TABLE][1])
    experience = json.loads(tables["exps2"][1])
    levels = experience.get("LevelExps") if isinstance(experience, dict) else None
    if (
        not isinstance(levels, list)
        or not isinstance(floors, list)
        or any(
            not isinstance(row, dict)
            or not integer(row.get("Floor"), maximum=LAST_SELECTABLE_FLOOR + 1, minimum=1)
            or not integer(row.get("StandardLevel"), maximum=len(levels) - 1)
            for row in floors
        )
    ):
        raise ValueError("Invalid Orbital Lift floor or enemy level.")
    if sorted(row["Floor"] for row in floors) != list(range(1, LAST_SELECTABLE_FLOOR + 2)):
        raise ValueError("The complete 3.57.0 Orbital Lift floor catalog is required.")
    # The native StandardLevel is zero-based. Use this mode's highest original
    # visible level, including its final record room, rather than the global cap.
    return floors, max(row["StandardLevel"] for row in floors) + 1


@lru_cache(maxsize=1)
def max_level(source):
    _, tables = records(decode(source))
    return floor_data(tables)[1]


def check_level(level, maximum):
    if level is not None and not integer(level, maximum=maximum, minimum=1):
        raise ValueError(f"Choose an enemy level from 1 to {maximum}.")


def state(references):
    maximum = max_level(references.read_bytes("static_data_get.bin"))
    data = settings(references)
    check_level(data["level"], maximum)
    return {
        "level": data["level"],
        "maxLevel": maximum,
        "revision": data["revision"],
        "colonyArmor": data.get("colonyArmor", False),
    }


@lru_cache(maxsize=2)
def prepare(source, level, revision, boards="", colony_armor=None):
    lines, tables = records(decode(source))
    floors, maximum = floor_data(tables)
    check_level(level, maximum)
    content = tables[TABLE][1]
    updates = {}
    if colony_armor:
        updates = armor_updates(tables, floors)
    elif colony_armor is False:
        # A client that cached the variants must reload all four parent tables.
        updates = {name: tables[name][1] for name in ARMOR_TABLES}
    if level is not None or boards:
        for row in floors:
            if level is not None and row["Floor"] <= LAST_SELECTABLE_FLOOR:
                row["StandardLevel"] = level - 1
        if boards:
            from .orbital_boards import apply_overrides

            apply_overrides(floors, json.loads(boards), tables, maximum)
        content = json.dumps(floors, ensure_ascii=False, separators=(",", ":"))
    updates[TABLE] = content
    checksum = digest(
        f"orbital-enemy-level-v1/{revision}/{tables['__checksum__'][1]}\n".encode()
        + content.encode()
        + (b"/colony-armor-on" if colony_armor else b"")
    )
    updates["__checksum__"] = checksum
    for name, value in updates.items():
        at, _, base_revision = tables[name]
        version = base_revision + revision
        if not integer(version, minimum=1):
            raise ValueError("Orbital Lift enemy level revision exceeds the native range.")
        lines[at : at + 4] = [
            f"{part}\n" for part in (name, value, version, digest(record_bytes(name, value)))
        ]
    return compress("".join(lines).encode()), checksum


def publish(references, source, data):
    data["revision"] += 1
    boards = json.dumps(data["boards"], sort_keys=True) if data["boards"] else ""
    prepare(source, data["level"], data["revision"], boards, data.get("colonyArmor"))
    atomic_write(
        references.directory / SELECTION, json.dumps(data, separators=(",", ":")).encode() + b"\n"
    )


def apply(references, body):
    if (
        not isinstance(body, dict)
        or set(body) not in ({"level", "revision"}, {"colonyArmor", "revision"})
        or not integer(body["revision"])
        or not isinstance(body.get("colonyArmor", False), bool)
    ):
        raise ValueError("Choose an enemy level or a valid armor growth setting.")
    with StateLock(references.directory, filename=".orbital_enemy_level.lock"):
        data = settings(references)
        if body["revision"] != data["revision"]:
            raise LevelChanged("Enemy settings changed. Reload before applying.")
        source = references.read_bytes("static_data_get.bin")
        if "level" in body:
            check_level(body["level"], max_level(source))
            changed = body["level"] != data["level"]
        else:
            changed = body["colonyArmor"] != data.get("colonyArmor", False)
        if changed:
            data.update(body)
            publish(references, source, data)
