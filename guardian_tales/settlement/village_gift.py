# SPDX-License-Identifier: Apache-2.0
"""Collect the Little Princess's scheduled village gift."""

import json
import random
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import CLIENT
from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.stamina_regen import TIMESTAMP

from . import farm_state, legacy_gift
from .village import MAX_REVISION, current_village, integer

ROUTE = "/lobby-village/receive-gift"


def create_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS village_gift_mock_requests "
        "(operation_id TEXT PRIMARY KEY, next_gift_time TEXT)"
    )


def load_catalog(references):
    path = references.directory / "village_gift_mock_catalog.json"
    if not path.is_file() or path.stat().st_size > 4096:
        raise ValueError("Village gifts require an explicit no-reward mock catalog")
    catalog = references.json(path.name)
    if (
        not isinstance(catalog, dict)
        or set(catalog) != {"client", "cooldown_seconds"}
        or catalog["client"] != CLIENT
        or not integer(catalog["cooldown_seconds"], 31536000, 1)
    ):
        raise ValueError("Invalid village gift mock catalog")
    return catalog


@lru_cache(maxsize=2)
def native_pool(path, stamp, size):
    row = source_tables(path.read_bytes()).get("lobbyvillage")
    if row:
        data = json.loads(row[1])
        constants = data.get("Constants", {})
        if "PrincessPresentCandidate" in constants:
            return legacy_gift.pool(constants, data["Candidate"])
    return None


def receive(account, body, operation_id, now=None):
    if (
        body not in (None, {})
        or not isinstance(operation_id, str)
        or not 1 <= len(operation_id) <= 200
        or account.needs_prologue()
    ):
        raise ValueError("Village gift accepts no parameters after the prologue")
    path = account.references.directory / "static_data_get.bin"
    native = None
    if path.is_file():
        stat = path.stat()
        native = native_pool(path, stat.st_mtime_ns, stat.st_size)
    with hero_transaction(account.db):
        return collect(account, operation_id, now, native)


def collect(account, operation_id, now, native):
    village = current_village(account.db)
    if account.db.execute(
        "SELECT 1 FROM village_gift_mock_requests WHERE operation_id=?", (operation_id,)
    ).fetchone():
        return {"UserLobbyVillage": village}
    interval = (
        native[0]
        if native
        else timedelta(seconds=load_catalog(account.references)["cooldown_seconds"])
    )
    profile = account.profile()
    user = profile["User"]
    if (
        not integer(village.get("UserId"), MAX_REVISION, 1)
        or village["UserId"] != user.get("Id")
        or "NextGiftTime" not in village
    ):
        raise ValueError("Invalid village gift owner or saved timer")
    now = datetime.fromtimestamp(time.time(), timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("Village gift clock must have a timezone")
    now = now.astimezone(timezone.utc)
    stamp = village["NextGiftTime"]
    due = None
    if stamp is not None:
        if not isinstance(stamp, str) or not TIMESTAMP.fullmatch(stamp):
            raise ValueError("Invalid saved village gift timer")
        try:
            due = datetime.fromisoformat(stamp).astimezone(timezone.utc)
            # Preserve a seventh .NET fraction digit in the eligibility check.
            fraction = TIMESTAMP.fullmatch(stamp).group(1) or ""
            due += timedelta(microseconds=len(fraction) == 7 and fraction[-1] != "0")
        except (ValueError, OverflowError) as exc:
            raise ValueError("Invalid saved village gift timer") from exc
    changed = due is not None and now >= due
    if changed:
        if not integer(village.get("Cas"), MAX_REVISION - 1):
            raise ValueError("Invalid village gift revision")
        try:
            next_time = now + interval
        except OverflowError as exc:
            raise ValueError("Village gift timer overflow") from exc
        village["NextGiftTime"] = next_time.isoformat(timespec="microseconds")
        village["Cas"] += 1
    result = {"UserLobbyVillage": village}
    if changed and native:
        rows = native[1]
        item = random.choices(rows, weights=[r["Probability"] for r in rows])[0]
        if not integer(user.get("Cas"), MAX_REVISION - 1):
            raise ValueError("Invalid Princess gift inventory revision")
        added = farm_state.grant(user, [item], {item["ItemId"]})
        user["Cas"] += 1
        result.update(User=user, AddedItems=added)
    if changed:
        if native:
            save_profile(account, profile)
        account.db.execute(
            "INSERT INTO village_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
            (json.dumps(village, separators=(",", ":")),),
        )
    account.db.execute(
        "INSERT INTO village_gift_mock_requests VALUES(?,?)",
        (operation_id, village["NextGiftTime"]),
    )
    return result
