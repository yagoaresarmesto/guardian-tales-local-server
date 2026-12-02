# SPDX-License-Identifier: Apache-2.0
"""Persist the signed-in player's friend request preference and read marker."""

from datetime import datetime, timezone

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.solo_dungeons import transact
from guardian_tales.settlement.village import MAX_REVISION, integer

ALLOW = "/friend2/allow-request"
CHECKED = "/friend2/set-checked"
ROUTES = (ALLOW, CHECKED)


def action(account, profile, route, body, now):
    friend = profile["UserFriend"]
    if (
        not isinstance(friend, dict)
        or friend.get("UserId") != profile["User"]["Id"]
        or not integer(friend.get("Cas"), MAX_REVISION)
        or type(friend.get("AllowRequest")) is not bool
        or not isinstance(friend.get("LastChecked"), str)
    ):
        raise ValueError("Invalid saved Friends preferences")
    if route == ALLOW:
        field, value = "AllowRequest", body["AllowRequest"]
    else:
        field = "LastChecked"
        previous = datetime.fromisoformat(friend[field])
        if previous.tzinfo is None:
            raise ValueError("The Friends read marker needs a timezone")
        value = now.isoformat() if now > previous else friend[field]
    if friend[field] != value:
        if friend["Cas"] == MAX_REVISION:
            raise ValueError("Friends preferences revision exhausted")
        friend[field] = value
        friend["Cas"] += 1
        save_profile(account, profile)
    return {"UserFriend": True}


def handle(account, route, body, operation_id, now=None):
    if route == ALLOW:
        if (
            not isinstance(body, dict)
            or set(body) != {"AllowRequest"}
            or type(body["AllowRequest"]) is not bool
        ):
            raise ValueError("The friend request preference requires a Boolean AllowRequest")
    elif route != CHECKED or body not in (None, {}):
        raise ValueError("Marking Friends checked accepts no parameters")
    return transact(account, route, body, operation_id, action, now or datetime.now(timezone.utc))
