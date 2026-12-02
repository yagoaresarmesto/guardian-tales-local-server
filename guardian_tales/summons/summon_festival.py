# SPDX-License-Identifier: Apache-2.0
"""Seasonal milestones from completed eligible summons."""

import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.punchking_season import timestamp
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.modes.solo_dungeons import region, transact
from guardian_tales.rewards.live_event_rewards import award, definitions
from guardian_tales.settlement.village import MAX_REVISION, integer

ROUTE = "/summon/claim-festival-event-rewards"
RESOURCE = "SummonFestivalEvents"


@lru_cache(maxsize=2)
def catalog(path, stamp, size):
    tables = source_tables(path.read_bytes())
    if "s3summonfestivalevents" not in tables or "seasondate" not in tables:
        return {}
    events = json.loads(tables["s3summonfestivalevents"][1])
    periods = {r["Id"]: r for r in json.loads(tables["seasondate"][1]).get("EventPeriod", [])}
    definitions = {}
    for spec in events.get(RESOURCE + ".KakaoGlobal", events.get(RESOURCE, [])):
        dates = periods.get(spec["SeasonId"], {})
        if not (region(dates.get("From")) and region(dates.get("To"))):
            continue
        rewards = sorted(
            (r for r in events["Rewards"] if r["Id"] == spec["RewardSetId"]),
            key=lambda r: r["Count"],
        )
        if (
            not rewards
            or not integer(spec.get("RewardLoop"), 100, minimum=1)
            or not all(integer(r["Count"], minimum=1) and r["Rewards"] for r in rewards)
            or len({r["Count"] for r in rewards}) != len(rewards)
        ):
            raise ValueError("Invalid Summon Festival reward catalog")
        definitions[spec["Id"]] = (timestamp(dates, "From"), timestamp(dates, "To"), spec, rewards)
    return definitions


def active(account, now):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        return {}
    stat = path.stat()
    return {
        key: (spec, rewards)
        for key, (start, end, spec, rewards) in catalog(
            path, stat.st_mtime_ns, stat.st_size
        ).items()
        if start <= now <= end
    }


def state(events, key, required=False):
    rows = events.setdefault(RESOURCE, {})
    if not isinstance(rows, dict):
        raise ValueError("Invalid saved Summon Festival records")
    saved = rows.get(str(key))
    if saved is None and not required:
        return {"Id": key, "Count": 0, "LastRewardedCount": 0}
    if (
        not isinstance(saved, dict)
        or saved.get("Id") != key
        or not integer(saved.get("Count"))
        or not integer(saved.get("LastRewardedCount"), saved["Count"])
    ):
        raise ValueError("Invalid or missing Summon Festival progress")
    return saved


def record(account, profile, target, count, now):
    """Return current progress, optionally counting a newly committed draw."""
    events = profile["UserEvent"]
    for key, (spec, rewards) in active(account, now).items():
        if target not in spec["EventTarget"] or spec["TargetPickUpSeason"]:
            continue
        saved = state(events, key)
        last = min(saved["Count"] + count, spec["RewardLoop"] * rewards[-1]["Count"])
        if last <= saved["Count"]:
            return events[RESOURCE].get(str(key))
        if events.get("UserId") != profile["User"]["Id"] or not integer(
            events.get("Cas"), MAX_REVISION - 1
        ):
            raise ValueError("Invalid Summon Festival ownership or revision")
        saved["Count"] = last
        events[RESOURCE][str(key)] = saved
        events["Cas"] += 1
        return saved
    return None


def claim(account, profile, route, body, args):
    (spec, rewards), data = args
    events = profile["UserEvent"]
    user = profile["User"]
    if events.get("UserId") != user["Id"] or not integer(events.get("Cas"), MAX_REVISION):
        raise ValueError("Invalid Summon Festival ownership or revision")
    saved = state(events, body["EventId"], required=True)
    stride = rewards[-1]["Count"]
    eligible = [
        (cycle * stride + row["Count"], row["Rewards"])
        for cycle in range(spec["RewardLoop"])
        for row in rewards
        if saved["LastRewardedCount"] < cycle * stride + row["Count"] <= saved["Count"]
    ]
    added = []
    if eligible:
        if events["Cas"] == MAX_REVISION or not integer(user.get("Cas"), MAX_REVISION - 1):
            raise ValueError("Summon Festival reward revisions are exhausted")
        added = award(account, profile, data, [r for _, items in eligible for r in items])
        saved["LastRewardedCount"] = eligible[-1][0]
        events["Cas"] += 1
        user["Cas"] += 1
        save_profile(account, profile)
    return {"User": True, "UserEvent": True, "AddedItems": added}


def handle(account, route, body, operation_id, now=None):
    if (
        account.needs_prologue()
        or route != ROUTE
        or not isinstance(body, dict)
        or set(body) != {"EventId"}
        or not integer(body["EventId"], minimum=1)
    ):
        raise ValueError("Invalid Summon Festival reward request")
    now = now or datetime.now(timezone.utc)
    event = active(account, now).get(body["EventId"])
    if not event:
        raise ValueError("The Summon Festival reward period is closed")
    result = transact(account, route, body, operation_id, claim, (event, definitions(account)))
    result["Progress"] = result["UserEvent"][RESOURCE][str(body["EventId"])]
    return result
