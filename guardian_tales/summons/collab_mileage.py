# SPDX-License-Identifier: Apache-2.0
"""Convert expired legacy collaboration mileage into ordinary mileage."""

import json
from datetime import datetime, timezone
from functools import lru_cache

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.modes.guild.raid_static import source_tables
from guardian_tales.rewards.challenges import grant_reward
from guardian_tales.settlement.village import INT_MAX, MAX_REVISION, integer

ROUTE = "/user/exchange-mileage"
MILEAGE = 70014


@lru_cache(maxsize=2)
def expiries(data):
    tables = source_tables(data)
    if not {"items", "liveevent", "seasondate"} <= tables.keys():
        raise ValueError("Missing Legacy collaboration mileage dates")
    items = {
        row["Id"]
        for row in json.loads(tables["items"][1])
        if row.get("Name", "").startswith("limited_mileage_ticket")
    }
    events = json.loads(tables["liveevent"][1])["CollaborationEvents"]
    periods = {r["Id"]: r["To"] for r in json.loads(tables["seasondate"][1])["EventPeriod"]}
    dates = {}
    for event in events:
        # The older client stores mileage assets at 73000 + collaboration ID.
        item = 73000 + event["Id"]
        if item not in items:
            continue
        deadline = datetime.fromisoformat(periods[event["SeasonId"]]["KakaoGlobal"])
        if deadline.utcoffset() is None or item in dates:
            raise ValueError("Invalid or ambiguous Legacy collaboration mileage period")
        dates[item] = deadline
    return dates


def current_time():
    return datetime.now(timezone.utc)


def handle(account, route, body, operation_id):
    if route != ROUTE or body not in (None, {}) or not operation_id or account.needs_prologue():
        raise ValueError("Exchange Legacy collaboration mileage after the prologue")
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS collab_mileage_requests (operation_id TEXT PRIMARY KEY)"
        )
        profile = account.profile()
        user = profile["User"]
        result = {"User": user, "ExchangeMileage": 0}
        if db.execute(
            "SELECT 1 FROM collab_mileage_requests WHERE operation_id=?", (operation_id,)
        ).fetchone():
            return result
        periods = expiries(account.references.read_bytes("static_data_get.bin"))
        now = current_time()
        assets = {r["Id"]: r for r in user["Assets"]}
        if len(assets) != len(user["Assets"]):
            raise ValueError("Legacy collaboration mileage requires unique asset balances")
        exchange = 0
        for item, deadline in periods.items():
            if now <= deadline or item not in assets:
                continue
            row = assets[item]
            amount = row["Amount"]
            if not integer(amount) or not integer(row.get("Spent"), INT_MAX - amount, -INT_MAX - 1):
                raise ValueError("Invalid Legacy collaboration mileage balance")
            exchange += amount
            row["Amount"] = 0
            row["Spent"] += amount
        if exchange:
            if not integer(exchange, minimum=1) or not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError("Mileage exchange exceeds the supported balance or revision")
            grant_reward(user, assets, {"item_id": MILEAGE, "amount": exchange})
            result["ExchangeMileage"] = exchange
            user["Cas"] += 1
            save_profile(account, profile)
        db.execute("INSERT INTO collab_mileage_requests VALUES(?)", (operation_id,))
        return result
