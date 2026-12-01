# SPDX-License-Identifier: Apache-2.0
"""Merge local pasture progress with the imported monster book."""

import json

from guardian_tales.accounts.snapshots import preserved_read
from guardian_tales.campaigns.campaign import FREE_GEMS

from . import farm_state

READ = "/pasture/collection-all"
CLAIM = "/pasture/collection-claim-monsters"
BOOK = "PastureMonsterCollections"
NEW = "NewPastureMonsters"
MAX = "MaxPastureMonsters"


def read(db):
    row = db.execute("SELECT data FROM pasture_collection WHERE id=1").fetchone()
    if row:
        return json.loads(row[0])
    return preserved_read(db, READ) or {BOOK: {}, NEW: [], MAX: []}


def save(db, book):
    db.execute("INSERT OR REPLACE INTO pasture_collection VALUES(1,?)", (json.dumps(book),))


def record(db, monsters, cap):
    book = read(db)
    entries = book[BOOK]
    changed = False
    milestone = False
    for monster in monsters:
        spec = monster["SpecId"]
        key = str(spec)
        affinity = monster["Affinity"]
        previous = entries.get(key)
        if previous is None:
            book.setdefault(NEW, []).append(spec)
            milestone = True
        if (previous is None or previous < cap) and affinity == cap:
            book.setdefault(MAX, []).append(spec)
            milestone = True
        if previous is None or previous < affinity:
            entries[key] = affinity
            changed = True
    if changed:
        save(db, book)
    return milestone


def claim(db, user, rules, body):
    if type(body["IsMax"]) is not bool:
        raise ValueError("IsMax must be a Boolean")
    ids = farm_state.ids(body["MonsterSpecIds"])
    book = read(db)
    pending = book.get(MAX if body["IsMax"] else NEW, [])
    if not set(ids) <= set(pending):
        raise ValueError("Monster book reward is unavailable")
    reward = "MaxAffinityReward" if body["IsMax"] else "AcquiredReward"
    gems = sum(farm_state.by_id(rules["PastureMonster"], i)[reward] for i in ids)
    if not any(a["Id"] == FREE_GEMS for a in user["Assets"]):
        raise ValueError("Free gem wallet is missing")
    pending[:] = [i for i in pending if i not in ids]
    save(db, book)
    return {"AddedItems": farm_state.grant(user, [{"ItemId": FREE_GEMS, "Amount": gems}])}, True
