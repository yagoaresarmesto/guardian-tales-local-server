# SPDX-License-Identifier: Apache-2.0
"""Play the preserved 5×5 event board with its stock cell and line rewards."""

import random
from datetime import datetime, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.solo_dungeons import transact
from guardian_tales.rewards.live_event_rewards import award, definitions
from guardian_tales.settlement.village import MAX_REVISION, integer

DRAW = "/live-event/claim-bingo-draw"
FIXED = "/live-event/claim-bingo-fixed-draw"
SKIP = "/live-event/skip-bingo-round"
ROUTES = (DRAW, FIXED, SKIP)
NUMBERS = range(1, 26)
RNG = random.SystemRandom()


def action(account, profile, route, body, args):
    data, now = args
    event_id = body["EventId"]
    window = data["bingo_events"].get(event_id)
    events = profile["UserEvent"]
    board = events.get("BingoEvents", {}).get(str(event_id))
    if (
        not window
        or not window[0] <= now <= window[1]
        or not isinstance(board, dict)
        or board.get("Id") != event_id
        or events.get("UserId") != profile["User"]["Id"]
        or not integer(events.get("Cas"), MAX_REVISION - 1)
        or not integer(board.get("Coin"))
        or not integer(board.get("Round"), 0x7FFFFFFE, 1)
    ):
        raise ValueError("An eligible Bingo board is required")
    numbers, marked = board.get("CellNumbers"), board.get("MarkedIndices")
    if (
        not isinstance(numbers, list)
        or len(numbers) != len(NUMBERS)
        or not all(integer(n, 25, 1) for n in numbers)
        or len(set(numbers)) != 25
        or not isinstance(marked, list)
        or not all(integer(i, 24) for i in marked)
        or len(marked) != len(set(marked))
    ):
        raise ValueError("Invalid saved Bingo board")
    rounds = data["bingo_rounds"].get(event_id, {})
    if not rounds:
        raise ValueError("Missing Bingo round definitions")
    # The native lookup reuses the final reward table on subsequent bonus boards.
    round_no = min(board["Round"], max(rounds))
    spec = rounds[round_no]
    already = set(marked)
    remaining = [i for i in range(25) if i not in already]
    picks = []
    rewards = []
    if route == SKIP:
        if not remaining:
            raise ValueError("A completed Bingo board cannot be skipped")
        cost = spec["SkipCost"]
    elif route == FIXED:
        cell = numbers.index(body["Number"])
        if cell in already or len(remaining) < 2:
            raise ValueError("Select an unmarked Bingo square with at least two squares left")
        cost = spec["FixedDrawCost"]
        picks = [cell]
    else:
        count = body["Count"]
        if len(remaining) < count:
            raise ValueError("Too few squares for this Bingo draw")
        cost = count * spec["DrawCost"]
        picks = RNG.sample(remaining, count)
    if not integer(cost) or cost > board["Coin"]:
        raise ValueError("Insufficient Bingo coins")
    draw = [numbers[i] for i in picks]
    if draw:
        # Cell rewards follow the ball number. Line patterns use board positions.
        for number in draw:
            reward_id = spec["CellRewardIds"][number - 1]
            rewards.extend(data["bingo_cells"][reward_id])
        completed = already.union(picks)
        for line in data["bingo_lines"][(event_id, round_no)]:
            pattern = data["bingo_patterns"][line["PatternId"]]
            if pattern <= completed and not pattern <= already:
                rewards.extend(line["Rewards"])
        marked.extend(picks)
    board["Coin"] -= cost
    if route == SKIP or len(marked) == 25:
        board.update(
            Round=board["Round"] + 1, CellNumbers=RNG.sample(NUMBERS, 25), MarkedIndices=[]
        )
    added = award(account, profile, data, rewards)
    if added:
        if not integer(profile["User"].get("Cas"), MAX_REVISION - 1):
            raise ValueError("Invalid user revision for Bingo rewards")
        profile["User"]["Cas"] += 1
    events["Cas"] += 1
    save_profile(account, profile)
    result = {"User": True, "UserEvent": True, "AddedItems": added}
    if route != SKIP:
        result["DrawNumbers"] = draw
    if "UserStickerPacks" in profile and any(
        data["items"][r["ItemId"]]["Type"] == "StickerPack" for r in rewards
    ):
        result["UserStickerPacks"] = True
    return result


def handle(account, route, body, operation_id, now=None):
    fields = {DRAW: {"EventId", "Count"}, FIXED: {"EventId", "Number"}, SKIP: {"EventId"}}
    if (
        account.needs_prologue()
        or route not in fields
        or not isinstance(body, dict)
        or set(body) != fields[route]
        or not integer(body.get("EventId"), minimum=1)
        or route == DRAW
        and (type(body["Count"]) is not int or body["Count"] not in (1, 5))
        or route == FIXED
        and not integer(body["Number"], 25, 1)
    ):
        raise ValueError("Invalid Bingo request")
    data = definitions(account)
    if not data:
        raise ValueError("Bingo requires matching live-event data")
    result = transact(
        account, route, body, operation_id, action, (data, now or datetime.now(timezone.utc))
    )
    if result.get("UserStickerPacks") is True:
        result["UserStickerPacks"] = account.profile()["UserStickerPacks"]
    return result
