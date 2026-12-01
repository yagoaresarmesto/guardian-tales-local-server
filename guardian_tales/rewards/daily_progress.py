# SPDX-License-Identifier: Apache-2.0
"""Reconcile today's daily missions against committed gameplay counters and receipts."""

import json
from datetime import datetime, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import solo_dungeons as dungeons
from guardian_tales.rewards.beginner import CHARGED_STAMINA, RESERVE_STAMINA

from . import daily_compass

MODE = "daily-mission-baseline"
WATCH = frozenset(
    {
        "/rift/clear-stage/v2",
        "/rift/sweep-stage/v2",
        "/rift/open-stage/v3",
        "/garage/clear-stage",
        "/garage/sweep-stage",
        "/rogue-chess3/end-stage",
        "/rogue-chess3/sweep/v2",
        "/lobby-village/harvest-all",
        "/guild/claim-guild-daily-attendance",
        "/pasture/donate",
        "/pasture/bond-monster",
        "/pasture/bond-monster-all",
        "/pasture/feed-monster",
        "/pasture/feed-monster/v2",
    }
)
LEDGERS = ("village_harvest_requests", "heavenhold_requests", "tetis_requests")


def metrics(profile):
    user, record = profile["User"], profile["UserRecord"]
    return {
        "UseStamina": sum(
            a.get("Spent", 0)
            for a in user["Assets"]
            if a["Id"] in (CHARGED_STAMINA, RESERVE_STAMINA)
        ),
        "RiftClear": sum(record.get("RiftClearCount", {}).values()),
        "GarageClear": record.get("GarageClearCount", 0),
        "GuildContentStart": sum(record.get("GuildContentStartCount", {}).values()),
        "EnhanceEquip": record.get("EnhanceWeaponCount", 0),
        "BuyShopItem": sum(
            record.get(k, 0)
            for k in ("BuyLobbyShopItemCount", "BuyHeavenHoldShopItemCount", "MarketPurchaseCount")
        ),
    }


def cursors(db):
    present = {
        row[0]
        for row in db.execute("SELECT name FROM sqlite_master WHERE name IN (?,?,?)", LEDGERS)
    }
    return {
        k: db.execute(f"SELECT coalesce(max(rowid),0) FROM {k}").fetchone()[0]
        for k in LEDGERS
        if k in present
    }


def begin_day(account, now):
    # Sign-in should never load/decode the game's static catalog.
    if not (account.references.directory / "static_data_get.bin").is_file():
        return
    day = now.date().toordinal()
    if dungeons.active(account.db, MODE, day) is not None:
        return
    with account.db:
        account.db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        if profile.get("UserMission") and dungeons.active(account.db, MODE, day) is None:
            dungeons.save_run(
                account.db, MODE, day, {"metrics": metrics(profile), "cursors": cursors(account.db)}
            )


def recent(db, before, after):
    from collections import Counter

    delta = Counter()
    for table, last in after.items():
        start = before.get(table, 0)
        if last <= start:
            continue
        if table == "village_harvest_requests":
            delta["HarvestAll"] += db.execute(
                "SELECT count(*) FROM village_harvest_requests WHERE rowid>? AND result!='[]'",
                (start,),
            ).fetchone()[0]
        elif table == "heavenhold_requests":
            by_route = dict(
                db.execute(
                    "SELECT route,count(*) FROM heavenhold_requests WHERE rowid>? GROUP BY route",
                    (start,),
                )
            )
            for route, kind in (
                ("/pasture/donate", "PastureDonationCount"),
                ("/pasture/bond-monster", "BondWithMonster"),
                ("/pasture/bond-monster-all", "BondWithMonster"),
                ("/pasture/feed-monster", "GiveMonsterFood"),
                ("/pasture/feed-monster/v2", "GiveMonsterFood"),
            ):
                delta[kind] += by_route.get(route, 0)
        else:
            for route, encoded in db.execute(
                "SELECT route,request FROM tetis_requests WHERE rowid>? "
                "AND route IN ('/rogue-chess3/end-stage','/rogue-chess3/sweep/v2')",
                (start,),
            ):
                body = json.loads(encoded)
                delta["RogueChessClear"] += (
                    int(body["EndStageInfo"]["IsCleared"])
                    if route.endswith("end-stage")
                    else body["Count"]
                )
    return delta


def refresh(account, profile, data, now, guild_attendance=False):
    mission = profile["UserMission"]
    daily = mission.get("Daily") or {}
    date = now.date()
    changed_date = str(daily.get("Date", ""))[:10] != date.isoformat()
    if changed_date:
        mission["Daily"] = daily = {
            "Date": now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
            "Scores": 0,
            "Rewarded": 0,
            "Counters": {},
        }
    counters = daily["Counters"]
    current, pointers = metrics(profile), cursors(account.db)
    state = {"metrics": current, "cursors": pointers}
    old = dungeons.active(account.db, MODE, date.toordinal())
    delta = recent(account.db, old["cursors"], pointers) if old else {}
    if old:
        delta.update({k: max(0, v - old["metrics"].get(k, v)) for k, v in current.items()})
    for row in data["daily"].values():
        key, kind = str(row["Id"]), row["Type"]
        count = counters.get(key) or {}
        value = count.get("Value", 0)
        value = min(row["Value"], value + delta.get(kind, 0)) if value < row["Value"] else value
        if kind == "SignIn":
            value = max(value, 1)
        if kind == "GuildAttendance" and guild_attendance:
            value = max(value, 1)
        if value > count.get("Value", 0):
            counters[key] = {
                "Id": 0,
                "Rewarded": False,
                "RewardedIds": None,
                "ExpireAt": None,
                **count,
                "Value": value,
            }
    if old != state:
        dungeons.save_run(account.db, MODE, date.toordinal(), state)
    return changed_date


def read(account, now=None, *, attendance=False, data=None):
    now = now or datetime.now(timezone.utc)
    if data is None:
        data = daily_compass.rules(account)
    with account.db:
        account.db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        mission = profile["UserMission"]
        if not data or not mission or account.needs_prologue():
            return mission
        before = json.dumps(mission, sort_keys=True)
        refresh(account, profile, data, now, attendance)
        if json.dumps(mission, sort_keys=True) != before:
            mission["Cas"] += 1
            save_profile(account, profile)
        if (profile.get("UserEvent") or {}).get("ReturnEvent"):
            from . import live_event_rewards, return_event

            events = live_event_rewards.definitions(account)
            if events and return_event.refresh(account, profile, events, now):
                save_profile(account, profile)
        return mission
