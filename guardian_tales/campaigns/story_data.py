# SPDX-License-Identifier: Apache-2.0
"""Numbered campaign and standalone story specifications from the client tables."""

import json
from functools import lru_cache

from guardian_tales.modes.guild.raid_static import decode, records


def load(references):
    path = references.directory / "static_data_get.bin"
    if not path.is_file():
        return {}, {}, {}
    stat = path.stat()
    return _parsed_file(path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=2)
def _parsed_file(path, stamp, size):
    return parse(path.read_bytes(), include_standalone=True)


@lru_cache(maxsize=2)
def parse(body, *, include_standalone=False):
    _, tables = records(decode(body))
    if not {"chapterdata", "stages", "quests"} <= tables.keys():
        return {}, {}, {}

    chapters = {}
    standalone = {}
    for row in json.loads(tables["chapterdata"][1])["Chapter"]:
        code = row["ChapterId"]
        if not row.get("FirstStageId"):
            continue
        name = row["Chapters"]
        if 10000 < code < 10300 and name.startswith("chapter_"):
            chapters[code] = []
        elif include_standalone and name.startswith(("event_", "shortstory_", "memorial_")):
            standalone[code] = row
            chapters[code] = []

    required_previous = {}
    if "mainqueststagesequence" in tables:
        for row in json.loads(tables["mainqueststagesequence"][1]):
            ids = row["StageSequence"]
            visited = set(ids[:1])
            for previous, stage_id in zip(ids, ids[1:]):
                # Revisiting a hub later in the quest must not overwrite the
                # original prerequisite or gate its first visit on a later stage.
                if stage_id not in visited:
                    required_previous[stage_id] = previous
                    visited.add(stage_id)

    stages = {}
    for row in json.loads(tables["stages"][1]):
        stage_id = row["Id"]
        chapter_code = stage_id // 10000
        challenge = (
            61000 <= chapter_code < 62000
            and chapter_code - 1000 in standalone
            and (row.get("Name") or "").startswith("substage_")
        )
        # Main stages and side stages/passages share the story map's chapter code.
        if 11000 < chapter_code < 11300:
            chapter_code -= 1000
        if challenge:
            # The challenge tab requests its own code. Its stages do not affect
            # the story tab's completion and collectible totals.
            chapters.setdefault(chapter_code, [])
        if chapter_code not in chapters:
            continue
        key = str(stage_id)
        if key in stages:
            raise ValueError("Duplicate story stage in preserved tables")
        chapters[chapter_code].append(key)
        required_stage = row.get("ClearedStageId") or required_previous.get(stage_id)
        required_quests = row.get("ClearedQuests") or []
        stages[key] = {
            "name": row.get("Name"),
            "chapter": chapter_code,
            "stamina": row["Stamina"],
            "tilemap": row["Tilemap"].get("Default"),
            "requires_cleared": [required_stage] if required_stage else [],
            "requires_quests": required_quests,
            "open_substages": row.get("OpenSubStages") or [],
            "quest_ids": row.get("Quests") or [],
            "requires_discovery": not (row.get("IsOpened") or required_stage or required_quests)
            or bool(row.get("MarkerCondition")),
        }
        chapter = standalone.get(chapter_code - 1000 if challenge else chapter_code)
        if chapter:
            stage = stages[key]
            stage["standalone"] = True
            if chapter["Chapters"].startswith(("event_", "shortstory_")):
                # The native ChapterCode groups both episode types under one currency.
                stage["purple_coin"] = 70016
            if chapter["Chapters"].startswith("event_"):
                stage["stamina"] = row.get("SideStoryStamina") or row["Stamina"]
            if challenge and row.get("IsOpened") and chapter.get("LastStageId"):
                # The native challenge tab opens after the episode's final story stage.
                stage["requires_cleared"] = [chapter["LastStageId"]]

    story_quest_ids = {quest_id for stage in stages.values() for quest_id in stage["quest_ids"]}
    quests = {
        r["Id"]: r
        for r in json.loads(tables["quests"][1])
        if r["Id"] in story_quest_ids
        or 10000 + (r.get("Chapter") or 0) in chapters
        or r.get("Chapter") in standalone
    }
    return chapters, stages, quests


def stage_quest(stages, quests, stage_id, quest_id):
    stage = stages.get(str(stage_id), {})
    if quest_id in stage.get("quest_ids", []):
        return True
    # A pair of hidden chapter quests have no individual stage assignment.
    return (
        quest_id in quests
        and quests[quest_id].get("Type") == "Hidden"
        and stage.get("chapter")
        == (0 if stage.get("standalone") else 10000) + (quests[quest_id].get("Chapter") or 0)
        and not any(quest_id in s["quest_ids"] for s in stages.values())
    )
