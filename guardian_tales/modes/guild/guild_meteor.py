# SPDX-License-Identifier: Apache-2.0
"""Guild meteor views, daily pickaxe claims and persistent solo excavation."""

import json
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import CLIENT
from guardian_tales.settlement.village import integer

from .guild_menu import own_guild
from .raid_static import source_tables

ROUTE = "/guild-meteor/enter"
REFRESH = "/guild-meteor/refresh"
EXCAVATE = "/guild-meteor/excavate"
CLAIM = "/guild-meteor/claim-pickaxe"
READS = (ROUTE, REFRESH)
ROUTES = (*READS, EXCAVATE, CLAIM)
CATALOG = "guild_meteor_entry_catalog.json"


def utc_now():
    return datetime.now(timezone.utc)


def load_catalog(references):
    path = references.directory / CATALOG
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Meteor entry requires a matching external season catalog")
    value = references.json(CATALOG)
    if (
        not isinstance(value, dict)
        or set(value) != {"client", "fresh_local", "seasons"}
        or value["client"] != CLIENT
        or value["fresh_local"] is not True
        or not isinstance(value["seasons"], list)
        or not 1 <= len(value["seasons"]) <= 1000
    ):
        raise ValueError("Invalid local meteor entry policy")
    dates, ids = [], set()
    for row in value["seasons"]:
        if (
            not isinstance(row, dict)
            or set(row) != {"id", "from"}
            or not integer(row["id"], minimum=1)
            or row["id"] in ids
            or not isinstance(row["from"], str)
        ):
            raise ValueError("Invalid meteor season identity")
        stamp = datetime.fromisoformat(row["from"])
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("Meteor season dates require a timezone")
        dates.append((stamp, row["id"]))
        ids.add(row["id"])
    if len({stamp for stamp, _ in dates}) != len(dates):
        raise ValueError("Meteor season dates must be unambiguous")
    return sorted(dates)


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS guild_meteor_progress "
        "(guild_id INTEGER, season_id INTEGER, guild_raid TEXT NOT NULL, "
        "PRIMARY KEY(guild_id, season_id))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS guild_meteor_requests "
        "(operation_id TEXT PRIMARY KEY, guild_id INTEGER, season_id INTEGER, "
        "request TEXT NOT NULL, added_items TEXT NOT NULL)"
    )


@lru_cache(maxsize=2)
def _load_rules(path, stamp, size):
    try:
        table = json.loads(source_tables(path.read_bytes())["guildmeteor"][1])
        return {
            "seasons": {row["Id"]: row for row in table["Seasons"]},
            "meteors": {row["Id"]: row for row in table["Meteors"]},
            "missions": {row["Id"]: row for row in table["Missions"]},
            "rewards": [row["Rewards"] for row in table["PickRewards"]],
            "powers": {table["Constants"]["BasePowerGauge"]}
            | {row["GaugePoint"] for row in table["PowerGauge"]},
            "capacity": table["Constants"]["MaxPickAxeCount"],
        }
    except (KeyError, TypeError) as exc:
        raise ValueError("Invalid guild meteor client data") from exc


def rules(account):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        raise ValueError("Meteor actions require the client static_data_get.bin")
    stat = path.stat()
    return _load_rules(path, stat.st_mtime_ns, stat.st_size)


def current_season(references, now):
    from .meteor_calendar import active

    local = active(references, now)
    if local is not None:
        return local
    return next((sid for stamp, sid in reversed(load_catalog(references)) if stamp <= now), None)


def view(account):
    from .meteor_calendar import active

    if account.needs_prologue():
        raise ValueError("Complete the prologue before entering the guild meteor menu")
    guild = own_guild(account, None)["Guild"]
    if guild is None:
        raise ValueError("Meteor entry requires owned guild membership")
    profile = account.profile()
    saved = profile.get("UserRaid") or {}
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved meteor progress")
    now = utc_now()
    season = current_season(account.references, now)
    if season is None:
        raise ValueError("No local meteor season has started")
    guild_id = guild["Id"]
    previous_season = saved.get("MeteorSeasonId", 0)
    opening_new_local_season = (
        active(account.references, now) == season and previous_season != season
    )
    if not opening_new_local_season and (previous_season or saved.get("MeteorClaimed")):
        if not account.db.execute(
            "SELECT 1 FROM guild_meteor_progress WHERE guild_id=? AND season_id=?",
            (guild_id, previous_season),
        ).fetchone():
            raise ValueError("Cannot reconstruct the imported guild's meteor progress")
    row = account.db.execute(
        "SELECT guild_raid FROM guild_meteor_progress WHERE guild_id=? AND season_id=?",
        (guild_id, season),
    ).fetchone()
    raid = (
        json.loads(row[0])
        if row
        else {
            "GuildId": guild_id,
            "MeteorSeasonId": season,
            "MeteorStatus": [],
            "ExcavationStatus": {},
        }
    )
    player = {"UserId": profile["User"]["Id"], "MeteorSeasonId": season, "MeteorClaimed": []}
    local_pickaxes = raid.pop("LocalPickAxeCount", 0)
    if row or previous_season or opening_new_local_season:
        player["PickAxeCount"] = (
            saved.get("PickAxeCount", 0) if previous_season == season else local_pickaxes
        )
    return profile, {
        "UserRaid": player,
        "GuildRaid": raid,
        "MeteorExcavation": [],
        "AddedItems": [],
    }


def enter(account, request):
    if (
        not isinstance(request, dict)
        or set(request) != {"IsPartial"}
        or type(request["IsPartial"]) is not bool
    ):
        raise ValueError("Meteor entry requires Boolean IsPartial")
    return view(account)[1]


def selected_season(config, raid):
    season = config["seasons"].get(raid["MeteorSeasonId"])
    if season is None:
        raise ValueError("Meteor season is missing from the installed client data")
    return season


def _expiry(counter):
    value = counter.get("ExpireAt")
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid meteor mission expiration")
    deadline = datetime.fromisoformat(value)
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    return deadline


def attendance(account):
    """Credit the current meteor attendance mission after a successful guild check-in."""
    directory = account.references.directory
    if not (directory / CATALOG).is_file() or not (directory / "static_data_get.bin").is_file():
        return {}
    if account.needs_prologue() or own_guild(account, None)["Guild"] is None:
        return {}
    now = utc_now()
    season_id = current_season(account.references, now)
    if season_id is None:
        return {}
    config = rules(account)
    season = selected_season(config, {"MeteorSeasonId": season_id})
    with account.db:
        account.db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        missions = profile.get("UserMission")
        if not isinstance(missions, dict):
            return {}
        counters = missions.setdefault("Event", {})
        if not isinstance(counters, dict):
            raise ValueError("Invalid event mission counters")
        changed = False
        for ident in season["MeteorMissions"]:
            spec = config["missions"][ident]
            if spec["Type"] != "GuildAttendance" or spec["ResetType"] != "Daily":
                continue
            key = str(spec["GroupId"])
            row = counters.get(key)
            if row:
                deadline = _expiry(row)
                if deadline is not None and deadline > now and row.get("Value", 0) >= 1:
                    continue
                if deadline is None and (row.get("Rewarded") or row.get("RewardedIds")):
                    continue
            end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            counters[key] = {
                "Id": spec["GroupId"],
                "Value": 1,
                "Rewarded": False,
                "RewardedIds": [],
                "ExpireAt": end.isoformat(),
            }
            changed = True
        if changed:
            from guardian_tales.campaigns.story_quests import save_profile

            missions["Cas"] = missions.get("Cas", 0) + 1
            save_profile(account, profile)
    return {"UserMission": missions}


def claim(profile, ids, season, config, axes, completed):
    mission = profile.get("UserMission") or {}
    counters = mission.get("Event") or {}
    earned = 0
    for ident in ids:
        if ident not in season["MeteorMissions"]:
            raise ValueError("Unknown pickaxe mission for this season")
        spec = config["missions"][ident]
        counter = counters.get(str(spec["GroupId"]))
        if not isinstance(counter, dict) or not integer(counter.get("Value")):
            raise ValueError("Pickaxe mission progress is missing")
        expires = _expiry(counter)
        if expires and expires <= utc_now():
            raise ValueError("Pickaxe mission has expired")
        claimed = counter.get("RewardedIds") or []
        if counter.get("Rewarded") or ident in claimed:
            continue
        if counter["Value"] < spec["Value"]:
            raise ValueError("Pickaxe mission is incomplete")
        if not completed and axes + earned + spec["PickAxe"] > config["capacity"]:
            continue
        counter["Rewarded"] = True
        counter["RewardedIds"] = [*claimed, ident]
        earned += spec["PickAxe"]
    return earned


def excavate(raid, uid, ident, power, config, axes):
    if axes < 1:
        raise ValueError("Excavation requires a pickaxe")
    if power not in config["powers"]:
        raise ValueError("Unknown meteor power gauge result")
    rocks = raid["MeteorStatus"]
    stone = next((row for row in rocks if row["Id"] == ident), None)
    if stone is None:
        stone = {
            "Id": ident,
            "RemainGauge": config["meteors"][ident]["Durability"],
            "ExtractedAt": None,
        }
        rocks.append(stone)
    remain = stone["RemainGauge"]
    if remain == 0:
        raise ValueError("Meteor has already been extracted")
    now = utc_now().isoformat()
    stone["RemainGauge"] = max(0, remain - power)
    if not stone["RemainGauge"]:
        stone["ExtractedAt"] = now
    member = raid["ExcavationStatus"].setdefault(str(uid), {"Damage": 0, "TryCount": 0})
    member.update(
        MeteorId=ident,
        ExcavateAt=now,
        TryCount=member["TryCount"] + 1,
        Damage=member["Damage"] + min(power, remain),
    )


def handle(account, route, request, operation_id=None):
    if route == ROUTE:
        return enter(account, request)
    if route == REFRESH:
        if (
            not isinstance(request, dict)
            or set(request) - {"MeteorId"}
            or (request.get("MeteorId") is not None and not integer(request["MeteorId"], minimum=1))
        ):
            raise ValueError("Meteor refresh requires a nullable MeteorId")
        result = view(account)[1]
        if request.get("MeteorId") is not None:
            season = selected_season(rules(account), result["GuildRaid"])
            if request["MeteorId"] not in season["Meteors"]:
                raise ValueError("Unknown meteor for this season")
        return {"GuildRaid": result["GuildRaid"]}
    if (
        not isinstance(request, dict)
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
    ):
        raise ValueError("Meteor actions require a request identity")
    if route == EXCAVATE:
        if set(request) != {"Power", "MeteorId"} or not all(
            integer(v, minimum=1) for v in request.values()
        ):
            raise ValueError("Meteor excavation requires MeteorId and Power")
    elif route == CLAIM:
        ids = request.get("missionIds")
        if (
            set(request) != {"missionIds"}
            or not isinstance(ids, list)
            or not 1 <= len(ids) <= 32
            or not all(integer(i, minimum=1) for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Invalid meteor missionIds")
    else:
        raise ValueError("Unknown guild meteor action")

    from guardian_tales.campaigns.story_quests import grant, save_profile

    db = account.db
    config = rules(account)
    encoded = json.dumps([route, request], sort_keys=True, separators=(",", ":"))
    with db:
        db.execute("BEGIN IMMEDIATE")
        profile, result = view(account)
        raid, player = result["GuildRaid"], result["UserRaid"]
        guild_id, season_id = raid["GuildId"], raid["MeteorSeasonId"]
        receipt = db.execute(
            "SELECT guild_id, season_id, request, added_items FROM guild_meteor_requests "
            "WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        if receipt:
            if receipt[:3] != (guild_id, season_id, encoded):
                raise ValueError("Meteor retry conflicts with its earlier request")
            result["AddedItems"] = json.loads(receipt[3])
        else:
            season = selected_season(config, raid)
            if profile.get("UserRaid") is None:
                profile["UserRaid"] = {}
            saved = profile["UserRaid"]
            axes = player.get("PickAxeCount", saved.get("PickAxeCount", 0))
            if not integer(axes):
                raise ValueError("Invalid saved pickaxe balance")
            rewards = 0
            if route == EXCAVATE:
                ident = request["MeteorId"]
                if ident not in season["Meteors"]:
                    raise ValueError("Unknown meteor for this season")
                excavate(raid, player["UserId"], ident, request["Power"], config, axes)
                axes -= 1
                rewards = 1
            extracted = sum(row["RemainGauge"] == 0 for row in raid["MeteorStatus"])
            completed = extracted == len(season["Meteors"])
            if route == CLAIM:
                earned = claim(profile, ids, season, config, axes, completed)
                axes += earned
                if earned:
                    mission = profile["UserMission"]
                    mission["Cas"] = mission.get("Cas", 0) + 1
            if completed:
                rewards += axes
                axes = 0
            if rewards > config["capacity"] + 1 + len(season["MeteorMissions"]):
                raise ValueError("Saved spare pickaxes exceed the convertible capacity")
            if rewards:
                # The public table supplies three individual drops without weights.
                drops = [item for _ in range(rewards) for item in secrets.choice(config["rewards"])]
                result["AddedItems"] = grant(account, profile, drops)["AddedItems"]
            player["PickAxeCount"] = axes
            saved.update(player)
            if "Cas" in saved:
                saved["Cas"] += 1
                player["Cas"] = saved["Cas"]
            save_profile(account, profile)
            db.execute(
                "INSERT INTO guild_meteor_progress VALUES(?,?,?) ON CONFLICT(guild_id,season_id) "
                "DO UPDATE SET guild_raid=excluded.guild_raid",
                (guild_id, season_id, json.dumps(dict(raid, LocalPickAxeCount=axes))),
            )
            db.execute(
                "INSERT INTO guild_meteor_requests VALUES(?,?,?,?,?)",
                (operation_id, guild_id, season_id, encoded, json.dumps(result["AddedItems"])),
            )
        if result["AddedItems"]:
            result["User"] = profile["User"]
        if route == CLAIM:
            result.update(UserMission=profile["UserMission"], DateChanged=False)
        return result
