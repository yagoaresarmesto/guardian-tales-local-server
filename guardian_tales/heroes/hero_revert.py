# SPDX-License-Identifier: Apache-2.0
"""Limited Reset of an owned hero while the Hero Revert account buff is active."""

from datetime import datetime, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.solo_dungeons import transact
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import GOLD, MAX_REVISION, integer

from .awakening_catalog import catalog
from .characters import owned_character
from .hero_awakening import paid_awakened_materials, refund_awakened_materials, saved_mask
from .training_room import saved_slots

ROUTE = "/user/account-buff-recall-character-growth"
ROUTES = (ROUTE,)
HERO_XP = 70004
USE_RECALL_ITEM = 2


def handle(account, route, body, operation_id=None):
    if (
        route != ROUTE
        or not isinstance(body, dict)
        or body.keys() != {"CharacterId"}
        or not integer(body["CharacterId"], minimum=1)
        or account.needs_prologue()
    ):
        raise ValueError("Limited Reset requires one owned hero")
    return transact(account, route, body, operation_id, apply_reset, None)


def apply_reset(account, profile, route, body, spec):
    user = profile["User"]
    hero = owned_character(user, body["CharacterId"])
    expiry = user.get("Options", {}).get("AccountBuffs", {}).get("HeroRevert")
    expiry = datetime.fromisoformat(expiry) if isinstance(expiry, str) else None
    if not expiry or expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
        raise ValueError("The Limited Reset account buff is inactive")
    flag = hero.get("Flag", 0)
    if not integer(flag) or flag & USE_RECALL_ITEM:
        raise ValueError("This hero is ineligible for Limited Reset")

    heroes, _ = catalog(account.references.read_bytes("static_data_get.bin"))
    if hero["CharacterId"] not in heroes:
        raise ValueError("Limited Reset requires the selected hero's awakening tree")
    tree, _ = heroes[hero["CharacterId"]]
    for slot in saved_slots(user).values():
        if slot.get("CharacterId"):
            trained = owned_character(user, slot["CharacterId"])
            # The awakening catalog constructs one tree per OriginId, shared by every form.
            if trained["CharacterId"] not in heroes or heroes[trained["CharacterId"]][0] is tree:
                raise ValueError("Remove this hero from the Training Room first")

    experience = hero.get("Experience", 0)
    gold = hero.get("AwakeningTreeGold", 0)
    _, mask = saved_mask(hero, len(tree.nodes))
    flags = int.from_bytes(mask, "little")
    if (
        not integer(experience)
        or not integer(gold)
        or flags.bit_length() > len(tree.nodes)
        or not integer(user.get("Cas"), MAX_REVISION - 1)
    ):
        raise ValueError("Invalid saved hero growth or revision")
    stones = paid_awakened_materials(account.db, hero["Id"], tree, flags)
    if not (experience or stones or gold):
        raise ValueError("This hero has no refundable growth")
    assets = {asset["Id"]: asset for asset in user["Assets"]}
    if len(assets) != len(user["Assets"]):
        raise ValueError("Ambiguous Limited Reset asset balance")
    added = []
    if experience:
        added.append(grant_reward(user, assets, {"item_id": HERO_XP, "amount": experience}))
    added.extend(refund_awakened_materials(user, stones))
    if gold:
        added.append(grant_reward(user, assets, {"item_id": GOLD, "amount": gold}))
    hero.update(Experience=0, AwakeningTree="", AwakeningTreeGold=0)
    user["Cas"] += 1
    account.db.execute("DELETE FROM free_awakening_nodes WHERE hero=?", (hero["Id"],))
    save_profile(account, profile)
    return {"User": True, "AddedItems": added}
