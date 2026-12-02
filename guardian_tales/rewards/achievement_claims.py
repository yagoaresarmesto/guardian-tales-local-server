# SPDX-License-Identifier: Apache-2.0
"""Claim retained Seasonal Achievement missions, point rewards and trophies."""

import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.guild_menu import local_guild, saved_member
from guardian_tales.modes.guild.punchking_season import timestamp
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.modes.solo_dungeons import region, transact
from guardian_tales.settlement.village import MAX_REVISION, integer

from .challenges import grant_reward
from .live_event_rewards import award, definitions

MISSIONS = "/achievement/claim-missions"
REWARDS = "/achievement/claim-rewards"
GUILD_REWARDS = "/achievement/claim-guild-rewards"
TROPHY = "/achievement/unlock-trophy"
ROUTES = (MISSIONS, REWARDS, GUILD_REWARDS, TROPHY)

# These objectives store a clear flag rather than the measured score or time.
CLEAR_COUNTERS = {
    "ArcadeClimbingScore",
    "ArcadeDeliveryScore",
    "ArcadeScore",
    "ArenaTrophy",
    "BossRushScore",
    "ColosseumTrophy",
    "DeathMatchTrophy",
    "ElementalTowerAnyOneManClear",
    "ElementalTowerHitCountClear",
    "ElementalTowerNoDamageClear",
    "ElementalTowerPartyLimitClear",
    "EventStageNoDamageClear",
    "EventStageNoHitClear",
    "ExpeditionExorcismClear",
    "ExpeditionNoSupportSkillClear",
    "ExpeditionRareHeroClear",
    "ExpeditionScore",
    "GuildMeteorScore",
    "KamazonBenefitClear",
    "KamazonCoinSpent",
    "KamazonCurseClear",
    "KamazonDifficultyClear",
    "PunchKingScore",
    "RogueChessFloor",
    "TowerOneManClear",
    "WinterSurvivalTimeAttack",
    "WorldFullClear",
}


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)
    if "achievements" not in tables or "seasondate" not in tables:
        raise ValueError("Seasonal Achievement claims require the installed calendar")
    data = json.loads(tables["achievements"][1])
    periods = json.loads(tables["seasondate"][1]).get("EventPeriod", [])
    ranges = {
        r["Id"]: (timestamp(r, "From"), timestamp(r, "To"))
        for r in periods
        if region(r.get("From")) and region(r.get("To"))
    }
    return (
        {r["Id"]: ranges[r["SeasonId"]] for r in data["Seasons"] if r["SeasonId"] in ranges},
        {r["Id"]: r for r in data["Missions"]},
        sorted(data["Rewards"], key=lambda r: r["Point"]),
        sorted(data.get("GuildRewards", []), key=lambda r: r["Point"]),
        {r["Id"]: r for r in data["TrophyData"]},
        ranges,
    )


def counter(record, spec):
    saved = record["Missions"].get(str(spec["GroupId"]))
    if (
        not isinstance(saved, dict)
        or saved.get("Id") != spec["GroupId"]
        or not integer(saved.get("Value"))
        or type(saved.get("Rewarded", False)) is not bool
        or not isinstance(saved.get("RewardedIds", []), list)
        or not all(integer(i, minimum=1) for i in saved.get("RewardedIds", []))
    ):
        raise ValueError("No matching saved Seasonal Achievement mission counter")
    return saved


def rewarded(saved, ident):
    return saved.get("Rewarded", False) or ident in saved.get("RewardedIds", [])


def settle_rewards(account, profile, data, earned):
    added = []
    user = profile["User"]
    for row in earned:
        for item in row["Rewards"]:
            ident = item["ItemId"]
            spec = data["items"][ident]
            if spec["Type"] in {"PrincessAppearance", "SettlerSummon"}:
                if spec["Type"] == "SettlerSummon" and spec["SettlerId"] in (
                    (profile.get("UserLobbyVillage") or {}).get("SettlerIds") or []
                ):
                    continue
                if not any(r["ItemId"] == ident for r in user["ItemMiscs"]):
                    added.append(
                        grant_reward(user, {}, dict(item_id=ident, amount=1, storage="misc"))
                    )
            else:
                added.extend(award(account, profile, data, [item]))
    return added


def guild_achievement(member, season, points):
    if not member:
        raise ValueError("Guild Achievement rewards require local guild membership")
    saved = member.get("Achievement")
    if saved is not None and (
        not isinstance(saved, dict)
        or not integer(saved.get("Id"))
        or not integer(saved.get("Points"))
        or not integer(saved.get("Rewarded"), saved["Points"])
    ):
        raise ValueError("Invalid saved guild Achievement points")
    if not saved or saved["Id"] != season:
        if not points:
            raise ValueError("The local guild has no matching seasonal contribution")
        saved = {"Id": season, "Points": 0, "Rewarded": 0}
        member["Achievement"] = saved
    if points:
        if not integer(saved["Points"] + points) or not integer(
            member.get("Cas"), MAX_REVISION - 1
        ):
            raise ValueError("Local guild Achievement progress overflow")
        saved["Points"] += points
        member["Cas"] += 1
    return saved


def claim(account, profile, route, body, args):
    (seasons, missions, rewards, guild_rewards, trophies, periods), data, now = args
    player = profile["UserAchievement"]
    user = profile["User"]
    if not isinstance(player, dict) or type(player.get("ASId")) is not int:
        raise ValueError("No saved Seasonal Achievement season")
    season = player["ASId"]
    period = seasons.get(season)
    if (
        not period
        or not period[0] <= now <= period[1]
        or player.get("UserId") != user["Id"]
        or not integer(player.get("Cas"), MAX_REVISION)
        or not integer(player.get("Points"))
        or not integer(player.get("Rewarded"), player["Points"])
        or not isinstance(player.get("Missions"), dict)
        or not isinstance(player.get("Trophies"), list)
    ):
        raise ValueError("No valid Seasonal Achievement record in its claim period")
    changed = False
    added = []
    result = {"User": True, "UserAchievement": True}
    if route == MISSIONS:
        points = 0
        for ident in body["MissionIds"]:
            spec = missions.get(ident)
            if not spec or spec["ASId"] != season:
                raise ValueError("Unknown mission in the saved Achievement season")
            saved = counter(player, spec)
            if rewarded(saved, ident):
                continue
            window = periods.get(spec["SeasonDateId"])
            threshold = 1 if spec["Type"] in CLEAR_COUNTERS else max(1, spec.get("Value", 0))
            if not window or not window[0] <= now <= window[1] or saved["Value"] < threshold:
                raise ValueError("Seasonal Achievement mission is unavailable or incomplete")
            saved.setdefault("RewardedIds", []).append(ident)
            points += spec["Point"]
        if not integer(player["Points"] + points):
            raise ValueError("Seasonal Achievement points overflow")
        player["Points"] += points
        changed = points > 0
        if points and any(r["ASId"] == season for r in guild_rewards):
            member = saved_member(profile)
            if member:
                guild_achievement(member, season, points)
                result["GuildMember"] = True
    elif route in (REWARDS, GUILD_REWARDS):
        guild = route == GUILD_REWARDS
        member = saved_member(profile) if guild else None
        record = guild_achievement(member, season, 0) if guild else player
        if body["Points"] > record["Points"]:
            raise ValueError("Seasonal Achievement points have not been earned")
        earned = [
            row
            for row in (guild_rewards if guild else rewards)
            if row["ASId"] == season and record["Rewarded"] < row["Point"] <= body["Points"]
        ]
        if earned:
            added = settle_rewards(account, profile, data, earned)
            for item in added:
                kind = data["items"][item["ItemId"]]["Type"]
                if kind == "farmblueprint":
                    result["UserHeavenHoldFarm"] = True
                elif kind == "StickerPack":
                    result["UserStickerPacks"] = True
            record["Rewarded"] = earned[-1]["Point"]
            if guild:
                if not integer(member.get("Cas"), MAX_REVISION - 1):
                    raise ValueError("Local guild Achievement revision exhausted")
                member["Cas"] += 1
            changed = True
        if guild:
            result["GuildMember"] = True
    else:
        ident = body["TrophyId"]
        spec = trophies.get(ident)
        if not spec or spec["ASId"] != season:
            raise ValueError("Unknown trophy in the saved Achievement season")
        if ident not in player["Trophies"]:
            mission = missions[spec["ClaimedMissionId"]]
            if not rewarded(counter(player, mission), mission["Id"]):
                raise ValueError("Claim the trophy's mission first")
            player["Trophies"].append(ident)
            changed = True
    if changed:
        if (
            route != GUILD_REWARDS
            and player["Cas"] == MAX_REVISION
            or added
            and not integer(user.get("Cas"), MAX_REVISION - 1)
        ):
            raise ValueError("Seasonal Achievement revision exhausted")
        if route != GUILD_REWARDS:
            player["Cas"] += 1
        if added:
            user["Cas"] += 1
        save_profile(account, profile)
    return {**result, "AddedItems": added}


def handle(account, route, body, operation_id, now=None):
    fields = {
        MISSIONS: "MissionIds",
        REWARDS: "Points",
        GUILD_REWARDS: "Points",
        TROPHY: "TrophyId",
    }
    field = fields.get(route)
    if not field or account.needs_prologue() or not isinstance(body, dict) or set(body) != {field}:
        raise ValueError("Invalid Seasonal Achievement request")
    value = body[field]
    if route == MISSIONS:
        if (
            not isinstance(value, list)
            or not 1 <= len(value) <= 512
            or not all(integer(i, minimum=1) for i in value)
            or len(set(value)) != len(value)
        ):
            raise ValueError("Choose distinct Seasonal Achievement mission IDs")
    elif not integer(value, minimum=1):
        raise ValueError("Invalid Seasonal Achievement reward or trophy")
    data = definitions(account)
    if not data:
        raise ValueError("Seasonal Achievement claims require the matching static data")
    result = transact(
        account,
        route,
        body,
        operation_id,
        claim,
        (catalog(data["source"]), data, now or datetime.now(timezone.utc)),
    )
    if result.get("GuildMember"):
        result["Guild"] = local_guild(result["GuildMember"], account.db)
    return result
