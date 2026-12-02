# SPDX-License-Identifier: Apache-2.0
"""Mark verified game requests in the shared offline gameplay route sheet."""

import argparse
import csv
from pathlib import Path

from scripts.audit_routes import coverage

SHEET = Path(__file__).resolve().parents[1] / "docs" / "reference" / "offline-gameplay-routes.csv"


def update(paths, status, sheet=SHEET):
    with sheet.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames
        rows = list(reader)
    recorded = {row["route"]: row for row in rows}
    if len(recorded) != len(rows):
        raise ValueError("The route sheet contains duplicate paths")
    registered = {
        row["route"]
        for row in coverage()["routes"]
        if row["native_game_methods"] and row["registered_in_checkout"]
    }
    for path in sorted(set(paths)):
        if path not in recorded or path not in registered:
            raise ValueError(f"{path} requires a registered game handler and a route-sheet row")
        entry = recorded[path]
        if entry["status"] == "Previously registered":
            raise ValueError(f"{path} belongs to the original baseline")
        if status == "Added and deployed" and entry["status"] not in (
            "Added and tested",
            "Added and deployed",
        ):
            raise ValueError(f"Mark {path} tested before recording deployment")
        if entry["status"] == "Added and deployed":
            continue
        entry["status"] = status
    with sheet.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tested", action="store_true", help="record passing automated checks")
    mode.add_argument("--deployed", action="store_true", help="record a verified local restart")
    mode.add_argument(
        "--needs-data", action="store_true", help="record a tested handler awaiting required data"
    )
    mode.add_argument(
        "--practice-only", action="store_true", help="record a handler limited to local practice"
    )
    parser.add_argument("routes", nargs="+", help="use each exact game request path")
    args = parser.parse_args()
    try:
        status = "Added and tested"
        if args.deployed:
            status = "Added and deployed"
        elif args.needs_data:
            status = "Implemented, needs data"
        elif args.practice_only:
            status = "Solo practice only"
        update(args.routes, status)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
