# SPDX-License-Identifier: Apache-2.0
"""Expedition forge relic breakdown and rarity evolution from the installed tables."""

import json
from collections import Counter
from functools import lru_cache
from secrets import randbelow

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.inventory_panel.owned_copies import detach_presets
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer

from .item_sell import remove_owned_items
from .jewel_upgrade import owned_inventory, target_row
from .relic_options import valid_rows
from .weapon_options import encode

BREAK = "/item/decomposition-relic"
EVOLVE = "/item/evolve-relic"
ROUTES = (BREAK, EVOLVE)
ARCANE = 70023
SUPERIOR = 70022


@lru_cache(maxsize=1)
def catalog(source):
    tables = source_tables(source)
    try:
        items = json.loads(tables["items"][1])
        grades = json.loads(tables["expedition"][1])["Relic"]
        return (
            {s["Id"]: s for s in items if s["Type"] == "relic"},
            {g["Rarity"]: g for g in grades},
        )
    except (KeyError, TypeError) as error:
        raise ValueError("The installed relic and Expedition grade tables are required") from error


def new_basic(pool):
    total = sum(option["Probability"] for option in pool)
    if not integer(total, minimum=1):
        raise ValueError("Missing new relic slot probabilities")
    ticket = randbelow(total)
    for spec in pool:
        if ticket < spec["Probability"]:
            level = spec["MinLevel"] + randbelow(1 + spec["MaxLevel"] - spec["MinLevel"])
            return dict(OptionId=spec["OptionId"], Level=level, OptionSource=1, Locked=False)
        ticket -= spec["Probability"]
    raise ValueError("Invalid new relic slot probabilities")


def evolved_options(options, previous, following):
    if not valid_rows(options):
        raise ValueError("Invalid saved relic options")
    result = []
    for source, field in ((1, "BaseOptions"), (2, "ChangeOptions")):
        saved = [option for option in options if option["OptionSource"] == source]
        old_pools = [pool for pool in previous[field] if pool]
        new_pools = [pool for pool in following[field] if pool]
        # A dropped relic may never have received a sub-option endowment.
        if source == 2 and not saved:
            continue
        if len(saved) != len(old_pools) or len(saved) > len(new_pools):
            raise ValueError("The relic's slots do not match its rarity")
        for option, old_pool, new_pool in zip(saved, old_pools, new_pools):
            ident, level = option["OptionId"], option["Level"]
            old = next((s for s in old_pool if s["OptionId"] == ident), None)
            new = next((s for s in new_pool if s["OptionId"] == ident), None)
            if not old or not new or not old["MinLevel"] <= level <= old["MaxLevel"]:
                raise ValueError("Unknown or out-of-range relic option")
            if source == 1:
                # The client promises the same basic stat type and no decrease.
                floor = max(level, new["MinLevel"])
                level = floor + randbelow(1 + new["MaxLevel"] - floor)
            else:
                # Mystic Resistance shifts its whole range at both rarity transitions.
                if new["MaxLevel"] - old["MaxLevel"] != new["MinLevel"] - old["MinLevel"]:
                    raise ValueError("Unknown sub-option inheritance scale")
                level += new["MinLevel"] - old["MinLevel"]
            result.append(dict(option, Level=level))
        if source == 1:
            result.extend(new_basic(pool) for pool in new_pools[len(saved) :])
    return result


def evolve(account, profile, target, spec, grades, items, assets):
    user = profile["User"]
    following = items.get(spec["EvolveTo"])
    grade = grades[spec["OriginRarity"]]
    cost = grade["EvolveNeeded"]
    if (
        not following
        or following["GroupId"] != spec["GroupId"]
        or following["OriginRarity"] != spec["OriginRarity"] + 1
        or grade["EvolveRequireGrade"] != 0
        or not integer(cost, minimum=1)
    ):
        raise ValueError("This relic has no available evolution")
    stones = assets.get(SUPERIOR, {})
    if not integer(stones.get("Amount"), minimum=cost) or not integer(
        stones.get("Spent"), INT_MAX - cost, -INT_MAX - 1
    ):
        raise ValueError("Insufficient Superior Arcane Stones or invalid spending total")
    target["RelicOptions"] = evolved_options(target["RelicOptions"], spec, following)
    target["ItemId"] = following["Id"]
    stones["Amount"] -= cost
    stones["Spent"] += cost
    user["Cas"] += 1
    account.db.execute("DELETE FROM relic_option_proposals WHERE item_id=?", (target["Id"],))
    save_profile(account, profile)


def handle(account, route, body, operation_id=None):
    if (
        account.needs_prologue()
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or not isinstance(body, dict)
        or route not in ROUTES
    ):
        raise ValueError("Invalid relic forge request")
    if route == BREAK and set(body) == {"ItemIds"}:
        ids = body["ItemIds"]
    elif route == EVOLVE and set(body) == {"RelicId"}:
        ids = [body["RelicId"]]
    else:
        raise ValueError("Select the owned relic copies for this action")
    if (
        not isinstance(ids, list)
        or not ids
        or any(not integer(ident, minimum=1) for ident in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Select distinct owned relic copies")
    request = encode([route, body])
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS relic_forge_requests "
            "(operation TEXT PRIMARY KEY, request TEXT NOT NULL)"
        )
        receipt = db.execute(
            "SELECT request FROM relic_forge_requests WHERE operation=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        if receipt:
            if receipt != (request,):
                raise ValueError("Relic forge identity reused for another selection")
            return {"User": user}
        items, grades = catalog(account.references.read_bytes("static_data_get.bin"))
        inventory = owned_inventory(user)
        assets = {asset["Id"]: asset for asset in user["Assets"]}
        if not integer(user.get("Cas"), MAX_REVISION - 1) or len(assets) != len(user["Assets"]):
            raise ValueError("Invalid inventory revision or asset balances")
        drops = Counter()
        for ident in ids:
            target = target_row(user, inventory, ident, "ItemMiscs")
            spec = items.get(target["ItemId"])
            if not spec or target["Amount"] != 1 or spec["OriginRarity"] not in grades:
                raise ValueError("Select individual relics from this build")
            if route == EVOLVE:
                evolve(account, profile, target, spec, grades, items, assets)
            else:
                grade = grades[spec["OriginRarity"]]
                drops[ARCANE] += grade["DecompositionDrop"]
                drops[SUPERIOR] += grade["EvolveTicketDrop"]
        if route == BREAK:
            # The native forge confirms removal from holders and saved parties.
            detach_presets(db, set(ids))
            for ident, amount in drops.items():
                if amount:
                    if ident not in assets:
                        asset = dict(Id=ident, Amount=0, MaxAdj=0, NextCharge=None, Spent=0)
                        user["Assets"].append(asset)
                        assets[ident] = asset
                    grant_reward(user, assets, dict(item_id=ident, amount=amount))
            remove_owned_items(db, profile, dict.fromkeys(ids, 1))
        db.execute("INSERT INTO relic_forge_requests VALUES(?,?)", (operation_id, request))
    # The native result animation computes both stone amounts locally from its selection.
    return {"User": user}
