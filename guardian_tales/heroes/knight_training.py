# SPDX-License-Identifier: Apache-2.0
"""Knight Training missions and world rewards for enrolled offline accounts."""

import json
from functools import lru_cache

from guardian_tales.campaigns.story_quests import grant, save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import MAX_REVISION, integer

CLEAR = "/knight-training/set-cleared"
CLAIM = "/knight-training/claim-all"
WORLD = "/knight-training/claim-world-clear"
ROUTES = (CLEAR, CLAIM, WORLD)


@lru_cache(maxsize=1)
def catalog(body):
    tables = source_tables(body)
    training = json.loads(tables["knighttraining"][1])
    return tuple(
        {r["Id"]: r for r in rows}
        for rows in (
            training["World"],
            training["Missions"],
            training["RewardSlot"],
            json.loads(tables["items"][1]),
        )
    )


def deliver(account, profile, rewards, items):
    standard, stones = [], []
    for r in rewards:
        spec = items.get(r.get("ItemId"), {})
        if spec.get("Type") == "gachaitem" and spec.get("BoxType") == "DropItemList":
            fixed = spec["DropItems"]["FixedItems"]
            standard.extend(
                {"ItemId": p["ItemId"], "Amount": p["Amount"] * r["Amount"]} for p in fixed
            )
        elif spec.get("Type") == "evolve_stone":
            stones.append(r)
        else:
            standard.append(r)
    result = grant(account, profile, standard)
    if result["AddedCharacters"]:
        added = {r["characterId"] for r in result["AddedCharacters"]}
        result["AddedCharacters"] = [
            {"CharacterId": c["CharacterId"], "Experience": c["Experience"]}
            for c in profile["User"]["Characters"]
            if c["CharacterId"] in added
        ]
    if stones:
        user = profile["User"]
        assets = {a["Id"]: a for a in user["Assets"]}
        if "User" not in result:
            user["Cas"] += 1
        result["AddedItems"].extend(
            grant_reward(
                user,
                assets,
                {"storage": "stackable", "item_id": r["ItemId"], "amount": r["Amount"]},
            )
            for r in stones
        )
    return {k: result[k] for k in ("AddedItems", "AddedCharacters")}


def handle(account, route, body, operation_id):
    if not operation_id or account.needs_prologue() or not isinstance(body, dict):
        raise ValueError("Knight Training requires an enrolled account and valid request")
    if route == WORLD:
        if set(body) != {"RewardId"} or not integer(body["RewardId"]):
            raise ValueError("Choose the current Knight Training world reward")
    elif (
        set(body) != {"MissionIds"}
        or not isinstance(body["MissionIds"], list)
        or not 1 <= len(body["MissionIds"]) <= 251
        or not all(integer(i, minimum=1) for i in body["MissionIds"])
        or len(set(body["MissionIds"])) != len(body["MissionIds"])
    ):
        raise ValueError("Choose distinct Knight Training missions")
    worlds, missions, choices, items = catalog(account.references.read_bytes("static_data_get.bin"))
    db = account.db
    with hero_transaction(db):
        profile = account.profile()
        progress = profile["UserProgress"]
        state = progress.get("KnightTraining")
        if (
            not isinstance(state, dict)
            or not state.get("Enabled")
            or not isinstance(state.get("Missions"), dict)
        ):
            raise ValueError("This account is not enrolled in Knight Training")
        db.execute(
            "CREATE TABLE IF NOT EXISTS knight_training_actions (operation_id TEXT PRIMARY KEY, route TEXT, body TEXT, extras TEXT)"
        )
        encoded = json.dumps(body, separators=(",", ":"))
        prior = db.execute(
            "SELECT route,body,extras FROM knight_training_actions WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        if prior:
            if prior[:2] != (route, encoded):
                raise ValueError("Knight Training request identity reused for another action")
            return response(profile, json.loads(prior[2]), route)
        world = state.get("World")
        if world not in worlds:
            raise ValueError("No current Knight Training world")
        records = state["Missions"]
        rewards = []
        changed = False
        if route == WORLD:
            if any(
                not records.get(str(i), {}).get("Rewarded")
                for i, r in missions.items()
                if r["World"] == world
            ):
                raise ValueError("Claim every mission reward in this Knight Training world first")
            spec = worlds[world]
            selection = body["RewardId"]
            if spec.get("RewardSlotId"):
                slot = spec["RewardSlotId"]["Default"]
                choice = choices.get(selection)
                if not choice or choice["SlotId"] != slot:
                    raise ValueError("Choose a reward offered for this Knight Training world")
                state.setdefault("SlotRewardId", {})[str(world)] = selection
                rewards.append({k: choice[k] for k in ("ItemId", "Amount", "Level")})
            elif selection:
                raise ValueError("This Knight Training world has a fixed reward")
            rewards.extend(spec["Rewards"])
            state["World"] += 1
            changed = True
        else:
            for ident in body["MissionIds"]:
                spec = missions.get(ident)
                if not spec or spec["World"] != world:
                    raise ValueError("Choose missions from the current Knight Training world")
                row = records.setdefault(str(ident), {"Id": ident, "Value": 0, "Rewarded": False})
                if route == CLEAR:
                    # The native KnightTrainingClient checks both saved conditions and battle-only events.
                    if row["Value"] != 999:
                        row["Value"] = 999
                        changed = True
                elif not row["Rewarded"]:
                    if row["Value"] != 999:
                        raise ValueError("Complete the Knight Training mission before claiming it")
                    row["Rewarded"] = True
                    rewards.extend(spec["Rewards"])
                    changed = True
        if not integer(profile["User"]["Cas"], MAX_REVISION - 1) or not integer(
            progress["Cas"], MAX_REVISION - 1
        ):
            raise ValueError("Knight Training revision overflow")
        extras = deliver(account, profile, rewards, items)
        if changed:
            progress["Cas"] += 1
            save_profile(account, profile)
        db.execute(
            "INSERT INTO knight_training_actions VALUES(?,?,?,?)",
            (operation_id, route, encoded, json.dumps(extras)),
        )
        return response(profile, extras, route)


def response(profile, extras, route):
    progress = profile["UserProgress"]
    resources = {"UserProgress": {k: progress[k] for k in ("UserId", "Cas", "KnightTraining")}}
    if route != CLEAR:
        resources.update(extras)
        resources["User"] = profile["User"]
    return resources
