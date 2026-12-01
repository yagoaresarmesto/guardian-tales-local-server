# SPDX-License-Identifier: Apache-2.0
"""Reward selection, stage sessions and sweeps for the single-player Rift."""

import json
import math
import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.campaigns.campaign import CHARGED_STAMINA, FREE_GEMS, RESERVE_STAMINA
from guardian_tales.campaigns.story_handles import catalog
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.guild_raid import party_damage_total
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import integer
from guardian_tales.summons.summon_payment import spend_gems, spend_tickets

from . import solo_dungeons as dungeons

BASE = "/rift/"
OPEN, START, LOSS, BEAT, CLEAR, END, SWEEP, REFILL, SELECT, BUY = (
    BASE + suffix
    for suffix in (
        "open-stage/v3",
        "start-stage",
        "add-loss-time",
        "beat-monsters/v3",
        "clear-stage/v2",
        "end-stage",
        "sweep-stage/v2",
        "reset-playcount",
        "set-evolvestone-reward",
        "buy-gnome-gold-dungeon-ticket",
    )
)
FIELDS = {
    OPEN: {"StageId", "Count", "IsBoost"},
    START: {"StageId"},
    LOSS: {"StageId", "LossTime"},
    BEAT: {"StageId", "MonsterHandleNames", "PlayTime"},
    CLEAR: {"StageId", "IsAuto", "Damages"},
    END: {"StageId"},
    SWEEP: {"StageId", "Count", "IsBoost"},
    REFILL: {"EventId"},
    SELECT: {"RiftRewardType", "RiftEvolveStoneReward"},
    BUY: {"Count"},
}
ROUTES = tuple(FIELDS)
GNOME_TICKET = 110008
OPENED, UNLOCKED, CLEARED, BRONZE, SILVER, GOLD, AUTO_GOLD = 1, 2, 4, 32, 64, 128, 256
REWARD_TYPES = (
    "None",
    "Gold",
    "Exp",
    "Item",
    "EvolveNone",
    "EvolveLight",
    "EvolveDarkness",
    "EvolveFire",
    "EvolveEarth",
    "EvolveIce",
    "Shard",
    "MythNone",
    "MythLight",
    "MythDarkness",
    "MythEarth",
    "MythFire",
    "MythIce",
    "RedShard",
)
RNG = random.SystemRandom()


@lru_cache(maxsize=2)
def settings(path, stamp, size):
    tables = source_tables(path.read_bytes())
    counters = json.loads(tables["counter"][1])["PlayCounter"] if "counter" in tables else []
    events = json.loads(tables["s3liveevents"][1])["LiveEvents"] if "s3liveevents" in tables else []
    guardian = json.loads(tables["guardianlevel"][1]) if "guardianlevel" in tables else {}
    return {r["Id"]: r for r in counters}, {r["Id"]: r for r in events}, guardian


def handle(account, route, body, operation_id=None):
    if account.needs_prologue() or not isinstance(body, dict) or set(body) != FIELDS[route]:
        raise ValueError("Invalid Rift request")
    if "Count" in body and not integer(body["Count"], minimum=1, maximum=1000):
        raise ValueError("Invalid Rift play count")
    if any(type(body[k]) is not bool for k in ("IsBoost", "IsAuto") if k in body):
        raise ValueError("Invalid Rift play option")
    stage = None
    if "StageId" in body:
        if not integer(body["StageId"], minimum=1):
            raise ValueError("Invalid Rift stage")
        stage = dungeons.stages(account).get(body["StageId"])
        if not stage or not any(name.startswith("Rift") for name in stage["Event"]):
            raise ValueError("Unknown Rift stage")
    return dungeons.transact(account, route, body, operation_id, action, stage)


def progress_type(value):
    if integer(value, maximum=len(REWARD_TYPES) - 1):
        value = REWARD_TYPES[value]
    if (
        not isinstance(value, str)
        or value not in REWARD_TYPES
        or not value.startswith(("Myth", "Evolve"))
    ):
        raise ValueError("Invalid evolution dungeon reward type")
    return value


def choose_stones(profile, items, body):
    name = progress_type(body["RiftRewardType"])
    choice = body["RiftEvolveStoneReward"]
    if not isinstance(choice, dict) or not {"UniqueStoneId"} <= choice.keys() <= {
        "UniqueStoneId",
        "StoryStoneIds",
    }:
        raise ValueError("Invalid Rift stone selection")
    unique = choice["UniqueStoneId"]
    rares = choice.get("StoryStoneIds", [])
    if rares is None:
        rares = []
    if (
        not integer(unique, minimum=1)
        or not isinstance(rares, list)
        or not all(integer(i, minimum=1) for i in rares)
    ):
        raise ValueError("Invalid Rift stone identifiers")
    if len(rares) > 4 or len(set(rares)) != len(rares):
        raise ValueError("Invalid number of selected story stones")
    myth = name.startswith("Myth")
    element = name.removeprefix("Myth" if myth else "Evolve").lower()
    box_name = ("myth_stone" if myth else "evolve_stone") + "_box_group_" + element
    box = next((i for i in items.values() if i.get("Name") == box_name), {})
    spec = items.get(unique, {})
    if (
        spec.get("Type") != "evolve_stone"
        or spec.get("EvolveGroup") not in box.get("EvolveGroups", [])
        or (myth and rares)
    ):
        raise ValueError("Select a unique stone of the dungeon’s element")
    rare_groups = {g - 100 for g in box.get("EvolveGroups", [])}
    if any(
        items.get(i, {}).get("Type") != "evolve_stone"
        or items[i].get("EvolveGroup") not in rare_groups
        for i in rares
    ):
        raise ValueError("Select story stones of the dungeon’s element")
    choices = profile["UserProgress"].setdefault("RiftEvolveStoneRewards", {})
    choices.pop(str(REWARD_TYPES.index(name)), None)
    choices[name] = dict(choice)
    profile["UserProgress"]["Cas"] += 1


def next_stages(all_stages, stage):
    # Different resource tracks share a chapter. Evolution trials are interleaved
    # with farming stages; explicit clear requirements take precedence.
    peers = [
        s
        for s in all_stages.values()
        if s.get("ChapterId") == stage.get("ChapterId")
        and s.get("RewardType") == stage.get("RewardType")
        and s.get("Event") == stage.get("Event")
        and s.get("EventRiftType") == stage.get("EventRiftType")
        and s["OrderId"] > stage["OrderId"]
    ]
    if not peers:
        return []
    order = min(s["OrderId"] for s in peers)
    return [s for s in peers if s["OrderId"] == order]


def required(stage):
    ids = list(stage.get("ClearedStageIds") or [])
    if stage.get("ClearedStageId"):
        ids.append(stage["ClearedStageId"])
    return ids


def reset_counter(ticket, now):
    if not isinstance(ticket, dict) or not all(
        integer(ticket.get(k)) for k in ("PlayCount", "RefillCount")
    ):
        raise ValueError("Invalid saved Rift counter")
    due = ticket.get("NextDailyReset")
    if not due or datetime.fromisoformat(due.replace("Z", "+00:00")) <= now:
        tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        ticket.update(PlayCount=0, RefillCount=0, NextDailyReset=tomorrow.isoformat())
    return ticket


def event_ticket(profile, event_id, events, now):
    if not integer(event_id, minimum=1) or event_id not in events:
        raise ValueError("Unknown Rift event")
    event = profile["UserEvent"].get("LiveEvents", {}).get(str(event_id))
    if not event or event.get("Id") != event_id:
        raise ValueError("This event Rift is unavailable on the account")
    return reset_counter(event.get("RiftTicket"), now)


def refill(profile, ident, counters, events, now):
    ticket = event_ticket(profile, ident, events, now)
    rule = counters[4]
    used = ticket["PlayCount"]
    num = ticket["RefillCount"]
    if used < rule["PlayLimit"] or num >= rule["RefillLimit"]:
        raise ValueError("Event Rift refill is unavailable")
    user = profile["User"]
    ticket_id, cost = rule.get("RefillTicketId", 0), rule.get("RefillTicketAmount", 1)
    if (
        ticket_id
        and sum(i["Amount"] for i in user["ItemStackables"] if i["ItemId"] == ticket_id) >= cost
    ):
        spend_tickets(user, ticket_id, cost)
    else:
        spend_gems(user, rule["RefillCost"][min(num, len(rule["RefillCost"]) - 1)])
    ticket["RefillCount"] += 1
    ticket["PlayCount"] = max(0, used - rule["RefillAmount"])
    user["Cas"] += 1
    profile["UserEvent"]["Cas"] += 1


def pay(profile, stage, count, boost, counters, events, now):
    user = profile["User"]
    multiplier = stage.get("BoostMultiplier", 1) if boost else 1
    boosted = 0
    if multiplier > 1:
        ticket = reset_counter(user.get("StageBoostTicket"), now)
        limit = counters[10]["PlayLimit"]
        upgrade_end = ticket.get("PlayLimitUpgradeExpireTime")
        if upgrade_end and datetime.fromisoformat(upgrade_end.replace("Z", "+00:00")) > now:
            limit += counters[10].get("PlayLimitUpgrade", 0)
        boosted = min(count, max(0, limit - ticket["PlayCount"]))
        ticket["PlayCount"] += boosted
    if stage.get("EventRiftType"):
        ident = next(
            (i for i, e in events.items() if str(stage["Id"]) in e.get("EventRiftClearDrop", {})), 0
        )
        ticket = event_ticket(profile, ident, events, now)
        rule = counters[4]
        if ticket["PlayCount"] + count > rule["PlayLimit"]:
            raise ValueError("Out of event Rift entries")
        ticket["PlayCount"] += count
        profile["UserEvent"]["Cas"] += 1
    elif stage["ChapterId"] == 420:
        spend_tickets(user, GNOME_TICKET, count)
    cost = stage.get("Stamina", 0) * count
    if cost:
        for item_id in (CHARGED_STAMINA, RESERVE_STAMINA):
            asset = next((a for a in user["Assets"] if a["Id"] == item_id), None)
            if asset is not None:
                used = min(cost, asset["Amount"])
                asset["Amount"] -= used
                asset["Spent"] += used
                cost -= used
        if cost:
            raise ValueError("Insufficient stamina for this Rift")
    user["Cas"] += 1
    return count + boosted * (multiplier - 1)


def draw(table):
    groups = list(table.get("CandidateSet", []))
    candidate = table.get("Candidate")
    if candidate:
        groups.extend([candidate] * RNG.randint(candidate["MinCount"], candidate["MaxCount"]))
    for group in groups:
        rows = group["Items"]
        if rows and (pick := RNG.choices(rows, [v["Probability"] for v in rows])[0]).get("Item"):
            yield pick["Item"]


def rewards(account, profile, stage, rank, rolls, items):
    totals = Counter()
    name = stage.get("RewardType")
    choices = profile["UserProgress"].get("RiftEvolveStoneRewards", {})
    selected = choices.get(name, {})
    if name in REWARD_TYPES and not selected:
        selected = choices.get(str(REWARD_TYPES.index(name)), {})
    for prefix in ("BossRewards_", "EvolveRewards_"):
        table = stage.get(prefix + rank, {})
        for _ in range(rolls):
            for drop in draw(table):
                ident, amount = drop["ItemId"], drop["Amount"]
                spec = items.get(ident, {})
                if spec.get("BoxType") != "EvolveStone":
                    totals[(ident, drop.get("Level", 0))] += amount
                    continue
                options = spec.get("EvolveStones") or [
                    i
                    for i, s in items.items()
                    if s.get("Type") == "evolve_stone"
                    and s.get("EvolveGroup") in spec.get("EvolveGroups", [])
                ]
                preferred = [
                    i
                    for i in [selected.get("UniqueStoneId"), *(selected.get("StoryStoneIds") or [])]
                    if i in options
                ]
                if not options:
                    raise ValueError("No matching stone in this Rift reward box")
                for _ in range(amount):
                    totals[(RNG.choice(preferred or options), 0)] += RNG.randint(
                        spec["MinCount"], spec["MaxCount"]
                    )
    added = []
    for (ident, level), amount in totals.items():
        if items.get(ident, {}).get("Type") == "evolve_stone":
            added.append(
                grant_reward(
                    profile["User"],
                    {},
                    {"item_id": ident, "amount": amount, "storage": "stackable"},
                )
            )
        else:
            # grant_item bounds a single allocation of individual pieces of equipment.
            while amount:
                batch = (
                    min(100, amount)
                    if items.get(ident, {}).get("Type") in ("weapon", "gachaitem")
                    else amount
                )
                added.extend(grant_item(account, profile["User"], ident, batch, level))
                amount -= batch
    return added


def action(account, profile, route, body, stage):
    now = datetime.now(timezone.utc)
    path = account.references.directory / "static_data_get.bin"
    stat = path.stat()
    counters, events, guardian = settings(path, stat.st_mtime_ns, stat.st_size)
    data = catalog(account.references)
    user = profile["User"]
    progress = profile["UserProgress"]
    if route in (BUY, SELECT, REFILL):
        if route == BUY:
            price = data["constants"].get("PaidGoldDungeonTicketPrice")
            if not integer(price, minimum=1):
                raise ValueError("Missing Gnome Gold Dungeon ticket price")
            spend_gems(user, price * body["Count"])
            added = grant_item(account, user, GNOME_TICKET, body["Count"])
            user["Cas"] += 1
            result = {"User": True, "AddedItems": added}
        elif route == SELECT:
            choose_stones(profile, data["items"], body)
            result = {"UserProgress": True}
        else:
            refill(profile, body["EventId"], counters, events, now)
            result = {"User": True, "UserEvent": True}
        save_profile(account, profile)
        return result
    db, ident = account.db, stage["Id"]
    run = dungeons.active(db, "rift", ident)
    states = progress["StageStates"]
    state = states.get(str(ident), 0)
    if route == END:
        if run:
            db.execute("DELETE FROM solo_dungeon_active WHERE mode='rift'")
        return {}
    if not (state & (OPENED | UNLOCKED | CLEARED) or stage.get("IsOpened")) or any(
        not states.get(str(i), 0) & CLEARED for i in required(stage)
    ):
        raise ValueError("This Rift stage is locked")
    if stage.get("AvailableDay") and (now.weekday() + 1) % 7 not in stage["AvailableDay"]:
        raise ValueError("This Rift is closed today")
    if route in (OPEN, START):
        if route == OPEN:
            # Validate the cost against the transaction's private profile. Open does
            # not save it. A clear rechecks and charges the current save atomically.
            pay(profile, stage, body["Count"], body["IsBoost"], counters, events, now)
            run = {
                "started": False,
                "count": body["Count"],
                "boost": body["IsBoost"],
                "loss": 0,
                "played": 0,
                "time": now.isoformat(),
            }
        elif run is None:
            raise ValueError("Open the Rift stage before starting it")
        else:
            if not run["started"]:
                run["time"] = now.isoformat()
            run["started"] = True
        dungeons.save_run(db, "rift", ident, run)
        return (
            {"Tilemap": dungeons.region(stage.get("Tilemap"))}
            if route == OPEN
            else {"Now": run["time"], "SendDamage": True}
        )
    if route != SWEEP and (not run or not run["started"]):
        raise ValueError("Start this Rift stage before reporting results")
    if route == LOSS:
        if not integer(body["LossTime"]) or not integer(run["loss"] + body["LossTime"]):
            raise ValueError("Invalid Rift timer adjustment")
        run["loss"] += body["LossTime"]
        dungeons.save_run(db, "rift", ident, run)
        return {}
    if route == BEAT:
        names, elapsed = body["MonsterHandleNames"], body["PlayTime"]
        if (
            not isinstance(names, list)
            or len(names) > 1024
            or any(not isinstance(n, str) or not 1 <= len(n) <= 200 for n in names)
            or type(elapsed) not in (int, float)
            or not math.isfinite(elapsed)
            or not 0 <= elapsed <= 2147483647
        ):
            raise ValueError("Invalid Rift monster report")
        run["played"] = max(run["played"], elapsed)
        dungeons.save_run(db, "rift", ident, run)
        return {"PlayedTime": run["played"]}
    if route == SWEEP:
        if not state & GOLD:
            raise ValueError("Clear this Rift with gold before sweeping")
        if body["Count"] > guardian.get("Constants", {}).get("MaxSweepCount", 0):
            raise ValueError("Rift sweep exceeds the configured maximum")
        count, boost, rank = body["Count"], body["IsBoost"], "Gold"
    else:
        party_damage_total(body["Damages"])
        count, boost = run["count"], run["boost"]
        elapsed = run["played"] or max(
            0, (now - datetime.fromisoformat(run["time"])).total_seconds() - run["loss"]
        )
        rank = next(
            (
                t["Rank"]
                for t in sorted(stage.get("ClearTime", []), key=lambda t: t["Time"])
                if elapsed <= t["Time"]
            ),
            "Bronze",
        )
    rolls = pay(profile, stage, count, boost, counters, events, now)
    added = rewards(account, profile, stage, rank, rolls, data["items"])
    if route == CLEAR:
        flags = {"Bronze": BRONZE, "Silver": SILVER, "Gold": GOLD}[rank]
        if rank == "Gold" and not state & GOLD and stage["ChapterId"] != 420:
            gems = data["constants"].get("GemsForStageClearGrade", 0)
            if gems:
                added.extend(grant_item(account, user, FREE_GEMS, gems))
        if rank == "Gold" and body["IsAuto"]:
            flags |= AUTO_GOLD
        states[str(ident)] = state | OPENED | UNLOCKED | CLEARED | flags
        for nxt in next_stages(dungeons.stages(account), stage):
            if all(states.get(str(i), 0) & CLEARED for i in required(nxt)):
                key = str(nxt["Id"])
                states[key] = states.get(key, 0) | OPENED
        progress["Cas"] += 1
        db.execute("DELETE FROM solo_dungeon_active WHERE mode='rift'")
    record = profile["UserRecord"]
    # MissionHelper.GetMissionProgressCount indexes RiftClearCount by chapter (401–421).
    chapter = str(stage["ChapterId"])
    counts = record.setdefault("RiftClearCount", {})
    counts[chapter] = counts.get(chapter, 0) + count
    record["Cas"] += 1
    save_profile(account, profile)
    return {
        "User": True,
        "UserProgress": True,
        "UserEvent": True,
        "UserRecord": True,
        "AddedItems": [v for v in added if route != SWEEP or v["ItemId"] not in (70001, 70004)],
        "DropGold": sum(v["Amount"] for v in added if v["ItemId"] == 70001),
        "DropExp": sum(v["Amount"] for v in added if v["ItemId"] == 70004),
    }
