# SPDX-License-Identifier: Apache-2.0
"""Awakening Dungeon stages, car drops and daily ticket prices from the installed pack."""

import json
import random
from collections import Counter
from functools import lru_cache

from guardian_tales.modes.guild.raid_static import source_tables

RNG = random.SystemRandom()
RANK = {"Gold": (1, 128), "Silver": (2, 64), "Bronze": (3, 32)}


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)
    try:
        stages = {
            row["Id"]: row
            for row in json.loads(tables["stages"][1])
            if "Garage" in (row.get("Event") or [])
            and (row.get("VersionFrom") or {}).get("KakaoGlobal") != "v9.99"
        }
        tickets = json.loads(tables["counter"][1])["PlayCounter"]
        ticket = next(row for row in tickets if row["Id"] == 1)
        chance = json.loads(tables["constants"][1])["GarageGoldenCarChance"]
    except (TypeError, KeyError, StopIteration) as error:
        raise ValueError("Missing Awakening Dungeon stage or ticket data") from error
    return stages, ticket, chance


def draw(table):
    drops = Counter()
    for row in table.get("FixedItems", ()):
        drops[row["ItemId"]] += row["Amount"]
    groups = list(table.get("CandidateSet", ()))
    if candidate := table.get("Candidate"):
        groups.extend([candidate] * RNG.randint(candidate["MinCount"], candidate["MaxCount"]))
    for group in groups:
        options = group["Items"]
        for outcome in RNG.choices(
            options, weights=[r["Probability"] for r in options], k=group.get("RepeatCount", 1)
        ):
            if item := outcome.get("Item"):
                drops[item["ItemId"]] += item["Amount"]
    return [{"ItemId": key, "Amount": value} for key, value in drops.items()]


def prepare_run(stage, chance):
    phases = stage["Phase"]
    golden = sum(RNG.random() < chance for _ in phases)
    return {
        "GoldenCarCount": golden,
        "GoldenRewardItems": [draw(stage["GoldenCarRewards"]) for _ in range(golden)],
        "NormalRewardItems": [draw(stage["PhaseRewards"]) for _ in range(len(phases) - golden)],
    }


def collect(run, stage, flags):
    gold_count = sum(flags.values())
    normal_count = len(flags) - gold_count
    if gold_count > len(run["GoldenRewardItems"]) or normal_count > len(run["NormalRewardItems"]):
        raise ValueError("The reported cars exceed the opened Awakening Dungeon run")
    drops = Counter()
    for group in run["GoldenRewardItems"][:gold_count] + run["NormalRewardItems"][:normal_count]:
        for item in group:
            drops[item["ItemId"]] += item["Amount"]
    for rule in sorted(stage["ClearPhase"], key=lambda r: r["Phase"], reverse=True):
        if len(flags) >= rule["Phase"]:
            for item in draw(stage["ClearRewards"]):
                drops[item["ItemId"]] += item["Amount"]
            return RANK[rule["Rank"]], drops
    return (0, 0), drops
