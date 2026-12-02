# SPDX-License-Identifier: Apache-2.0
"""Giant Capsule Machine draws and its empty-capsule shop."""

import random
from datetime import datetime, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.solo_dungeons import transact
from guardian_tales.rewards.live_event_rewards import award, definitions
from guardian_tales.settlement.village import MAX_REVISION, integer

DRAW = "/live-event/claim-giant-gacha-machine-draw-rewards"
BUY = "/live-event/claim-giant-gacha-machine-giveaway-reward"
FIELDS = {DRAW: {"Count", "MachineId"}, BUY: {"GiveawayId"}}
ROUTES = tuple(FIELDS)
RNG = random.SystemRandom()


def action(account, profile, route, body, args):
    data, now = args
    key = body["EventId"]
    events = profile["UserEvent"]
    window = data["gacha_events"].get(key)
    state = events.get("GiantGachaMachineEvents", {}).get(str(key))
    if (
        not window
        or not window[0] <= now <= window[1]
        or not isinstance(state, dict)
        or state.get("Id") != key
        or events.get("UserId") != profile["User"]["Id"]
        or not integer(events.get("Cas"), MAX_REVISION - 1)
        or not integer(state.get("Coin"))
        or not integer(state.get("Capsule"))
        or not isinstance(state.get("PurchasedGiveawayCount"), dict)
    ):
        raise ValueError("An eligible Giant Capsule Machine event is required")
    result = {"User": True, "UserEvent": True, "AddedCharacters": []}
    if route == DRAW:
        count = body["Count"]
        pool = data["gacha_machines"].get((key, body["MachineId"]))
        if not pool or state["Coin"] < count or not integer(state["Capsule"] + count):
            raise ValueError("A stock machine and enough voucher coins are required")
        drawn = RNG.choices(pool, weights=[r["Probability"] for r in pool], k=count)
        result["Capsules"] = [r["CapsuleId"] for r in drawn]
        rewards = [reward for capsule in drawn for reward in capsule["Rewards"]]
        state["Coin"] -= count
        state["Capsule"] += count
    else:
        spec = data["gacha_shop"].get(key, {}).get(body["GiveawayId"])
        offer = str(body["GiveawayId"])
        purchases = state["PurchasedGiveawayCount"]
        bought = purchases.get(offer, 0)
        if (
            not spec
            or not integer(bought, spec["PurchasableCount"] - 1)
            or state["Capsule"] < spec["Price"]
        ):
            raise ValueError("This Giant Capsule Machine prize is unavailable")
        state["Capsule"] -= spec["Price"]
        purchases[offer] = bought + 1
        rewards = spec["Rewards"]
    result["AddedItems"] = award(account, profile, data, rewards)
    if result["AddedItems"]:
        if not integer(profile["User"].get("Cas"), MAX_REVISION - 1):
            raise ValueError("Invalid user revision for Giant Capsule Machine rewards")
        profile["User"]["Cas"] += 1
    events["Cas"] += 1
    save_profile(account, profile)
    return result


def handle(account, route, body, operation_id, now=None):
    if (
        account.needs_prologue()
        or route not in FIELDS
        or not isinstance(body, dict)
        or set(body) != FIELDS[route] | {"EventId"}
        or not all(integer(value, minimum=1) for value in body.values())
        or route == DRAW
        and body["Count"] not in (1, 10)
    ):
        raise ValueError("Invalid Giant Capsule Machine request")
    data = definitions(account)
    if not data:
        raise ValueError("The Giant Capsule Machine requires matching live-event data")
    return transact(
        account, route, body, operation_id, action, (data, now or datetime.now(timezone.utc))
    )
