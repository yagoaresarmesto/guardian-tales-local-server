# SPDX-License-Identifier: Apache-2.0
"""Use the native Ad Pass and daily inbox rewards on the local server."""

import json
import random
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_loot import grant_item
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables

INIT = "/ad/init-inbox"
CLAIM = "/ad/get-inbox-reward"


@lru_cache(maxsize=2)
def reward_pool(path, stamp):
    try:
        row = source_tables(path.read_bytes()).get("constants")
    except (OSError, ValueError):
        return None
    if row:
        settings = json.loads(row[1]).get("AdInboxRewardItems")
        if settings:
            return settings["Default"]["Candidate"]["Items"]
    return None


def rules(account):
    path = account.references.directory / "static_data_get.bin"
    return reward_pool(path, path.stat().st_mtime_ns) if path.is_file() else None


def account_view(profile):
    user = profile.get("User")
    options = user.get("Options") if isinstance(user, dict) else None
    if isinstance(options, dict) and isinstance(options.get("AccountBuffs"), dict):
        buffs = dict(options["AccountBuffs"], AdBypass="2099-12-31T23:59:59+00:00")
        return dict(profile, User=dict(user, Options=dict(options, AccountBuffs=buffs)))
    return profile


def handle(account, route, body, operation_id=None, now=None):
    if body not in (None, {}) or account.needs_prologue():
        raise ValueError("Advertising inbox accepts no arguments after the prologue")
    pool = rules(account)
    if not pool:
        if route == INIT:
            return {"UserRecord": account.profile()["UserRecord"]}
        raise ValueError("Advertising inbox rewards need matching client data")

    today = (
        (now or datetime.now(timezone.utc))
        .astimezone(timezone.utc)
        .replace(hour=0, minute=0, second=0, microsecond=0)
    )
    with hero_transaction(account.db):
        profile = account.profile()
        claimed = profile.setdefault("UserClaimedReward", {})
        ad = claimed.setdefault("Ad", {})
        inbox = ad.get("Inbox") or {}
        saved = inbox.get("Date")
        current = (
            saved and datetime.fromisoformat(saved).astimezone(timezone.utc).date() == today.date()
        )
        changed = not current
        if changed:
            drop = random.choices(pool, weights=[row["Probability"] for row in pool])[0]["Item"]
            inbox = {
                "Date": today.isoformat(),
                "Rewards": [dict(drop, CharacterId=0, Level=0, EventId=None)],
                "Ticket": {
                    "Type": 21,
                    "PlayCount": 0,
                    "RefillCount": 0,
                    "NextCharge": None,
                    "NextDailyReset": (today + timedelta(days=1)).isoformat(),
                    "PlayLimitUpgradeExpireTime": None,
                },
            }
            ad["Inbox"] = inbox
        result = {"UserClaimedReward": claimed, "UserRecord": profile["UserRecord"]}
        if route == CLAIM:
            added = []
            user = profile["User"]
            if not inbox["Ticket"]["PlayCount"]:
                for item in inbox["Rewards"]:
                    added.extend(grant_item(account, user, item["ItemId"], item["Amount"]))
                inbox["Ticket"]["PlayCount"] = 1
                user["Cas"] += 1
                changed = True
            result.update(User=user, AddedItems=added)
        if changed:
            if "Cas" in claimed:
                claimed["Cas"] += 1
            save_profile(account, profile)
        return result
