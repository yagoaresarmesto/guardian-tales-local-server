# SPDX-License-Identifier: Apache-2.0
"""Own only the CLI processes started for this profile."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from guardian_tales.launcher.setup import content_status
from guardian_tales.runtime.android_bridge import PACKAGE, Device, preflight, serial
from guardian_tales.runtime.client_cert import generate
from guardian_tales.runtime.service_control import active_services


class SessionIssue(RuntimeError):
    """A session failure with a recovery action the launcher can offer."""

    def __init__(self, message, action, *, log=None):
        super().__init__(message)
        self.log = log if log and log.is_file() else None
        self.action = "Open log" if self.log else action


@contextmanager
def startup_step(description, action="Retry", *, log=None):
    try:
        yield
    except SessionIssue:
        raise
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        raise SessionIssue(f"{description} {error}", action, log=log) from error


def hidden_console():
    if os.name != "nt":
        return {}
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return {"startupinfo": info, "creationflags": subprocess.CREATE_NEW_CONSOLE}


def find_mumu_cli(preferred=None):
    root = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Netease"
    candidates = [Path(preferred)] if preferred else []
    for folder in ("MuMuPlayerGlobal-12.0", "MuMuPlayer"):
        candidates.append(root / folder / "nx_main" / "mumu-cli.exe")
    return next((path for path in candidates if path.is_file()), candidates[0])


def instances(cli):
    if not Path(cli).is_file():
        return []
    raw = subprocess.check_output([cli, "info", "--vmindex", "all"], timeout=10, **hidden_console())
    result = json.loads(raw)
    rows = [result] if "index" in result else result.values()
    return [
        (int(row["index"]), row["name"], row.get("is_android_started"))
        for row in rows
        if isinstance(row, dict)
        and str(row.get("index", "")).isdigit()
        and int(row["index"]) > 0
        and not row.get("is_main")
        and row.get("name")
    ]


def connect_device(cli, target):
    device = Device(cli, *target)
    info = device.check()
    if not info.get("is_android_started"):
        raise SessionIssue(
            f"{target[1]} is offline. Start it in MuMu, then refresh the list.", "Refresh MuMu"
        )
    address = serial(info)
    subprocess.run(
        [device.adb_path, "connect", address],
        check=True,
        capture_output=True,
        timeout=15,
        **hidden_console(),
    )
    return device


def check_build(device):
    package = device.adb("shell", "dumpsys", "package", PACKAGE).decode(errors="replace")
    if "versionCode=" not in package:
        raise SessionIssue(
            "Guardian Tales is missing. Install the game in this instance.", "Install APK files"
        )
    if not re.search(r"\bversionName=3\.57\.0(?=\s|$)", package) or not re.search(
        r"\bversionCode=431(?=\s|$)", package
    ):
        raise SessionIssue(
            "The installed game is incompatible. Select a dedicated instance with the European Google Play build 3.57.0 (431).",
            "Refresh MuMu",
        )


@contextmanager
def apk_files(selection):
    """Provide one installable set for ADB for the duration of the install."""
    suffixes = [Path(path).suffix.lower() for path in selection]
    if suffixes and all(suffix == ".apk" for suffix in suffixes):
        yield selection
        return
    if suffixes != [".apks"]:
        raise ValueError("Choose one .apks archive, or the base .apk and its splits together.")

    with tempfile.TemporaryDirectory(prefix="gt-launcher-apks-") as directory:
        paths = []
        try:
            with zipfile.ZipFile(selection[0]) as archive:
                members = [
                    member
                    for member in archive.infolist()
                    if not member.is_dir() and member.filename.lower().endswith(".apk")
                ]
                if not members:
                    raise ValueError("This .apks archive contains no APK files.")
                names = [PurePosixPath(member.filename.lower()) for member in members]
                if len(members) > 1 and (
                    len({name.parent for name in names}) != 1
                    or len(set(names)) != len(names)
                    or not any(name.name == "base.apk" for name in names)
                ):
                    raise ValueError(
                        "Choose a single set containing base.apk and its matching splits."
                    )
                if sum(member.file_size for member in members) > shutil.disk_usage(directory).free:
                    raise ValueError(
                        "There is not enough temporary disk space to open this .apks archive."
                    )
                members.sort(
                    key=lambda member: PurePosixPath(member.filename.lower()).name != "base.apk"
                )
                for index, member in enumerate(members):
                    # The APK manifest identifies the split. Archive paths are never used as output paths.
                    path = Path(directory) / f"{index}.apk"
                    with archive.open(member) as source, path.open("xb") as target:
                        shutil.copyfileobj(source, target, length=1024 * 1024)
                    paths.append(str(path))
        except zipfile.BadZipFile as error:
            raise ValueError("The .apks archive is damaged or incomplete.") from error
        yield paths


def install_apks(cli, target, files):
    device = connect_device(cli, target)
    if device.adb("shell", "pm", "path", PACKAGE, check=False).startswith(b"package:"):
        check_build(device)
        return "The supported game is already installed."
    with apk_files(files) as packages:
        action = "install-multiple" if len(packages) > 1 else "install"
        output = device.adb(action, "--pkg", PACKAGE, *packages).decode(errors="replace")
    if "Success" not in output:
        raise ValueError("MuMu could not install this APK set: " + output[-200:])
    check_build(device)
    return "Game installed and verified."


def require_free_ports(ports):
    for port in ports:
        with socket.socket() as test:
            if os.name == "nt":
                test.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                test.bind(("127.0.0.1", port))
            except OSError as exc:
                raise ValueError(
                    f"Port {port} is in use. Close the other service using that port, then retry."
                ) from exc


class Session:
    def __init__(self, profile):
        self.profile = profile
        self.local = profile / "local"
        self.content = self.local / "client-data"
        self.state = self.local / "state"
        self.cert = self.local / "client-tls"
        self.bridge = self.local / "android-bridge"
        self.workers = {}
        self.panel_port = None
        self.game_device = None
        self.logs = profile / "logs"

    def spawn(self, name, args):
        self.logs.mkdir(exist_ok=True, parents=True)
        executable = (
            Path(sys.executable).with_name("python.exe")
            if os.name == "nt"
            else Path(sys.executable)
        )
        with (self.logs / (name + ".log")).open("wb") as log:
            self.workers[name] = subprocess.Popen(
                [
                    str(executable),
                    "-B",
                    "-u",
                    "-m",
                    "guardian_tales.launcher.worker",
                    *map(str, args),
                ],
                cwd=self.profile,
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=subprocess.STDOUT,
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
                **hidden_console(),
            )

    def ensure_alive(self):
        for name, process in self.workers.items():
            if process.poll() is not None:
                path = self.logs / (name + ".log")
                lines = (
                    path.read_text(errors="replace").strip().splitlines() if path.is_file() else []
                )
                detail = lines[-1] if lines else "No output was recorded."
                raise SessionIssue(
                    f"{name} exited ({process.returncode}). {detail}", "Retry", log=path
                )

    def bridge_record(self):
        record = self.bridge / "session.json"
        return json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}

    def prepare_cert(self):
        if not self.cert.exists():
            self.local.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=self.local) as folder:
                staged = Path(folder) / "cert"
                generate(staged)
                staged.rename(self.cert)

    def start(self, cli, target, status, *, launch_game=False):
        if self.workers:
            raise ValueError("Stop this session before starting another.")
        with startup_step("Check the content pack and local account in Setup.", "Open Setup"):
            if not content_status(self.content) or not (self.state / "server.sqlite3").is_file():
                raise ValueError("Import the content pack and account before starting.")
        if target:
            if not Path(cli).is_file():
                raise SessionIssue("The configured MuMu tool could not be found.", "Locate MuMu")
            with startup_step(f"Could not connect to {target[1]}.", "Refresh MuMu"):
                device = connect_device(cli, target)
            with startup_step(
                f"Could not check the installed game on {target[1]}.", "Refresh MuMu"
            ):
                check_build(device)
            if self.bridge_record().get("active"):
                raise SessionIssue(
                    "The previous MuMu session still needs restoration.", "Restore MuMu"
                )
        # Server-only preview uses its own ports so the regular installation can keep running.
        api, auth, health, panel, cdn = (
            (10100, 10500, 17657, 17658, 18081) if target else (19100, 19500, 19657, 19658, 19881)
        )
        with startup_step("Could not reserve the local session ports."):
            require_free_ports([api, auth, health, panel, cdn])
        status("Preparing local certificates…")
        with startup_step(
            "Could not prepare the local certificates. Check that Player data is writable.",
            "Open data folder",
        ):
            self.prepare_cert()
        refs = self.content / "reference"
        status("Starting the game backend and resource server…")
        try:
            with startup_step("Could not start the game backend.", log=self.logs / "game.log"):
                self.spawn(
                    "game",
                    [
                        "serve",
                        "--data-dir",
                        self.state,
                        "--reference-dir",
                        refs,
                        "--cert-dir",
                        self.cert,
                        "--api-port",
                        api,
                        "--auth-port",
                        auth,
                        "--status-port",
                        health,
                        "--raid-panel-port",
                        panel,
                    ],
                )
            with startup_step("Could not start the content server.", log=self.logs / "cdn.log"):
                self.spawn(
                    "cdn",
                    [
                        "assets",
                        "--reference-dir",
                        refs,
                        "--resource-root",
                        self.content / "resources/files",
                        "--port",
                        cdn,
                        "--journal",
                        self.local / "cdn-requests.jsonl",
                    ],
                )
            deadline = time.monotonic() + 120
            with startup_step("The game backend did not become ready.", log=self.logs / "game.log"):
                self.wait_for(
                    lambda: any(
                        p == api for p, *_ in active_services("game", self.state / "server.sqlite3")
                    ),
                    deadline,
                )
            with startup_step(
                "The content server did not become ready.", log=self.logs / "cdn.log"
            ):
                self.wait_for(
                    lambda: any(p == cdn for p, *_ in active_services("cdn", self.content)),
                    deadline,
                )
            with startup_step("The web panel did not become ready.", log=self.logs / "game.log"):
                with socket.create_connection(("127.0.0.1", panel), timeout=5):
                    pass
            if target:
                with startup_step("The local connection check failed before connecting MuMu."):
                    preflight(self.cert, cdn)
                status("Connecting the selected MuMu instance…")
                with startup_step(
                    f"The connection to {target[1]} did not become ready.",
                    log=self.logs / "bridge.log",
                ):
                    self.spawn(
                        "bridge",
                        [
                            "android-bridge",
                            "run",
                            "--mumu-cli",
                            cli,
                            "--index",
                            target[0],
                            "--name",
                            target[1],
                            "--cert-dir",
                            self.cert,
                            "--session-dir",
                            self.bridge,
                            "--cdn-port",
                            cdn,
                        ],
                    )
                    self.wait_for(
                        lambda: "BRIDGE READY:"
                        in (self.logs / "bridge.log").read_text(errors="replace"),
                        time.monotonic() + 180,
                    )
                self.game_device = device
            self.panel_port = panel
        except BaseException:
            self.stop()
            raise
        if target and launch_game:
            status(f"Opening Guardian Tales on {target[1]}…")
            self.open_game()

    def open_game(self):
        device = self.game_device
        if not device or not self.panel_port:
            raise RuntimeError("Start a local MuMu session first.")
        self.ensure_alive()
        with startup_step(
            f"The session is ready, but Android could not open Guardian Tales on {device.name}.",
            "Retry opening game",
        ):
            intent = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER")
            output = device.adb(
                "shell", "cmd", "package", "resolve-activity", "--brief", *intent, "-p", PACKAGE
            )
            component = next(
                (
                    line
                    for line in output.decode().splitlines()
                    if re.fullmatch(re.escape(PACKAGE) + r"/[\w.$]+", line)
                ),
                None,
            )
            if not component:
                raise ValueError("Android could not find the game's launcher activity.")
            response = device.adb("shell", "am", "start", "-W", *intent, "-n", component).decode(
                errors="replace"
            )
            if "Status: ok" not in response.splitlines():
                raise ValueError(response.strip() or "Android did not confirm the launch.")

    def wait_for(self, condition, deadline):
        while time.monotonic() < deadline:
            self.ensure_alive()
            if condition():
                return
            time.sleep(0.25)
        raise TimeoutError("The readiness check timed out.")

    def stop(self):
        self.panel_port = None
        self.game_device = None
        failed_bridge = False
        for name in ("bridge", "cdn", "game"):
            process = self.workers.get(name)
            if process is not None:
                if not process.stdin.closed:
                    process.stdin.close()
                process.wait(timeout=180 if name == "bridge" else 30)
                self.workers.pop(name)
                if name == "bridge":
                    failed_bridge = self.bridge_record().get("active", False)
        if failed_bridge:
            raise SessionIssue("MuMu still needs restoration before playing again.", "Restore MuMu")

    def restore(self, cli, target):
        if not target or self.workers or not self.bridge_record().get("active"):
            raise ValueError("Select the affected MuMu instance with the local session stopped.")
        args = [
            "android-bridge",
            "restore",
            "--mumu-cli",
            cli,
            "--index",
            target[0],
            "--name",
            target[1],
            "--session-dir",
            self.bridge,
            "--cert-dir",
            self.cert,
        ]
        self.spawn("restore", args)
        process = self.workers["restore"]
        try:
            if process.wait(timeout=180):
                raise ValueError("Restoration failed. See restore.log.")
        finally:
            process.stdin.close()
            process.wait(timeout=180)
            self.workers.pop("restore")
