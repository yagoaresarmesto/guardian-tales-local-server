# SPDX-License-Identifier: Apache-2.0
"""Spend Visitor Event points and claim the earned Backroom friendship milestones."""

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import solo_dungeons
from guardian_tales.modes.guild.punchking_season import timestamp
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards import live_event_rewards
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer

GIFTS = "/my-room/visitor-gifts"
CLAIM = "/my-room/claim-friendship-reward"
ROUTES = (GIFTS, CLAIM)


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)
    if "visitorevents" not in tables or "seasondate" not in tables:
        raise ValueError("The installed reference lacks the Visitor Event calendar")
    data = json.loads(tables["visitorevents"][1])
    periods = {r["Id"]: r for r in json.loads(tables["seasondate"][1])["EventPeriod"]}
    windows = {}
    for row in data.get("VisitorEvents.KakaoGlobal", data.get("VisitorEvents", [])):
        period = periods.get(row["SeasonId"])
        if period and not row.get("Expired") and solo_dungeons.region(period.get("From")):
            end = "RewardUntil" if solo_dungeons.region(period.get("RewardUntil")) else "To"
            windows[row["Id"]] = (timestamp(period, "From"), timestamp(period, end))
    levels = {}
    for row in data["FriendshipLevel"]:
        levels.setdefault(row["EventId"], []).append(row)
    for rows in levels.values():
        rows.sort(key=lambda r: r["Step"])
        if len(rows) != data["Constants"]["MaxLevel"] + 1 or any(
            r["Step"] != i
            or not integer(r.get("Points"), minimum=1)
            or (i > 1 and r["Points"] <= rows[i - 2]["Points"])
            for i, r in enumerate(rows, 1)
        ):
            raise ValueError("Invalid Visitor friendship reward thresholds")
    if data["Constants"].get("BonusDayScale") != 0:
        raise ValueError("Unsupported visitor gift bonus scale")
    return windows, {r["Id"]: r for r in data["Presents"]}, levels


def present(state, friendship, body, presents, now):
    spec = presents.get(body["presentsId"])
    if not spec or spec["EventId"] != state["Id"]:
        raise ValueError("This present belongs to a different visitor")
    count = body["buyCount"]
    weekday = (now.weekday() + 1) % 7  # DateTimeOffset.DayOfWeek starts on Sunday.
    if spec.get("BonusDay") and weekday not in spec["BonusDay"]:
        raise ValueError("This visitor present is available on different weekdays")
    price = spec["Cost"] * count
    increase = spec["FriendshipValue"] * count
    if not integer(price, state["Points"], 1) or not integer(
        increase, INT_MAX - friendship["Points"], 1
    ):
        raise ValueError("Insufficient visitor points or friendship balance overflow")
    if spec["PurchasePeriod"] == "Daily":
        counters = state.setdefault("PurchaseCounter", {})
        if not isinstance(counters, dict):
            raise ValueError("Invalid visitor purchase counters")
        key = str(spec["Id"])
        prior = counters.get(key)
        used = 0
        deadline = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        if prior is not None:
            if (
                not isinstance(prior, dict)
                or not integer(prior.get("Count"))
                or not isinstance(prior.get("NextResetTime"), str)
            ):
                raise ValueError("Invalid visitor purchase counter")
            reset = datetime.fromisoformat(prior["NextResetTime"])
            if reset.utcoffset() is None:
                raise ValueError("Visitor purchase reset time must include the timezone")
            if now < reset:
                used, deadline = prior["Count"], reset
        if used + count > spec["PurchaseLimitCount"]:
            raise ValueError("This order exceeds the visitor's daily gift allowance")
        counters[key] = {"Count": used + count, "NextResetTime": deadline.isoformat()}
    elif spec["PurchasePeriod"] != "None" or spec["PurchaseLimitCount"]:
        raise ValueError("Unsupported visitor gift purchase period")
    state["Points"] -= price
    friendship["Points"] += increase


def claim(account, profile, friendship, rows, data):
    if not rows:
        raise ValueError("No matching visitor friendship rewards")
    points = friendship["Points"]
    claimed = friendship["ClaimedRewardStep"]
    adjusted = max(claimed, len(rows) - 1)
    rewards = []
    for row in rows[:-1]:
        if claimed < row["Step"] and row["Points"] <= points:
            rewards.extend(row["Rewards"])
            claimed = row["Step"]
    # The client measures repeated levels from the last non-repeating threshold.
    # Remove a full interval after each repeat so its red dot and next level agree.
    interval = rows[-1]["Points"] - rows[-2]["Points"]
    repeats = max(0, (points - rows[-2]["Points"]) // interval)
    if repeats:
        if not integer(adjusted, INT_MAX - repeats):
            raise ValueError("Visitor friendship step overflow")
        claimed = adjusted + repeats
        points -= repeats * interval
        rewards.extend(dict(r, Amount=r["Amount"] * repeats) for r in rows[-1]["Rewards"])
    if not rewards:
        raise ValueError("No unclaimed visitor friendship rewards")
    added = []
    user = profile["User"]
    for reward in rewards:
        item = reward["ItemId"]
        spec = data["items"].get(item)
        if not spec:
            raise ValueError("Missing Visitor friendship reward definition")
        if spec["Type"] == "MyRoomMedia":
            if not any(r["ItemId"] == item for r in user["ItemMiscs"]):
                added.append(grant_reward(user, {}, dict(item_id=item, amount=1, storage="misc")))
        else:
            added.extend(live_event_rewards.award(account, profile, data, [reward]))
    friendship.update(Points=points, ClaimedRewardStep=claimed)
    return added


def apply(account, profile, route, body, args):
    data, now = args
    windows, presents, levels = catalog(data["source"])
    ident = body["eventId"]
    events = profile["UserEvent"]
    window = windows.get(ident)
    state = events.get("VisitorEvents", {}).get(str(ident))
    if (
        not window
        or not window[0] <= now <= window[1]
        or not isinstance(state, dict)
        or state.get("Id") != ident
    ):
        raise ValueError("There is no eligible saved Visitor Event in this period")
    friendship = state.get("Friendship")
    if (
        events.get("UserId") != profile["User"]["Id"]
        or not integer(events.get("Cas"), MAX_REVISION - 1)
        or not integer(state.get("Points"))
        or not isinstance(friendship, dict)
        or not integer(friendship.get("Points"))
        or not integer(friendship.get("ClaimedRewardStep"))
    ):
        raise ValueError("Invalid saved Visitor Event balances or ownership")
    if route == GIFTS:
        present(state, friendship, body, presents, now)
        result = {"UserEvent": True}
    else:
        if not integer(profile["User"].get("Cas"), MAX_REVISION - 1):
            raise ValueError("Visitor inventory revision overflow")
        added = claim(account, profile, friendship, levels.get(ident), data)
        profile["User"]["Cas"] += 1
        result = {"UserEvent": True, "User": True, "AddedItems": added}
    events["Cas"] += 1
    save_profile(account, profile)
    return result


def handle(account, route, body, operation_id, now=None):
    fields = {"eventId", "presentsId", "buyCount"} if route == GIFTS else {"eventId"}
    if (
        route not in ROUTES
        or account.needs_prologue()
        or not isinstance(body, dict)
        or set(body) != fields
        or not all(integer(value, minimum=1) for value in body.values())
    ):
        raise ValueError("Invalid Backroom visitor request")
    data = live_event_rewards.definitions(account)
    if not data:
        raise ValueError("Visitor gifts require the matching static reference")
    return solo_dungeons.transact(
        account, route, body, operation_id, apply, (data, now or datetime.now(timezone.utc))
    )
