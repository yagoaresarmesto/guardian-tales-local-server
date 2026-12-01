# SPDX-License-Identifier: Apache-2.0
"""Play menu prerequisites, saved mode entry and Co-op Expedition narrative history."""

from guardian_tales.modes.expedition import coop_narratives, coop_presets

COOP_STAGE_RANKINGS = "/coop-expedition/get-stage-rankings"
PLAY_MENU_ROUTES = (
    "/coop-expedition/enter",
    COOP_STAGE_RANKINGS,
    coop_narratives.MARK,
    "/rift/enter",
    "/tower-infinity/enter",
    "/tower-infinity/get-rankings",
)


def read(store, route, body):
    if route == COOP_STAGE_RANKINGS:
        if not isinstance(body, dict) or set(body) not in ({"stageId"}, {"StageId"}):
            raise ValueError("Select one Co-op Expedition stage for the Hall of Fame")
        stage = next(iter(body.values()))
        if type(stage) is not int or not 1 <= stage <= 0x7FFFFFFF:
            raise ValueError("Invalid Co-op Expedition stage ID")
        # The Hall of Fame caches one ranking list per stage. Local solo runs have no room ranking.
        return {"Rankings": []}
    if route == "/tower-infinity/get-rankings":
        if body not in (None, {}):
            raise ValueError("Infinite tower rankings accept no parameters")
        # The offline server has no shared leaderboard. The native callback
        # and list view require a non-null Rankings list, including when empty.
        return {"Rankings": []}
    if route == "/tower-infinity/enter":
        if body not in (None, {}):
            raise ValueError("Infinite tower entry accepts no parameters")
        tower = store.account.profile()["UserProgress"].get("TowerInfinity")
        if (
            not isinstance(tower, dict)
            or type(tower.get("Floor")) is not int
            or not -0x7FFFFFFF <= tower["Floor"] <= 0x7FFFFFFF
        ):
            raise ValueError("Invalid saved infinite tower progress")
        # The entry callback reads this top-level object directly. Returning
        # only UserProgress would not satisfy it. Retain legacy Formation and
        # signed floors without migrating presets or saving any state.
        return {"TowerInfinity": tower}
    if route == "/rift/enter":
        if body not in (None, {}):
            raise ValueError("Rift entry accepts no parameters")
        # Return the saved selections, including imported evolution-stone
        # rewards. Entry does not reset them or refresh daily bonuses.
        return {"UserProgress": store.account.profile()["UserProgress"]}
    if route not in ("/coop-expedition/enter", coop_narratives.MARK):
        raise ValueError("Unsupported contents-book read")
    if route == "/coop-expedition/enter" and (
        not isinstance(body, dict)
        or set(body) != {"IsPartial"}
        or type(body["IsPartial"]) is not bool
    ):
        raise ValueError("Cooperative expedition entry requires a Boolean IsPartial")
    slots = coop_presets.slots(store.db)
    # Imports supply the slots. The local save tracks watched scenes.
    # Send the full resource even if the client enters with an older cache.
    narratives = (
        coop_narratives.mark(store.account, body)
        if route == coop_narratives.MARK
        else coop_narratives.viewed(store.db)
    )
    return {
        "IsPartial": False,
        "UserCoopExpedition": {
            "Slots": slots,
            "StageStates": {},
            "Narratives": narratives,
            "LikeCount": 0,
            "DailyRandomMatchRewardCount": 0,
            "WeeklyRandomMatchRewardCount": 0,
            "WeeklyHelpRewardCount": 0,
            "WeeklyClearRewardCount": {},
            "LastUpdated": "2000-01-01T00:00:00+00:00",
            "BonusTreasureCount": 0,
        },
    }
