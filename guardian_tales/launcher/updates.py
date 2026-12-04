# SPDX-License-Identifier: Apache-2.0
"""Install published Windows packages beside the active runtime and the player profile."""

import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from urllib.request import Request, urlopen

try:
    import certifi
except ImportError:  # Source checkouts can run with only the standard library.
    certifi = None

REPOSITORY = "yagoaresarmesto/guardian-tales-local-server"
API = f"https://api.github.com/repos/{REPOSITORY}/releases"
ASSET = "Guardian-Tales-Launcher-Windows-x64.zip"
STORE = ".launcher-updates"
STAMP = "Application/launcher-build.txt"
VERSION_STAMP = "Application/launcher-version.txt"
LIMIT = 512 * 1024 * 1024


@dataclass(frozen=True)
class Release:
    build: int
    url: str
    size: int
    sha256: str
    version: str | None = None

    @property
    def label(self):
        return f"Version {self.version}" if self.version else f"Build {self.build}"


def update_tls_context():
    context = ssl.create_default_context()
    if certifi is not None:
        context.load_verify_locations(cafile=certifi.where())
    context.set_alpn_protocols(["http/1.1"])
    return context


def latest_release():
    page = 1
    newest = None
    context = update_tls_context()
    while True:
        request = Request(
            f"{API}?per_page=100&page={page}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "GT-local-launcher"},
        )
        with urlopen(request, timeout=20, context=context) as response:
            releases = json.load(response)
        for item in releases:
            tag = item["tag_name"]
            match = re.fullmatch(r"launcher-win-([1-9][0-9]*)", tag)
            if not match or item["draft"] or item.get("prerelease"):
                continue
            number = int(match[1])
            if newest is None or number > newest[0]:
                newest = number, tag, item
        if len(releases) < 100:
            break
        page += 1
    if newest is None:
        return None
    number, tag, item = newest
    title = re.fullmatch(r"Windows launcher ([0-9]+\.[0-9]+(?:\.[0-9]+)?)", item.get("name") or "")
    url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{ASSET}"
    for asset in item["assets"]:
        if asset["name"] != ASSET or asset["browser_download_url"] != url:
            continue
        digest = re.fullmatch(r"sha256:([a-f0-9]{64})", asset.get("digest") or "")
        if asset["state"] == "uploaded" and digest and 0 < asset["size"] <= LIMIT:
            return Release(number, url, asset["size"], digest[1], title[1] if title else None)
    raise ValueError(f"GitHub has no verified Windows package for build {number}. Try again later.")


def installation_root(package):
    if package.name in ("A", "B") and package.parent.name == STORE:
        return package.parent.parent
    return package


def installed_build(package):
    return int((package / STAMP).read_text(encoding="ascii").strip())


def installed_label(package):
    version = package / VERSION_STAMP
    if version.is_file():
        return f"Version {version.read_text(encoding='ascii').strip()}"
    return f"Build {installed_build(package)}"


def download(release, path, report):
    digest = hashlib.sha256()
    received = 0
    with (
        urlopen(release.url, timeout=30, context=update_tls_context()) as source,
        path.open("xb") as target,
    ):
        while chunk := source.read(1024 * 1024):
            received += len(chunk)
            if received > release.size:
                raise ValueError("The download exceeds its published size.")
            digest.update(chunk)
            target.write(chunk)
            report(f"Downloading {release.label.lower()}… {100 * received // release.size}%")
    if received != release.size or digest.hexdigest() != release.sha256:
        raise ValueError("The download failed its SHA-256 or size check. Please try again.")


def unpack(archive, payload, build):
    with zipfile.ZipFile(archive) as bundle:
        if sum(item.file_size for item in bundle.infolist()) > LIMIT * 3:
            raise ValueError("The expanded update is too large.")
        for item in bundle.infolist():
            parts = item.filename.split("/")
            if item.is_dir():
                parts.pop()
            if (
                not parts
                or any(
                    part in ("", ".", "..")
                    or part.endswith((" ", "."))
                    or re.search(r'[\\:<>"|?*\x00-\x1f]', part)
                    or PureWindowsPath(part).is_reserved()
                    for part in parts
                )
                or (
                    parts[0] != "Application"
                    and parts not in (["Launcher.exe"], ["LICENSE"], ["NOTICE"])
                )
            ):
                raise ValueError("Unexpected path in the launcher update.")
            path = payload.joinpath(*parts)
            if item.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(item) as source, path.open("xb") as target:
                    shutil.copyfileobj(source, target)
    if installed_build(payload) != build or not (payload / "Launcher.exe").is_file():
        raise ValueError("The package does not match the published launcher build.")


def check_runtime(payload):
    runtime = payload / "Application"
    env = dict(
        os.environ, TCL_LIBRARY=str(runtime / "tcl/tcl8.6"), TK_LIBRARY=str(runtime / "tcl/tk8.6")
    )
    subprocess.run(
        [
            runtime / "pythonw.exe",
            "-I",
            "-B",
            "-c",
            "import tkinter as tk; from guardian_tales.launcher import ui; tk.Tcl().eval('info patchlevel')",
        ],
        cwd=payload,
        env=env,
        check=True,
        timeout=30,
    )


def install(package, release, report):
    package = package.resolve()
    if release.build <= installed_build(package):
        raise ValueError("This build is already installed or newer.")
    root = installation_root(package)
    store = root / STORE
    if store.resolve() != store:
        raise ValueError("The update folder points outside this installation.")
    store.mkdir(exist_ok=True)
    marker = store / "current"
    active = marker.read_text(encoding="ascii").strip() if marker.exists() else ""
    expected = package.name if package.parent == store else ""
    if active != expected:
        raise ValueError("An update is already selected. Reopen the launcher.")
    slot = store / ("B" if active == "A" else "A")
    with tempfile.TemporaryDirectory(prefix="stage-", dir=store) as tmp:
        staging = Path(tmp)
        archive, payload = staging / "release.zip", staging / "package"
        download(release, archive, report)
        report("Checking the downloaded launcher…")
        unpack(archive, payload, release.build)
        check_runtime(payload)
        if slot.resolve() != slot:
            raise ValueError("The update slot points outside this installation.")
        if slot.exists():
            if not (slot / STAMP).is_file():
                raise ValueError("The update slot contains an unrecognized folder.")
            shutil.rmtree(slot)
        payload.rename(slot)
        selection = staging / "current"
        selection.write_text(slot.name, encoding="ascii")
        os.replace(selection, marker)
