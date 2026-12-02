# SPDX-License-Identifier: Apache-2.0
"""Handle legacy Base Camp party slots and timed Guardian Point collection."""

import json
import time
from math import isfinite

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.heroes.characters import hero_transaction
from guardian_tales.settlement.village import GOLD, MAX_REVISION, MAX_TIME, integer

from . import basecamp_parties, farm_state, legacy_heavenhold, village_tickets

CHANGE = "/heavenhold/basecamp/change-party"
UNLOCK = "/heavenhold/basecamp/unlock-party"
HARVEST = "/heavenhold/harvests/basecamp"
TICKET = "/heavenhold/harvests/basecamp/ticket"
FIELDS = {
    CHANGE: {"PartyId", "CharacterIds"},
    UNLOCK: {"PartyId"},
    HARVEST: {"HarvestTime"},
    TICKET: {"ItemId", "Count"},
}
ROUTES = tuple(FIELDS)
# Both IDs share the GuardianBaseCamp popup. The sealed 200500 opens neither.
PRODUCERS = (200501, 200502)


def timestamp(value):
    return type(value) in (float, int) and 0 <= value <= MAX_TIME and isfinite(value)


def harvest(user, portal, party_view, data, end):
    start = portal.get("EndTime")
    if not timestamp(start):
        raise ValueError("Invalid saved Legacy Base Camp production clock")
    limit = data.guardian
    elapsed = min(end - start, limit["HarvestGuardianPointMaxTime"])
    if elapsed < limit["HarvestGuardianPointMinTime"]:
        return []
    portal["EndTime"] = end
    score = int(basecamp_parties.hourly_score(user, party_view, data) * elapsed / 3600)
    if not integer(score):
        raise ValueError("Legacy Base Camp production exceeds the supported balance")
    return village_tickets.camp_rewards(user, data, score)


def handle(account, route, body, operation_id):
    if (
        not operation_id
        or route not in FIELDS
        or not isinstance(body, dict)
        or body.keys() != FIELDS[route]
        or any(
            not integer(value, minimum=1)
            for key, value in body.items()
            if key not in {"CharacterIds", "HarvestTime"}
        )
        or (route == HARVEST and not timestamp(body.get("HarvestTime")))
        or not legacy_heavenhold.available(account)
    ):
        raise ValueError("Invalid or unavailable Legacy Base Camp action")
    encoded = json.dumps(body, separators=(",", ":"), sort_keys=True)
    db = account.db
    with hero_transaction(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS legacy_basecamp_requests "
            "(id TEXT PRIMARY KEY, route TEXT NOT NULL, body TEXT NOT NULL)"
        )
        prior = db.execute(
            "SELECT route,body FROM legacy_basecamp_requests WHERE id=?", (operation_id,)
        ).fetchone()
        profile = account.profile()
        user = profile["User"]
        state = legacy_heavenhold.current(account)
        payload = {"User": user, legacy_heavenhold.RESOURCE: state, "AddedItems": []}
        if prior:
            if prior != (route, encoded):
                raise ValueError("Legacy Base Camp identity reused for another operation")
            return payload
        portals = [row for row in state["DeployData"] if row["SpecId"] in PRODUCERS]
        if len(portals) != 1 or portals[0].get("WorkType", 0) != 0:
            raise ValueError("Open the Legacy Guardian Base Camp first")
        portal = portals[0]
        data = basecamp_parties.catalog(account.references.read_bytes("static_data_get.bin"))
        party_view = {"BaseCampParties": state["Parties"]}
        rewards = []
        if route in (UNLOCK, CHANGE):
            selection = {"partyId": body["PartyId"], "characterIds": body.get("CharacterIds")}
            basecamp_parties.update_party(user, party_view, data, selection, route == CHANGE)
        elif route == TICKET:
            rewards = village_tickets.camp_ticket(
                user, party_view, data, {"itemId": body["ItemId"], "count": body["Count"]}
            )
        else:
            rewards = harvest(user, portal, party_view, data, min(body["HarvestTime"], time.time()))
        if rewards:
            if not integer(user["Cas"], MAX_REVISION - 1):
                raise ValueError("Legacy Base Camp revision overflow")
            point = data.guardian["GuardianPointItemId"]
            payload["AddedItems"] = farm_state.grant(user, rewards, {GOLD, point})
            user["Cas"] += 1
            save_profile(account, profile)
        legacy_heavenhold.write(db, state)
        db.execute(
            "INSERT INTO legacy_basecamp_requests VALUES(?,?,?)", (operation_id, route, encoded)
        )
        return payload
