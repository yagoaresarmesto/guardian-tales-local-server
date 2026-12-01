# SPDX-License-Identifier: Apache-2.0
"""Returning-player days, mission points and limited shop purchases."""

from datetime import datetime, timedelta, timezone

from guardian_tales.accounts.snapshots import is_imported
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import solo_dungeons as dungeons
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer

from . import daily_progress, live_event_rewards

DAY = "/return-event/claim-day-rewards"
MISSION = "/return-event/claim-mission"
SHOP = "/return-event/claim-point-rewards"
ROUTES = (DAY, MISSION, SHOP)
BASELINE = "return-event-missions"


def moment(stamp):
    if not isinstance(stamp, str):
        raise ValueError("Invalid returning-player date")
    value = datetime.fromisoformat(stamp)
    if value.utcoffset() is None:
        raise ValueError("Returning-player dates need a timezone")
    return value.astimezone(timezone.utc)


def qualified(profile, spec):
    required = spec.get("TargetRequireQuestId")
    return not required or any(
        q.get("Id") == required and integer(q.get("Grade"))
        for q in profile["UserProgress"]["QuestProgresses"]
    )


def enroll(account, last_login, now):
    # Imported profiles may preserve their original ReturnEvent. Their local
    # first sign-in cannot establish an absence on the original account.
    if not last_login or account.needs_prologue() or is_imported(account.db):
        return
    absent = (now - moment(last_login)).days
    if absent <= 0:
        return
    data = live_event_rewards.definitions(account)
    if not data:
        return
    for since, until, spec in data["returns"].values():
        if not since <= now <= until or absent < spec["ReturnDaysMin"]:
            continue
        with account.db:
            account.db.execute("BEGIN IMMEDIATE")
            profile = account.profile()
            events = profile["UserEvent"]
            old = events.get("ReturnEvent")
            if old:
                previous = data["returns"].get(old.get("Id"))
                if (
                    not previous
                    or old["Id"] == spec["Id"]
                    or now
                    < moment(old["DateStart"])
                    + timedelta(days=previous[2]["Days"] + previous[2]["RewardDays"])
                ):
                    return
            if not qualified(profile, spec):
                return
            events["ReturnEvent"] = {
                "Id": spec["Id"],
                "UserId": profile["User"]["Id"],
                "InactiveDays": absent,
                "DateStart": now.isoformat(),
                "ClaimedRewardDay": 0,
                "LastAttendanceDate": "2000-01-01T00:00:00+00:00",
                "Point": 0,
                "Purchase": {},
            }
            events["Cas"] += 1
            refresh(account, profile, data, now)
            save_profile(account, profile)
        return


def on_login(account, profile, last_login, now):
    if not mission_state(account, profile, now):
        enroll(account, last_login, now)


def mission_state(account, profile, now):
    if not (profile.get("UserEvent") or {}).get("ReturnEvent"):
        return {}
    data = live_event_rewards.definitions(account)
    if not data or not eligible(profile, data, now):
        return {}
    with account.db:
        account.db.execute("BEGIN IMMEDIATE")
        profile = account.profile()
        if refresh(account, profile, data, now):
            save_profile(account, profile)
        return {"UserMission": profile["UserMission"]}


def eligible(profile, data, now, shop=False):
    events = profile.get("UserEvent") or {}
    state = events.get("ReturnEvent") or {}
    if not isinstance(state, dict):
        return None
    window = data["returns"].get(state.get("Id"))
    if (
        not window
        or state.get("UserId") != events.get("UserId")
        or events.get("UserId") != profile["User"]["Id"]
    ):
        return None
    since, until, spec = window
    try:
        start = moment(state.get("DateStart"))
    except ValueError:
        return None
    duration = spec["Days"] + (spec["RewardDays"] if shop else 0)
    if (
        not since <= start <= until
        or not start <= now < start + timedelta(days=duration)
        or not integer(state.get("InactiveDays"), minimum=spec["ReturnDaysMin"])
        or not qualified(profile, spec)
    ):
        return None
    return spec


def refresh(account, profile, data, now):
    """Reconcile only locally observed activity since this return started."""
    spec = eligible(profile, data, now)
    if not spec:
        return False
    values = daily_progress.metrics(profile)
    record = profile["UserRecord"]
    values["SummonAll"] = record.get("SummonCharacterCount", 0) + record.get("SummonWeaponCount", 0)
    values["EvoRiftClear"] = sum(
        record.get("RiftClearCount", {}).get(str(i), 0) for i in data["evo_chapters"]
    )
    pointers = daily_progress.cursors(account.db)
    saved = profile["UserEvent"]["ReturnEvent"]
    today = now.date().isoformat()
    current = {"start": saved["DateStart"], "day": today, "values": values, "cursors": pointers}
    old = dungeons.active(account.db, BASELINE, spec["Id"]) or {}
    if current == old:
        return False
    dungeons.save_run(account.db, BASELINE, spec["Id"], current)
    delta = {}
    if old.get("start") == current["start"]:
        delta = {k: max(0, v - old["values"].get(k, v)) for k, v in values.items()}
        delta["RogueChessClear"] = daily_progress.recent(account.db, old["cursors"], pointers).get(
            "RogueChessClear", 0
        )
    next_day = (
        (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    )
    mission = profile["UserMission"]
    grouped = {
        r["GroupId"]: r for r in data["return_missions"].values() if r["EventId"] == spec["Id"]
    }
    changed = False
    for group, r in grouped.items():
        key = str(group)
        existing = mission["Event"].get(key)
        day = r["ResetType"] == "Daily"
        row = dict(existing or {})
        if day and row.get("ExpireAt") and moment(row["ExpireAt"]) <= now:
            row = {}
        increment = delta.get(r["Type"], 0) if not day or old.get("day") == today else 0
        if not row:
            row = {
                "Id": group,
                "Value": 0,
                "Rewarded": False,
                "RewardedIds": [],
                "ExpireAt": next_day if day else None,
            }
        row["Value"] += increment
        if row != existing:
            mission["Event"][key] = row
            changed = True
    if changed:
        mission["Cas"] += 1
    return changed


def mission_rewards(profile, data, state, ids, now):
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 512
        or not all(integer(k, minimum=1) for k in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Choose distinct returning-player mission IDs")
    rows = data["return_missions"]
    rewards, points = [], 0
    for key in ids:
        spec = rows.get(key)
        if not spec or spec["EventId"] != state["Id"]:
            raise ValueError("Mission belongs to another return event")
        count = profile["UserMission"]["Event"].get(str(spec["GroupId"])) or {}
        previous = count.get("RewardedIds") or []
        if key in previous:
            continue
        if (
            count.get("Value", 0) < spec["Value"]
            or spec["ResetType"] == "Daily"
            and count.get("ExpireAt")
            and moment(count["ExpireAt"]) <= now
        ):
            raise ValueError("Complete the returning-player mission before claiming")
        count["RewardedIds"] = [*previous, key]
        count["Rewarded"] = all(
            r["Id"] in count["RewardedIds"]
            for r in rows.values()
            if r["EventId"] == state["Id"] and r["GroupId"] == spec["GroupId"]
        )
        points += spec["ReturnPointRewards"]
        rewards.extend(spec["Rewards"])
    if points:
        if not integer(state.get("Point"), INT_MAX - points):
            raise ValueError("Invalid returning-player point balance")
        state["Point"] += points
        profile["UserMission"]["Cas"] += 1
    return rewards


def apply(account, profile, route, body, args):
    data, now = args
    spec = eligible(profile, data, now, shop=route == SHOP)
    if not spec or not integer(profile["UserEvent"].get("Cas"), MAX_REVISION - 1):
        raise ValueError("This account has no eligible returning-player event")
    state = profile["UserEvent"]["ReturnEvent"]
    stale = False
    if route == MISSION and isinstance(body.get("missionIds"), list):
        for key in body["missionIds"]:
            row = data["return_missions"].get(key) if integer(key, minimum=1) else None
            if row and row["EventId"] == spec["Id"] and row["ResetType"] == "Daily":
                previous = profile["UserMission"]["Event"].get(str(row["GroupId"])) or {}
                if previous.get("ExpireAt") and moment(previous["ExpireAt"]) <= now:
                    stale = True
    updated = refresh(account, profile, data, now)
    if route == DAY:
        day = body["day"]
        if not integer(day, 7, 1) or not integer(state.get("ClaimedRewardDay"), 7):
            raise ValueError("Unknown return attendance day")
        rewards = []
        if day > state["ClaimedRewardDay"]:
            if (
                day != state["ClaimedRewardDay"] + 1
                or moment(state["LastAttendanceDate"]).date() >= now.date()
            ):
                raise ValueError("Claim one sequential return attendance reward per day")
            rewards = data["return_days"].get((spec["Id"], day))
            if not rewards:
                raise ValueError("No matching return attendance reward")
            state.update(
                ClaimedRewardDay=day,
                LastAttendanceDate=now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ).isoformat(),
            )
    elif route == MISSION:
        rewards = [] if stale else mission_rewards(profile, data, state, body["missionIds"], now)
    else:
        key, n = body["rewardId"], body["amount"]
        item = data["return_shop"].get(key) if integer(key, minimum=1) else None
        if not item or item["EventId"] != spec["Id"] or not integer(n, minimum=1):
            raise ValueError("Unknown returning-player shop item or quantity")
        limit = item["ExchangeLimitCount"]
        if item.get("UseDynamicLimit"):
            limit += min(state["InactiveDays"], spec["ReturnDaysMax"]) - spec["ReturnDaysMin"]
        purchases = state.get("Purchase")
        if (
            not isinstance(purchases, dict)
            or not integer(purchases.get(str(key), 0), limit)
            or purchases.get(str(key), 0) + n > limit
            or not integer(state.get("Point"), minimum=item["Price"] * n)
        ):
            raise ValueError("Insufficient returning-player points or remaining stock")
        state["Point"] -= n * item["Price"]
        purchases[str(key)] = purchases.get(str(key), 0) + n
        rewards = [{**r, "Amount": r["Amount"] * n} for r in item["Rewards"]]
    added = live_event_rewards.award(account, profile, data, rewards)
    if rewards:
        profile["UserEvent"]["Cas"] += 1
        profile["User"]["Cas"] += int(bool(added))
    if rewards or updated:
        save_profile(account, profile)
    result = {
        "User": True,
        "UserEvent": True,
        "UserMission": True,
        "AddedItems": added,
        "AddedCharacters": [],
    }
    if route == MISSION:
        result["DateChanged"] = stale
    return result


def handle(account, route, body, operation_id, now=None):
    fields = {DAY: {"day"}, MISSION: {"missionIds"}, SHOP: {"rewardId", "amount"}}
    if (
        route not in fields
        or not isinstance(body, dict)
        or set(body) != fields[route]
        or account.needs_prologue()
    ):
        raise ValueError("Invalid returning-player request")
    data = live_event_rewards.definitions(account)
    if not data:
        raise ValueError("Returning-player rewards require the matching static data")
    return dungeons.transact(
        account, route, body, operation_id, apply, (data, now or datetime.now(timezone.utc))
    )
