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
            "native_game_methods": methods.get(path, []),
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
    args = parser.parse_args()
    try:
        report = coverage(args.state_db)
    except (OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Could not read the route audit inputs: {exc}\n")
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
