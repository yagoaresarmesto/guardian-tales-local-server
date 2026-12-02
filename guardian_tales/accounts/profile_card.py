# SPDX-License-Identifier: Apache-2.0
"""Read the single local user's profile card and guild-member summary."""

from guardian_tales.modes.guild.guild_menu import SCARECROW_INDIVIDUAL, own_guild
from guardian_tales.modes.guild.guild_menu import read as guild_read

from .profile_stickers import owned_packs
from .profile_stickers import saved as saved_stickers

SUMMARY = "/user/get-user-summary"


def _number(value, label, nullable=False):
    if nullable and value is None:
        return None
    if type(value) is not int or not -0x80000000 <= value <= 0x7FFFFFFF:
        raise ValueError("Invalid saved profile-card " + label)
    return value


def own_profile(account, request):
    if (
        not isinstance(request, dict)
        or set(request) != {"UserId"}
        or type(request["UserId"]) is not int
        or not 1 <= request["UserId"] <= 0x7FFFFFFF
    ):
        raise ValueError("Profile cards require one positive integer UserId")
    profile = account.profile()
    user, record, progress = (profile[k] for k in ("User", "UserRecord", "UserProgress"))
    if not isinstance(user, dict) or type(user.get("Id")) is not int:
        raise ValueError("Invalid saved profile-card user")
    if request["UserId"] != user["Id"]:
        raise ValueError("Only the saved local user's profile card is available")
    if not isinstance(record, dict) or not isinstance(progress, dict):
        raise ValueError("Invalid saved profile-card records")
    return profile


def summary(account, route, request, operation_id=None):
    profile = own_profile(account, request)
    record = profile["UserRecord"]
    guild_view = own_guild(account, None)
    guild = guild_view["Guild"] or {}
    scarecrows = []
    if guild:
        scores = guild_read(account, SCARECROW_INDIVIDUAL, None)["MyScore"]
        scarecrows = [score or 0 for score in scores]
    return {
        "UserSummary": {
            "User": profile["User"],
            "Trophy": _number(record.get("ArenaTrophy", 0), "ArenaTrophy", nullable=True),
            "Rank": _number(record.get("ArenaRank"), "ArenaRank", nullable=True),
            "GuildName": guild.get("Name"),
            "GuildEmblem": guild.get("Emblem"),
            "Scarecrow": scarecrows,
        }
    }


def read(account, request):
    profile = own_profile(account, request)
    user, record, progress = (profile[k] for k in ("User", "UserRecord", "UserProgress"))
    misc = record.get("Misc", {})
    tower = progress.get("TowerInfinity", {})
    if not isinstance(misc, dict) or not isinstance(tower, dict):
        raise ValueError("Invalid saved profile-card records")
    board, stickers = saved_stickers(account.db)
    card = {
        "User": user,
        # The own-profile native callback replaces these with the current
        # representative avatar and device-local badge before rendering.
        "Avatar": None,
        "Badge": None,
        "TowerInfinityFloor": _number(tower.get("Floor"), "floor", nullable=True),
        "SelectedBoard": board,
        "AttachedStickers": stickers,
        "GuildName": None,
        "GuildRaidDamage": 0,
        "Scarecrow": [],
        "UnlockFriend": False,
        "PunchKingScore": None,
        "CoopExpeditionLike": None,
        "RogueChessHighScore": None,
    }
    for key in ("ArenaTrophy", "ArenaRank", "ColosseumTrophy", "ColosseumRank"):
        nullable = key.endswith("Rank")
        card[key] = _number(record.get(key, None if nullable else 0), key, nullable)
    for key in (
        "ChampionArenaHighestRank",
        "ChampionArenaHighestTrophy",
        "DeathMatchHighestRank",
        "DeathMatchHighestTrophy",
    ):
        card[key] = _number(misc.get(key), key, nullable=True)
    return {"UserProfileCard": card, "UserStickerPacks": owned_packs(profile)}
