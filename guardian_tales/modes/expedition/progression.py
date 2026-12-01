# SPDX-License-Identifier: Apache-2.0
"""Handle explicit solo Expedition map actions against the saved regional progress."""

import base64
import json
import random
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import allocate_reward_item, grant_reward
from guardian_tales.settlement.village import MAX_REVISION, integer

OPEN = "/expedition/open-stage"
UPGRADE = "/expedition/upgrade"
PICKUP = "/expedition/interact-collectibles"
SPECIAL = "/expedition/interact-special-collectibles"
DISTRICT = "/expedition/claim-district-reward"
PLAY_REWARD = "/expedition/claim-special-collectibles-play-rewards"
FIELDS = {
    OPEN: {"StageId"},
    UPGRADE: {"RegionId", "Grade"},
    PICKUP: {"StageId", "Collectibles"},
    SPECIAL: {"StageId", "SpecialCollectibles"},
    DISTRICT: {"DistrictId", "DistrictScore"},
    PLAY_REWARD: {"SpecialCollectiblesId"},
}
REGION = 1


@lru_cache(maxsize=1)
def rules(body):
    tables = source_tables(body)
    try:
        data = json.loads(tables["expedition"][1])
        districts = {d["Id"]: d["StageIds"] for d in data["Districts"]}
        stage_ids = {s for ids in districts.values() for s in ids}
        stages = {s["Id"]: s for s in json.loads(tables["stages"][1]) if s["Id"] in stage_ids}
        items = {s["Id"]: s for s in json.loads(tables["items"][1])}
        return {
            "districts": districts,
            "stages": stages,
            "items": items,
            "grades": {g["Id"]: g for g in data["Grade"] if g["RegionId"] == REGION},
            "quests": {q["Id"]: q for q in data["Quests"]},
            "rewards": {(r["Id"], r["DistrictScore"]): r for r in data["DistrictRewards"]},
            "collectibles": {c["Id"]: c for c in data["Collectibles"] if c["RegionId"] == REGION},
            "special": {c["Id"]: c for c in data["SpecialCollectibles"] if c["RegionId"] == REGION},
        }
    except (KeyError, TypeError) as exc:
        raise ValueError("Missing solo Expedition progression data") from exc


def score(saved, stage_states, catalog, districts):
    points = 0
    for district_id in districts:
        for stage_id in catalog["districts"][district_id]:
            state = stage_states.get(stage_id)
            if not state:
                continue
            stage = catalog["stages"][stage_id]
            if stage["ExpeditionStageType"] == 1:
                if state["StageState"] & 4:
                    points += stage["BonusScore"]
            else:
                points += min(stage["MaxScore"], state["MaxScore"])
    for ident in set(saved["Collectibles"]):
        spec = catalog["collectibles"].get(ident)
        if spec and spec["DistrictId"] in districts:
            points += spec["AchieveScore"]
    return points


def open_stage(saved, states, stage_id):
    state = states.get(stage_id)
    if state:
        state["StageState"] |= 3
    else:
        state = {"Id": stage_id, "StageState": 3, "MaxScore": 0, "NumCleared": 0}
        saved["StageStates"].append(state)
        states[stage_id] = state


def upgrade(saved, area, states, catalog, grade):
    grades = catalog["grades"]
    current = area["Grade"]
    if grade not in grades or current not in grades:
        raise ValueError("Unknown Expedition grade")
    if grade == current:
        return
    following = next((g for g in sorted(grades) if g > current), None)
    if grade != following:
        raise ValueError("Select the next Expedition grade")
    points = score(saved, states, catalog, catalog["districts"])
    for quest_id in grades[current]["QuestIds"]:
        quest = catalog["quests"][quest_id]
        if quest["Type"] == "TotalScore" and points >= quest["Value"]:
            continue
        if (
            quest["Type"] == "ClearStage"
            and states.get(quest["Value"], {}).get("StageState", 0) & 4
        ):
            continue
        raise ValueError("Complete the current Expedition grade requirements")
    area["Grade"] = grade
    for stage_id in catalog["districts"][grades[grade]["OpenDistrictId"]]:
        stage = catalog["stages"][stage_id]
        if (
            stage["ExpeditionStageType"] in (0, 2)
            and stage["IsOpened"]
            and stage["NecessaryGrade"] <= grade
            and stage["NecessaryScore"] <= points
        ):
            open_stage(saved, states, stage_id)


def collect(saved, states, catalog, route, body):
    stage_id = body["StageId"]
    stage = catalog["stages"].get(stage_id)
    if not stage or states.get(stage_id, {}).get("StageState", 0) & 3 != 3:
        raise ValueError("Expedition pickups require an accessible stage")
    if route == SPECIAL:
        ident = body["SpecialCollectibles"]
        spec = catalog["special"].get(ident)
        allowed = (
            spec
            and stage["ExpeditionStageType"] == 1
            and stage_id in catalog["districts"].get(spec["DistrictId"], [])
        )
    else:
        ident = body["Collectibles"]
        spec = catalog["collectibles"].get(ident)
        allowed = (
            spec
            and spec["Obtainable"]
            and (spec["DropType"] == stage_id or ident in stage.get("Collectibles_UI", []))
        )
    if not allowed:
        raise ValueError("Unknown Expedition collectible for this stage")
    fresh = ident not in saved["Collectibles"]
    if fresh:
        saved["Collectibles"].append(ident)
    return {"AddedCollectibles": [ident] if fresh else []}


def relic_reward(user, box, items):
    pool = [
        r
        for r in items.values()
        if r["Type"] == "relic"
        and r["GroupId"] in box["RelicGroups"]
        and str(r["OriginRarity"]) in box["RarityWeights"]
    ]
    if not pool:
        raise ValueError("Expedition relic pack has no matching reward")
    spec = random.choices(
        pool, weights=[box["RarityWeights"][str(r["OriginRarity"])] for r in pool]
    )[0]
    return make_relic(user, spec)


def make_relic(user, spec):
    item = allocate_reward_item(user, spec["Id"])
    item["RelicOptions"] = []
    for source, field in ((1, "BaseOptions"), (2, "ChangeOptions")):
        for options in spec[field]:
            if not options:
                continue
            option = random.choices(options, weights=[o["Probability"] for o in options])[0]
            item["RelicOptions"].append(
                {
                    "OptionId": option["OptionId"],
                    "Level": random.randint(option["MinLevel"], option["MaxLevel"]),
                    "OptionSource": source,
                    "Locked": False,
                }
            )
    user["ItemMiscs"].append(item)
    return dict(item)


def grant(user, rewards, catalog):
    added = []
    assets = {r["Id"]: r for r in user["Assets"]}
    for reward in rewards.get("KakaoGlobal", rewards.get("Default", [])):
        ident, amount = reward["ItemId"], reward["Amount"]
        spec = catalog["items"][ident]
        if not integer(amount, minimum=1):
            raise ValueError("Invalid Expedition reward quantity")
        if spec.get("BoxType") == "Relic":
            added.extend(relic_reward(user, spec, catalog["items"]) for _ in range(amount))
        elif spec["Type"] in {"goods", "seed", "ticket", "material"}:
            if spec["Type"] == "goods" and ident not in assets:
                assets[ident] = {
                    "Id": ident,
                    "Amount": 0,
                    "Spent": 0,
                    "MaxAdj": 0,
                    "NextCharge": None,
                }
                user["Assets"].append(assets[ident])
            storage = "asset" if spec["Type"] == "goods" else "stackable"
            added.append(
                grant_reward(user, assets, {"item_id": ident, "amount": amount, "storage": storage})
            )
        else:
            raise ValueError("Unsupported Expedition reward type")
    return added


def claim(saved, area, states, catalog, route, body, user):
    extra = {"AddedItems": [], "AddedCollectibles": []}
    if route == DISTRICT:
        district, threshold = body["DistrictId"], body["DistrictScore"]
        spec = catalog["rewards"].get((district, threshold))
        if not spec:
            raise ValueError("Unknown Expedition district reward")
        claimed = area.setdefault("DistrictRewards", {}).setdefault(str(district), [])
        if threshold in claimed:
            return extra
        if score(saved, states, catalog, {district}) < threshold:
            raise ValueError("Expedition district reward score has not been reached")
        claimed.append(threshold)
        special = spec["SpecialCollectiblesRewards"]
        if special and special not in saved["Collectibles"]:
            saved["Collectibles"].append(special)
            extra["AddedCollectibles"].append(special)
        rewards = spec["Rewards"]
    else:
        ident = body["SpecialCollectiblesId"]
        if ident not in catalog["special"] or ident not in saved["Collectibles"]:
            raise ValueError("Collect the Expedition document before claiming its play reward")
        flags = bytearray(
            base64.b64decode(saved.get("SpecialCollectiblesPlay") or "", validate=True)
        )
        index, bit = divmod(ident, 8)
        flags.extend(bytes(max(0, index + 1 - len(flags))))
        if flags[index] & (1 << bit):
            return extra
        flags[index] |= 1 << bit
        saved["SpecialCollectiblesPlay"] = base64.b64encode(flags).decode("ascii")
        rewards = catalog["special"][ident]["PlayReward"]
    extra["AddedItems"] = grant(user, rewards, catalog)
    if extra["AddedItems"]:
        if not integer(user["Cas"], maximum=MAX_REVISION - 1):
            raise ValueError("Expedition inventory revision overflow")
        user["Cas"] += 1
    return extra


def apply(account, route, body, operation_id):
    if (
        not isinstance(body, dict)
        or set(body) != FIELDS[route]
        or not all(integer(value, minimum=1) for value in body.values())
    ):
        raise ValueError("Invalid Expedition progression request")
    catalog = rules(account.references.read_bytes("static_data_get.bin"))
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        user, saved = profile["User"], profile["UserExpedition"]
        if saved["UserId"] != user["Id"]:
            raise ValueError("Invalid Expedition account")
        db.execute(
            "CREATE TABLE IF NOT EXISTS expedition_actions "
            "(operation_id TEXT PRIMARY KEY, route TEXT, body TEXT, extras TEXT)"
        )
        encoded = json.dumps(body, sort_keys=True, separators=(",", ":"))
        receipt = db.execute(
            "SELECT route,body,extras FROM expedition_actions WHERE operation_id=?", (operation_id,)
        ).fetchone()
        if receipt:
            if receipt[:2] != (route, encoded):
                raise ValueError("Expedition request identity reused with different input")
            return response(user, saved, route, json.loads(receipt[2]))
        area = next((a for a in saved["AreaProgresses"] if a["Id"] == REGION), None)
        if not area:
            raise ValueError("No Expedition region progress")
        states = {s["Id"]: s for s in saved["StageStates"]}
        extra = {}
        if route == OPEN:
            ident = body["StageId"]
            target = catalog["stages"].get(ident)
            if (
                not target
                or target["ExpeditionStageType"] != 1
                or target["NecessaryGrade"] > area["Grade"]
                or not any(
                    s.get("UnlockStageId") == ident
                    and states.get(s["Id"], {}).get("StageState", 0) & 3 == 3
                    for s in catalog["stages"].values()
                )
            ):
                raise ValueError("Discover the hidden Expedition stage in an accessible trial")
            open_stage(saved, states, ident)
        elif route == UPGRADE:
            if body["RegionId"] != REGION:
                raise ValueError("Unknown Expedition region")
            upgrade(saved, area, states, catalog, body["Grade"])
        elif route in (PICKUP, SPECIAL):
            extra = collect(saved, states, catalog, route, body)
        else:
            extra = claim(saved, area, states, catalog, route, body, user)
        save_profile(account, profile)
        db.execute(
            "INSERT INTO expedition_actions VALUES(?,?,?,?)",
            (operation_id, route, encoded, json.dumps(extra)),
        )
        return response(user, saved, route, extra)


def response(user, saved, route, extra):
    result = {"UserExpedition": saved, **extra}
    if route in (DISTRICT, PLAY_REWARD):
        result["User"] = {
            key: user[key]
            for key in ("Id", "Cas", "Assets", "ItemIdCounter", "ItemStackables", "ItemMiscs")
        }
    return result
