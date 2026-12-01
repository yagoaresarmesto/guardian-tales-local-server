# SPDX-License-Identifier: Apache-2.0
"""Seasonal Kama-ZONE gifts, sweeps, event missions and retired bottle caps."""

import json
import random
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import garage_rewards
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import integer

from . import kamazone

EXCEPT = "/kamazonland/get-except-item-spec-ids"
BOX = "/kamazonland/buy-random-box"
GIFT = "/kamazonland/buy-gacha"
CLAIM = "/kamazonland/claim-likeability-reward"
SWEEP = "/kamazonland/sweep"
EXCHANGE = "/exchange/kamazon-land"
MISSIONS = "/mission/claim-event-all"
ROUTES = (EXCEPT, BOX, GIFT, CLAIM, SWEEP, EXCHANGE, MISSIONS)
CAPS = 70020
RNG = random.SystemRandom()
UNIQUE = {
    "costume",
    "equipcostume",
    "orb",
    "portraitframe",
    "profilebadge",
    "farmblueprint",
    "StickerPack",
}


@lru_cache(maxsize=1)
def items_and_archive(source):
    tables = source_tables(source)
    if "items" not in tables or "kamazonland" not in tables:
        raise ValueError("The Kama-ZONE item or archived reward table is missing")
    return (
        {row["Id"]: row for row in json.loads(tables["items"][1])},
        json.loads(tables["kamazonland"][1]),
    )


def season_wallet(account, season):
    db = getattr(account, "db", None)
    if (
        db is not None
        and db.execute("SELECT 1 FROM sqlite_master WHERE name='kamazon_wallets'").fetchone()
    ):
        row = db.execute("SELECT wallet FROM kamazon_wallets WHERE season=?", (season,)).fetchone()
        if row:
            return json.loads(row[0])
    saved = account.profile().get("UserKamazonLand") or {}
    if saved.get("SeasonId") != season:
        saved = {}
    like = saved.get("Likeability") or {}
    return dict(
        points=saved.get("KamazonEventPoint", 0),
        tickets=saved.get("KamazonTicket", 0),
        gifts=like.get("Points", 0),
        step=like.get("ClaimedRewardStep", 0),
    )


def project(account, season, response):
    mode = response["UserKamazonLand"]
    wallet = season_wallet(account, season)
    mode["KamazonEventPoint"] += wallet["points"]
    mode["KamazonTicket"] = wallet["tickets"]
    mode["Likeability"] = {"Points": wallet["gifts"], "ClaimedRewardStep": wallet["step"]}
    return response


def box_spec(archive, season):
    selected = next((r for r in archive["Seasons"] if r["Id"] == season), {})
    return next((r for r in archive["Gacha"] if r["Id"] == selected.get("GachaId")), None)


def excluded(profile, spec, items):
    user = profile["User"]
    owned = {r["ItemId"] for r in user["ItemMiscs"] if r.get("Amount", 1) > 0}
    owned.update(profile.get("UserStickerPacks") or [])
    groups = (profile.get("UserHeavenHoldFarm") or {}).get("ExtraBuildingCount") or {}
    owned.update(
        row["Id"]
        for row in items.values()
        if row["Type"] == "farmblueprint" and groups.get(str(row["FarmBuildingGroupId"]), 0) > 0
    )
    return sorted(
        {
            r["ItemId"]
            for tier in (spec or {}).get("TierItems", [])
            for group in tier
            for r in group
            if items[r["ItemId"]]["Type"] in UNIQUE and r["ItemId"] in owned
        }
    )


def caps(user):
    return next((r for r in user["Assets"] if r["Id"] == CAPS), None)


def spend_caps(user, amount):
    row = caps(user)
    if not row or row["Amount"] < amount or not integer(row.get("Spent", 0) + amount):
        raise ValueError("Insufficient available bottle caps")
    row["Amount"] -= amount
    row["Spent"] = row.get("Spent", 0) + amount


def deliver(account, profile, source, items, spec_id, amount):
    user = profile["User"]
    spec = items[spec_id]
    kind = spec["Type"]
    if kind in {"evolve_stone", "merchenhance"}:
        return [grant_reward(user, {}, dict(item_id=spec_id, amount=amount, storage="stackable"))]
    if kind == "StickerPack":
        packs = profile.setdefault("UserStickerPacks", [])
        if spec_id in packs:
            return []
        packs.append(spec_id)
        return [{"Id": 0, "ItemId": spec_id, "Amount": 1}]
    if kind == "farmblueprint":
        from guardian_tales.settlement import farm_state, heavenhold_farm

        if not profile.get("UserHeavenHoldFarm"):
            profile["UserHeavenHoldFarm"] = heavenhold_farm.initial(
                user["Id"], farm_state.catalog(source)
            )
        groups = profile["UserHeavenHoldFarm"].setdefault("ExtraBuildingCount", {})
        group = str(spec["FarmBuildingGroupId"])
        if groups.get(group, 0) > 0:
            return []
        groups[group] = spec["AddFarmBuildableCount"]
        return [{"Id": 0, "ItemId": spec_id, "Amount": 1}]
    if kind in {"portraitframe", "profilebadge"}:
        if any(r["ItemId"] == spec_id for r in user["ItemMiscs"]):
            return []
        return [grant_reward(user, {}, dict(item_id=spec_id, amount=1, storage="misc"))]
    if kind == "gachaitem" and spec.get("BoxType") in {"GaragePackage", "EvolveStone"}:
        drops = Counter()
        if spec["BoxType"] == "GaragePackage":
            stages, _, chance = garage_rewards.catalog(source)
            for _ in range(amount):
                stage = stages[RNG.choice(spec["RewardStageIds"])]
                run = garage_rewards.prepare_run(stage, chance)
                flags = {
                    phase: int(i < run["GoldenCarCount"]) for i, phase in enumerate(stage["Phase"])
                }
                drops.update(garage_rewards.collect(run, stage, flags)[1])
        else:
            pool = [
                r["Id"]
                for r in items.values()
                if r["Type"] == "evolve_stone" and r.get("EvolveGroup") in spec["EvolveGroups"]
            ]
            for _ in range(amount * spec["RepeatCount"]):
                drops[RNG.choice(pool)] += RNG.randint(spec["MinCount"], spec["MaxCount"])
        return [
            row
            for ident, n in drops.items()
            for row in deliver(account, profile, source, items, ident, n)
        ]
    return grant_item(account, user, spec_id, amount)


def add_rewards(totals, rows):
    for r in rows:
        totals[r["ItemId"]] += r["Amount"]


def exchange(user, archive):
    amount = (caps(user) or {}).get("Amount", 0)
    if not amount:
        return {}, []
    spend_caps(user, amount)
    return {70001: amount * archive["Constants"]["BottleCapGoldExchangeRate"]}, [
        {"Id": 0, "ItemId": CAPS, "Amount": amount}
    ]


def mission_rewards(profile, mode, season, records, wallet, request):
    ids = request["missionIds"]
    if (
        not isinstance(ids, list)
        or not ids
        or not all(integer(i, minimum=1) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Choose distinct completed event missions")
    specs = {r["Id"]: r for r in mode["Missions"] if r["EventId"] == season}
    if not set(ids) <= specs.keys():
        raise ValueError("These missions do not belong to the selected Kama-ZONE season")
    saved = profile["UserMission"]
    points = tickets = 0
    for ident in ids:
        spec = specs[ident]
        group = str(spec["GroupId"])
        task = saved["Event"].get(group, {})
        if (
            spec["ResetType"] == "Daily"
            and task.get("ExpireAt")
            and datetime.fromisoformat(task["ExpireAt"]) <= datetime.now(timezone.utc)
        ):
            raise ValueError("This daily Kama-ZONE mission has expired")
        previous = task.get("RewardedIds", [])
        if ident in previous:
            continue
        if spec["Type"] == "KamazonLandClear":
            value = max(
                (int(key) for key, floor in records.items() if floor >= spec["Key"]), default=0
            )
        else:
            value = task.get("Value", 0)
        if value < spec["Value"]:
            raise ValueError("Complete the Kama-ZONE event mission before claiming it")
        points += spec.get("RewardPoint", 0)
        tickets += spec.get("RewardToken", 0)
        saved["Event"][group] = {
            **task,
            "Id": spec["GroupId"],
            "Value": value,
            "Rewarded": True,
            "RewardedIds": [*previous, ident],
        }
    if tickets and wallet["tickets"] >= mode["Constants"]["MaxTokenCount"]:
        raise ValueError("Use a Kama-ZONE ticket before claiming more")
    wallet["tickets"] = min(mode["Constants"]["MaxTokenCount"], wallet["tickets"] + tickets)
    wallet["points"] += points
    if points or tickets:
        saved["Cas"] += 1


def action(account, profile, source, season, run, wallet, route, body):
    user = profile["User"]
    items, archive = items_and_archive(source)
    totals = Counter()
    exchanged = []
    if route == EXCHANGE:
        converted, exchanged = exchange(user, archive)
        totals.update(converted)
    else:
        mode = kamazone.mode_data(source, season)
        selected = kamazone.one(mode["Seasons"], "Id", season)
        records = (run or {}).get("clear_records", {})
        if route == MISSIONS:
            mission_rewards(profile, mode, season, records, wallet, body)
        elif route == SWEEP:
            count = body["count"]
            if not records or wallet["tickets"] < count:
                raise ValueError("Sweep requires a cleared floor and sufficient Kama-ZONE tickets")
            difficulty = max(map(int, records))
            floor = min(records[str(difficulty)], 8)
            reward = next(
                r
                for r in mode["Difficulty"]
                if r["Difficulty"] == difficulty and r["Floor"] == floor
            )
            wallet["tickets"] -= count
            wallet["points"] += reward["TicketReward"] * count
        elif route == GIFT:
            count = body["Count"]
            cost = mode["Constants"]["GachaPrice"] * count
            if (run or {}).get("season_points", 0) + wallet["points"] < cost:
                raise ValueError("Insufficient Kama-ZONE season points for these gifts")
            pool = [r for r in mode.get("Gacha", []) if r["GachaSetId"] == selected["GachaSetId"]]
            if not any(r["Weight"] > 0 for r in pool):
                raise ValueError("This season has no gift reward set")
            for row in RNG.choices(pool, weights=[r["Weight"] for r in pool], k=count):
                add_rewards(totals, row["Rewards"])
            wallet["points"] -= cost
            wallet["gifts"] += count
        elif route == CLAIM:
            step = wallet["step"] + 1
            spec = next(
                (r for r in mode["PointRewards"] if r["SeasonId"] == season and r["Step"] == step),
                None,
            )
            if not spec or wallet["gifts"] < spec["Points"]:
                raise ValueError("Reach the next NPC gift threshold before claiming its reward")
            add_rewards(totals, spec["Rewards"])
            wallet["step"] = step
        elif route == BOX:
            count = body["Count"]
            spec = box_spec(archive, season)
            if not spec:
                raise ValueError("This season has no archived bottle-cap box")
            spend_caps(user, spec["Price"] * count)
            claimed = set(excluded(profile, spec, items))
            for _ in range(count):
                tiers = [
                    [group for group in tier if any(r["ItemId"] not in claimed for r in group)]
                    for tier in spec["TierItems"]
                ]
                weights = [weight if tier else 0 for tier, weight in zip(tiers, spec["TierProb"])]
                for r in RNG.choice(RNG.choices(tiers, weights=weights, k=1)[0]):
                    ident = r["ItemId"]
                    if ident not in claimed:
                        totals[ident] += r["Amount"]
                        if items[ident]["Type"] in UNIQUE:
                            claimed.add(ident)
    added = [r for i, n in totals.items() for r in deliver(account, profile, source, items, i, n)]
    if added or exchanged or route == BOX:
        user["Cas"] += 1
    return {"AddedItems": added, **({"ExchangeItems": exchanged} if route == EXCHANGE else {})}


def handle(account, route, body, operation_id=None):
    from . import kamazone_preview, kamazone_run

    if account.needs_prologue():
        raise ValueError("Complete the prologue before playing Kama-ZONE")
    fields = {GIFT: {"Count"}, BOX: {"Count"}, SWEEP: {"count"}, MISSIONS: {"missionIds"}}
    body = {} if body is None else body
    if route not in ROUTES or not isinstance(body, dict) or set(body) != fields.get(route, set()):
        raise ValueError("Unexpected Kama-ZONE reward request")
    for key in ("Count", "count"):
        if key in body and not integer(body[key], minimum=1, maximum=1000):
            raise ValueError("Invalid Kama-ZONE purchase or sweep count")
    if route == EXCHANGE:
        source = account.references.read_bytes("static_data_get.bin")
        season = 0
        run = None
    else:
        selected, source = kamazone_preview.selected_source(account)
        season = selected["season_id"]
        run = kamazone_run.matching(account, source, season)
    if route == EXCEPT:
        items, archive = items_and_archive(source)
        return {"ExceptItemSpecIds": excluded(account.profile(), box_spec(archive, season), items)}
    if not operation_id:
        raise ValueError("A Kama-ZONE purchase requires a packet identity")
    encoding = json.dumps([season, route, body], sort_keys=True, separators=(",", ":"))
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS kamazon_wallets (season INTEGER PRIMARY KEY,wallet TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS kamazon_reward_receipts (operation TEXT PRIMARY KEY,request TEXT NOT NULL,reply TEXT NOT NULL)"
        )
        receipt = db.execute(
            "SELECT request,reply FROM kamazon_reward_receipts WHERE operation=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        if receipt:
            if encoding != receipt[0]:
                raise ValueError("Kama-ZONE reward request identity reused")
            reply = json.loads(receipt[1])
        else:
            wallet = season_wallet(account, season)
            reply = action(account, profile, source, season, run, wallet, route, body)
            if route != EXCHANGE:
                db.execute(
                    "INSERT OR REPLACE INTO kamazon_wallets VALUES(?,?)",
                    (season, json.dumps(wallet)),
                )
            if reply["AddedItems"] or route in (MISSIONS, BOX):
                save_profile(account, profile)
            db.execute(
                "INSERT INTO kamazon_reward_receipts VALUES(?,?,?)",
                (operation_id, encoding, json.dumps(reply)),
            )
    if route != EXCHANGE:
        reply.update(kamazone_preview.enter(account, {"IsPartial": False}))
    user = profile["User"]
    reply["User"] = reply.get("User", {}) | {
        k: user[k]
        for k in (
            "Id",
            "Cas",
            "Assets",
            "ItemIdCounter",
            "ItemWeapons",
            "ItemStackables",
            "ItemMiscs",
        )
    }
    if route == MISSIONS:
        reply["UserMission"] = profile["UserMission"]
    if route == BOX:
        for key in ("UserHeavenHoldFarm", "UserStickerPacks"):
            if key in profile:
                reply[key] = profile[key]
    return reply
