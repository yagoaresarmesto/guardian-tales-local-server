# SPDX-License-Identifier: Apache-2.0
"""Timed android dispatch choices, building effects and completion rewards."""

import random

from . import farm_state
from .village import integer

EFFECTS = {
    "DispatchTimeDecrease": ("RarityDispatchTimeDecrease", "SpecializationMatchTimeDecrease"),
    "FinishEventRateUp": (
        "RarityDispatchFinishEventRateUp",
        "SpecializationMatchFinishEventRateUp",
    ),
    "EventSpDecrease": ("RarityDispatchEventSpDecrease", "SpecializationMatchEventSpDecrease"),
}


def effects(state, data, section):
    constants = data["village"]["Constants"]
    totals = dict.fromkeys(EFFECTS, 0)
    for row in state["Buildings"]:
        spec = data["buildings"].get(row["SpecId"], {})
        if spec.get("Section") != section:
            continue
        for effect in spec.get("Effect", []):
            key = effect["Type"]
            if key not in EFFECTS:
                continue
            rarity_key, match_key = EFFECTS[key]
            bonus = 0
            for ident in row.get("DeployVillagers") or []:
                follower = data["residents"][ident]
                bonus += constants[rarity_key][follower["Rarity"]]
                if follower["Specialization"].strip() == spec["Specialization"].strip():
                    bonus += constants[match_key]
            totals[key] += effect["Value"] * (100 + bonus) // 100
    return totals


def pay_choice(user, village, event, choice_id, discount):
    group = event["ChoiceGroupId"]
    if not group:
        if choice_id is not None:
            raise ValueError("This dispatch event has no choices")
        return None
    choice = farm_state.by_id(village["DispatchChoices"], choice_id)
    if choice["GroupId"] != group:
        raise ValueError("Select an option from the current dispatch event")
    price = choice["CostItemValue"]
    price -= price * min(100, discount) // 100
    if price:
        farm_state.pay(user, [dict(ItemId=choice["CostItemId"], Amount=price)])
    return choice["ChoiceRewardGroup"]


def grant_group(user, data, group):
    pool = [r for r in data["village"]["Candidate"] if r["GroupId"] == group]
    if not pool:
        raise ValueError("Missing stock dispatch rewards for this event")
    rewards = []
    for row in pool:
        if not integer(row["Probability"], maximum=100) or not integer(row["Amount"], minimum=1):
            raise ValueError("Invalid dispatch reward definition")
        if random.random() * 100 < row["Probability"]:
            rewards.append(dict(ItemId=row["ItemId"], Amount=row["Amount"]))
    currencies = {r["ItemId"] for r in rewards if data["items"][r["ItemId"]]["Type"] == "goods"}
    return farm_state.grant(user, rewards, currencies)


def transition(user, state, data, body, finish, now):
    ident = body["dispatchBuildingId"]
    base = farm_state.by_id(state["Buildings"], ident)
    spec = data["buildings"][base["SpecId"]]
    if spec.get("PortalType") != "DispatchBase" or not spec.get("IsOpened"):
        raise ValueError("Select an open android dispatch base")
    row = farm_state.by_id(state["Dispatches"] or [], ident)
    village = data["village"]
    if row["DispatchId"] != spec["DispatchId"]:
        raise ValueError("The saved dispatch belongs to another base")
    rule = farm_state.by_id(village["Dispatches"], row["DispatchId"])
    buffs = effects(state, data, spec["Section"])
    if finish:
        if (
            base["Status"] != 4
            or base["EndTime"] > now
            or row["FinishEventId"] not in (rule["FinishEvents"] + rule["FinishEventsNoChoices"])
        ):
            raise ValueError("Wait for the current android dispatch to return")
        event = farm_state.by_id(village["DispatchEvents"], row["FinishEventId"])
        extra = pay_choice(user, village, event, body["choiceId"], buffs["EventSpDecrease"])
        start_items = grant_group(user, data, row["StartRewardGroupId"])
        items = grant_group(user, data, rule["RewardGroup"])
        if extra:
            items.extend(grant_group(user, data, extra))
        state["Dispatches"].remove(row)
        base.update(Status=0, EndTime=0)
        return dict(AddedItems=items, StartChoiceAddedItems=start_items)
    if (
        base["Status"] != 0
        or row["StartEventId"] not in rule["StartEvents"]
        or row["FinishEventId"]
    ):
        raise ValueError("Prepare a new dispatch at an idle base first")
    event = farm_state.by_id(village["DispatchEvents"], row["StartEventId"])
    row["StartRewardGroupId"] = pay_choice(
        user, village, event, body["choiceId"], buffs["EventSpDecrease"]
    )
    chance = min(1, rule["FinishEventRate"] + buffs["FinishEventRateUp"] / 100)
    pool = rule["FinishEvents"] if random.random() < chance else rule["FinishEventsNoChoices"]
    row["FinishEventId"] = random.choice(pool)
    base.update(
        Status=4, EndTime=now + 60 * max(0, rule["DispatchTime"] - buffs["DispatchTimeDecrease"])
    )
    return {}
