# SPDX-License-Identifier: Apache-2.0
"""Redeem earned Web Event points and cash from a preserved event record."""

from guardian_tales.rewards.live_points import handle_points

CLAIM = "/live-event/claim-web-point-rewards"
ALL = "/live-event/claim-all-web-point-rewards"
BUY = "/live-event/buy-items-by-web-event-cash"
FIELDS = {CLAIM: {"Step"}, ALL: set(), BUY: {"BuyShopId", "Count"}}
ROUTES = tuple(FIELDS)


def handle(account, route, body, operation_id, now=None):
    return handle_points(account, route, body, operation_id, FIELDS, "web", "WebEvents", now)
