# SPDX-License-Identifier: Apache-2.0
"""Import the supplied Drive content and save into a separate launcher profile."""

import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from guardian_tales.content.content_pack import import_pack, load_manifest

DATABASES = ("server.sqlite3", "andras-myth-trial.sqlite3")


def install_content(manifest, destination):
    manifest = Path(manifest)
    info = load_manifest(manifest)
    for part in info["parts"]:
        name = part["name"]
        if Path(name).name != name or not (manifest.parent / name).is_file():
            raise ValueError(f"Place the missing part next to the manifest: {name}")
    destination = Path(destination)
    if destination.exists():
        raise ValueError("This profile already has content. Use Verify files to check it.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        prepared = Path(temp) / "content"
        result = import_pack(manifest, prepared)
        prepared.rename(destination)
    return result


def import_account(archive, destination):
    destination = Path(destination)
    if destination.exists():
        raise ValueError(
            "This profile already has a state directory. Your working save is retained."
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with (
        zipfile.ZipFile(archive) as source,
        tempfile.TemporaryDirectory(dir=destination.parent) as temp,
    ):
        prepared = Path(temp) / "state"
        prepared.mkdir()
        entries = source.namelist()
        if DATABASES[0] not in entries:
            raise ValueError("Choose the account ZIP containing server.sqlite3.")
        for name in DATABASES:
            if name not in entries:
                continue
            checksum = name + ".sha256"
            if entries.count(name) != 1 or entries.count(checksum) != 1:
                raise ValueError(f"Missing checksum or repeated entry for {name}.")
            if source.getinfo(checksum).file_size > 512 or source.getinfo(name).file_size > 2**31:
                raise ValueError(f"Unexpected size for {name} or its checksum.")
            words = source.read(checksum).decode("ascii").split()
            if not words or not re.fullmatch(r"[a-fA-F0-9]{64}", words[0]):
                raise ValueError(f"Invalid checksum for {name}.")
            path = prepared / name
            with source.open(name) as incoming, path.open("xb") as target:
                shutil.copyfileobj(incoming, target)
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != words[0].lower():
                    raise ValueError(f"Checksum mismatch for {name}.")
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError(f"Integrity check failed for {name}.")
                if (
                    name == DATABASES[0]
                    and not db.execute("SELECT 1 FROM imported_account WHERE id=1").fetchone()
                ):
                    raise ValueError("No imported account found in the selected save.")
        prepared.rename(destination)


def content_status(content):
    report = content / "import-report.json"
    if not report.is_file():
        return None
    data = json.loads(report.read_text(encoding="utf-8"))
    if data.get("result") != "PASS" or not all(
        (content / name).is_file()
        for name in ("manifest.json", "content-manifest.json", "reference/static_data_get.bin")
    ):
        raise ValueError("The installed pack is incomplete. Check your content files.")
    return data["content_id"]
