# SPDX-License-Identifier: Apache-2.0
"""Play an eligible preserved Marble board with the matching event's rewards."""

import random
from datetime import datetime, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.garage_rewards import draw
from guardian_tales.modes.solo_dungeons import transact
from guardian_tales.rewards.live_event_rewards import award, definitions
from guardian_tales.settlement.village import MAX_REVISION, integer

DRAW = "/live-event/claim-marble-draw"
FIXED = "/live-event/claim-marble-fixed-draw"
LAP = "/live-event/claim-marble-laps-rewards"
ALL_LAPS = "/live-event/claim-marble-all-laps-rewards"
MONOPOLY = "/live-event/claim-marble-monopoly-rewards"
FIELDS = {
    DRAW: {"Count"},
    FIXED: {"Number"},
    LAP: {"laps"},
    ALL_LAPS: set(),
    MONOPOLY: {"TileType"},
}
ROUTES = tuple(FIELDS)
RNG = random.SystemRandom()


def roll(board, route, body, data, laps):
    rules = data["marble_constants"]
    count = body.get("Count", 1)
    if route == DRAW and count not in (1, rules["MultiDiceLimit"]):
        raise ValueError("Choose one die or the stock multi-dice quantity")
    if route == FIXED and board["SumNumber"] // rules["TileCount"] < max(laps):
        raise ValueError("Reach the final reward lap before using a fixed die")
    cost = rules["SpecialDiceCost"] if route == FIXED else count * rules["DiceCost"]
    if board["Points"] < cost:
        raise ValueError("Insufficient Marble points")
    numbers = [body["Number"]] if route == FIXED else [RNG.randint(1, 6) for _ in range(count)]
    if not integer(board["SumNumber"] + sum(numbers)):
        raise ValueError("Marble movement exceeds the saved counter range")
    board["Points"] -= cost
    rewards = []
    for number in numbers:
        board["SumNumber"] += number
        turns, tile = divmod(board["SumNumber"], rules["TileCount"])
        if tile:
            board["TileLevels"][tile] = min(rules["MaxTileLevel"], board["TileLevels"][tile] + 1)
        phase = laps[min(turns, max(laps))]["Phase"] if turns else 1
        rewards.extend(draw(data["marble_basic"][board["Id"]][phase]["Rewards"]))
    return numbers, rewards


def action(account, profile, route, body, args):
    data, now = args
    key = body["EventId"]
    events = profile["UserEvent"]
    window = data["marble_events"].get(key)
    board = events.get("MarbleEvents", {}).get(str(key))
    if (
        not window
        or not window[0] <= now <= window[1]
        or not isinstance(board, dict)
        or board.get("Id") != key
        or events.get("UserId") != profile["User"]["Id"]
        or not integer(events.get("Cas"), MAX_REVISION - 1)
    ):
        raise ValueError("An eligible Marble board is required")
    rules = data["marble_constants"]
    laps = data["marble_laps"][key]
    monopolies = data["marble_monopolies"][key]
    levels, claimed = board.get("TileLevels"), board.get("ClaimedRewardMonopoly")
    if (
        not integer(board.get("Points"))
        or not integer(board.get("SumNumber"))
        or not integer(board.get("ClaimedRewardLaps"), max(laps))
        or not isinstance(levels, list)
        or len(levels) != rules["TileCount"]
        or not all(integer(value, rules["MaxTileLevel"]) for value in levels)
        or not isinstance(claimed, list)
        or not all(integer(value) and value in monopolies for value in claimed)
        or len(claimed) != len(set(claimed))
    ):
        raise ValueError("Invalid saved Marble board")
    earned = min(max(laps), board["SumNumber"] // rules["TileCount"])
    previous = board["ClaimedRewardLaps"]
    if earned < previous:
        raise ValueError("Claimed Marble laps exceed the saved distance")
    rewards, numbers = [], []
    if route in (DRAW, FIXED):
        numbers, rewards = roll(board, route, body, data, laps)
    elif route == MONOPOLY:
        theme = body["TileType"]
        tiles = [i for i, t in data["marble_tiles"].items() if t == theme]
        if (
            theme not in monopolies
            or earned < max(laps)
            or not tiles
            or any(levels[i] != rules["MaxTileLevel"] for i in tiles)
        ):
            raise ValueError("Max out every building of an eligible Marble theme")
        if theme not in claimed:
            claimed.append(theme)
            rewards = monopolies[theme]["Rewards"]
    else:
        target = body["laps"] if route == LAP else earned
        if target > earned or (route == LAP and target not in laps):
            raise ValueError("This Marble lap reward has not been earned")
        if route == LAP and target > previous + 1:
            raise ValueError("Claim the next outstanding Marble lap or use Claim All")
        if previous < target:
            for lap in sorted(laps):
                if previous < lap <= target:
                    rewards.extend(laps[lap]["Rewards"])
            board["ClaimedRewardLaps"] = target
    added = award(account, profile, data, rewards)
    if added:
        if not integer(profile["User"].get("Cas"), MAX_REVISION - 1):
            raise ValueError("Invalid user revision for Marble rewards")
        profile["User"]["Cas"] += 1
    if numbers or rewards:
        events["Cas"] += 1
        save_profile(account, profile)
    result = {"User": True, "UserEvent": True, "AddedItems": added, "AddedCharacters": []}
    if numbers:
        result["DrawNumbers"] = numbers
    return result


def handle(account, route, body, operation_id, now=None):
    if (
        account.needs_prologue()
        or route not in FIELDS
        or not isinstance(body, dict)
        or set(body) != FIELDS[route] | {"EventId"}
        or not all(integer(value, minimum=1) for value in body.values())
        or route == FIXED
        and body["Number"] > 6
    ):
        raise ValueError("Invalid Marble request")
    data = definitions(account)
    if not data:
        raise ValueError("Marble requires matching live-event data")
    return transact(
        account, route, body, operation_id, action, (data, now or datetime.now(timezone.utc))
    )
