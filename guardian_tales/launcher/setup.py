# SPDX-License-Identifier: Apache-2.0
"""Import the supplied Drive content and save into a separate launcher profile."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from guardian_tales.content.content_pack import import_pack, load_manifest, safe_name
from guardian_tales.runtime.state_lock import StateLock

DATABASES = ("server.sqlite3", "andras-myth-trial.sqlite3")
ACCOUNT_CHECK = "Checking account integrity"


def _preflight(manifest, stage, save):
    parent = stage.parent
    info = load_manifest(manifest)
    missing = []
    for part in info["parts"]:
        name = safe_name(part["name"])
        if Path(name).name != name:
            raise ValueError("Invalid content ZIP part name.")
        path = manifest.parent / name
        if not path.is_file():
            missing.append(name)
        elif path.stat().st_size != part["bytes"]:
            raise ValueError(
                f"The size of {name} differs from the manifest. Download this part again."
            )
    if missing:
        raise ValueError("Place these missing ZIP parts beside the manifest: " + ", ".join(missing))

    # Nested ZIPs remain on disk alongside their expanded resources. Count each output once.
    files = dict(info["payload"])
    files.update(("resources/files/" + name, record) for name, record in info["resources"].items())
    files.update(("reference/" + name, record) for name, record in info["references"].items())
    required = sum((r["bytes"] + 4095) // 4096 * 4096 for r in files.values())
    required += 2 * manifest.stat().st_size + 1024**2
    if save:
        with zipfile.ZipFile(save) as archive:
            required += sum(
                entry.file_size for entry in archive.infolist() if entry.filename in DATABASES
            )
    free = shutil.disk_usage(parent).free
    if free < required:
        raise ValueError(
            f"Not enough space in {parent}. Estimated need: {required / 1024**3:.2f} GiB; available: {free / 1024**3:.2f} GiB."
        )
    probe = stage / "content"
    try:
        probe.mkdir()
        (probe / "test").write_bytes(b"test")
        # Test the actual paths so machines with long-path support keep working.
        if os.name == "nt":
            longest = max(files, key=len)
            deepest = max(files, key=lambda name: len(name.rpartition("/")[0]))
            for name in {longest, deepest}:
                path = probe / name
                if len(str(path.resolve()).encode("utf-16-le")) >= 248 * 2:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
        with tempfile.TemporaryDirectory(dir=parent, prefix=".import-probe-") as temp:
            target = Path(temp)
            target.rmdir()
            probe.rename(target)
    except OSError as error:
        if getattr(error, "winerror", None) == 206:
            raise ValueError(
                f"The resource paths are too long for Windows at {parent}. Move the launcher to a shorter path and try again."
            ) from error
        raise ValueError(
            f"Cannot create and rename a test folder in {parent}. Choose a writable local folder for the launcher. {error}"
        ) from error


def _staging(destination):
    stage = destination.with_name("." + destination.name + "-import")
    if stage.resolve() != stage.parent.resolve() / stage.name:
        raise ValueError("The import staging directory points outside this profile.")
    return stage


def content_pending(destination):
    return (_staging(destination) / "verified").is_file()


def _finish_content(destination, stage, progress):
    if progress:
        progress("Finishing installation", 0, 0)
    save = json.loads((stage / "launcher-import.json").read_text(encoding="utf-8"))["save"]
    prepared = stage / "content"
    if prepared.exists():
        if destination.exists():
            raise ValueError(
                "There is already content at the destination. The staged pack was kept."
            )
        if not content_status(prepared):
            raise ValueError("The staged content report is missing.")
        try:
            prepared.rename(destination)
        except OSError as error:
            raise OSError(
                f"The pack is verified, but could not be moved to {destination}. Close anything using that folder, then choose Retry installation in Setup. {error}"
            ) from error
    elif not content_status(destination):
        raise ValueError("The verified content directory is missing.")
    state = destination.parent / "state"
    try:
        if save and not state.exists():
            if progress:
                progress(ACCOUNT_CHECK, 0, 0)
            import_account(save, state)
    finally:
        # A failed account import can be retried separately once content is installed.
        (stage / "verified").unlink()
        (stage / "launcher-import.json").unlink()
        stage.rmdir()


def retry_content(destination, *, progress=None):
    destination = Path(destination)
    with StateLock(destination.parent, filename=".content-import.lock"):
        if not content_pending(destination):
            raise ValueError("There is no verified installation to retry.")
        _finish_content(destination, _staging(destination), progress)


def install_content(manifest, destination, *, progress=None, save=None):
    manifest, destination = Path(manifest), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with StateLock(destination.parent, filename=".content-import.lock"):
        if content_pending(destination):
            raise ValueError("A verified pack is waiting. Choose Retry installation in Setup.")
        if destination.exists():
            raise ValueError("This profile already has content. Use Verify content to check it.")
        stage = _staging(destination)
        job = stage / "launcher-import.json"
        if stage.exists():
            if job.is_file():
                shutil.rmtree(stage)
            else:
                # An interruption just after mkdir can leave an empty directory.
                try:
                    stage.rmdir()
                except OSError as error:
                    raise ValueError(f"The import folder is already in use: {stage}") from error
        if progress:
            progress("Checking ZIP parts, free space and destination permissions", 0, 0)
        stage.mkdir()
        try:
            job.write_text(
                json.dumps({"save": str(Path(save).resolve()) if save else None}), encoding="utf-8"
            )
            _preflight(manifest, stage, save)
            result = import_pack(manifest, stage / "content", progress=progress)
            (stage / "verified").touch()
        except Exception:
            shutil.rmtree(stage)
            raise
        _finish_content(destination, stage, progress)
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
