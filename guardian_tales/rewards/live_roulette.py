# SPDX-License-Identifier: Apache-2.0
"""Spin the stock collaboration roulette with the saved local paid-gem balance."""

import random
from datetime import datetime, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.solo_dungeons import transact
from guardian_tales.rewards.live_event_rewards import award, definitions
from guardian_tales.settlement.village import MAX_REVISION, integer
from guardian_tales.summons.summon_payment import PAID_GEMS

ROUTE = "/live-event/turntable-draw"
RNG = random.SystemRandom()


def prize_weights(pool):
    fixed = sum(row["Probability"] for row in pool if row["IsFixedProbability"])
    ordinary = sum(row["Probability"] for row in pool if not row["IsFixedProbability"])
    # Costumes retain their published percentage until only costumes remain.
    return [
        r["Probability"] if r["IsFixedProbability"] else r["Probability"] * (100 - fixed) / ordinary
        for r in pool
    ]


def spin(account, profile, route, body, args):
    data, now = args
    event, count = body["eventId"], body["count"]
    window = data["roulette_events"].get(event)
    events, user = profile["UserEvent"], profile["User"]
    state = events.get("TurntableEvents", {}).get(str(event))
    if (
        not window
        or not window[0] <= now <= window[1]
        or not isinstance(state, dict)
        or state.get("Id") != event
        or events.get("UserId") != user["Id"]
        or not integer(events.get("Cas"), MAX_REVISION - 1)
        or not integer(user.get("Cas"), MAX_REVISION - 1)
    ):
        raise ValueError("An eligible Lucky Roulette wheel is required")
    prizes = data["roulette_prizes"][event]
    claimed = state.get("ClaimedRewards")
    if (
        not isinstance(claimed, list)
        or not all(integer(k, minimum=1) and k in prizes for k in claimed)
        or len(claimed) != len(set(claimed))
        or count > len(prizes) - len(claimed)
    ):
        raise ValueError("Too few unclaimed roulette prizes or invalid saved wheel")
    prices = window[2]["CostPaidGem"]
    if len(prices) != len(prizes):
        raise ValueError("Incomplete roulette price schedule")
    cost = sum(prices[len(claimed) : len(claimed) + count])
    if cost:
        rows = [r for r in user["Assets"] if r["Id"] == PAID_GEMS]
        if (
            len(rows) != 1
            or not integer(rows[0].get("Amount"), minimum=cost)
            or not integer(rows[0].get("Spent"), MAX_REVISION - cost)
        ):
            raise ValueError("Insufficient saved paid gems for these spins")
        rows[0]["Amount"] -= cost
        rows[0]["Spent"] += cost
    pool = [row for key, row in prizes.items() if key not in claimed]
    won, rewards = [], []
    for _ in range(count):
        selected = RNG.choices(pool, weights=prize_weights(pool), k=1)[0]
        pool.remove(selected)
        won.append(selected["Id"])
        rewards.extend(selected["Rewards"])
    claimed.extend(won)
    added = award(account, profile, data, rewards)
    user["Cas"] += int(bool(cost or added))
    events["Cas"] += 1
    save_profile(account, profile)
    result = {"User": True, "UserEvent": True, "RewardsTurntableIds": won, "AddedItems": added}
    if any(data["items"][r["ItemId"]]["Type"] == "StickerPack" for r in rewards):
        result["UserStickerPacks"] = True
    return result


def handle(account, route, body, operation_id, now=None):
    if (
        account.needs_prologue()
        or route != ROUTE
        or not isinstance(body, dict)
        or set(body) != {"eventId", "count"}
        or not all(integer(value, minimum=1) for value in body.values())
    ):
        raise ValueError("Invalid Lucky Roulette request")
    data = definitions(account)
    if not data:
        raise ValueError("Lucky Roulette requires matching live-event data")
    result = transact(
        account, route, body, operation_id, spin, (data, now or datetime.now(timezone.utc))
    )
    if result.get("UserStickerPacks") is True:
        result["UserStickerPacks"] = account.profile()["UserStickerPacks"]
    return result
