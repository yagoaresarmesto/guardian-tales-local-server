# SPDX-License-Identifier: Apache-2.0
"""Ordinary live-event point milestones and their event-cash exchange shop."""

from datetime import datetime, timedelta, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.solo_dungeons import transact
from guardian_tales.rewards.inbox import attachments_data, grant_hero
from guardian_tales.rewards.live_event_rewards import award, definitions
from guardian_tales.settlement.village import MAX_REVISION, integer

CLAIM = "/live-event/claim-live-point-rewards"
ALL = "/live-event/claim-all-live-point-rewards"
BUY = "/live-event/buy-items-by-live-event-cash"
FIELDS = {CLAIM: {"Step"}, ALL: set(), BUY: {"BuyShopId", "Count"}}
ROUTES = tuple(FIELDS)


def buy(state, body, shops, now, active_until):
    key, quantity = body["BuyShopId"], body["Count"]
    event = state["Id"]
    spec = shops.get(event, {}).get(key)
    if not spec or (spec.get("PurchaseForEventPeriod") and now > active_until):
        raise ValueError("This item is outside its event shop window")
    price = spec["Cash"] * quantity
    if price > state["Cash"]:
        raise ValueError("Insufficient event cash for this purchase")
    counters = state.setdefault("PurchaseCounter", {})
    if not isinstance(counters, dict):
        raise ValueError("Invalid live-event shop purchase history")
    prior = counters.get(str(key), {"Count": 0, "NextResetTime": None})
    if not isinstance(prior, dict) or not integer(prior.get("Count")):
        raise ValueError("Invalid saved event shop counter")
    used = prior["Count"]
    deadline = None
    if spec["PurchasePeriod"] == "Daily":
        old = prior.get("NextResetTime")
        if old is not None:
            if not isinstance(old, str):
                raise ValueError("Invalid daily shop reset time")
            reset = datetime.fromisoformat(old)
            if reset.utcoffset() is None:
                raise ValueError("Invalid daily shop reset time")
            if now >= reset:
                used = 0
            else:
                deadline = reset
        deadline = deadline or (now.astimezone(timezone.utc) + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    elif spec["PurchasePeriod"] != "None":
        raise ValueError("Unknown event shop purchase period")
    count = used + quantity
    if not integer(count) or (spec["PurchaseLimitCount"] and count > spec["PurchaseLimitCount"]):
        raise ValueError("This order exceeds the remaining stock")
    state["Cash"] -= price
    counters[str(key)] = {
        "Count": count,
        "NextResetTime": deadline.isoformat() if deadline else None,
    }
    return [{**r, "Amount": r["Amount"] * quantity} for r in spec["Rewards"]]


def milestones(state, body, rows):
    previous = state.get("ClaimedRewardStep")
    if not rows or not integer(previous, max(rows)) or not integer(state.get("Points")):
        raise ValueError("Invalid or missing event milestone progress")
    if "Step" in body:
        target = body["Step"]
        if target not in rows or target > previous + 1 or rows[target]["Points"] > state["Points"]:
            raise ValueError("Claim the next earned event milestone")
    else:
        target = max((i for i, r in rows.items() if r["Points"] <= state["Points"]), default=0)
    selections = [rows[i] for i in range(previous + 1, target + 1)]
    if selections:
        cash = state["Cash"] + sum(r.get("RewardCash", 0) for r in selections)
        if not integer(cash):
            raise ValueError("Event cash balance overflow")
        state.update(ClaimedRewardStep=target, Cash=cash)
    return [reward for r in selections for reward in r["Rewards"]]


def grant_event_rewards(account, profile, data, rewards):
    user = profile["User"]
    result = {"User": True, "UserEvent": True, "AddedItems": [], "AddedCharacters": []}
    for r in rewards:
        if "CharacterId" in r:
            rules = attachments_data(data["source"])
            hero = rules[1][r["CharacterId"]]
            if any(
                rules[1][c["CharacterId"]]["OriginId"] == hero["OriginId"]
                for c in user["Characters"]
            ):
                continue
            _, new = grant_hero(account, user, r["CharacterId"], r["Level"], rules)
            result["AddedCharacters"].extend(
                {"CharacterId": c["CharacterId"], "Experience": c["Experience"]} for c in new
            )
        else:
            result["AddedItems"].extend(award(account, profile, data, [r]))
            if data["items"][r["ItemId"]]["Type"] == "StickerPack":
                result["UserStickerPacks"] = True
    if result["AddedItems"] or result["AddedCharacters"]:
        if not integer(user.get("Cas"), MAX_REVISION - 1):
            raise ValueError("Invalid user revision for event rewards")
        user["Cas"] += 1
    return result


def action(account, profile, route, body, args):
    data, now, family, collection = args
    event = body["EventId"]
    window = data[family + "_claims"].get(event)
    events, user = profile["UserEvent"], profile["User"]
    state = events.get(collection, {}).get(str(event))
    if (
        not window
        or not window[0] <= now <= window[1]
        or not isinstance(state, dict)
        or state.get("Id") != event
        or not integer(state.get("Cash"))
        or events.get("UserId") != user["Id"]
        or not integer(events.get("Cas"), MAX_REVISION - 1)
    ):
        raise ValueError("An eligible live-event record is required")
    old_step = state.get("ClaimedRewardStep")
    if "BuyShopId" in body:
        rewards = buy(state, body, data[family + "_shops"], now, data[family + "_active"][event][1])
    else:
        rewards = milestones(state, body, data[family + "_steps"].get(event))
    result = grant_event_rewards(account, profile, data, rewards)
    if "BuyShopId" in body or old_step != state.get("ClaimedRewardStep"):
        events["Cas"] += 1
        save_profile(account, profile)
    return result


def handle_points(account, route, body, operation_id, fields, family, collection, now=None):
    if (
        account.needs_prologue()
        or route not in fields
        or not isinstance(body, dict)
        or set(body) != fields[route] | {"EventId"}
        or not all(integer(v, minimum=1) for v in body.values())
    ):
        raise ValueError("Invalid event point or shop request")
    data = definitions(account)
    if not data:
        raise ValueError("Live-event actions require the matching static data")
    result = transact(
        account,
        route,
        body,
        operation_id,
        action,
        (data, now or datetime.now(timezone.utc), family, collection),
    )
    if result.get("UserStickerPacks") is True:
        result["UserStickerPacks"] = account.profile()["UserStickerPacks"]
    return result


def handle(account, route, body, operation_id, now=None):
    return handle_points(account, route, body, operation_id, FIELDS, "live", "LiveEvents", now)
