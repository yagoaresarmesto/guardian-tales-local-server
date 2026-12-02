# SPDX-License-Identifier: Apache-2.0
"""Settle Slime Juice runs, shop grades, and earned seasonal rewards."""

import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.punchking_season import timestamp
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.modes.solo_dungeons import region, transact
from guardian_tales.settlement.village import MAX_REVISION, integer

from .live_event_rewards import award, definitions

END = "/live-event/slime-juice/end"
UPGRADE = "/live-event/slime-juice/upgrade"
COIN = "/live-event/slime-juice/claim-coin-reward"
SNS = "/live-event/slime-juice/claim-sns-reward"
ROUTES = (END, UPGRADE, COIN, SNS)
RESOURCE = "SlimeJuiceEvents"


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)
    if "s3slimejuiceevents" not in tables or "seasondate" not in tables:
        raise ValueError("Slime Juice needs the matching event and calendar tables")
    data = json.loads(tables["s3slimejuiceevents"][1])
    periods = {r["Id"]: r for r in json.loads(tables["seasondate"][1]).get("EventPeriod", [])}
    editions = {}
    for spec in data.get(RESOURCE + ".KakaoGlobal", data.get(RESOURCE, [])):
        dates = periods.get(spec["SeasonId"], {})
        if not (region(dates.get("From")) and region(dates.get("To"))):
            continue
        start, end = timestamp(dates, "From"), timestamp(dates, "To")
        until = timestamp(dates, "RewardUntil") if region(dates.get("RewardUntil")) else end
        editions[spec["Id"]] = (start, end, until, spec)
    return (
        editions,
        {r["Grade"]: r for r in data["ShopGrade"]},
        {r["Id"]: r for r in data["Customer"]},
        sorted(data["CoinRewards"], key=lambda r: r["Step"]),
        sorted(data["SNSRewards"], key=lambda r: r["Step"]),
        data["Constants"]["HoldingCoinMax"],
    )


def action(account, profile, route, body, args):
    (editions, grades, customers, coin_rewards, sns_rewards, coin_cap), data, now = args
    ident = body["EventId"]
    events, user = profile["UserEvent"], profile["User"]
    window = editions.get(ident)
    if not window or not window[0] <= now <= window[1 if route in (END, UPGRADE) else 2]:
        raise ValueError("The Slime Juice event action is outside its original period")
    if events.get("UserId") != user["Id"] or not integer(events.get("Cas"), MAX_REVISION):
        raise ValueError("Invalid Slime Juice event owner or revision")
    spec = window[3]
    saved = events.setdefault(RESOURCE, {})
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved Slime Juice records")
    key = str(ident)
    row = saved.get(key)
    if row is None and route == END:
        row = dict(
            Id=ident,
            ShopGrade=1,
            FollowCustomers=[],
            Coin=0,
            LastCoinRewardedStep=0,
            LastSnsRewardedStep=0,
        )
    if (
        not isinstance(row, dict)
        or row.get("Id") != ident
        or not integer(row.get("ShopGrade"), minimum=1)
        or row["ShopGrade"] not in grades
        or not isinstance(row.get("FollowCustomers"), list)
        or not all(integer(i, minimum=1) and i in customers for i in row["FollowCustomers"])
        or len(set(row["FollowCustomers"])) != len(row["FollowCustomers"])
        or not integer(row.get("Coin"), coin_cap)
        or not integer(row.get("LastCoinRewardedStep"))
        or not integer(row.get("LastSnsRewardedStep"))
    ):
        raise ValueError("Invalid or missing Slime Juice progress")
    grade = row["ShopGrade"]
    rule = grades[grade]
    followers = row["FollowCustomers"]
    changed = False
    added = []
    if route == END:
        amount = body["IncCoin"]
        new = body["AddCustomers"]
        if not integer(amount, rule["RewardCoinMax"]) or any(
            i not in customers
            or customers[i]["SetId"] not in spec["CustomerSet"]
            or customers[i]["UnlockShopGrade"] > grade
            for i in new
        ):
            raise ValueError("Slime Juice earnings or customers are unavailable at this grade")
        balance = min(coin_cap, row["Coin"] + amount)
        roster = list(dict.fromkeys([*followers, *new]))
        changed = key not in saved or balance != row["Coin"] or roster != followers
        row.update(Coin=balance, FollowCustomers=roster)
    elif route == UPGRADE:
        if (
            grade + 1 not in grades
            or row["Coin"] < rule["RequiredCoin"]
            or len(followers) < rule["RequiredCustomer"]
        ):
            raise ValueError("The Slime Juice shop needs more revenue or followers")
        row["ShopGrade"] += 1
        changed = True
    else:
        currency = route == COIN
        field = "LastCoinRewardedStep" if currency else "LastSnsRewardedStep"
        count = row["Coin"] if currency else len(followers)
        target = "Coin" if currency else "Points"
        reward_set = spec["CoinRewardSet" if currency else "SNSRewardSet"]
        claimable = [
            r
            for r in (coin_rewards if currency else sns_rewards)
            if r["SetId"] == reward_set and r["Step"] > row[field] and r[target] <= count
        ]
        if claimable:
            added = award(
                account, profile, data, [item for r in claimable for item in r["Rewards"]]
            )
            row[field] = claimable[-1]["Step"]
            changed = True
    if changed:
        if (
            events["Cas"] == MAX_REVISION
            or added
            and not integer(user.get("Cas"), MAX_REVISION - 1)
        ):
            raise ValueError("Slime Juice event revisions are exhausted")
        saved[key] = row
        events["Cas"] += 1
        user["Cas"] += int(bool(added))
        save_profile(account, profile)
    return {"User": True, "UserEvent": True, "AddedItems": added, "AddedCharacters": []}


def handle(account, route, body, operation_id, now=None):
    fields = {"EventId", "IncCoin", "AddCustomers"} if route == END else {"EventId"}
    if (
        route not in ROUTES
        or account.needs_prologue()
        or not isinstance(body, dict)
        or set(body) != fields
        or not integer(body["EventId"], minimum=1)
    ):
        raise ValueError("Invalid Slime Juice event request")
    if route == END:
        customers = body["AddCustomers"]
        if (
            not isinstance(customers, list)
            or len(customers) > 100
            or not all(integer(i, minimum=1) for i in customers)
            or not integer(body["IncCoin"])
        ):
            raise ValueError("Invalid Slime Juice run totals")
    data = definitions(account)
    if not data:
        raise ValueError("Slime Juice requires the matching static data")
    return transact(
        account,
        route,
        body,
        operation_id,
        action,
        (catalog(data["source"]), data, now or datetime.now(timezone.utc)),
    )
