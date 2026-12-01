# SPDX-License-Identifier: Apache-2.0
"""Read legacy party presets and the current resource for one native preset category."""

import json

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.modes.tetis.tetis_presets import group as character_group

LEGACY = "/party/get-presets"
TYPED = "/preset/get-presets-from-type"
ROUTES = (LEGACY, TYPED)


def read(account, route, body):
    if route == LEGACY:
        if body not in (None, {}):
            raise ValueError("Legacy party preset lookup accepts no parameters")
        # Legacy preset IDs belonged to a single list. The newer IDs encode a game mode.
        return {"UserPartyPreset": account.profile().get("UserPartyPreset", {"Presets": []})}
    if (
        not isinstance(body, dict)
        or set(body) != {"PresetType"}
        or type(body["PresetType"]) is not int
        or not 1 <= body["PresetType"] <= 19
    ):
        raise ValueError("Choose a supported preset type from 1 to 19")
    kind = body["PresetType"]
    if kind in (12, 17):
        return {"UserCharacterListPreset": character_group(account.db)}
    name = "UserMultiPartyPreset" if kind == 9 else "UserPartyPreset2"
    saved = preserved_read(account.db, "/preset/get-presets")
    if saved is None:
        table = "multi_party_preset_state" if kind == 9 else "party_preset_state"
        row = account.db.execute("SELECT value FROM " + table + " WHERE id=1").fetchone()
        saved = {name: json.loads(row[0])} if row else {}
    # A full Presets property replaces that native resource. Include its other
    # modes so a lookup cannot erase them from the already-loaded client.
    return {name: saved.get(name, {"Cas": 0, "Presets": []})}
