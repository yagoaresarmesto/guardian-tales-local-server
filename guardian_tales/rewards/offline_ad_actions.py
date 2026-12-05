# SPDX-License-Identifier: Apache-2.0
"""Settle gameplay actions normally unlocked by an ad using the local Ad Pass."""

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.campaigns import story_interactions
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes import garage
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement import legacy_heavenhold
from guardian_tales.settlement.village import MAX_REVISION, MAX_TIME, current_village, integer

GARAGE = "/ad/garage-refill-playcount"
GARAGE_AD_COUNTER = 22
RADAR = "/ad/enable-radar"
LEGACY = "/ad/upgrade-accelerate-heavenhold"
VILLAGE = "/ad/upgrade-accelerate-lobby-village"
ACTIONS = {
    GARAGE: (GARAGE_AD_COUNTER, "AdGarageTicket"),
    LEGACY: (23, "AdBuildingUpgrade"),
    VILLAGE: (23, "AdBuildingUpgrade"),
    RADAR: (24, "AdEnableStageRadar"),
}


class AdUnavailable(ValueError):
    """A valid ad button can no longer be used in the current state."""


@lru_cache(maxsize=2)
def catalog(path, stamp):
    try:
        tables = source_tables(path.read_bytes())
    except (OSError, ValueError):
        return {}, {}
    if not {"counter", "constants"} <= tables.keys():
        return {}, {}
    constants = json.loads(tables["constants"][1])
    counters = {r["Id"]: r for r in json.loads(tables["counter"][1])["PlayCounter"]}
    return constants, counters


def rules(account):
    path = account.references.directory / "static_data_get.bin"
    return catalog(path, path.stat().st_mtime_ns) if path.is_file() else ({}, {})


def enabled(constants, key):
    value = constants.get(key, {})
    return value.get("KakaoGlobal", value.get("Default")) is True


def counter(claimed, kind, now):
    counters = claimed.setdefault("Ad", {}).setdefault("Counters", {})
    ticket = counters.setdefault(str(kind), {})
    deadline = ticket.get("NextDailyReset")
    if deadline and datetime.fromisoformat(deadline) > now:
        # The dungeon cards check this counter before sending a refill request.
        # An imported or previously used offline pass can have today's watch recorded.
        if kind == GARAGE_AD_COUNTER:
            ticket["PlayCount"] = 0
        return ticket
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    ticket.update(
        Type=kind,
        PlayCount=0,
        RefillCount=0,
        NextCharge=None,
        NextDailyReset=midnight.isoformat(),
        PlayLimitUpgradeExpireTime=None,
    )
    return ticket


def account_view(profile, account):
    claimed = profile.get("UserClaimedReward")
    if isinstance(claimed, dict) and "Ad" in claimed:
        constants, specs = rules(account)
        now = datetime.now(timezone.utc)
        for kind, key in ACTIONS.values():
            if kind in specs and enabled(constants, key):
                counter(claimed, kind, now)
    return profile


def target(route, body):
    if route == GARAGE:
        if body not in (None, {}):
            raise ValueError("The Awakening Dungeon ad refill takes no arguments")
        return None
    keys = {"Id", "id", "StageId", "stageId"} if route == RADAR else {"BuildingId", "buildingId"}
    if not isinstance(body, dict) or len(body) != 1 or not body.keys() <= keys:
        raise ValueError("The ad action requires one game ID")
    ident = next(iter(body.values()))
    if not integer(ident, minimum=1):
        raise ValueError("Invalid ad action ID")
    return ident


def construction(account, user, route, ident):
    if route == LEGACY:
        if not legacy_heavenhold.available(account):
            raise AdUnavailable("The original Heavenhold board is unavailable")
        state = legacy_heavenhold.current(account)
        rows, status, resource = state["DeployData"], "WorkType", legacy_heavenhold.RESOURCE
    else:
        state = current_village(account.db)
        if state.get("UserId") != user["Id"]:
            raise AdUnavailable("The village does not belong to this player")
        rows, status, resource = state["Buildings"], "Status", "UserLobbyVillage"
    row = next((row for row in rows if row["Id"] == ident), None)
    if row is None:
        raise AdUnavailable("The building is no longer available")
    return state, row, status, resource


def apply(account, profile, route, ident, now, constants, specs, result):
    user = profile["User"]
    if route == GARAGE:
        ticket = garage.refresh_ticket(user, now)
        amount = specs[1]["RefillAmount"]
        if not integer(amount, minimum=1) or ticket["PlayCount"] < amount:
            raise AdUnavailable("There is room for no additional Awakening Dungeon tickets")
        if not integer(user["Cas"], MAX_REVISION - 1):
            raise ValueError("Account revision overflow")
        ticket["PlayCount"] -= amount
        user["Cas"] += 1
        return True
    if route == RADAR:
        try:
            states, _ = story_interactions.radar_state(account, profile, ident)
        except ValueError as exc:
            raise AdUnavailable(str(exc)) from exc
        if states[str(ident)] & story_interactions.RADAR_FLAG:
            return False
        story_interactions.enable_radar(profile, ident)
        return True
    state, row, status, resource = construction(account, user, route, ident)
    seconds = constants.get("AdBuildingUpgradeLimitSec")
    if not integer(seconds, minimum=1):
        raise ValueError("Missing construction ad duration")
    if (
        row[status] != 1
        or state["WorkerUsingCount"] < 1
        or not integer(row["EndTime"], MAX_TIME, int(now.timestamp()) + seconds + 1)
    ):
        raise AdUnavailable("The building no longer has enough construction time to reduce")
    row["EndTime"] -= seconds
    result["Completed"] = False
    if route == LEGACY:
        legacy_heavenhold.write(account.db, state)
    else:
        if not integer(state["Cas"], MAX_REVISION - 1):
            raise ValueError("Village revision overflow")
        state["Cas"] += 1
        account.db.execute(
            "INSERT INTO village_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
            (json.dumps(state, separators=(",", ":")),),
        )
    result[resource] = state
    return True


def handle(account, route, body, operation_id, now=None):
    if account.needs_prologue() or not isinstance(operation_id, str) or not operation_id:
        raise ValueError("The ad action requires a completed account and request ID")
    ident = target(route, body)
    constants, specs = rules(account)
    kind, key = ACTIONS[route]
    if kind not in specs or not enabled(constants, key):
        raise AdUnavailable("This ad action is unavailable in the installed client data")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    encoded = json.dumps([route, ident], separators=(",", ":"))
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS offline_ad_requests "
            "(id TEXT PRIMARY KEY, request TEXT NOT NULL)"
        )
        prior = db.execute(
            "SELECT request FROM offline_ad_requests WHERE id=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        claimed = profile["UserClaimedReward"]
        result = {"UserClaimedReward": claimed}
        if prior:
            if prior != (encoded,):
                raise ValueError("Ad action request ID reused")
            if route in (LEGACY, VILLAGE):
                state, row, status, resource = construction(account, profile["User"], route, ident)
                result.update({resource: state, "Completed": row[status] != 1})
        else:
            ticket = counter(claimed, kind, now)
            if (
                not integer(ticket.get("PlayCount"))
                or ticket["PlayCount"] >= specs[kind]["PlayLimit"]
            ):
                raise AdUnavailable("The daily allowance for this ad action has been used")
            if apply(account, profile, route, ident, now, constants, specs, result):
                if route != GARAGE:
                    ticket["PlayCount"] += 1
                if "Cas" in claimed:
                    claimed["Cas"] += 1
                save_profile(account, profile)
            db.execute("INSERT INTO offline_ad_requests VALUES(?,?)", (operation_id, encoded))
        if route == GARAGE:
            result["User"] = profile["User"]
        elif route == RADAR:
            result["UserProgress"] = profile["UserProgress"]
        return result
