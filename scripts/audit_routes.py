# SPDX-License-Identifier: Apache-2.0
"""Compare the preserved Android API inventory with this checkout's dispatch tables."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from guardian_tales.runtime.bootstrap import BOOTSTRAP_ROUTES
from guardian_tales.runtime.platform import PLATFORM_ROUTES

REFERENCE = Path(__file__).resolve().parents[1] / "docs" / "reference"

# This triages the remaining engineering work. It does not imply a method is
# reachable in this build or that its server-side rules have been recovered.
PEER_SYSTEMS = {
    "arena",
    "champion-arena",
    "chat",
    "deathmatch",
    "friend2",
    "friendly-arena",
    "friendly-deathmatch",
    "guild-castle",
}
PEER_ACTIONS = {
    "animate",
    "cancel-matching",
    "chat",
    "create",
    "get-room-list",
    "get-stage-id-by-room-id",
    "give-like",
    "invite-coop",
    "join",
    "kick",
    "leave",
    "request-join",
    "request-matching",
    "save-troll",
    "set-private-room",
    "set-ready",
    "set-recruiting",
}
PLATFORM_ACTIONS = {
    "/inbox/use-kong-coupon",
    "/shop/claim-subscribe",
    "/shop/fallback-invoice-cashshop-item",
    "/shop/invoice-cashshop-item",
    "/shop/reserve-cashshop-item",
    "/shop/set-user-age",
    "/user/claim-survey-rewards",
    "/user/get-web-event-token",
    "/user/report",
}


def area(path):
    family, _, action = path.lstrip("/").partition("/")
    if (
        family in {"abuser-report", "ad", "auth", "kakao", "static-data", "test", "web-event"}
        or path in PLATFORM_ACTIONS
    ):
        return "platform-or-service"
    if (
        family in PEER_SYSTEMS
        or family == "guild"
        or (family in {"coop-expedition", "escape"} and action in PEER_ACTIONS)
    ):
        return "guild-or-multiplayer"
    return "local-gameplay-candidate"


def read_history(database):
    history = defaultdict(dict)
    if database is None:
        return history
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for name, value in db.execute(
            "SELECT name, value FROM counters WHERE name LIKE 'api:/%'"
            " OR name GLOB 'rejected_api:/*' OR name GLOB 'unsupported_api:/*'"
            " OR name LIKE 'platform:/%'"
        ):
            kind, route = name.split(":", 1)
            history[route][kind] = value
    return history


def coverage(database=None):
    original = json.loads((REFERENCE / "client-api-inventory.json").read_text(encoding="utf-8"))
    additions = json.loads((REFERENCE / "client-api-additions.json").read_text(encoding="utf-8"))
    callers = json.loads((REFERENCE / "client-api-callers.json").read_text(encoding="utf-8"))[
        "callers"
    ]
    methods = {row["route"]: row["client_methods"] for row in original["routes"]}
    methods.update({path: [name] for path, name in additions["additional_route_methods"].items()})
    contracts = json.loads((REFERENCE / "api-contracts.json").read_text(encoding="utf-8"))
    sampled = {row["route"] for row in contracts["routes"]}
    history = read_history(database)
    game = set(BOOTSTRAP_ROUTES)
    platform = set(PLATFORM_ROUTES)
    routes = []
    systems = defaultdict(Counter)
    observed_missing = []
    for path in sorted(methods.keys() | game | platform | history.keys() | sampled):
        is_platform = path in platform or "platform" in history.get(path, {})
        registered = path in (platform if is_platform else game)
        row = {
            "route": path,
            "transport": "platform-https" if is_platform else "game",
            "registered_in_checkout": registered,
            "area": "platform-or-service" if is_platform else area(path),
            "native_game_methods": methods.get(path, []),
            "direct_native_callers": callers.get(path, []),
            "startup_response_sample": path in sampled,
        }
        if database is not None:
            row["local_counters"] = history.get(path, {})
            if history.get(path, {}).get("unsupported_api") and not registered:
                observed_missing.append(path)
        routes.append(row)
        if path in methods:
            group = systems[path.split("/")[1]]
            group["registered" if registered else "unregistered"] += 1
    summary = {
        "native_game_routes": len(methods),
        "native_game_routes_registered": len(methods.keys() & game),
        "native_game_routes_unregistered": len(methods.keys() - game),
        "unregistered_by_area": dict(
            sorted(Counter(area(p) for p in methods.keys() - game).items())
        ),
        "registered_game_routes_outside_native_inventory": sorted(game - methods.keys()),
        "registered_platform_routes": sorted(platform),
    }
    if database is not None:
        summary["historically_unsupported_still_unregistered"] = observed_missing
    return {
        "client_version": original["client_version"],
        "summary": summary,
        "systems": {
            name: {"registered": counts["registered"], "unregistered": counts["unregistered"]}
            for name, counts in sorted(systems.items())
        },
        "routes": routes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state-db",
        type=Path,
        help="read cumulative route counters from an existing server.sqlite3",
    )
    parser.add_argument(
        "--json", action="store_true", help="print the complete route-by-route report"
    )
    parser.add_argument(
        "--remaining",
        action="store_true",
        help="list every unregistered native game path with its feature area",
    )
    args = parser.parse_args()
    try:
        report = coverage(args.state_db)
    except (OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Could not read the route audit inputs: {exc}\n")
    if args.remaining:
        missing = [
            r
            for r in report["routes"]
            if r["native_game_methods"] and not r["registered_in_checkout"]
        ]
        if args.json:
            print(json.dumps(missing, indent=2))
        else:
            for name in sorted({r["area"] for r in missing}):
                group = [r for r in missing if r["area"] == name]
                print(f"\n{name} ({len(group)})")
                for row in group:
                    print(row["route"])
        return
    if args.json:
        print(json.dumps(report, indent=2))
        return
    summary = report["summary"]
    print(
        f"Android {report['client_version']}: {summary['native_game_routes']} native game routes, "
        f"{summary['native_game_routes_registered']} registered, "
        f"{summary['native_game_routes_unregistered']} unregistered."
    )
    print(f"{'System':<24} {'Registered':>10} {'Unregistered':>12}")
    for system, counts in report["systems"].items():
        print(f"{system:<24} {counts['registered']:>10} {counts['unregistered']:>12}")
    print("Separate HTTPS platform routes:", ", ".join(summary["registered_platform_routes"]))
    extra = summary["registered_game_routes_outside_native_inventory"]
    if extra:
        print("Additional registered game routes:", ", ".join(extra))
    if args.state_db:
        missing = summary["historically_unsupported_still_unregistered"]
        print("Historically unsupported and still unregistered:", ", ".join(missing) or "none")


if __name__ == "__main__":
    main()
