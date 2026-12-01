# SPDX-License-Identifier: Apache-2.0
"""First-view rewards in the Heavenhold and Lobby Village theatres."""

import base64
import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import CLIENT
from guardian_tales.campaigns.story_quests import grant, save_profile
from guardian_tales.content.release import available_in_client
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.settlement.village import MAX_REVISION, integer

CLAIM = "/user/claim-one-act-play-rewards"
ROUTES = (CLAIM,)
VERSION = tuple(map(int, CLIENT["version"].split(".")))


@lru_cache(maxsize=1)
def episodes(source):
    table = source_tables(source).get("oneactplaydata")
    if not table:
        raise ValueError("The installed One-Act Play catalog is required")
    return {scene["Id"]: scene for scene in json.loads(table[1])}


def unlocked(scene, profile):
    quest = scene.get("UnlockQuestId", 0)
    if quest:
        return any(
            q["Id"] == quest and q["Grade"] >= 0 for q in profile["UserProgress"]["QuestProgresses"]
        )
    item = scene.get("UnlockItemId", 0)
    if item:
        return any(
            copy["ItemId"] == item and copy["Amount"] > 0
            for kind in ("ItemMiscs", "ItemStackables", "ItemWeapons")
            for copy in profile["User"][kind]
        )
    # The Visitor Book's opening episode is unlocked without a token.
    return scene["Category"] == "VisitorBook"


def handle(account, route, body, operation_id=None):
    if (
        route != CLAIM
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or not isinstance(body, dict)
        or set(body) != {"OneActPlayId"}
        or not integer(body["OneActPlayId"], minimum=1)
        or account.needs_prologue()
    ):
        raise ValueError("Select one unlocked theatre episode")
    ident = body["OneActPlayId"]
    scene = episodes(account.references.read_bytes("static_data_get.bin")).get(ident)
    if (
        not scene
        or not scene["Visible"]
        or not available_in_client(scene, VERSION, datetime.now(timezone.utc))
    ):
        raise ValueError("This episode is unavailable in the local client")
    db = account.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS one_act_play_requests(operation TEXT PRIMARY KEY, episode INTEGER NOT NULL)"
        )
        receipt = db.execute(
            "SELECT episode FROM one_act_play_requests WHERE operation=?", (operation_id,)
        ).fetchone()
        if receipt and receipt != (ident,):
            raise ValueError("This theatre request belongs to a different episode")
        profile = account.profile()
        user, claimed = profile["User"], profile["UserClaimedReward"]
        if claimed["UserId"] != user["Id"] or profile["UserProgress"]["UserId"] != user["Id"]:
            raise ValueError("Theatre progress belongs to a different account")
        bits = bytearray(base64.b64decode(claimed["OneActPlay"] or "", validate=True))
        byte, bit = divmod(ident, 8)
        if receipt or byte < len(bits) and bits[byte] & (1 << bit):
            return {"User": user, "UserClaimedReward": claimed, "AddedItems": []}
        if not unlocked(scene, profile):
            raise ValueError("Complete the required quest or acquire the episode item first")
        if not all(integer(s["Cas"], MAX_REVISION - 1) for s in (user, claimed)):
            raise ValueError("Invalid theatre progress revision")
        result = grant(account, profile, scene["Rewards"])
        bits.extend(bytes(max(0, byte + 1 - len(bits))))
        bits[byte] |= 1 << bit
        claimed["OneActPlay"] = base64.b64encode(bits).decode("ascii")
        claimed["Cas"] += 1
        save_profile(account, profile)
        db.execute("INSERT INTO one_act_play_requests VALUES(?,?)", (operation_id, ident))
        return {"User": user, "UserClaimedReward": claimed, "AddedItems": result["AddedItems"]}
