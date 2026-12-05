# SPDX-License-Identifier: Apache-2.0
"""Lobby catalogs and read responses for the local single-player server."""

import json
from datetime import datetime, timedelta, timezone

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.content.reference import TEMPLATES, compressed_empty_list
from guardian_tales.modes.guild.raid_static import compress
from guardian_tales.runtime.protocol import Packet
from guardian_tales.summons.summon_selection import load_selection_catalog
from guardian_tales.summons.weapon_selection import (
    load_selection_catalog as load_weapon_selection_catalog,
)
from guardian_tales.summons.weapon_selection import selection_checksum

from .shop_currency import wire_offer

ROOT = TEMPLATES
READ_RESPONSES = json.loads((ROOT / "empty_lobby.json").read_text())
LOBBY_ROUTES = tuple(READ_RESPONSES)


def village_shop(db, body, now):
    if body not in (None, {}):
        raise ValueError("Village shop entry accepts no parameters")
    entry = preserved_read(db, "/lobby-village/enter") if db is not None else None
    if entry is None:
        entry = READ_RESPONSES["/lobby-village/enter"]["value"]
    saved = entry.get("UserLobbyVillage")
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved village state")
    village = saved.copy()
    captured_shop = preserved_read(db, "/lobby-village/enter-shop") if db is not None else None
    offers = (captured_shop or entry).get("LobbyVillageShopItems", [])
    if not isinstance(offers, list) or any(not isinstance(row, dict) for row in offers):
        raise ValueError("Invalid saved village shop offers")
    withdrawn_ids = range(2_001_000_001, 2_001_000_005)
    offers = [row for row in offers if row.get("Id") not in withdrawn_ids]
    if village.get("SaleProductIds") == list(withdrawn_ids):
        # A previous version saved its four generated slots over the imported rotation.
        original = db.execute("SELECT startup_reads FROM imported_account WHERE id=1").fetchone()
        original_village = json.loads(original[0])["/lobby-village/enter"]["value"][
            "UserLobbyVillage"
        ]
        captured_village = (captured_shop or {}).get("UserLobbyVillage") or {}
        if not isinstance(captured_village, dict) or captured_village.get(
            "UserId", saved.get("UserId")
        ) != saved.get("UserId"):
            raise ValueError("The captured shop belongs to a different village")
        for field, default in (
            ("SaleProductIds", []),
            ("PurchasedShopItemCount", {}),
            ("NextShopRefreshTime", None),
        ):
            village[field] = captured_village.get(field, original_village.get(field, default))
        if village["SaleProductIds"] == list(withdrawn_ids) or not village["SaleProductIds"]:
            village.update(SaleProductIds=[], PurchasedShopItemCount={})
    refresh = village.get("NextShopRefreshTime")
    deadline = datetime.fromisoformat(refresh) if isinstance(refresh, str) else None
    if deadline is None or deadline.utcoffset() is None or deadline <= now:
        # The popup automatically requests entry again when its countdown expires.
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        village["NextShopRefreshTime"] = midnight.isoformat()
        if offers:
            village["PurchasedShopItemCount"] = {}
    return {
        "LobbyVillageShopItems": [wire_offer(row) for row in offers],
        "UserLobbyVillage": village,
    }


def respond(request, references=None, db=None, request_body=None):
    template = READ_RESPONSES[request["api"]]
    value = template["value"]
    if request["api"] == "/lobby-village/enter-shop":
        value = village_shop(db, request_body, datetime.now(timezone.utc))
    if request["api"] == "/preset/get-presets" and db is not None:
        from guardian_tales.modes.expedition import coop_presets
        from guardian_tales.modes.tetis.tetis_presets import group

        value = dict(
            value, UserCharacterListPreset=group(db), CoopExpeditionSlots=coop_presets.slots(db)
        )
        party = db.execute("SELECT value FROM party_preset_state WHERE id=1").fetchone()
        if party:
            value["UserPartyPreset2"] = json.loads(party[0])
    if request["api"] == "/content-book/recommend" and db is not None:
        from guardian_tales.modes.tetis.tetis_progress import load_catalog, stored_progress
        from guardian_tales.modes.tetis.tetis_sweep import counter

        progress = stored_progress(db)
        if progress and references is not None:
            catalog = load_catalog(references)
            value = dict(
                value,
                RogueChessFloor=progress["floors"].get(str(catalog.current), 0),
                RogueChessSweepCount=counter(progress, catalog)["PlayCount"],
            )
    if request["api"] in ("/summon/enter", "/summon/on-event"):
        catalog = load_selection_catalog(references)
        weapons = load_weapon_selection_catalog(references)
        if catalog is not None:
            value = dict(value, Checksum=catalog[1])
            if request["api"] == "/summon/on-event":
                value["SelectableCharacter"] = catalog[0]
        if weapons is not None:
            value = dict(value, Checksum=selection_checksum(catalog[0] if catalog else [], weapons))
            if request["api"] == "/summon/on-event":
                value["SelectableWeapon"] = weapons
    if template["body_type"] == 2:
        assert template["value"] == []
        offers = []
        if request["api"] == "/shop/get-sales-lobbyshop":
            from .lobby_shop import client_offers

            offers = client_offers(references)
        body = (
            compress(json.dumps(offers, separators=(",", ":")).encode())
            if offers
            else compressed_empty_list()
        )
    else:
        body = json.dumps(value, separators=(",", ":")).encode()
    return Packet(
        packet_type=1,
        body_type=template["body_type"],
        sequence_id=request["sequence_id"],
        body=body,
    )
