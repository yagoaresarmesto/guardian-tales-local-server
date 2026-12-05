# SPDX-License-Identifier: Apache-2.0
"""Select one Meteor Excavation season on the local calendar."""

import json
import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from .guild_meteor import load_catalog
from .punchking_static import atomic_write, selection_lock
from .raid_static import compress, decode, digest, records, selected_static_seed, source_tables

FILENAME = "guild_meteor_selection.json"


class MeteorChanged(ValueError):
    """The editor needs to load a newer selection."""


@lru_cache(maxsize=2)
def source_seasons(path, stamp):
    table = source_tables(path.read_bytes()).get("guildmeteor")
    if table is None:
        raise ValueError("Meteor Excavation needs the matching client tables")
    return {row["Id"]: row["SeasonId"] for row in json.loads(table[1])["Seasons"]}


def selection(references):
    path = references.directory / FILENAME
    return references.json(FILENAME) if path.is_file() else None


def active(references, now):
    selected = selection(references)
    if selected and selected["season"] is not None:
        start = datetime.fromisoformat(selected["start"])
        if start <= now < start + timedelta(days=7):
            return selected["season"]
    return None


def state(references):
    path = references.directory / "static_data_get.bin"
    ids = source_seasons(path, path.stat().st_mtime_ns)
    dates = [
        {"id": sid, "date": date.date().isoformat()}
        for date, sid in reversed(load_catalog(references))
        if sid in ids
    ]
    current = selection(references) or {}
    return {
        "seasons": dates,
        "active": active(references, datetime.now(timezone.utc)),
        "revision": current.get("revision", 0),
    }


def apply(references, body):
    if (
        not isinstance(body, dict)
        or body.keys() != {"season", "revision"}
        or type(body["revision"]) is not int
        or (body["season"] is not None and type(body["season"]) is not int)
    ):
        raise ValueError("Choose a season using the current revision")
    with selection_lock(references):
        current = state(references)
        if current["revision"] != body["revision"]:
            raise MeteorChanged("Reload the Meteor calendar before saving again.")
        season = body["season"]
        if season is not None and season not in {row["id"] for row in current["seasons"]}:
            raise ValueError("This Meteor season is unavailable")
        start = datetime.now(timezone.utc).replace(microsecond=0)
        value = {
            "season": season,
            "start": start.isoformat(),
            "revision": max(int(time.time()), current["revision"] + 1),
        }
        atomic_write(references.directory / FILENAME, json.dumps(value).encode())


def prepare(source, selected, revision):
    lines, entries = records(decode(source))
    meteors = json.loads(entries["guildmeteor"][1])["Seasons"]
    calendar = json.loads(entries["seasondate"][1])
    ids = {row["Id"]: row["SeasonId"] for row in meteors}
    if selected["season"] is not None:
        start = datetime.fromisoformat(selected["start"])
        stop = start + timedelta(days=7)
        target = ids[selected["season"]]
        found = False
        for row in calendar["EventPeriod"]:
            if row["Id"] == target:
                row["From"]["KakaoGlobal"] = start.isoformat()
                row["To"]["KakaoGlobal"] = stop.isoformat()
                found = True
            elif row["Id"] in ids.values():
                # The client selects a single current Meteor period. Shift
                # conflicting Global windows only while a local one is selected.
                a, b = (row[key].get("KakaoGlobal") for key in ("From", "To"))
                if a and b and (calendar_time(a) < stop and calendar_time(b) >= start):
                    row["From"]["KakaoGlobal"] = "2000-01-01T00:00:00+00:00"
                    row["To"]["KakaoGlobal"] = "2000-01-08T00:00:00+00:00"
        if not found:
            raise ValueError("Missing selected Meteor calendar row")
    text = json.dumps(calendar, ensure_ascii=False, separators=(",", ":"))
    checksum = digest(
        b"local-meteor-calendar-v1\n" + entries["__checksum__"][1].encode() + text.encode()
    )
    revision = max(revision, entries["seasondate"][2] + 1, entries["__checksum__"][2] + 1)
    for name, content in (("seasondate", text), ("__checksum__", checksum)):
        at = entries[name][0]
        lines[at : at + 4] = [
            f"{name}\n",
            f"{content}\n",
            f"{revision}\n",
            f"{digest(content.encode())}\n",
        ]
    return compress("".join(lines).encode()), checksum


def calendar_time(stamp):
    value = datetime.fromisoformat(re.sub(r"(?<=[ T])(\d):", r"0\1:", stamp, count=1))
    return value if value.utcoffset() is not None else value.replace(tzinfo=timezone.utc)


def bootstrap_seed(references, filename, request, parent):
    def selected(refs):
        value = selection(refs)
        return value, value["revision"] if value else 0

    return selected_static_seed(references, filename, request, parent, selected, prepare)
