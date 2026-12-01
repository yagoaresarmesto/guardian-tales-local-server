# SPDX-License-Identifier: Apache-2.0
"""Local Kama-ZONE challenge/map and battle entry, separate from account progress."""

import copy
import hashlib
import json
import math
import random
import secrets
from functools import lru_cache
from threading import Lock

from guardian_tales.modes.guild.punchking_static import atomic_write
from guardian_tales.settlement.village import integer
from guardian_tales.teams.presets import GEAR_FIELDS, owned_party_preset, validate_members

from . import (
    kamazone,
    kamazone_aids,
    kamazone_battle,
    kamazone_event_effects,
    kamazone_events,
    kamazone_loot,
    kamazone_shelter,
    kamazone_shop,
)

CHALLENGE = "/kamazonland/challenge"
SELECT = "/kamazonland/select-characters"
START = "/kamazonland/start-stage"
BATTLE = "/kamazonland/start-battle"
CONCLUDE = "/kamazonland/conclude"
INFINITY = "/kamazonland/infinitize"
PRESET = "/kamazonland/apply-preset"
SET_PRESET = "/kamazonland/apply-set-preset"
ROUTES = (
    CHALLENGE,
    SELECT,
    START,
    BATTLE,
    CONCLUDE,
    INFINITY,
    PRESET,
    SET_PRESET,
    kamazone_aids.PICK,
    *kamazone_battle.ROUTES,
    *kamazone_events.ROUTES,
    *kamazone_shop.ROUTES,
    kamazone_shelter.TAKE,
)
STATE = "kamazone_run.json"
_run_lock = Lock()
HP_SCALE = 10000
COMBAT = ("Normal", "Elite", "Boss")
NODE_TYPES = ("Starting", *COMBAT, "Shelter", "Shop", "Special")
ENTRY_TYPES = (*COMBAT, "Shelter", "Shop", "Special")
PROBABILITIES = ("Normal", "Elite", "Shelter", "Shop", "Special")


def valid_positions(value):
    return (
        isinstance(value, list)
        and len(value) == 4
        and all(integer(i, maximum=24) for i in value)
        and len(set(value)) == 4
    )


def valid_formation(value):
    return (
        isinstance(value, dict)
        and set(value) == {"Id", "Positions"}
        and integer(value["Id"])
        and valid_positions(value["Positions"])
    )


@lru_cache(maxsize=2)
def catalog(source, season_id, floor=1):
    if not kamazone.playable_season(source, season_id):
        raise ValueError("Kama-ZONE challenge requires a preserved Global season")
    mode = kamazone.mode_data(source, season_id)
    season = kamazone.one(mode["Seasons"], "Id", season_id)
    maximum = season.get("MaxDifficulty")
    if not integer(maximum, maximum=32, minimum=1):
        raise ValueError("Invalid Kama-ZONE season difficulty range")
    layouts = season.get("Floors", [1])
    if not isinstance(layouts, list) or not layouts or not integer(floor, minimum=1):
        raise ValueError("Missing seasonal Kama-ZONE floor layout")
    # The last authored layout repeats for infinity. The native client computes
    # enemy levels via GetInfiniteLevel and uses floor 8 for reward lookups.
    last_regular = max(row["Floor"] for row in mode["Difficulty"])
    if floor > last_regular and len(layouts) <= last_regular:
        raise ValueError("This season has no infinity floor layout")
    regular = min(floor, last_regular)
    tiers = {}
    for difficulty in range(1, maximum + 1):
        rows = [
            r
            for r in mode.get("Difficulty", [])
            if isinstance(r, dict)
            and r.get("Difficulty") == difficulty
            and r.get("Floor") == regular
        ]
        if len(rows) != 1 or any(
            not integer(rows[0].get(k), minimum=1)
            for k in ("NormalLevel", "EliteLevel", "BossLevel")
        ):
            raise ValueError("Missing or ambiguous Kama-ZONE difficulty/floor definitions")
        tiers[difficulty] = rows[0]
    floors = [
        r
        for r in mode.get("FloorPresets", [])
        if isinstance(r, dict) and r.get("FloorId") == layouts[min(floor, len(layouts)) - 1]
    ]
    if not 2 <= len(floors) <= 128 or any(
        not integer(r.get("Id"), minimum=1) or not integer(r.get("Step")) for r in floors
    ):
        raise ValueError("Invalid opening Kama-ZONE floor graph")
    nodes = {r["Id"]: r for r in floors}
    roots = [r["Id"] for r in floors if r["Step"] == 0]
    if len(nodes) != len(floors) or len(roots) != 1:
        raise ValueError("Kama-ZONE floor requires one starting node and unique IDs")
    for row in floors:
        next_ids = row.get("NextNodeIds")
        if next_ids is not None and (
            not isinstance(next_ids, list)
            or not next_ids
            or len(set(next_ids)) != len(next_ids)
            or any(
                not integer(i, minimum=1) or i not in nodes or nodes[i]["Step"] != row["Step"] + 1
                for i in next_ids
            )
        ):
            raise ValueError("Invalid Kama-ZONE floor connections")
        if row["Id"] != roots[0] and next_ids:
            weights = [row.get(k + "Prob") for k in PROBABILITIES]
            if (
                any(type(w) not in (int, float) or not math.isfinite(w) or w < 0 for w in weights)
                or sum(weights) <= 0
            ):
                raise ValueError("Invalid Kama-ZONE node probabilities")
    monsters = mode.get("Monsters")
    presets = mode.get("BattlePresets")
    if not isinstance(monsters, list) or not isinstance(presets, list):
        raise ValueError("Kama-ZONE battle definitions are missing")
    monsters = [
        r
        for r in monsters
        if isinstance(r, dict)
        and r.get("Hidden") is False
        and integer(r.get("Id"), minimum=1)
        and integer(r.get("MonsterId"), minimum=1)
    ]
    groups = {kind: {} for kind in COMBAT}
    for row in presets:
        if (
            not isinstance(row, dict)
            or row.get("Hidden") is not False
            or row.get("Difficulty") not in groups
        ):
            continue
        if not integer(row.get("GroupId"), minimum=1) or not integer(
            row.get("Position"), maximum=24
        ):
            raise ValueError("Invalid Kama-ZONE battle preset identity/position")
        explicit, classes = row.get("Monster"), row.get("Class")
        candidates = (
            [r["Id"] for r in monsters if r["Id"] == explicit]
            if explicit is not None
            else [
                r["Id"] for r in monsters if isinstance(classes, list) and r.get("Class") in classes
            ]
        )
        groups[row["Difficulty"]].setdefault(row["GroupId"], []).append(
            (row["Position"], candidates)
        )
    for kind, by_id in groups.items():
        groups[kind] = {
            ident: rows
            for ident, rows in by_id.items()
            if rows and len({r[0] for r in rows}) == len(rows) and all(r[1] for r in rows)
        }
        if not groups[kind]:
            raise ValueError("No usable preserved Kama-ZONE " + kind + " battle preset")
    next_tiers = {
        row["Difficulty"]
        for row in mode["Difficulty"]
        if floor < len(layouts) and row.get("Floor") == floor + 1
    }
    return dict(
        tiers=tiers,
        nodes=nodes,
        starting=roots[0],
        groups=groups,
        next_tiers=next_tiers,
        infinity_floor=last_regular if len(layouts) > last_regular else None,
        loot=kamazone_loot.pools(mode, season, COMBAT),
    )


@lru_cache(maxsize=4)
def floor_nodes(source, season_id, seed, floor=1):
    data = catalog(source, season_id, floor)
    rng = random.Random(seed if floor == 1 else f"kamazone-floor:{seed}:{floor}")
    kinds = {}
    for ident, row in sorted(data["nodes"].items()):
        kinds[ident] = (
            "Starting"
            if ident == data["starting"]
            else (
                "Boss"
                if not row.get("NextNodeIds")
                else rng.choices(PROBABILITIES, [row[k + "Prob"] for k in PROBABILITIES])[0]
            )
        )
    # Keep a reachable opening battle for this local entry milestone, choosing
    # only a type with nonzero probability in the original floor definition.
    opening = data["nodes"][data["starting"]].get("NextNodeIds") or []
    if not any(kinds[i] in COMBAT for i in opening):
        first = next((i for i in opening if data["nodes"][i].get("NormalProb", 0) > 0), None)
        if first is None:
            raise ValueError("Opening Kama-ZONE floor has no reachable normal battle")
        kinds[first] = "Normal"
    result = []
    for ident, row in sorted(data["nodes"].items()):
        kind = kinds[ident]
        enemies = []
        if kind in COMBAT:
            groups = data["groups"][kind]
            group = groups[rng.choice(sorted(groups))]
            enemies = [
                dict(Id=rng.choice(ids), Position=position, OptionId=None, Hp=HP_SCALE)
                for position, ids in group
            ]
        result.append(
            dict(
                Id=ident,
                Step=row["Step"],
                Type=kind,
                State=0,
                BattleMonsters=enemies,
                LootArtifacts=[],
                LootCurses=[],
                ShopArtifacts={},
                ShopCurses={},
                ShopEffectArtifacts={},
                SpecialEventChoices={},
                ChoiceEffectResults=[],
            )
        )
    return result


def run_file(source, season_id):
    return (
        f"kamazone_old_run_{season_id}.json" if season_id in kamazone.old_seasons(source) else STATE
    )


def load(references, filename=STATE):
    path = references.directory / filename
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 32768:
        raise ValueError("Invalid local Kama-ZONE run file")
    value = kamazone_events.upgrade(
        kamazone_shelter.upgrade(kamazone_battle.upgrade(references.json(filename)))
    )
    # Existing v1 files predate the distinction between opening the encounter
    # panel and loading combat. Reading them must not rewrite their contents.
    if isinstance(value, dict) and "battle_started" not in value:
        value = dict(value, battle_started=False)
    if isinstance(value, dict):
        value.setdefault("floor", 1)
        value.setdefault("keeping_artifact_id", None)
        value.setdefault("opening_aids", {})
        value.setdefault("infinite", False)
        value.setdefault("clear_records", {})
        value.setdefault("season_points", 0)
        value.setdefault("preset_members", [])
    if isinstance(value, dict) and "shops" not in value:
        value = dict(value, shops={})
    if (
        not isinstance(value, dict)
        or set(value)
        != {
            "version",
            "source_sha256",
            "season_id",
            "user_id",
            "difficulty",
            "floor",
            "seed",
            "active",
            "stage_started",
            "battle_started",
            "current_node_id",
            "characters",
            "formation",
            "states",
            "keeping_artifact_id",
            "opening_aids",
            "infinite",
            "clear_records",
            "season_points",
            "preset_members",
            "seen_operations",
            "shops",
            *kamazone_shelter.defaults(),
            *kamazone_battle.defaults(),
            *kamazone_events.defaults(),
        }
        or type(value["version"]) is not int
        or value["version"] != 1
        or not isinstance(value["source_sha256"], str)
        or len(value["source_sha256"]) != 64
        or any(c not in "0123456789abcdef" for c in value["source_sha256"])
        or any(
            not integer(value[k], minimum=1)
            for k in ("season_id", "user_id", "difficulty", "floor", "current_node_id")
        )
        or not integer(value["seed"], maximum=0x7FFFFFFFFFFFFFFF)
        or type(value["active"]) is not bool
        or type(value["stage_started"]) is not bool
        or type(value["battle_started"]) is not bool
        or type(value["infinite"]) is not bool
        or not integer(value["season_points"])
        or not isinstance(value["clear_records"], dict)
        or any(
            not k.isdecimal()
            or not integer(int(k), minimum=1, maximum=32)
            or not integer(v, minimum=1)
            for k, v in value["clear_records"].items()
        )
        or not isinstance(value["preset_members"], list)
        or len(value["preset_members"]) > 4
        or not isinstance(value["characters"], list)
        or len(value["characters"]) > 4
        or any(not integer(i, minimum=1) for i in value["characters"])
        or len(set(value["characters"])) != len(value["characters"])
        or value["formation"] is not None
        and not valid_formation(value["formation"])
        or not isinstance(value["states"], dict)
        or len(value["states"]) > 128
        or any(
            not k.isascii() or not k.isdecimal() or str(int(k)) != k or not integer(v, maximum=15)
            for k, v in value["states"].items()
        )
        or not isinstance(value["seen_operations"], list)
        or len(value["seen_operations"]) > 64
        or any(not isinstance(i, str) or not 1 <= len(i) <= 160 for i in value["seen_operations"])
        or len(set(value["seen_operations"])) != len(value["seen_operations"])
        or not kamazone_battle.valid_state(value)
        or not kamazone_shop.valid(value["shops"])
        or not kamazone_shelter.valid(value)
        or not kamazone_events.valid(value)
        or not kamazone_aids.valid(value)
    ):
        raise ValueError("Invalid local Kama-ZONE run state")
    return value


def owner(account):
    user = account.profile().get("User", {})
    roster = user.get("Characters")
    if (
        not integer(user.get("Id"), minimum=1)
        or not isinstance(roster, list)
        or any(not isinstance(r, dict) or not integer(r.get("Id"), minimum=1) for r in roster)
    ):
        raise ValueError("Kama-ZONE challenge requires a valid owned roster")
    return user["Id"], {r["Id"] for r in roster}


def matching(account, source, season_id):
    value = load(account.references, run_file(source, season_id))
    if value and value["season_id"] != season_id:
        value = load(account.references, f"kamazone_season_run_{season_id}.json")
    user_id, owned = owner(account)
    if (
        value is None
        or value["source_sha256"] != hashlib.sha256(source).hexdigest()
        or (value["season_id"], value["user_id"]) != (season_id, user_id)
    ):
        return None
    data = catalog(source, season_id, value["floor"])
    nodes = floor_nodes(source, season_id, value["seed"], value["floor"])
    if (
        value["difficulty"] not in data["tiers"]
        or value["current_node_id"] not in data["nodes"]
        or any(int(k) not in data["nodes"] for k in value["states"])
        or not set(value["characters"]) <= owned
        or value["stage_started"]
        and not value["active"]
        or value["battle_started"]
        and (not value["stage_started"] or not value["characters"] or value["formation"] is None)
        or not kamazone_battle.matches(value, owned, nodes)
        or not kamazone_shop.matches(value, source, season_id, nodes)
        or not kamazone_shelter.matches(value, source, season_id, nodes)
        or not kamazone_events.matches(value, source, season_id, nodes)
        or value["opening_aids"]
        and (
            not value["active"]
            or value["floor"] != 1
            or value["current_node_id"] != data["starting"]
        )
    ):
        raise ValueError("Local Kama-ZONE run no longer matches its owner or content")
    current = next(node for node in nodes if node["Id"] == value["current_node_id"])
    if value["battle_loot"] and value["battle_loot"] != kamazone_loot.offer(
        data["loot"], value, current
    ):
        raise ValueError("Kama-ZONE battle loot does not match its encounter")
    # Old servers finalized empty boss victories and stranded the active run.
    # Reopen only that terminal victory, without publishing during a read.
    if (
        value["active"]
        and current["Type"] == "Boss"
        and value["difficulty"] in data["next_tiers"]
        and value["states"].get(str(current["Id"])) in (3, 11)
        and value["last_result_hash"]
        and not value["last_loot_close"]
        and not value["battle_loot"]
        and value["monster_hps"].get(str(current["Id"])) == [0] * len(current["BattleMonsters"])
    ):
        choices = kamazone_loot.offer(data["loot"], value, current)
        if choices:
            value.update(battle_loot=choices, stage_started=True, pending_result=1)
            value["states"][str(current["Id"])] = 3
    kamazone_battle.finish_empty_victory(value, current)
    return value


def project(account, source, season_id, response):
    value = matching(account, source, season_id)
    if value is None:
        return response
    user = response["UserKamazonLand"]
    _, owned = owner(account)
    user.update(Characters=list(value["characters"]), Hps={str(i): HP_SCALE for i in sorted(owned)})
    if value["formation"] is not None:
        user["Formation"] = copy.deepcopy(value["formation"])
    if value["clear_records"]:
        records = [0] * (1 + max(int(k) for k in value["clear_records"]))
        for key, floor in value["clear_records"].items():
            records[int(key)] = floor
        user.update(
            ClearRecords=records,
            ClearRecordsInSeason=records[:],
            KamazonEventPoint=value["season_points"],
        )
        if max(records) > 8:
            user["InfinityRecordInSeason"] = max(records)
    if value["preset_members"]:
        # Older clients build combat units from User.Characters. Supply the
        # mode loadout with the same roster kept in UserKamazonLand.Characters.
        original = account.profile()["User"]
        members = {r["Id"]: r for r in value["preset_members"]}
        heroes = copy.deepcopy(original["Characters"])
        for hero in heroes:
            if hero["Id"] in members:
                for field in GEAR_FIELDS:
                    hero["Accessory1" if field == "Accessory" else field] = (
                        members[hero["Id"]].get(field) or None
                    )
        response["User"] = {"Id": original["Id"], "Cas": original["Cas"], "Characters": heroes}
    if value["active"] or value["states"]:
        nodes = copy.deepcopy(floor_nodes(source, season_id, value["seed"], value["floor"]))
        for node in nodes:
            node["State"] = value["states"].get(str(node["Id"]), 0)
        user.update(
            Difficulty=value["difficulty"],
            Nodes=nodes,
            Progress=dict(
                Floor=value["floor"],
                CurrentNodeId=value["current_node_id"],
                Concluded=not value["active"],
                **kamazone_aids.progress(value),
            ),
        )
        kamazone_battle.project(value, owned, user)
        kamazone_shop.project(value, user)
        kamazone_shelter.project(value, user)
        kamazone_events.project(value, user)
        if value["infinite"]:
            user["Progress"]["Infinitized"] = True
    return response


def handle(account, source, season_id, route, request, operation_id):
    # Two connections can operate on the same run. Serialize reading the old
    # choices, validating the request and atomically publishing its result.
    with _run_lock:
        return _handle(account, source, season_id, route, request, operation_id)


def _handle(account, source, season_id, route, request, operation_id):
    if not isinstance(operation_id, str) or not 1 <= len(operation_id) <= 160:
        raise ValueError("Invalid Kama-ZONE operation identity")
    previous = matching(account, source, season_id)
    floor = previous["floor"] if previous and route != CHALLENGE else 1
    data = catalog(source, season_id, floor)
    user_id, owned = owner(account)
    if route == CHALLENGE:
        if (
            not isinstance(request, dict)
            or set(request) != {"Difficulty"}
            or (
                not integer(request["Difficulty"], minimum=1)
                or request["Difficulty"] not in data["tiers"]
            )
        ):
            raise ValueError(
                "Select a preserved Kama-ZONE difficulty from 1 to " + str(max(data["tiers"]))
            )
    elif route in (PRESET, SET_PRESET):
        key = "PresetId" if route == PRESET else "PartyPreset"
        if not isinstance(request, dict) or set(request) != {key}:
            raise ValueError("Select a Kama-ZONE party preset")
        if route == PRESET:
            if not integer(request[key], minimum=1):
                raise ValueError("Invalid Kama-ZONE preset ID")
            preset = owned_party_preset(account.db, account.profile(), request[key])
        else:
            preset = request[key]
        if not isinstance(preset, dict) or not isinstance(preset.get("Characters"), list):
            raise ValueError("Invalid Kama-ZONE preset characters")
        preset_members = [r for r in preset["Characters"] if r is not None]
        validate_members(account.profile(), preset_members)
        preset_members = [{k: r[k] for k in ("Id", *GEAR_FIELDS) if k in r} for r in preset_members]
    elif route == INFINITY:
        if request not in (None, {}) or not previous or not previous["active"]:
            raise ValueError("Enter infinity from a completed Kama-ZONE challenge")
    elif route == SELECT:
        ids = request.get("CharacterIds") if isinstance(request, dict) else None
        if (
            not isinstance(request, dict)
            or set(request) != {"CharacterIds"}
            or not isinstance(ids, list)
            or not 1 <= len(ids) <= 4
            or any(not integer(i, minimum=1) or i not in owned for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Select one to four distinct owned Kama-ZONE characters")
    elif route in (START, BATTLE):
        if (
            not isinstance(request, dict)
            or set(request) != ({"NodeId"} if route == START else {"NodeId", "Formation"})
            or not integer(request["NodeId"], minimum=1)
            or route == BATTLE
            and not valid_positions(request["Formation"])
        ):
            raise ValueError(
                "Kama-ZONE battle entry requires a node ID and four formation positions"
                if route == BATTLE
                else "Kama-ZONE stage entry requires a node ID"
            )
        if previous is None or not previous["active"]:
            raise ValueError("Start a Kama-ZONE challenge before entering a node")
    elif route in kamazone_battle.ROUTES:
        kamazone_battle.validate(route, request)
        if previous is None or not previous["active"]:
            raise ValueError("Start a Kama-ZONE challenge before reporting combat")
    elif route in kamazone_shop.ROUTES:
        if previous is None:
            raise ValueError("Open a Kama-ZONE shop first")
        # Validate before checking receipts as with the other native operations.
        kamazone_shop.validate(route, request)
    elif route == kamazone_shelter.TAKE:
        kamazone_shelter.validate(request)
        if previous is None:
            raise ValueError("Open a Kama-ZONE shelter before choosing an action")
    elif route == CONCLUDE:
        # Native Finish Challenge sends this nullable, lower-camel-case field.
        if (
            not isinstance(request, dict)
            or set(request) != {"keepingArtifactId"}
            or (
                request["keepingArtifactId"] is not None
                and not integer(request["keepingArtifactId"], minimum=1)
            )
        ):
            raise ValueError("Kama-ZONE finish requires a nullable, positive keepingArtifactId")
        if previous is None or not previous["states"]:
            raise ValueError("Start a Kama-ZONE challenge before finishing it")
    elif route == kamazone_aids.PICK:
        kamazone_aids.validate_pick(request)
        if previous is None:
            raise ValueError("Start a Kama-ZONE challenge before selecting an aid")
    elif route in kamazone_events.ROUTES:
        kamazone_events.validate(route, request)
        if previous is None:
            raise ValueError("Open a Kama-ZONE special event before choosing/closing it")
    else:
        raise ValueError("Unsupported local Kama-ZONE run operation")
    if previous and operation_id in previous["seen_operations"]:
        return response_extras(route, request, previous)
    value = (
        copy.deepcopy(previous)
        if previous
        else dict(
            version=1,
            source_sha256=hashlib.sha256(source).hexdigest(),
            season_id=season_id,
            user_id=user_id,
            floor=1,
            difficulty=min(data["tiers"]),
            seed=0,
            active=False,
            stage_started=False,
            battle_started=False,
            current_node_id=data["starting"],
            characters=[],
            formation=None,
            states={},
            keeping_artifact_id=None,
            opening_aids={},
            infinite=False,
            clear_records={},
            season_points=0,
            preset_members=[],
            seen_operations=[],
            shops={},
            **kamazone_battle.defaults(),
            **kamazone_shelter.defaults(),
            **kamazone_events.defaults(),
        )
    )
    if route == CHALLENGE:
        if not (
            value["active"]
            and value["floor"] == 1
            and value["current_node_id"] == data["starting"]
            and value["difficulty"] == request["Difficulty"]
        ):
            value.update(
                floor=1,
                difficulty=request["Difficulty"],
                seed=secrets.randbits(63),
                active=True,
                stage_started=False,
                battle_started=False,
                current_node_id=data["starting"],
                states={str(data["starting"]): 8},
                infinite=False,
                shops={},
                **kamazone_battle.defaults(),
                **kamazone_shelter.defaults(),
            )
            floor_nodes(source, season_id, value["seed"], value["floor"])
            kamazone_events.reset(value)
            kamazone_aids.start(
                value, kamazone_aids.selected(account.references, source, season_id), source
            )
    elif route in (SELECT, PRESET, SET_PRESET):
        if value["battle_started"] or value["pending_result"] == 1:
            raise ValueError("Cannot change Kama-ZONE characters during an active stage")
        if route == SELECT:
            value["characters"] = list(ids)
            value["preset_members"] = [r for r in value["preset_members"] if r["Id"] in ids]
        else:
            value["characters"] = [r["Id"] for r in preset_members]
            value["preset_members"] = preset_members
    elif route == INFINITY:
        node_id = value["current_node_id"]
        if not value["infinite"]:
            if (
                value["difficulty"] != max(data["tiers"])
                or floor != data["infinity_floor"]
                or data["nodes"][node_id].get("NextNodeIds")
                or not value["states"].get(str(node_id), 0) & 2
            ):
                raise ValueError(
                    "Clear the final boss on the highest difficulty before entering infinity"
                )
            value["infinite"] = True
            if value["pending_result"] is None:
                next_floor(value, source, season_id)
    elif route == BATTLE:
        if not value["stage_started"] or request["NodeId"] != value["current_node_id"]:
            raise ValueError("Enter the selected Kama-ZONE node before loading its battle")
        if not value["characters"]:
            raise ValueError("Select a Kama-ZONE party before loading combat")
        node = next(
            n
            for n in floor_nodes(source, season_id, value["seed"], value["floor"])
            if n["Id"] == request["NodeId"]
        )
        if node["Type"] not in COMBAT or not node["BattleMonsters"]:
            raise ValueError("Only a Kama-ZONE combat node can load a battle")
        if value["pending_result"] == 1 or any(
            value["hps"].get(str(i), HP_SCALE) == 0 for i in value["characters"]
        ):
            raise ValueError("Close the cleared battle or select surviving Kama-ZONE heroes")
        # BeforeLoad sends Formation.Positions, not the Formation model itself.
        # The shared singleton and local state still require the model object.
        value["formation"] = dict(
            Id=(value["formation"] or {}).get("Id", 0), Positions=list(request["Formation"])
        )
        value["battle_started"] = True
        value["states"][str(request["NodeId"])] = 1
        value.update(pending_result=None, last_result_hash=None)
    elif route in kamazone_battle.ROUTES:
        count = value["battle_count"]
        nodes = floor_nodes(source, season_id, value["seed"], floor)
        settled_victory = kamazone_battle.apply(
            value, route, request, nodes, data["loot"], source, account.references
        )
        if settled_victory and not data["nodes"][request["NodeId"]].get("NextNodeIds"):
            key = str(value["difficulty"])
            best = value["clear_records"].get(key, 0)
            tier = data["tiers"][value["difficulty"]]
            if floor <= (data["infinity_floor"] or floor):
                value["season_points"] += tier.get("SeasonPoint", 0)
                if floor > best:
                    value["season_points"] += tier.get("SeasonPointSpecial", 0)
            value["clear_records"][key] = max(best, floor)
            if value["difficulty"] in data["next_tiers"] or value["infinite"]:
                next_floor(value, source, season_id)
        if value["battle_count"] != count:
            kamazone_event_effects.tick(value, "Battle")
    elif route in kamazone_shop.ROUTES:
        kamazone_shop.handle(
            value,
            source,
            season_id,
            route,
            request,
            floor_nodes(source, season_id, value["seed"], floor),
        )
    elif route == kamazone_shelter.TAKE:
        kamazone_shelter.take(
            value,
            source,
            season_id,
            request,
            floor_nodes(source, season_id, value["seed"], value["floor"]),
        )
    elif route in kamazone_events.ROUTES:
        kamazone_events.handle(value, source, season_id, route, request, owned)
    elif route == kamazone_aids.PICK:
        kamazone_aids.pick(value, source, season_id, request, data["starting"])
    elif route == CONCLUDE:
        keep_id = request["keepingArtifactId"]
        if value["active"]:
            if (
                (value["floor"] == 1 and value["current_node_id"] == data["starting"])
                or value["battle_started"]
                or value["pending_result"] == 1
            ):
                raise ValueError(
                    "Leave the starting position and resolve combat/loot before finishing"
                )
            bonuses = (
                kamazone_aids.selected(account.references, source, season_id)
                if keep_id is not None
                else {}
            )
            kamazone_aids.keep(value, keep_id, source, bonuses)
            value.update(
                active=False, stage_started=False, battle_started=False, pending_result=None
            )
        elif keep_id != value["keeping_artifact_id"]:
            raise ValueError("This challenge already ended with a different artifact selection")
    else:
        ident, current = request["NodeId"], value["current_node_id"]
        if ident != current and ident in (data["nodes"][current].get("NextNodeIds") or []):
            kamazone_shelter.skip(value, current, source)
        # The APK opens the node first. EnterStage then initializes PartyInfo,
        # sends select-characters, and finally calls start-battle from BeforeLoad.
        if value["pending_result"] == 1:
            raise ValueError("Close the cleared Kama-ZONE battle before moving")
        if value["stage_started"] and ident != current:
            raise ValueError("Finish the active Kama-ZONE stage before moving")
        if not value["stage_started"]:
            retry = ident == current and value["states"].get(str(current), 0) & 4
            retry = retry or (
                ident == current
                and str(current) in value["shelters"]
                and value["shelters"][str(current)]["choice"] is None
            )
            advance = (
                current == data["starting"] or value["states"].get(str(current), 0) & 2
            ) and ident in (data["nodes"][current].get("NextNodeIds") or [])
            if not retry and not advance:
                raise ValueError("The Kama-ZONE node is not connected to a cleared position")
        nodes = floor_nodes(source, season_id, value["seed"], value["floor"])
        node = next((r for r in nodes if r["Id"] == ident), None)
        if (
            node is None
            or node["Type"] not in ENTRY_TYPES
            or node["Type"] in COMBAT
            and not node["BattleMonsters"]
        ):
            raise ValueError("This Kama-ZONE node requires an unimplemented special-event handler")
        if node["Type"] == "Shop":
            kamazone_shop.open_shop(value, source, season_id, node)
        value["opening_aids"] = {}
        value["current_node_id"] = ident
        value["stage_started"] = True
        value["states"][str(ident)] = 1
        if node["Type"] == "Shelter":
            new_visit = str(ident) not in value["shelters"]
            kamazone_shelter.open_shelter(value, source, season_id, node)
            if new_visit:
                kamazone_event_effects.tick(value, "Shelter")
        if node["Type"] == "Special":
            kamazone_events.open_event(value, source, season_id, node, owned)
        value.update(pending_result=None, last_result_hash=None)
    value["seen_operations"] = (value["seen_operations"] + [operation_id])[-64:]
    encoded = json.dumps(value, indent=2).encode() + b"\n"
    if not kamazone_events.valid(value) or len(encoded) > 32768:
        raise ValueError("Local Kama-ZONE event state exceeds its bounded format")
    filename = run_file(source, season_id)
    if filename == STATE:
        old = load(account.references)
        if old is not None and old["season_id"] != season_id:
            atomic_write(
                account.references.directory / f"kamazone_season_run_{old['season_id']}.json",
                json.dumps(old).encode(),
            )
    atomic_write(account.references.directory / filename, encoded)
    return response_extras(route, request, value)


def next_floor(value, source, season_id):
    floor = value["floor"] + 1
    starting = catalog(source, season_id, floor)["starting"]
    floor_nodes(source, season_id, value["seed"], floor)
    value.update(
        floor=floor,
        current_node_id=starting,
        states={str(starting): 8},
        monster_hps={},
        shops={},
        shelters={},
        events={},
        last_result_hash=None,
        pending_result=None,
        stage_started=False,
    )


def response_extras(route, request, value):
    return (
        kamazone_battle.response(route, request, value)
        | kamazone_shop.response(route)
        | kamazone_shelter.response(route)
        | kamazone_events.response(route)
    )
