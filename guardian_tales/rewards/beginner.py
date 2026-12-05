# SPDX-License-Identifier: Apache-2.0
"""Atomic beginner-reward batches with per-mission flags and persistent receipts."""

import base64
import json
from functools import lru_cache

from guardian_tales.campaigns.campaign import (
    CHARGED_STAMINA,
    FIRST_STAGE_ID,
    FREE_GEMS,
    RESERVE_STAMINA,
    STAGE_CLEARED,
)
from guardian_tales.campaigns.story_data import load as native_story
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.inventory.items import inventory_item
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import MAX_REVISION, integer

from .challenge_progress import CONDITIONS, progress_value
from .missions import BEGINNER_REWARDS, STAMINA_MISSION_SPEND


def load_beginner_catalog(references):
    if not (references.directory / "beginner_mission_catalog.json").is_file():
        return {}
    value = references.json("beginner_mission_catalog.json")
    rows = value.get("missions") if isinstance(value, dict) else None
    if not isinstance(rows, dict) or not 1 <= len(rows) <= 1000:
        raise ValueError("Invalid external beginner mission catalog")
    for key, row in rows.items():
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or key.startswith("0")
            or len(key) > 4
            or not 1 <= int(key) <= 8191
            or int(key) in BEGINNER_REWARDS
            or not isinstance(row, dict)
            or set(row) != {"summon_count", "rewards"}
            or type(row["summon_count"]) is not int
            or not 1 <= row["summon_count"] <= 1000000
            or not isinstance(row["rewards"], list)
            or not 1 <= len(row["rewards"]) <= 32
        ):
            raise ValueError("Invalid beginner summon milestone")
        for reward in row["rewards"]:
            if (
                not isinstance(reward, dict)
                or set(reward) != {"item_id", "amount", "storage"}
                or type(reward["item_id"]) is not int
                or not 1 <= reward["item_id"] <= 0x7FFFFFFF
                or type(reward["amount"]) is not int
                or not 1 <= reward["amount"] <= 0x7FFFFFFF
                or reward["storage"] not in ("asset", "stackable")
            ):
                raise ValueError("Only verified asset/stackable beginner rewards are supported")
    return rows


def eligible(account, profile, mission_id, catalog):
    user = profile["User"]
    progress = profile["UserProgress"]
    if mission_id == 0:
        return bool(progress["StageStates"].get(str(FIRST_STAGE_ID), 0) & STAGE_CLEARED)
    if mission_id == 1:
        knight = next((c for c in user["Characters"] if c["Id"] == 1), None)
        trained = account.db.execute(
            "SELECT experience FROM first_knight_training WHERE character_id=1"
        ).fetchone()
        return trained == (37,) and knight is not None and knight["Experience"] >= 37
    if mission_id == 9:
        return (
            sum(a["Spent"] for a in user["Assets"] if a["Id"] in (CHARGED_STAMINA, RESERVE_STAMINA))
            >= STAMINA_MISSION_SPEND
        )
    count = profile["UserRecord"]["SummonCharacterCount"]
    return type(count) is int and count >= catalog[str(mission_id)]["summon_count"]


def claim_beginner(account, request):
    path = account.references.directory / "static_data_get.bin"
    if path.is_file():
        stat = path.stat()
        specs = native_missions(path, stat.st_mtime_ns, stat.st_size)
        if specs:
            return claim_native(account, request, specs)
    catalog = load_beginner_catalog(account.references)
    if (
        not isinstance(request, dict)
        or set(request) != {"missionIds"}
        or not isinstance(request["missionIds"], list)
        or not 1 <= len(request["missionIds"]) <= 512
        or any(
            type(i) is not int or i not in BEGINNER_REWARDS and str(i) not in catalog
            for i in request["missionIds"]
        )
        or account.needs_prologue()
    ):
        raise ValueError("Only known beginner missions can be claimed after the prologue")
    ids = list(dict.fromkeys(request["missionIds"]))
    profile = account.profile()
    user = profile["User"]
    mission = profile["UserMission"]
    bits = bytearray(base64.b64decode(mission["GuideClaimed"], validate=True))
    saved = {}
    for mission_id in ids:
        index, bit = divmod(mission_id, 8)
        marked = index < len(bits) and bool(bits[index] & (1 << bit))
        receipt = account.db.execute(
            "SELECT rewards FROM beginner_mission_claims WHERE mission_id=?", (mission_id,)
        ).fetchone()
        if bool(receipt) != marked:
            raise ValueError("Mission receipt does not match saved claim flags")
        if not eligible(account, profile, mission_id, catalog):
            raise ValueError("Complete every requested beginner mission before claiming the batch")
        if receipt:
            saved[mission_id] = json.loads(receipt[0])
    new = {}
    assets = {a["Id"]: a for a in user["Assets"]}
    for mission_id in ids:
        if mission_id in saved:
            continue
        if mission_id in BEGINNER_REWARDS:
            rewards = [
                {
                    "item_id": i,
                    "amount": n,
                    "storage": "asset" if i in (FREE_GEMS, RESERVE_STAMINA) else "stackable",
                }
                for i, n in BEGINNER_REWARDS[mission_id]
            ]
        else:
            rewards = catalog[str(mission_id)]["rewards"]
        notices = []
        for reward in rewards:
            item_id, amount = reward["item_id"], reward["amount"]
            if reward["storage"] == "asset":
                if item_id not in assets:
                    raise ValueError("The saved account is missing a reward asset")
                asset = assets[item_id]
                if asset["Amount"] + amount > 0x7FFFFFFF:
                    raise ValueError("Beginner reward balance overflow")
                asset["Amount"] += amount
                inventory_id = 0
            else:
                if item_id in assets:
                    raise ValueError("An asset reward cannot be stored as an inventory item")
                item = next((i for i in user["ItemStackables"] if i["ItemId"] == item_id), None)
                if item is None:
                    if user["ItemIdCounter"] >= 0x7FFFFFFF:
                        raise ValueError("Inventory counter overflow")
                    user["ItemIdCounter"] += 1
                    item = inventory_item(user["ItemIdCounter"], item_id)
                    item["Amount"] = 0
                    user["ItemStackables"].append(item)
                if item["Amount"] + amount > 0x7FFFFFFF:
                    raise ValueError("Beginner reward stack overflow")
                item["Amount"] += amount
                inventory_id = item["Id"]
            notices.append({"Id": inventory_id, "ItemId": item_id, "Amount": amount})
        index, bit = divmod(mission_id, 8)
        bits.extend(bytes(max(0, index + 1 - len(bits))))
        bits[index] |= 1 << bit
        new[mission_id] = notices
    if new:
        mission["GuideClaimed"] = base64.b64encode(bits).decode("ascii")
        mission["Cas"] += 1
        user["Cas"] += 1
        with account.db:
            for mission_id, rewards in new.items():
                account.db.execute(
                    "INSERT INTO beginner_mission_claims VALUES(?,?)",
                    (mission_id, json.dumps(rewards, separators=(",", ":"))),
                )
            account.db.execute(
                "UPDATE local_account SET profile=? WHERE id=1",
                (json.dumps(profile, separators=(",", ":")),),
            )
    notices = [notice for i in ids for notice in (saved[i] if i in saved else new[i])]
    return {"User": user, "UserMission": mission, "AddedItems": notices}


@lru_cache(maxsize=2)
def native_missions(path, stamp, size):
    table = source_tables(path.read_bytes()).get("missions")
    if not table:
        return {}
    return {
        row["Id"]: row
        for row in json.loads(table[1]).get("BeginnerMission", [])
        if row.get("TabId", 0) > 0 and row.get("VersionFrom", {}).get("KakaoGlobal") != "v9.99"
    }


def native_eligible(account, profile, spec):
    kind, key, required = spec["Type"], spec.get("Key"), spec.get("Value", 1)
    if kind in ("Stage", "StageNightmare", "WorldFullClear"):
        progress = profile["UserProgress"]
        flags = progress["StageStates"]
        if kind != "WorldFullClear":
            return bool(flags.get(str(key), 0) & STAGE_CLEARED)
        world, _, quests = native_story(account.references)
        cleared = {r["Id"] for r in progress["QuestProgresses"] if r["Grade"] >= 0}
        return (
            bool(world.get(key))
            and all(flags.get(stage, 0) & STAGE_CLEARED for stage in world[key])
            and all(q["Id"] in cleared for q in quests.values() if q.get("Chapter") == key - 10000)
            and all(
                profile[field].get(str(key), {}).get("Current", -1)
                == profile[field].get(str(key), {}).get("Total")
                for field in ("PurpleCoins", "StarPieces")
            )
        )
    if kind in CONDITIONS:
        return progress_value(profile, kind) >= required
    record = profile["UserRecord"]
    field = {
        "AddExp": "AddCharacterExperienceAmount",
        "BuildBuildings": "HeavenHoldBuildCount",
        "EnhanceEquip": "EnhanceWeaponCount",
        "EnhanceMerch": "EnhanceMerchCount",
        "GarageClear": "GarageClearCount",
        "UpgradeBuilding": "HeavenHoldUpgradeCount",
    }.get(kind)
    if field:
        return record.get(field, 0) >= required
    if kind == "GuildContentStart":
        return sum(record.get("GuildContentStartCount", {}).values()) >= required
    if kind == "GuildJoin":
        from guardian_tales.modes.guild.guild_menu import saved_member

        return saved_member(profile) is not None
    if kind == "BuyShopItem":
        return (
            sum(
                record.get(name, 0)
                for name in (
                    "BuyLobbyShopItemCount",
                    "BuyHeavenHoldShopItemCount",
                    "MarketPurchaseCount",
                )
            )
            >= required
        )
    if kind in ("Evolve4Equips", "Evolve5Equips"):
        return record.get("EvolveWeaponCount", {}).get(kind[6], 0) >= required
    return False


def claim_native(account, request, specs):
    if (
        not isinstance(request, dict)
        or request.keys() != {"missionIds"}
        or not isinstance(request["missionIds"], list)
        or not 1 <= len(request["missionIds"]) <= 512
        or any(type(i) is not int or i not in specs for i in request["missionIds"])
        or account.needs_prologue()
    ):
        raise ValueError("Invalid native beginner mission batch")
    db = account.db
    with hero_transaction(db):
        profile = account.profile()
        user, mission = profile["User"], profile["UserMission"]
        bits = bytearray(base64.b64decode(mission["GuideClaimed"], validate=True))
        notices = []
        changed = False
        for ident in dict.fromkeys(request["missionIds"]):
            index, bit = divmod(ident, 8)
            if index < len(bits) and bits[index] & (1 << bit):
                # Imported accounts already contain the claim flags for official rewards.
                continue
            spec = specs[ident]
            if not native_eligible(account, profile, spec):
                continue
            for reward in spec["Rewards"]:
                notices.extend(
                    grant_item(
                        account, user, reward["ItemId"], reward["Amount"], reward.get("Level", 0)
                    )
                )
            bits.extend(bytes(max(0, index + 1 - len(bits))))
            bits[index] |= 1 << bit
            changed = True
        if changed:
            for resource in (mission, user):
                if not integer(resource.get("Cas"), MAX_REVISION - 1):
                    raise ValueError("Beginner mission resource revision exhausted")
                resource["Cas"] += 1
            mission["GuideClaimed"] = base64.b64encode(bits).decode()
            save_profile(account, profile)
        return {"User": user, "UserMission": mission, "AddedItems": notices}
