# SPDX-License-Identifier: Apache-2.0
"""Read a local player's retained seasonal Achievement records."""

from guardian_tales.accounts.account_name import owned_member
from guardian_tales.settlement.village import MAX_REVISION, integer

ENTER = "/achievement/enter"
RANKINGS = "/achievement/get-rankings"
ROUTES = (ENTER, RANKINGS)


def read(account, route, body, operation_id=None):
    if route not in ROUTES or body is not None and (not isinstance(body, dict) or body):
        raise ValueError("Achievement reads accept no parameters")
    if route == RANKINGS:
        # The world ranking popup indexes this map by turn. Saves contain no ranking rows.
        return {"Rankings": {}}

    profile = account.profile()
    record = profile.get("UserAchievement")
    if (
        not isinstance(record, dict)
        or not integer(record.get("UserId"), minimum=1)
        or record["UserId"] != profile["User"]["Id"]
        or not integer(record.get("Cas"), MAX_REVISION)
        or not isinstance(record.get("LastChecked"), str)
        or not record["LastChecked"]
    ):
        raise ValueError("Invalid saved Achievement record")
    # The seasonal scene reads LastChecked directly from the response body.
    result = {"LastChecked": record["LastChecked"], "UserAchievement": record}
    member = owned_member(profile)
    if member is not None and isinstance(member.get("Achievement"), dict):
        result["GuildMember"] = member
    return result
