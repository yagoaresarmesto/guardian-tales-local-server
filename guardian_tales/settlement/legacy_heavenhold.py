# SPDX-License-Identifier: Apache-2.0
"""Open the separate Heavenhold lobby used before World 19."""

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.campaigns.campaign import STAGE_CLEARED, STAGE_OPENED
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables

from .village import integer

ENTER = "/heavenhold/enter"
RESOURCE = "UserHeavenHold"
INN_POSITION = (17, 28)


@lru_cache(maxsize=2)
def catalog(data):
    tables = source_tables(data)
    if not {"heavenholddeploydata", "heavenholdspot", "unlockfeature"} <= tables.keys():
        raise ValueError("Legacy Heavenhold needs its original deployment and unlock tables")
    specs = {row["Id"]: row for row in json.loads(tables["heavenholddeploydata"][1])}
    spots = json.loads(tables["heavenholdspot"][1])
    features = {row["Id"]: row for row in json.loads(tables["unlockfeature"][1])}
    if not spots or not all(row["SpecId"] in specs for row in spots):
        raise ValueError("Legacy Heavenhold has unknown default deployments")
    (inn_spot,) = (s["Id"] for s in spots if (s["X"], s["Y"]) == INN_POSITION)
    (inn,) = (
        row["Id"]
        for row in specs.values()
        if row.get("BuildingType") == "Inn" and row["Level"] == 1
    )
    requirements = []
    for feat, kind in ((6, "StageClear"), (96, "StageOpen")):
        feature = features.get(feat, {})
        regions = feature.get("Value", {})
        stage = regions.get("KakaoGlobal", regions.get("Default"))
        if feature.get("Type") != kind or not integer(stage, minimum=1):
            raise ValueError("Missing Legacy Heavenhold story gates")
        requirements.append(str(stage))
    return spots, inn_spot, inn, *requirements


def available(account):
    _, _, _, opens_at, switches_at = catalog(account.references.read_bytes("static_data_get.bin"))
    stages = account.profile()["UserProgress"]["StageStates"]
    return bool(stages.get(opens_at, 0) & STAGE_CLEARED) and not (
        stages.get(switches_at, 0) & (STAGE_OPENED | STAGE_CLEARED)
    )


def initial(account, now):
    data = account.references.read_bytes("static_data_get.bin")
    spots, inn_spot, inn, *_ = catalog(data)
    tables = source_tables(data)
    preset = {inn_spot: inn}
    if "heavenholdpreset2" in tables:
        rows = json.loads(tables["heavenholdpreset2"][1])
        known_spots = {s["Id"] for s in spots}
        known_deployments = {s["Id"] for s in json.loads(tables["heavenholddeploydata"][1])}
        if len({s["Id"] for s in rows}) != len(rows) or any(
            s["Id"] not in known_spots or s["SpecId"] not in known_deployments for s in rows
        ):
            raise ValueError("Invalid Legacy Heavenhold starting layout")
        preset.update({s["Id"]: s["SpecId"] for s in rows})
    start = now.isoformat()
    tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return {
        "DeployData": [
            {
                "Id": s["Id"],
                "SpecId": preset.get(s["Id"], s["SpecId"]),
                "WorkType": 0,
                "EndTime": 0,
            }
            for s in spots
        ],
        "Visitors": initial_visitors(data, account.profile()["UserProgress"], now),
        "Parties": [],
        "WorkerUsingCount": 0,
        "LastGenerateTime": start,
        "LastHarvestTime": {"Building": start, "SoulPoint": start},
        "NextGiftTime": tomorrow.isoformat(),
        "NextShopRefreshTime": tomorrow.isoformat(),
        "PurchasedShopItemCount": {},
        "SaleProductIds": [],
    }


def initial_visitors(data, progress, now):
    tables = source_tables(data)
    if "followers" not in tables or "heavenholddata" not in tables:
        return []
    owned = set(progress.get("Followers", []))
    eligible = [
        row["Id"]
        for row in json.loads(tables["followers"][1])["Followers"]
        if row.get("HeavenholdVisitRegard") and row["Id"] in owned
    ]
    rules = json.loads(tables["heavenholddata"][1])["Constants"]
    first_visit = int(now.timestamp()) + rules["VisitFollowerInterval"]
    return [
        {"Id": ident, "NextVisitTime": first_visit, "NextSuperSoulPoint": False}
        for ident in eligible[: rules["VisitFollowerMaxCount"]]
    ]


def current(account):
    table = account.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='legacy_heavenhold_state'"
    ).fetchone()
    if table:
        row = account.db.execute("SELECT value FROM legacy_heavenhold_state WHERE id=1").fetchone()
        if row:
            return json.loads(row[0])
    entry = preserved_read(account.db, ENTER)
    if entry is not None:
        return entry[RESOURCE]
    return initial(account, datetime.now(timezone.utc))


def write(db, state):
    db.execute(
        "CREATE TABLE IF NOT EXISTS legacy_heavenhold_state "
        "(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)"
    )
    db.execute(
        "INSERT INTO legacy_heavenhold_state VALUES(1,?) "
        "ON CONFLICT(id) DO UPDATE SET value=excluded.value WHERE value<>excluded.value",
        (json.dumps(state, separators=(",", ":")),),
    )


def enter(account, route, request, operation_id=None):
    if request not in (None, {}):
        if (
            not isinstance(request, dict)
            or set(request) != {"IsPartial", "LastLobbyShopUpdated"}
            or type(request["IsPartial"]) is not bool
        ):
            raise ValueError("Legacy Heavenhold entry expects its original cache fields")
        hint = request["LastLobbyShopUpdated"]
        if hint is not None and (
            not isinstance(hint, str) or datetime.fromisoformat(hint).utcoffset() is None
        ):
            raise ValueError("Invalid Legacy Heavenhold shop cache timestamp")
    if not available(account):
        raise ValueError("Legacy Heavenhold is available between its two story gates")
    with hero_transaction(account.db):
        state = current(account)
        write(account.db, state)
    return {RESOURCE: state, "PrincessAlarm": 0}
