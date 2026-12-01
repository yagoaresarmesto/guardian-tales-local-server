# SPDX-License-Identifier: Apache-2.0
"""Calendar, scores and event currency for the single-player Unexplored Expedition."""

import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import solo_dungeons as dungeons
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.modes.kamazone.kamazone_economy import deliver
from guardian_tales.settlement.village import integer

from . import expedition, progression

BASE = "/unexplored-expedition/"
ENTER = BASE + "enter"
END = BASE + "end-battle"
BUY = BASE + "buy-shop-item"
CLAIM = BASE + "claim-rank-reward"
MINE = BASE + "get-my-ranking"
TOP = BASE + "get-top-rankings"
DOT = "/content-book/unexplored-expedition-red-dot"
READS = (DOT, MINE, TOP)
ROUTES = (*READS, ENTER, END, BUY, CLAIM)
RESOURCE = "UserUnexploredExpedition"
DOT_FIELDS = ("SeasonId", "SeasonClaimed", "PlayEarnedEventCoin")


def utc_now():
    return datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def catalog(path, stamp, size):
    source = path.read_bytes()
    tables = source_tables(source)
    if "unexploredexpeditionevents" not in tables:
        return None
    data = json.loads(tables["unexploredexpeditionevents"][1])
    periods = {r["Id"]: r for r in json.loads(tables["seasondate"][1])["EventPeriod"]}
    seasons = []
    stage_ids = set()
    for spec in data["Seasons"]:
        dates = periods[spec["SeasonId"]]
        start, end, until = (
            datetime.fromisoformat(dungeons.region(dates[k])) for k in ("From", "To", "RewardUntil")
        )
        seasons.append((start, end, until, spec))
        stage_ids.add(spec["StageId"])
    return {
        "source": source,
        "seasons": sorted(seasons, key=lambda row: row[0], reverse=True),
        "stages": {r["Id"]: r for r in json.loads(tables["stages"][1]) if r["Id"] in stage_ids},
        "items": {r["Id"]: r for r in json.loads(tables["items"][1])},
        "rules": data,
    }


def window(account):
    path = account.references.directory / "static_data_get.bin"
    if path.is_file():
        stat = path.stat()
        data = catalog(path, stat.st_mtime_ns, stat.st_size)
        now = utc_now()
        for start, end, until, season in (data or {}).get("seasons", []):
            if start <= now <= until:
                return data, season, now <= end
    return None, None, False


def state(profile, season, progress):
    saved = (progress or {}).get("wallet") or profile.get(RESOURCE)
    if saved and saved.get("SeasonId") == season:
        return saved
    return {
        "UserId": profile["User"]["Id"],
        "SeasonId": season,
        "ShopPurchaseCounts": {},
        "SeasonClaimed": False,
        "EventCoinBalance": 0,
        "PlayEarnedEventCoin": 0,
    }


def ranking(profile, best):
    user = profile["User"]
    if best <= 0:
        return None
    return {
        "UserId": user["Id"],
        "UserName": user["Name"],
        "Value": best,
        "Ranking": 1,
        "Avatar": (profile.get("GuildMember") or {}).get("Avatar"),
    }


def handle(account, route, body, operation_id=None):
    body = {} if body is None else body
    fields = {
        ENTER: {"IsPartial"},
        END: {"PlayTime", "KillScore", "PartySwitchingCount", "Survivors"},
        BUY: {"ShopId", "count"},
        CLAIM: set(),
        **dict.fromkeys(READS, set()),
    }
    if not isinstance(body, dict) or set(body) != fields.get(route):
        raise ValueError("Invalid Unexplored Expedition request")
    if route == ENTER and type(body["IsPartial"]) is not bool:
        raise ValueError("Unexplored Expedition entry requires Boolean IsPartial")
    if route != DOT and account.needs_prologue():
        raise ValueError("Complete the prologue before playing Unexplored Expedition")
    profile = account.profile()
    if (
        route == DOT
        and not (profile.get(RESOURCE) or {}).get("SeasonId")
        and not account.db.execute(
            "SELECT 1 FROM solo_dungeon_active WHERE mode LIKE 'unexplored-%' LIMIT 1"
        ).fetchone()
    ):
        return {"SeasonId": 0, "SeasonClaimed": False, "PlayEarnedEventCoin": 0}
    data, season, playing = window(account)
    ident = season["Id"] if season else 0
    row = dungeons.active(account.db, mode(ident), ident) or {}
    saved = state(profile, ident, row)
    if route == DOT:
        return {key: saved[key] for key in DOT_FIELDS}
    if route == ENTER and not season:
        return {RESOURCE: saved, "IsPartial": False}
    if route in (TOP, MINE):
        best = row.get("score", 0)
        record = ranking(profile, best)
        if route == MINE:
            return {"MyScore": best, "MyRanking": 1 if record else None, "NextTierEntryScore": 0}
        return {"MyEntry": record, "Rankings": [record] if record else []}
    if not season:
        raise ValueError("No current Unexplored Expedition season or claim period")
    result = dungeons.transact(account, route, body, operation_id, action, (data, season, playing))
    result[RESOURCE] = state(
        account.profile(), ident, dungeons.active(account.db, mode(ident), ident)
    )
    return result


def mode(ident):
    return f"unexplored-{ident}"


def rewards(account, profile, data, drops, count=1):
    added = []
    for drop in drops:
        ident, amount = drop["ItemId"], drop["Amount"] * count
        spec = data["items"][ident]
        if spec["Type"] == "relic":
            added.extend(progression.make_relic(profile["User"], spec) for _ in range(amount))
        else:
            added.extend(deliver(account, profile, data["source"], data["items"], ident, amount))
    if added:
        user = profile["User"]
        user["Cas"] = user.get("Cas", 0) + 1
    return added


def action(account, profile, route, body, context):
    data, season, playing = context
    ident = season["Id"]
    rules = data["rules"]
    progress = dungeons.active(account.db, mode(ident), ident)
    current = state(profile, ident, progress)
    result = {}
    if route == ENTER:
        if progress is None:
            progress = {"score": 0}
        result["IsPartial"] = False
    elif progress is None:
        raise ValueError("Enter this Unexplored Expedition before playing or claiming rewards")
    elif route == END:
        if not playing:
            raise ValueError("Unexplored Expedition battles ended for this season")
        stage = data["stages"][season["StageId"]]
        parts = expedition.battle_score(
            body, stage["Time"], stage["PartyCount"], rules["Constants"]
        )
        total = sum(parts.values())
        best = progress["score"]
        result.update(parts, TotalScore=total, NewRecord=total > best)
        if total > best:
            progress["score"] = total
        earned = min(
            max(0, season["EventCoinPlayLimit"] - current["PlayEarnedEventCoin"]),
            total // season["EventCoinExchangeMagnification"],
        )
        current["EventCoinBalance"] += earned
        current["PlayEarnedEventCoin"] += earned
    elif route == BUY:
        shop, count = body["ShopId"], body["count"]
        if not integer(shop, minimum=1) or not integer(count, minimum=1):
            raise ValueError("Invalid event shop quantity or selection")
        offer = next(
            (r for r in rules["Shop"] if (r["EventId"], r["ShopId"]) == (ident, shop)), None
        )
        purchased = current["ShopPurchaseCounts"].get(str(shop), 0)
        if not offer or purchased + count > offer["PurchaseLimitCount"]:
            raise ValueError("Unexplored Expedition shop selection unavailable")
        cost = offer["Cash"] * count
        if current["EventCoinBalance"] < cost:
            raise ValueError("Insufficient Unexplored Expedition coins")
        result.update(
            AddedItems=rewards(account, profile, data, offer["Rewards"], count), User=True
        )
        current["EventCoinBalance"] -= cost
        current["ShopPurchaseCounts"][str(shop)] = purchased + count
    elif route == CLAIM:
        if playing or progress["score"] <= 0 or current["SeasonClaimed"]:
            raise ValueError("No available Unexplored Expedition ranking reward")
        tier = next(
            (
                r
                for r in rules["Ranks"]
                if r["EventId"] == ident and r["RankRange"][0] <= 1 <= r["RankRange"][1]
            ),
            None,
        )
        if not tier:
            raise ValueError("This Unexplored Expedition season has no local rank reward")
        result.update(AddedItems=rewards(account, profile, data, tier["SeasonRewards"]), User=True)
        current["SeasonClaimed"] = True
    progress["wallet"] = current
    dungeons.save_run(account.db, mode(ident), ident, progress)
    if RESOURCE in profile:
        profile[RESOURCE] = current
    if RESOURCE in profile or result.get("User"):
        save_profile(account, profile)
    return result
