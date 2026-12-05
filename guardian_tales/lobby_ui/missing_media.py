# SPDX-License-Identifier: Apache-2.0
"""Use preserved artwork when native menu image downloads are absent."""

import re
from functools import lru_cache
from io import BytesIO

from guardian_tales.content.reference import ReferenceData
from guardian_tales.panel_common.artwork import Atlas

from .recommended_art import STORY_SCENERY

SCHOOL_POINTS = "media/liveevent/event_kanterbury_high_school/event_liveevent_ic_point_01.png"
EVENT_ITEMS = Atlas("spritesheets/items", "items")
LOCALIZED = re.compile(
    r"(?P<stem>media/(?:guildraid|guildwar|guildmeteor|liveevent/[^/]+)"
    r"/[a-zA-Z0-9._-]+)_[a-z]{2}[A-Z]{2}(?P<suffix>\.png|\.jpg)"
)
STORY = re.compile(
    r"media/(?:short_story/(?:short_story_[a-zA-Z0-9_]+|shortstory_bg)"
    r"|liveevent/event_[a-z0-9_]+/[a-zA-Z0-9._-]*(?:shortstory[a-zA-Z0-9._-]*"
    r"|_[a-z]{2}[A-Z]{2}))\.jpg"
)


@lru_cache(maxsize=6)
def jpeg_preview(path, checksum):
    from PIL import Image

    content = BytesIO()
    with Image.open(path) as image:
        image.convert("RGB").save(content, "JPEG", quality=90)
    return content.getvalue()


def find(library, relative):
    if relative == SCHOOL_POINTS:
        entry = library.files.get("AssetBundles/Android/" + EVENT_ITEMS.bundle)
        if entry:
            local = ReferenceData(entry[0].parents[5] / "reference")
            try:
                return None, EVENT_ITEMS.read(local, frame="purple_coin_event")
            except (ImportError, OSError, KeyError, ValueError):
                pass
    match = LOCALIZED.fullmatch(relative or "")
    if match:
        stem, suffix = match["stem"], match["suffix"]
        for language in ("enUS", "frFR", "esES", "koKR", "jaJP"):
            entry = library.files.get(f"{stem}_{language}{suffix}")
            if entry:
                return entry, None
        if stem.startswith("media/guildraid/") and "_raid_banner_" in stem:
            for path in (
                "media/roadmap/v3.57_roadmap_banner_indaver_journalist_enUS.png",
                "media/guildraid/raid_bg_02.png",
            ):
                if path in library.files:
                    return library.files[path], None
    if STORY.fullmatch(relative or ""):
        entry = library.files.get(STORY_SCENERY)
        if entry:
            try:
                return None, jpeg_preview(*entry)
            except (ImportError, OSError, ValueError):
                return entry, None
    return None, None
