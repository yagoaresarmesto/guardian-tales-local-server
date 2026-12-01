# SPDX-License-Identifier: Apache-2.0
"""Persist the six Co-op Expedition loadouts shared by the lobby and preset editor."""

import json

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.teams.presets import GEAR_FIELDS, validate_members

APPLY = "/coop-expedition/apply-slots"
ROLES = ("Healer", "Dealer", "Tanker")


def slots(db):
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='coop_expedition_slots_state'"
    ).fetchone():
        row = db.execute("SELECT value FROM coop_expedition_slots_state WHERE id=1").fetchone()
        if row:
            return json.loads(row[0])
    captured = preserved_read(db, "/preset/get-presets") or {}
    result = captured.get("CoopExpeditionSlots", {})
    if not isinstance(result, dict):
        raise ValueError("Invalid preserved Co-op Expedition slots")
    return result


def edits(payload, profile):
    if isinstance(payload, list):
        entries = [(r.get("Id", i) if isinstance(r, dict) else i, r) for i, r in enumerate(payload)]
    elif isinstance(payload, dict):
        entries = list(payload.items())
    else:
        raise ValueError("Invalid Co-op Expedition slot list")
    if not 1 <= len(entries) <= 6:
        raise ValueError("Co-op Expedition has six preset slots")
    result = {}
    for key, slot in entries:
        if str(key) not in ("0", "1", "2", "3", "4", "5") or not isinstance(slot, dict):
            raise ValueError("Invalid Co-op Expedition slot")
        ident = int(key)
        if (
            str(key) in result
            or type(slot.get("Id", ident)) is not int
            or slot.get("Id", ident) != ident
            or set(slot) - {"Id", *ROLES}
            or not any(role in slot for role in ROLES)
        ):
            raise ValueError("Invalid Co-op Expedition slot fields")
        updates = {role: slot[role] for role in ROLES if role in slot}
        for member in updates.values():
            if member is not None:
                if not isinstance(member, dict) or set(member) - {"Id", *GEAR_FIELDS}:
                    raise ValueError("Invalid Co-op Expedition hero loadout")
                validate_members(profile, [member])
        result[str(ident)] = updates
    return result


def handle(account, route, body, operation_id):
    if (
        route != APPLY
        or not isinstance(body, dict)
        or set(body) != {"slots"}
        or not operation_id
        or account.needs_prologue()
    ):
        raise ValueError("Co-op preset edits require slots and a signed-in hero roster")
    db = account.db
    with hero_transaction(db):
        current = slots(db)
        db.execute(
            "CREATE TABLE IF NOT EXISTS coop_expedition_slots_state (id INTEGER PRIMARY KEY, value TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS coop_preset_receipts(operation TEXT PRIMARY KEY, request TEXT NOT NULL)"
        )
        request = json.dumps(body, sort_keys=True, separators=(",", ":"))
        row = db.execute(
            "SELECT request FROM coop_preset_receipts WHERE operation=?", (operation_id,)
        ).fetchone()
        if row:
            if row[0] != request:
                raise ValueError("Co-op Expedition request identity already used")
        else:
            for key, changed in edits(body["slots"], account.profile()).items():
                slot = current.setdefault(key, dict.fromkeys(ROLES))
                slot.update(changed, Id=int(key))
            db.execute(
                "INSERT OR REPLACE INTO coop_expedition_slots_state VALUES(1,?)",
                (json.dumps(current),),
            )
            db.execute("INSERT INTO coop_preset_receipts VALUES(?,?)", (operation_id, request))
        return {"UserCoopExpedition": {"Slots": current}, "CoopExpeditionSlots": current}
