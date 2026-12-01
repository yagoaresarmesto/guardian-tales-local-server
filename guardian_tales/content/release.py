# SPDX-License-Identifier: Apache-2.0
"""Availability of an item or collection in the supported Global game catalog."""

from datetime import datetime, timezone


def available_in_client(row, version, now):
    start_version = row.get("VersionFrom", {}).get("KakaoGlobal")
    if start_version and tuple(map(int, start_version.lstrip("v").split("."))) > version:
        return False
    stamp = row.get("DateFrom", {}).get("KakaoGlobal")
    if not stamp:
        return True
    try:
        start = datetime.fromisoformat(stamp)
    except ValueError:
        # Some Global entries write midnight as "0:00:00".
        start = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    return (start if start.tzinfo else start.replace(tzinfo=timezone.utc)) <= now
