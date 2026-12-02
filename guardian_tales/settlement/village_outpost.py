# SPDX-License-Identifier: Apache-2.0
"""Signed settlement recruitment and dispatch transitions for modern Heavenhold."""

import json
import random
import time
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.inventory.weapon_options import encode
from guardian_tales.modes.guild.raid_static import source_tables

from . import farm_state
from .village import MAX_REVISION, SOUL_POINTS, current_village, integer

START = "/lobby-village/start-dispatch"
FINISH = "/lobby-village/finish-dispatch"
RECRUIT = "/lobby-village/summon-villager/v2"
SETTLE = "/lobby-village/summon-settler"
ROUTES = (START, FINISH, RECRUIT, SETTLE)


@lru_cache(maxsize=1)
def catalog(body):
    tables = source_tables(body)
    village = json.loads(tables["lobbyvillage"][1])
    followers = json.loads(tables["followers"][1])
    items = json.loads(tables["items"][1])
    return dict(
        village=village,
        followers=followers,
        items={r["Id"]: r for r in items},
        buildings={r["Id"]: r for r in village["LobbyBuildings"]},
        residents={r["Id"]: r for r in followers["Followers"]},
    )


def collect_settler(user, state, data, item_id):
    tickets = [
        (group, item)
        for group in ("ItemMiscs", "ItemStackables")
        for item in user[group]
        if item["Id"] == item_id
    ]
    if len(tickets) != 1:
        raise ValueError("Select an owned migrant ticket")
    group, item = tickets[0]
    spec = data["items"].get(item["ItemId"], {})
    if spec.get("Type") != "SettlerSummon" or item.get("Locked"):
        raise ValueError("This item is not an available migrant ticket")
    settler = spec["SettlerId"]
    if not any(r["Id"] == settler for r in data["village"]["Settler"]):
        raise ValueError("Unknown migrant on this ticket")
    settlers = state.get("SettlerIds") or []
    if settler in settlers:
        raise ValueError("This migrant has already been recruited")
    if group == "ItemStackables":
        if not integer(item["Amount"], minimum=1):
            raise ValueError("The migrant ticket has already been consumed")
        item["Amount"] -= 1
    else:
        user[group].remove(item)
    state["SettlerIds"] = settlers + [settler]
    return {}


def recruit(profile, state, data, body):
    group = farm_state.by_id(data["followers"]["FollowerGroup"], body["followerGroupId"])
    ceiling = data["followers"]["Constants"]["FollowerSummonCeilingCount"]
    attempts = body["count"]
    if not integer(attempts, ceiling, minimum=1):
        raise ValueError("Select a valid number of recruitment attempts")
    inn_level = max(
        (
            b["Level"]
            for r in state["Buildings"]
            if (b := data["buildings"].get(r["SpecId"], {})).get("BuildingType") == "Inn"
        ),
        default=0,
    )
    found = set(group["CharacterIds"]) & set(profile["UserProgress"]["Followers"])
    eligible = sorted(
        i
        for i in found
        if data["residents"][i]["HeavenholdVisitRegard"] and i not in state["VillagerIds"]
    )
    if (
        inn_level < group["UnlockInnLevel"]
        or len(found) < group["UnlockFollowerCount"]
        or not eligible
    ):
        raise ValueError("Find more members of this group or upgrade the inn before recruiting")
    counter = state.get("VillagerSummonCount", 0)
    if not integer(counter, ceiling - 1):
        raise ValueError("Invalid village recruitment counter")
    user = profile["User"]
    sp = farm_state.by_id(user["Assets"], SOUL_POINTS)["Amount"]
    cost = group["RecruitSpCost"]
    if not integer(cost, minimum=1) or sp < cost:
        raise ValueError("Insufficient SP for one recruitment attempt")
    chosen = 0
    for used in range(1, min(attempts, sp // cost) + 1):
        counter += 1
        if counter >= ceiling or random.random() < group["FollowerSummonProbability"]:
            tiers = {}
            for ident in eligible:
                tiers.setdefault(data["residents"][ident]["Rarity"], []).append(ident)
            tier = random.choices(list(tiers), [group["FollowerTierWeight"][t] for t in tiers])[0]
            chosen = random.choice(tiers[tier])
            state["VillagerIds"].append(chosen)
            counter = 0
            break
    state["VillagerSummonCount"] = counter
    farm_state.pay(user, [dict(ItemId=SOUL_POINTS, Amount=used * cost)])
    return dict(Success=bool(chosen), SummonVillagerId=chosen, SummonCount=used)


def handle(account, route, body, operation_id):
    fields = {
        RECRUIT: {"count", "followerGroupId"},
        SETTLE: {"itemId"},
        START: {"dispatchBuildingId", "choiceId"},
        FINISH: {"dispatchBuildingId", "choiceId"},
    }
    if (
        account.needs_prologue()
        or route not in fields
        or not isinstance(body, dict)
        or set(body) != fields[route]
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or any(
            not integer(v, minimum=1)
            for k, v in body.items()
            if not (k == "choiceId" and route == FINISH and v is None)
        )
    ):
        raise ValueError("Invalid village dispatch or recruitment request")
    db = account.db
    request = encode([route, body])
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS village_outpost_requests "
            "(operation TEXT PRIMARY KEY, request TEXT NOT NULL, extras TEXT NOT NULL)"
        )
        profile = account.profile()
        user = profile["User"]
        state = current_village(db)
        if state["UserId"] != user["Id"]:
            raise ValueError("The village belongs to another account")
        prior = db.execute(
            "SELECT request, extras FROM village_outpost_requests WHERE operation=?",
            (operation_id,),
        ).fetchone()
        if prior:
            if prior[0] != request:
                raise ValueError("The operation was previously used for another village action")
            extras = json.loads(prior[1])
        else:
            data = catalog(account.references.read_bytes("static_data_get.bin"))
            if route == RECRUIT:
                extras = recruit(profile, state, data, body)
            elif route == SETTLE:
                extras = collect_settler(user, state, data, body["itemId"])
            else:
                from .village_outpost_dispatch import transition

                extras = transition(user, state, data, body, route == FINISH, int(time.time()))
            if not all(integer(x["Cas"], MAX_REVISION - 1) for x in (state, user)):
                raise ValueError("Invalid village or inventory revision")
            state["Cas"] += 1
            user["Cas"] += 1
            save_profile(account, profile)
            db.execute(
                "INSERT INTO village_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
                (encode(state),),
            )
            db.execute(
                "INSERT INTO village_outpost_requests VALUES(?,?,?)",
                (operation_id, request, encode(extras)),
            )
        return dict(User=user, UserLobbyVillage=state, **extras)
