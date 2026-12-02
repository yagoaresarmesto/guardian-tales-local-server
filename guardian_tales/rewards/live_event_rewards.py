# SPDX-License-Identifier: Apache-2.0
"""Attendance calendars and Roadmap claims from the matching Global event catalog."""

import json
import secrets
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import is_imported
from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import solo_dungeons as dungeons
from guardian_tales.modes.guild.punchking_season import timestamp
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.modes.kamazone.kamazone_economy import deliver
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import MAX_REVISION, integer

ATTENDANCE = "/live-event/claim-attendance-day-rewards"
NODE = "/live-event/claim-roadmap-point-rewards"
SELECTED = "/live-event/claim-roadmap-point-selected-rewards"
EXCHANGE = "/live-event/claim-roadmap-point-remaining-rewards"
ROUTES = (ATTENDANCE, NODE, SELECTED, EXCHANGE)


@lru_cache(maxsize=1)
def catalog(path, stamp, size):
    source = path.read_bytes()
    tables = source_tables(source)

    def table(key):
        return json.loads(tables[key][1]) if key in tables else {}

    roadmap = table("s3roadmapevents")
    attendance = table("liveevent")
    bingo = table("s3bingoevents")
    marble = table("s3marbleevents")
    gacha = table("s3gachaevents")
    roulette = table("turntable")
    live = table("s3liveevents")
    returning = table("s3returnevents")
    quiz = table("quizevents")
    web = table("webevents")
    periods = {r["Id"]: r for r in table("seasondate").get("EventPeriod", [])}

    def schedules(data, key, reward_period):
        result = {}
        for r in data.get(key + ".KakaoGlobal", data.get(key, [])):
            dates = periods.get(r["SeasonId"], {})
            end = (
                "RewardUntil"
                if reward_period and dungeons.region(dates.get("RewardUntil"))
                else "To"
            )
            if dungeons.region(dates.get("From")) and dungeons.region(dates.get(end)):
                result[r["Id"]] = (timestamp(dates, "From"), timestamp(dates, end), r)
        return result

    nodes = {}
    for r in roadmap.get("RoadmapPointRewards", []):
        nodes.setdefault(r["EventId"], {})[r["NodeId"]] = r
    rounds = {}
    lines = {}
    for r in bingo.get("BingoRounds", []):
        rounds.setdefault(r["EventId"], {})[r["Round"]] = r
    for r in bingo.get("BingoPatternCompleteRewards", []):
        lines.setdefault((r["EventId"], r["Round"]), []).append(r)

    def event_rows(rows, index):
        events = {}
        for row in rows:
            events.setdefault(row["EventId"], {})[row[index]] = row
        return events

    def web_rows(section, index):
        # Both Yutnori tables spell the item identifier "itemid" on disk.
        rows = web.get(section, [])
        for row in rows:
            for reward in row["Rewards"]:
                reward["ItemId"] = reward.pop("itemid")
        return event_rows(rows, index)

    machines = {}
    for row in gacha.get("GiantGachaMachineDrawRewards", []):
        machines.setdefault((row["EventId"], row["MachineId"]), []).append(row)
    quiz_rewards = {}
    for row in quiz.get("QuizEventRewards", []):
        quiz_rewards.setdefault((row["EventId"], row["RewardsType"]), []).append(row)
    for rows in quiz_rewards.values():
        rows.sort(key=lambda r: r["Step"])
    return {
        "web_active": schedules(web, "WebEvents", False),
        "web_claims": schedules(web, "WebEvents", True),
        "web_steps": web_rows("PointRewards", "Step"),
        "web_shops": web_rows("Shops", "ShopId"),
        "quiz_play": schedules(quiz, "QuizEvents", False),
        "quiz_claim": schedules(quiz, "QuizEvents", True),
        "quiz_questions": {r["Id"]: r for r in quiz.get("QuizEventSets", [])},
        "quiz_rewards": quiz_rewards,
        "play_limits": {r["Id"]: r["PlayLimit"] for r in table("counter").get("PlayCounter", [])},
        "live_active": schedules(live, "LiveEvents", False),
        "live_claims": schedules(live, "LiveEvents", True),
        "live_steps": event_rows(live.get("LivePointRewards", []), "Step"),
        "live_shops": event_rows(live.get("Shops", []), "ShopId"),
        "roulette_events": schedules(roulette, "TurntableEvents", False),
        "roulette_prizes": event_rows(roulette.get("TurntableRewards", []), "Id"),
        "gacha_events": schedules(gacha, "GiantGachaMachineEvents", True),
        "gacha_machines": machines,
        "gacha_shop": event_rows(gacha.get("GiantGachaMachineGiveawayRewards", []), "GiveawayId"),
        "marble_events": schedules(marble, "MarbleEvents", True),
        "marble_constants": marble.get("MarbleConstants", {}),
        "marble_tiles": {r["Order"]: r["Type"] for r in marble.get("MarbleTiles", [])},
        "marble_laps": event_rows(marble.get("MarbleLapsRewards", []), "Laps"),
        "marble_basic": event_rows(marble.get("MarbleBasicRewards", []), "Phase"),
        "marble_monopolies": event_rows(marble.get("MarbleMonopolyRewards", []), "Type"),
        "bingo_events": schedules(bingo, "BingoEvents", True),
        "bingo_rounds": rounds,
        "bingo_cells": {r["Id"]: r["Rewards"] for r in bingo.get("BingoCellRewards", [])},
        "bingo_patterns": {r["Id"]: set(r["Pattern"]) for r in bingo.get("BingoPatterns", [])},
        "bingo_lines": lines,
        "roadmaps": schedules(roadmap, "RoadmapEvents", True),
        "attendance": schedules(attendance, "AttendanceEvents", False),
        "returns": schedules(returning, "ReturnEvents", False),
        "return_days": {
            (r["EventId"], r["Day"]): r["Rewards"] for r in returning.get("ReturnDayRewards", [])
        },
        "return_shop": {r["Id"]: r for r in returning.get("ReturnShop", [])},
        "return_missions": {r["Id"]: r for r in returning.get("Missions", [])},
        "evo_chapters": {
            r["ChapterId"] for r in table("stages") if "RiftEvolve" in (r.get("Event") or [])
        },
        "nodes": nodes,
        "constants": roadmap.get("Constants", {}),
        "days": {
            (r["EventId"], r["Day"]): r["Rewards"]
            for r in attendance.get("AttendanceDayRewards", [])
        },
        "items": {r["Id"]: r for r in table("items")},
        "source": source,
    }


def definitions(account):
    path = account.references.directory / "static_data_get.bin"
    if path.is_file():
        stat = path.stat()
        return catalog(path, stat.st_mtime_ns, stat.st_size)
    return None


def signup_age(account, now):
    if (
        is_imported(account.db)
        or not account.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='guest'"
        ).fetchone()
    ):
        return None
    row = account.db.execute("SELECT created_at FROM guest WHERE id=1").fetchone()
    return (
        (now.date() - datetime.fromisoformat(row[0]).astimezone(timezone.utc).date()).days
        if row
        else None
    )


def enroll_attendance(account, profile, now=None):
    """Offer the current new-player calendar to a genuinely new local guest."""
    if account.needs_prologue() or is_imported(account.db):
        return profile
    now = now or datetime.now(timezone.utc)
    data = definitions(account)
    if not data or not data["attendance"]:
        return profile
    age = signup_age(account, now)
    eligible = [
        key
        for key, (start, end, r) in data["attendance"].items()
        if start <= now <= end
        and r.get("Target") == "New"
        and age is not None
        and 0 <= age < r["ValidWIthinDays"]
    ]
    if not any(
        str(key) not in profile["UserEvent"].get("AttendanceEvents", {}) for key in eligible
    ):
        return profile
    with account.db:
        account.db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        events = profile["UserEvent"]
        rows = events.setdefault("AttendanceEvents", {})
        missing = [key for key in eligible if str(key) not in rows]
        for key in missing:
            rows[str(key)] = {
                "Id": key,
                "ClaimedRewardDay": 0,
                "LastAttendanceDate": "2000-01-01T00:00:00+00:00",
            }
        if missing:
            events["Cas"] += 1
            save_profile(account, profile)
        return profile


def award(account, profile, data, rewards):
    result = []
    for reward in rewards:
        item, amount = reward["ItemId"], reward["Amount"]
        spec = data["items"][item]
        if spec["Type"] in {"MyRoomMedia", "PrincessAppearance"}:
            user = profile["User"]
            if not any(r["ItemId"] == item for r in user["ItemMiscs"]):
                result.append(grant_reward(user, {}, dict(item_id=item, amount=1, storage="misc")))
        elif spec.get("BoxType") == "DropItemList" and spec.get("DropItems", {}).keys() == {
            "FixedItems"
        }:
            fixed = [{**r, "Amount": r["Amount"] * amount} for r in spec["DropItems"]["FixedItems"]]
            result.extend(award(account, profile, data, fixed))
        elif spec.get("BoxType") == "Weapon" and spec.get("ExclusiveProbability") == 1:
            # A Legend exclusive box awards the evolved grade of a summonable
            # weapon. Only the base grade carries Summonable in the item table.
            eligible_families = {
                (r["ExclusiveCharacterId"], r["NameWithoutRarity"])
                for r in data["items"].values()
                if r.get("Type") == "weapon"
                and r.get("ExclusiveCharacterId")
                and r.get("NameWithoutRarity")
                and r.get("Summonable")
                and r.get("Limited") is False
            }
            pool = [
                r["Id"]
                for r in data["items"].values()
                if r.get("Type") == "weapon"
                and r.get("ExclusiveCharacterId")
                and (
                    r.get("Summonable")
                    or (r["ExclusiveCharacterId"], r.get("NameWithoutRarity")) in eligible_families
                )
                and r.get("Limited") is False
                and r.get("Rarity") == spec["Rarity"]
                and r.get("OriginRarity") == spec["OriginRarity"]
                and spec["WeaponType"] in ("All", r.get("WeaponType"))
            ]
            if not pool:
                raise ValueError("No matching exclusive weapon in the event box")
            for _ in range(amount):
                result.extend(grant_item(account, profile["User"], secrets.choice(pool)))
        elif spec["Type"] == "weapon":
            result.extend(
                grant_item(
                    account,
                    profile["User"],
                    item,
                    amount,
                    reward.get("Level", reward.get("level", 0)),
                )
            )
        else:
            result.extend(deliver(account, profile, data["source"], data["items"], item, amount))
    return result


def roadmap_claim(data, state, route, body):
    nodes = data["nodes"].get(state["Id"], {})
    points = state.get("Points")
    saved = state.get("ClaimedRewardNodeIds")
    if (
        not nodes
        or not integer(points)
        or not isinstance(saved, list)
        or not all(integer(k, minimum=1) and k in nodes for k in saved)
    ):
        raise ValueError("Invalid saved Roadmap points or nodes")
    owned = set(saved)
    if route == EXCHANGE:
        if owned != nodes.keys():
            raise ValueError("Complete the reward path before exchanging remaining points")
        constants = data["constants"]
        groups, remainder = divmod(points, constants["RemainRoadmapPointExchangePerPoint"])
        if not groups:
            return []
        state["Points"] = remainder
        return [
            {"ItemId": 70001, "Amount": groups * constants["RemainRoadmapPointExchangeGoldRate"]}
        ]

    selected = [body["NodeId"]] if route == NODE else body["NodeIds"]
    if (
        not isinstance(selected, list)
        or not 1 <= len(selected) <= len(nodes)
        or not all(integer(k, minimum=1) and k in nodes for k in selected)
        or len(set(selected)) != len(selected)
    ):
        raise ValueError("Choose distinct catalogued Roadmap nodes")
    # A branch opens through any claimed predecessor. Native multi-selection can
    # send the dictionary in display order, so traverse the selected paths.
    remaining = set(selected) - owned
    reachable = {next(iter(nodes))}
    for k in owned:
        reachable.update(nodes[k].get("NextNodeIds") or ())
    while remaining:
        unlocked = remaining & reachable
        if not unlocked:
            raise ValueError("A selected Roadmap node has no claimed path")
        for k in unlocked:
            reachable.update(nodes[k].get("NextNodeIds") or ())
        remaining -= unlocked
    new = [k for k in selected if k not in owned]
    cost = sum(nodes[k]["Cost"] for k in new)
    if cost > points:
        raise ValueError("Insufficient Roadmap points for the selected nodes")
    state["Points"] -= cost
    saved.extend(new)
    return [reward for k in new for reward in nodes[k]["Rewards"]]


def claim(account, profile, route, body, args):
    data, now = args
    events = profile["UserEvent"]
    key = body["EventId"]
    attendance = route == ATTENDANCE
    window = data["attendance" if attendance else "roadmaps"].get(key)
    state = events.get("AttendanceEvents" if attendance else "RoadmapEvents", {}).get(str(key))
    if not window or not window[0] <= now <= window[1] or not state or state.get("Id") != key:
        raise ValueError("The account has no eligible event in its claim period")
    if events.get("UserId") != profile["User"]["Id"] or not integer(
        events.get("Cas"), MAX_REVISION - 1
    ):
        raise ValueError("Invalid saved event ownership or revision")
    if attendance:
        spec = window[2]
        day = body["Day"]
        previous = state.get("ClaimedRewardDay")
        if not integer(day, spec["Days"], 1) or not integer(previous, spec["Days"]):
            raise ValueError("Unknown event attendance day")
        age = signup_age(account, now)
        if (
            age is not None
            and spec.get("Target") == "New"
            and not 0 <= age < spec["ValidWIthinDays"]
        ):
            raise ValueError("The new-player attendance period has ended")
        if day <= previous:
            rewards = []
        else:
            last = datetime.fromisoformat(state["LastAttendanceDate"]).astimezone(timezone.utc)
            if day != previous + 1 or last.date() >= now.date():
                raise ValueError("Claim one sequential attendance reward per day")
            rewards = data["days"].get((key, day))
            if not rewards:
                raise ValueError("No stock reward for this attendance day")
            state.update(
                ClaimedRewardDay=day,
                LastAttendanceDate=now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ).isoformat(),
            )
    else:
        rewards = roadmap_claim(data, state, route, body)
    added = award(account, profile, data, rewards)
    if rewards:
        events["Cas"] += 1
        profile["User"]["Cas"] += int(bool(added))
        save_profile(account, profile)
    return {"User": True, "UserEvent": True, "AddedItems": added, "AddedCharacters": []}


def handle(account, route, body, operation_id, now=None):
    fields = {NODE: {"NodeId"}, SELECTED: {"NodeIds"}, EXCHANGE: set(), ATTENDANCE: {"Day"}}
    if (
        account.needs_prologue()
        or route not in fields
        or not isinstance(body, dict)
        or set(body) != fields[route] | {"EventId"}
        or not integer(body.get("EventId"), minimum=1)
    ):
        raise ValueError("Invalid live-event claim")
    data = definitions(account)
    if not data:
        raise ValueError("Live-event claims require the matching static data")
    now = now or datetime.now(timezone.utc)
    return dungeons.transact(account, route, body, operation_id, claim, (data, now))
