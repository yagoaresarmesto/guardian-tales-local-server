# SPDX-License-Identifier: Apache-2.0
"""Viewed story scenes in the current Co-op Expedition."""

import json

from guardian_tales.modes.guild.raid_static import source_tables

MARK = "/coop-expedition/mark-narrative"


def viewed(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='coop_expedition_narratives'"
    ).fetchone():
        return []
    return [row[0] for row in db.execute("SELECT id FROM coop_expedition_narratives ORDER BY id")]


def mark(account, body):
    if not isinstance(body, dict) or set(body) != {"NarrativeSpecId"}:
        raise ValueError("Co-op Expedition requires one NarrativeSpecId")
    ident = body["NarrativeSpecId"]
    if type(ident) is not int or ident <= 0:
        raise ValueError("Invalid Co-op Expedition narrative ID")
    tables = source_tables(account.references.read_bytes("static_data_get.bin"))
    try:
        specs = json.loads(tables["coopexpedition"][1])["Narratives"]
        known = {spec["Id"] for spec in specs}
    except (KeyError, TypeError) as error:
        raise ValueError("Missing Co-op Expedition narrative catalog") from error
    if ident not in known:
        raise ValueError("Unknown Co-op Expedition narrative")
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS coop_expedition_narratives (id INTEGER PRIMARY KEY)")
        db.execute(
            "INSERT INTO coop_expedition_narratives(id) VALUES(?) ON CONFLICT(id) DO NOTHING",
            (ident,),
        )
        return viewed(db)
