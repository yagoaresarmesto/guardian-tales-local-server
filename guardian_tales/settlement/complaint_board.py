# SPDX-License-Identifier: Apache-2.0
"""Civil Affairs Center offers, refusal timers and specialist purchases."""

import json
import random
from datetime import datetime, timedelta
from functools import lru_cache

from guardian_tales.modes.guild.raid_static import source_tables

from . import farm_state
from .village import integer

NEW, ACCEPTED, COMPLETE = 1, 2, 3


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)
    village = json.loads(tables["lobbyvillage"][1])
    buildings = village["LobbyBuildings"]
    return {
        "complaints": {r["Id"]: r for r in village["Complaints"]},
        "events": {r["Id"]: r for r in village["ComplaintEvents"]},
        "choices": {r["Id"]: r for r in village["ComplaintEventchoices"]},
        "centers": {
            r["Id"]: r["Level"]
            for r in buildings
            if r.get("PortalType") == "CommunityCenter" and r.get("IsOpened")
        },
        "service": village["Constants"]["ServiceReward"],
        "thresholds": village["Constants"]["ServiceRewardCondition"],
        "counter": next(
            r for r in json.loads(tables["counter"][1])["PlayCounter"] if r["Id"] == 13
        ),
        "items": {r["Id"]: r for r in json.loads(tables["items"][1])},
    }


def deadline(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Missing time zone in Civil Affairs Center clock")
    return result


def pick(data, level, exclude, count, now):
    pool = []
    for spec in data["complaints"].values():
        if spec["Id"] in exclude or any(
            rule["Type"] != "CenterLevel" or rule["Value"] > level
            for rule in spec["UnlockConditions"]
        ):
            continue
        start = spec.get("From", {}).get("KakaoGlobal")
        end = spec.get("To", {}).get("KakaoGlobal")
        if (not start or deadline(start) <= now) and (not end or now <= deadline(end)):
            pool.append(spec["Id"])
    if len(pool) < count:
        raise ValueError("Too few eligible Civil Affairs Center requests")
    # The catalog retains seasonal eligibility. The original host's base draw weights are absent.
    return [dict(SpecId=i, Status=NEW, Interaction={}) for i in random.sample(pool, count)]


def charge(state, data, now, spend=0):
    spec = data["counter"]
    counter = state.get("RefuseCount")
    if counter is None:
        counter = state["RefuseCount"] = dict(
            Type=13,
            PlayCount=0,
            RefillCount=0,
            NextCharge=None,
            NextDailyReset=None,
            PlayLimitUpgradeExpireTime=None,
        )
    limit = spec["PlayLimit"]
    used = counter["PlayCount"]
    interval = timedelta(minutes=spec["ChargeInterval"])
    if counter["Type"] != 13 or not integer(used, limit) or interval <= timedelta(0):
        raise ValueError("Invalid Civil Affairs Center refusal counter")
    next_charge = deadline(counter["NextCharge"]) if counter.get("NextCharge") else None
    if used and next_charge and next_charge <= now:
        recovered = min(used, 1 + (now - next_charge) // interval)
        used -= recovered
        next_charge += recovered * interval
    if used + spend > limit:
        raise ValueError("No replacement complaints available yet")
    if not used or not next_charge:
        next_charge = now + interval
    counter.update(
        PlayCount=used + spend, NextCharge=next_charge.isoformat() if used + spend else None
    )


def roll_rewards(data, rewards):
    result = []
    for reward in rewards:
        spec = data["items"][reward["ItemId"]]
        if spec.get("Type") != "gachaitem":
            result.append(reward)
            continue
        pool = spec.get("DropItems", {}).get("Candidate", {})
        if (
            spec.get("BoxType") != "DropItem"
            or pool.get("MinCount") != 1
            or pool.get("MaxCount") != 1
        ):
            raise ValueError("Unsupported Civil Affairs Center lucky bag")
        candidates = pool["Items"]
        selected = random.choices(
            candidates, [r["Probability"] for r in candidates], k=reward["Amount"]
        )
        result.extend(r["Item"] for r in selected)
    return result


def interact(user, row, spec, data, key, choice_id):
    conditions = {r["Key"]: r["Value"] for r in spec["ClearConditions"]}
    progress = row["Interaction"]
    current = progress.get(str(key), 0)
    if (
        row["Status"] != ACCEPTED
        or key not in conditions
        or not integer(current, conditions[key] - 1)
    ):
        raise ValueError("Select an unfinished objective on an accepted complaint")
    rewards = []
    if spec["Type"] == "HireSpecialist":
        event = data["events"][key]
        choice = data["choices"].get(choice_id, {})
        if choice_id not in event["Choices"] or choice.get("EventId") != key:
            raise ValueError("Select a choice from this specialist event")
        if choice["ChoiceType"] == "Buy":
            required = choice["CostItemValue"]
            if not integer(required, minimum=1):
                raise ValueError("Invalid specialist price")
            farm_state.pay(user, [dict(ItemId=choice["CostItemId"], Amount=required)])
            ratios = choice["ChoiceRewardScaleRatio"]
            scale = float(random.choices(list(ratios), list(ratios.values()))[0]) if ratios else 1
            rewards = [
                dict(ItemId=r["ItemId"], Amount=round(r["Amount"] * scale))
                for r in choice["ChoiceRewards"]
            ]
        elif choice["ChoiceType"] not in ("Migration", "Denied"):
            raise ValueError("This specialist choice closes the popup without recording progress")
    elif choice_id is not None:
        raise ValueError("This objective does not take a specialist choice")
    progress[str(key)] = current + 1
    return roll_rewards(data, rewards)
