# SPDX-License-Identifier: Apache-2.0
"""Apply the native character appearance and voice settings to owned heroes."""

import json
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction, owned_character
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import MAX_REVISION, integer

GENDER = "/user/change-gender"
VOICE = "/user/change-voice"
SPRITE = "/user/change-sprite-rank"
ROUTES = (GENDER, VOICE, SPRITE)
PAIRED_ORIGINS = {1: 2, 2: 1, 52: 53, 53: 52}


@lru_cache(maxsize=1)
def appearance_catalog(raw):
    tables = source_tables(raw)
    heroes = {r["Id"]: r for r in json.loads(tables["heroes"][1]) if r.get("Playable")}
    by_rank = {(r["OriginId"], r["Rank"]): r for r in heroes.values()}
    return heroes, by_rank, json.loads(tables["constants"][1])["CharacterMaxRank"]


def voice(user, value):
    if not integer(value, maximum=2):
        raise ValueError("Choose a valid Knight voice")
    user["VoiceType"] = value


def update(account, user, route, body):
    if route == VOICE:
        voice(user, body["VoiceType"])
        return
    ident = body["CharacterId"]
    if not integer(ident, minimum=1):
        raise ValueError("Select an owned hero")
    hero = owned_character(user, ident)
    heroes, by_rank, threshold = appearance_catalog(
        account.references.read_bytes("static_data_get.bin")
    )
    form = heroes.get(hero["CharacterId"])
    if not form:
        raise ValueError("Unknown hero form")
    origin, rank = form["OriginId"], form["Rank"]
    if route == SPRITE:
        selected = body["SpriteRank"]
        if (
            form.get("CollaborationId")
            or form.get("SummonCategory") == "Normal"
            or rank < threshold
        ):
            raise ValueError("This hero cannot change rarity appearance")
        if not integer(selected, maximum=rank) or (origin, selected) not in by_rank:
            raise ValueError("Choose an unlocked form of this hero")
        hero["SpriteRank"] = selected
        return
    target = by_rank.get((PAIRED_ORIGINS.get(origin), rank))
    if not target:
        raise ValueError("This hero has no alternate gender form")
    if any(
        heroes.get(other["CharacterId"], {}).get("OriginId") == target["OriginId"]
        for other in user["Characters"]
    ):
        raise ValueError("The alternate hero is already present in the roster")
    if origin in (1, 2):
        voice(user, body["VoiceType"])
    elif type(body["VoiceType"]) is not int or body["VoiceType"] != -1:
        raise ValueError("Changing the martial artist leaves the Knight voice alone")
    hero["CharacterId"] = target["Id"]


def handle(account, route, body, operation_id):
    fields = {
        VOICE: {"VoiceType"},
        SPRITE: {"CharacterId", "SpriteRank"},
        GENDER: {"CharacterId", "VoiceType"},
    }
    if (
        not isinstance(body, dict)
        or set(body) != fields.get(route)
        or not operation_id
        or account.needs_prologue()
    ):
        raise ValueError("Invalid character appearance request")
    with hero_transaction(account.db):
        db = account.db
        db.execute(
            "CREATE TABLE IF NOT EXISTS appearance_changes(operation TEXT PRIMARY KEY, request TEXT NOT NULL)"
        )
        signature = json.dumps([route, body], sort_keys=True, separators=(",", ":"))
        row = db.execute(
            "SELECT request FROM appearance_changes WHERE operation=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        if row:
            if row[0] != signature:
                raise ValueError("Appearance request identity was reused")
        else:
            if not integer(user["Cas"], maximum=MAX_REVISION - 1):
                raise ValueError("Invalid save revision")
            update(account, user, route, body)
            user["Cas"] += 1
            save_profile(account, profile)
            db.execute("INSERT INTO appearance_changes VALUES(?,?)", (operation_id, signature))
        return {"User": {k: user[k] for k in ("Id", "Cas", "VoiceType", "Characters")}}
