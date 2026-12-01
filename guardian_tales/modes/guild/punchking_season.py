# SPDX-License-Identifier: Apache-2.0
"""Dungeon Kingdom Arena during the stock Global calendar, including its local coin exchange."""

import json
from bisect import bisect_right
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from itertools import accumulate

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes import solo_dungeons as dungeons
from guardian_tales.modes.kamazone.kamazone_economy import deliver
from guardian_tales.teams.presets import DKA_PRESET_COUNT, owned_party_preset

from . import punchking as arena
from .guild_menu import own_guild
from .raid_static import source_tables


def timestamp(row, key):
    value = dungeons.region(row[key])
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        stamp = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


@lru_cache(maxsize=1)
def catalog(path, stamp, size):
    source = path.read_bytes()
    tables = source_tables(source)
    rules = json.loads(tables["guildpunchking"][1])
    periods = {r["Id"]: r for r in json.loads(tables["seasondate"][1])["EventPeriod"]}
    windows = []
    for spec in rules["Seasons"]:
        dates = periods.get(spec["SeasonId"])
        if dates and dungeons.region(dates["From"]) and dungeons.region(dates["To"]):
            windows.append((timestamp(dates, "From"), timestamp(dates, "To"), spec))
    hp = {}
    for row in rules.get("HPBar", []):
        hp.setdefault(row["HPBarTypeId"], []).append(row["MonsterHp"])
    # GetHp selects min(hpStep + 1, last index), including at initialization.
    # UpdateHpNextStep assigns the next bar before incrementing hpStep.
    thresholds = {
        k: list(accumulate([bars[min(1, len(bars) - 1)], *bars[1:]])) for k, bars in hp.items()
    }
    return {
        "rules": rules,
        "windows": windows,
        "thresholds": thresholds,
        "monsters": {m["Id"]: m for m in rules["Monsters"]},
        "source": source,
        "items": {r["Id"]: r for r in json.loads(tables["items"][1])} if "items" in tables else {},
    }


def rules(account):
    path = account.references.directory / "static_data_get.bin"
    if not path.is_file():
        raise ValueError("Dungeon Kingdom Arena requires the matching stock static data")
    stat = path.stat()
    return catalog(path, stat.st_mtime_ns, stat.st_size)


def hp_score(data, monster, damage):
    bars = data["thresholds"].get(data["monsters"][monster]["HPBarType"])
    if not bars:
        raise ValueError("The scheduled Arena monster has no HP bar table")
    if damage < bars[-1]:
        return bisect_right(bars, damage)
    last_hp = bars[-1] - bars[-2] if len(bars) > 1 else bars[0]
    return len(bars) + (damage - bars[-1]) // last_hp


def personal(profile, season):
    saved = profile.get("UserRaid") or {}
    if saved.get("PunchKingSeasonId") == season:
        return {
            key: deepcopy(saved.get(key, default))
            for key, default in {
                "UserId": profile["User"]["Id"],
                "PunchKingSeasonId": season,
                "PunchKingCoins": 0,
                "PunchKingRewardStep": 0,
                "PunchKingPurchase": {},
            }.items()
        }
    return {
        "UserId": profile["User"]["Id"],
        "PunchKingSeasonId": season,
        "PunchKingCoins": 0,
        "PunchKingRewardStep": 0,
        "PunchKingPurchase": {},
    }


def season_state(account, profile, spec, start, guild):
    ident = spec["Id"]
    mode = f"punchking-{ident}-{guild['Id']}"
    stored = dungeons.active(account.db, mode, ident)
    if stored:
        return mode, stored
    member = str(profile["User"]["Id"])
    saved = profile.get("GuildRaid") or {}
    if saved.get("GuildId") == guild["Id"] and saved.get("PunchKingSeasonId") == ident:
        status = deepcopy(saved.get("PunchKingStatus"))
        if not isinstance(status, list) or len(status) != 7:
            raise ValueError("Invalid preserved Arena daily record")
    else:
        status = [
            {
                "Id": day,
                "Date": (start + timedelta(days=day)).isoformat(),
                "UserStatus": {member: {"Damage": 0, "Score": 0, "Characters": [], "PlayCount": 0}},
            }
            for day in range(7)
        ]
    return mode, {"status": status, "messages": {}, "personal": personal(profile, ident)}


def totals(status):
    scores = {}
    for row in status:
        for member, record in row["UserStatus"].items():
            scores[member] = scores.get(member, 0) + record["Score"]
    return scores


def view(spec, guild, state):
    return {
        "GuildId": guild["Id"],
        "PunchKingSeasonId": spec["Id"],
        "PunchKingPoints": sum(totals(state["status"]).values()),
        "PunchKingStatus": state["status"],
    }


def handle(account, route, body, operation_id):
    guild = own_guild(account, None)["Guild"]
    if account.needs_prologue() or not guild:
        raise ValueError("Dungeon Kingdom Arena requires an established guild member")
    data = rules(account)
    now = arena.utc_now()
    period = next(((s, e, spec) for s, e, spec in reversed(data["windows"]) if s <= now <= e), None)
    if not period:
        raise ValueError(
            "No current Dungeon Kingdom Arena season; select a practice variant with dka-season set"
        )
    start, _, spec = period
    day = (now.date() - start.date()).days
    if not 0 <= day < len(spec["Monsters"]):
        raise ValueError("This Arena season has no monster for today")
    profile = account.profile()
    if route in (*arena.RANKINGS, arena.ENTRY):
        _, state = season_state(account, profile, spec, start, guild)
        raid = view(spec, guild, state)
        if route == arena.ENTRY:
            return {"GuildRaid": raid, "UserRaid": state["personal"]}
        user = profile["User"]
        scores = totals(state["status"])
        score = scores.get(str(user["Id"]), 0)
        rank = 1 + sum(s > score for s in scores.values())
        if route == arena.RANKINGS[0]:
            score = raid["PunchKingPoints"]
            rank = 1
            record = {
                "GuildId": guild["Id"],
                "GuildName": guild["Name"],
                "Emblem": guild["Emblem"],
                "Ranking": 1,
                "GuildPunchKingPoints": score,
            }
        else:
            record = {
                "UserId": user["Id"],
                "UserName": user["Name"],
                "GuildName": guild["Name"],
                "Avatar": profile["GuildMember"].get("Avatar"),
                "Ranking": rank,
                "Value": score,
            }
        result = {"Rankings": [record] if score > 0 else []}
        if route != arena.RANKINGS[1]:
            result.update(MyRank=rank if score > 0 else None, MyScore=score)
        return result
    result = dungeons.transact(
        account, route, body, operation_id, action, (data, spec, start, day, guild)
    )
    if route != arena.START:
        _, state = season_state(account, account.profile(), spec, start, guild)
        result.update(UserRaid=state["personal"], GuildRaid=view(spec, guild, state))
    return result


def action(account, profile, route, body, ctx):
    data, spec, start, day, guild = ctx
    mode, state = season_state(account, profile, spec, start, guild)
    member = str(profile["User"]["Id"])
    record = state["status"][day]["UserStatus"].setdefault(
        member,
        {
            "Damage": 0,
            "Score": 0,
            "PlayCount": 0,
            "Characters": [],
        },
    )
    saved = state["personal"]
    monster = spec["Monsters"][day]
    message_key = str(monster)
    ruleset = data["rules"]
    reply = {}
    if route == arena.START:
        if body["MonsterId"] != monster:
            raise ValueError("Select today's scheduled Arena monster")
        preset = profile["User"]["SelectedPresetId"].get("GuildPunchKing")
        if not arena.integer(preset, 1300, 1300 + DKA_PRESET_COUNT - 1):
            raise ValueError("Select an owned Arena team")
        party = owned_party_preset(account.db, profile, preset)
        chars = {r["Id"]: r["CharacterId"] for r in profile["User"]["Characters"]}
        state["battle"] = {
            "day": day,
            "party": [chars[r["Id"]] for r in party["Characters"] if r["Id"]],
        }
        reply["Messages"] = (
            [state["messages"][message_key]] if message_key in state["messages"] else []
        )
    elif route == arena.END:
        run = state.pop("battle", {})
        if run.get("day") != day:
            raise ValueError("Start a battle against today's Arena monster first")
        renew = not body["Abandoned"] and body["Damage"] > record["Damage"]
        if not body["Abandoned"]:
            if record["PlayCount"] < ruleset["Constants"]["PlayCount"]:
                saved["PunchKingCoins"] += ruleset["Constants"]["DailyReward"]
            record["PlayCount"] += 1
            if renew:
                record.update(
                    Score=hp_score(data, monster, body["Damage"]),
                    Damage=body["Damage"],
                    Characters=run["party"],
                )
        reply.update(Abandoned=body["Abandoned"], IsRenew=renew)
    elif route == arena.MESSAGE:
        if body["MonsterId"] != monster or record["Damage"] <= 0:
            raise ValueError("Set the comment after scoring on today's Arena monster")
        validate_message(body["Message"], ruleset["Constants"]["MaxMessageLetters"])
        state["messages"][message_key] = body["Message"]
    elif route == arena.BUY:
        offer = next(
            (
                r
                for r in ruleset["Shops"]
                if (r["PunchkingId"], r["ShopId"]) == (spec["Id"], body["BuyShopId"])
            ),
            None,
        )
        count = body["Count"]
        key = str(body["BuyShopId"])
        purchased = saved["PunchKingPurchase"].get(key, 0)
        if not offer or offer["MaxPurchase"] > 0 and purchased + count > offer["MaxPurchase"]:
            raise ValueError("Unavailable Arena exchange or quantity")
        cost = offer["Coins"] * count
        if cost > saved["PunchKingCoins"]:
            raise ValueError("Insufficient Arena coins")
        items = []
        for r in offer["Rewards"]:
            items.extend(
                deliver(
                    account,
                    profile,
                    data["source"],
                    data["items"],
                    r["ItemId"],
                    count * r["Amount"],
                )
            )
        saved["PunchKingPurchase"][key] = purchased + count
        saved["PunchKingCoins"] -= cost
        profile["User"]["Cas"] = profile["User"].get("Cas", 0) + 1
        reply.update(AddedItems=items, AddedCharacters=[], User=True)
    else:
        eligible = claimable(
            spec, ruleset, body, saved["PunchKingRewardStep"], sum(totals(state["status"]).values())
        )
        if route == arena.CLAIM:
            if not eligible or eligible[0]["Step"] != body["Step"]:
                raise ValueError("This Arena point milestone has not been reached")
            eligible = eligible[:1]
        for tier in eligible:
            saved["PunchKingCoins"] += tier["CoinAmount"]
            saved["PunchKingRewardStep"] = tier["Step"]
    for key, changes in (("UserRaid", saved), ("GuildRaid", view(spec, guild, state))):
        if key not in profile:
            continue
        old = profile.get(key) or {}
        updated = dict(old, **changes)
        if updated != old and "Cas" in old:
            updated["Cas"] = old["Cas"] + 1
        profile[key] = updated
    if "UserRaid" in profile or "GuildRaid" in profile or reply.get("User"):
        save_profile(account, profile)
    dungeons.save_run(account.db, mode, spec["Id"], state)
    return reply


def validate_message(text, limit):
    if (
        not isinstance(text, str)
        or not text.strip()
        or not text.isprintable()
        or len(text.encode("utf-16-le")) // 2 > limit
    ):
        raise ValueError("Invalid Arena comment text or length")


def claimable(spec, ruleset, body, previous, guild_points):
    selected = body["RewardSetId"]
    if selected != spec.get("RewardSet"):
        raise ValueError("This reward set does not belong to the selected Arena season")
    return sorted(
        (
            r
            for r in ruleset.get("Rewards", [])
            if r["SetId"] == selected and r["Step"] > previous and r["GuildPoints"] <= guild_points
        ),
        key=lambda r: r["Step"],
    )


def practice_messages(account, selection, variant):
    monster = variant["days"][selection["day"] - 1]["id"]
    row = dungeons.active(account.db, "punchking-practice-comment", monster)
    return [row["message"]] if row and row["content_date"] == selection["content_date"] else []


def practice_action(account, route, body, operation_id, selection, variant, guild):
    data = rules(account)["rules"]
    spec = next(row for row in data["Seasons"] if row["Id"] == variant["season_id"])
    if route == arena.MESSAGE:
        monster = variant["days"][selection["day"] - 1]["id"]
        if body["MonsterId"] != monster:
            raise ValueError("Select today's Arena monster")
        validate_message(body["Message"], data["Constants"]["MaxMessageLetters"])
        return dungeons.transact(
            account, route, body, operation_id, save_practice_message, selection
        )
    if route == arena.BUY:
        raise ValueError("The Arena practice selector has no spendable coins")
    claimable(spec, data, body, 0, 0)
    if route == arena.CLAIM:
        raise ValueError("The Arena practice selector has no earned guild points")
    return {
        "GuildRaid": guild,
        "UserRaid": {"UserId": account.profile()["User"]["Id"], "PunchKingSeasonId": spec["Id"]},
        "AddedItems": [],
    }


def save_practice_message(account, profile, route, body, selection):
    # Practice has no ranked rewards; only a completed local fight can supply its comment.
    finished = account.db.execute(
        "SELECT 1 FROM punchking_requests WHERE token=? AND json_extract(request, '$.route')=? "
        "AND json_extract(request, '$.body.Abandoned')=0 AND json_extract(request, '$.body.Damage')>0 LIMIT 1",
        (selection["static_data_sha256"], arena.END),
    ).fetchone()
    if not finished:
        raise ValueError("Complete today's Arena practice before setting a comment")
    dungeons.save_run(
        account.db,
        "punchking-practice-comment",
        body["MonsterId"],
        {
            "content_date": selection["content_date"],
            "message": body["Message"],
        },
    )
    return {}
