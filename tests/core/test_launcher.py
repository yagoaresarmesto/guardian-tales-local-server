# SPDX-License-Identifier: Apache-2.0

import hashlib
import io
import json
import sqlite3
import ssl
import sys
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

from guardian_tales.launcher import session as sessions
from guardian_tales.launcher import updates
from guardian_tales.launcher.session import PACKAGE, Session, SessionIssue, apk_files, install_apks
from guardian_tales.launcher.setup import import_account, install_content


@unittest.skipUnless(sys.platform == "win32", "Windows launcher UI")
class LauncherViewTests(unittest.TestCase):
    def test_setup_switches_to_play_only_after_files_and_account_are_ready(self):
        import tkinter as tk

        from guardian_tales.launcher.ui import Launcher

        with tempfile.TemporaryDirectory() as temp, patch.object(Launcher, "detect"):
            root = tk.Tk()
            root.withdraw()
            try:
                ui = Launcher(root, Path(temp))
                root.update()
                self.assertEqual(ui.tabs.select(), str(ui.setup_page))
                self.assertEqual(ui.navigation.get(), str(ui.setup_page))
                content = ui.session.content
                (content / "reference").mkdir(parents=True)
                for name in (
                    "manifest.json",
                    "content-manifest.json",
                    "reference/static_data_get.bin",
                ):
                    (content / name).touch()
                (content / "import-report.json").write_text(
                    json.dumps({"result": "PASS", "content_id": "test"})
                )
                ui.render()
                self.assertEqual(ui.tabs.select(), str(ui.setup_page))
                self.assertTrue(ui.start_button.instate(["disabled"]))

                ui.feedback = ui.files_status
                ui.show_progress("Verifying resources", 8200, 15941)
                self.assertIn("8,200 / 15,941", ui.files_status.label["text"])
                self.assertEqual(int(ui.files_status.bar["value"]), 8200)
                ui.show_progress("Checking account integrity", 0, 0)
                self.assertFalse(ui.files_status.winfo_manager())
                self.assertEqual(ui.account_status.winfo_manager(), "pack")
                ui.account_status.clear()

                ui.session.state.mkdir()
                (ui.session.state / "server.sqlite3").touch()
                ui.render()
                self.assertEqual(ui.tabs.select(), str(ui.play_page))
                root.update()
                self.assertEqual(ui.navigation.get(), str(ui.play_page))
                self.assertFalse(ui.start_button.instate(["disabled"]))
                ui.tabs.select(ui.setup_page)
                ui.render()
                self.assertEqual(ui.tabs.select(), str(ui.setup_page))
                self.assertEqual(ui.verify_button.winfo_manager(), "pack")
                self.assertFalse(ui.drive_button.winfo_manager())

                ui.tabs.select(ui.play_page)
                ui.session.workers = {"game": Mock()}
                ui.session.panel_port = 17658
                ui.render()
                self.assertFalse(ui.start_button.winfo_manager())
                self.assertEqual(ui.open_button.winfo_manager(), "pack")
                self.assertTrue(ui.selector.instate(["disabled"]))
                self.assertFalse(ui.stop_button.instate(["disabled"]))
            finally:
                for event in root.tk.splitlist(root.tk.call("after", "info")):
                    root.after_cancel(event)
                root.destroy()

    def test_remembered_instance_name_and_offline_status_follow_the_selection(self):
        import tkinter as tk

        from guardian_tales.launcher.ui import Launcher

        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp)
            settings = profile / "launcher.json"
            settings.write_text(json.dumps({"target": "MuMu 2 · GT-CLEAN"}))
            root = tk.Tk()
            root.withdraw()
            self.addCleanup(root.destroy)
            rows = [(2, "GT-CLEAN", False), (3, "GT-CLEAN", True)]
            with (
                patch("guardian_tales.launcher.ui.instances", return_value=rows),
                patch("threading.Thread.start", lambda thread: thread.run()),
            ):
                ui = Launcher(root, profile)
                ui.poll()
            self.assertEqual(ui.selector["text"], "GT-CLEAN")
            self.assertIn("Instance 2", ui.platform["text"])
            self.assertIn("Offline", ui.platform["text"])
            ui.target_menu.invoke(2)
            self.assertEqual(ui.selection(), (3, "GT-CLEAN"))
            self.assertNotIn("Offline", ui.platform["text"])
            self.assertEqual(json.loads(settings.read_text())["target"], "MuMu 3 · GT-CLEAN")
            ui.target_menu.invoke(0)
            self.assertIsNone(ui.selection())
            self.assertEqual(ui.selector["text"], "Server only")
            for event in root.tk.splitlist(root.tk.call("after", "info")):
                root.after_cancel(event)


class MuMuDiscoveryTests(unittest.TestCase):
    def test_find_cli_across_installations_and_saved_paths(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(sessions.os.environ, {"ProgramFiles": temp}),
        ):
            vendor = Path(temp) / "Netease"
            legacy = vendor / "MuMuPlayerGlobal-12.0/nx_main/mumu-cli.exe"
            current = vendor / "MuMuPlayer/nx_main/mumu-cli.exe"
            custom = Path(temp) / "custom/mumu-cli.exe"
            self.assertFalse(sessions.find_mumu_cli().is_file())
            current.parent.mkdir(parents=True)
            current.touch()
            self.assertEqual(sessions.find_mumu_cli(), current)
            self.assertEqual(sessions.find_mumu_cli(str(custom)), current)
            legacy.parent.mkdir(parents=True)
            legacy.touch()
            self.assertEqual(sessions.find_mumu_cli(), legacy)
            self.assertEqual(sessions.find_mumu_cli(str(current)), current)
            custom.parent.mkdir()
            custom.touch()
            self.assertEqual(sessions.find_mumu_cli(str(custom)), custom)


class LauncherUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "Application").mkdir()
        (self.root / updates.STAMP).write_text("0")
        self.data = self.root / "Player data"
        self.data.mkdir()
        for name in ("server.sqlite3", "resource", "launcher.json"):
            (self.data / name).write_bytes(name.encode())

    def package(self, build, extra=None, *, version=None):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(updates.STAMP, str(build))
            if version:
                archive.writestr(updates.VERSION_STAMP, version)
            archive.writestr("Launcher.exe", "test executable")
            if extra:
                archive.writestr(extra, "unexpected")
        blob = content.getvalue()
        release = updates.Release(
            build, "https://example.invalid/update", len(blob), hashlib.sha256(blob).hexdigest()
        )
        return blob, release

    def install(self, source, release, content, *, runtime_error=None):
        with (
            patch.object(updates, "urlopen", return_value=io.BytesIO(content)),
            patch.object(updates, "check_runtime", side_effect=runtime_error),
        ):
            updates.install(source, release, lambda _: None)

    def test_update_tls_adds_packaged_roots_to_the_default_context(self):
        context = ssl.create_default_context()
        with (
            patch.object(updates.ssl, "create_default_context", return_value=context),
            patch.object(updates, "certifi", Mock(where=Mock(return_value="roots.pem"))),
            patch.object(context, "load_verify_locations") as load,
        ):
            self.assertIs(updates.update_tls_context(), context)
        load.assert_called_once_with(cafile="roots.pem")
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_release_lookup_and_download_use_the_update_context(self):
        blob, release = self.package(2)
        with (
            patch.object(updates, "update_tls_context") as tls,
            patch.object(
                updates, "urlopen", side_effect=[io.BytesIO(b"[]"), io.BytesIO(blob)]
            ) as get,
        ):
            self.assertIsNone(updates.latest_release())
            updates.download(release, self.root / "update.zip", lambda _: None)
        self.assertEqual(
            [call.kwargs["context"] for call in get.call_args_list], [tls.return_value] * 2
        )

    def test_rotation_keeps_profile_and_original_while_updating_three_times(self):
        store = self.root / updates.STORE
        package = self.root
        for number, slot in enumerate(("A", "B", "A"), start=1):
            blob, release = self.package(number)
            self.install(package.parent / ".." / package.parent.name / package.name, release, blob)
            package = store / slot
            self.assertEqual((store / "current").read_text(), slot)
            self.assertEqual(updates.installation_root(package), self.root)
            self.assertEqual(updates.installed_build(package), number)
        self.assertEqual(updates.installed_build(self.root), 0)
        self.assertEqual(updates.installed_build(store / "B"), 2)
        for path in self.data.iterdir():
            self.assertEqual(path.read_bytes(), path.name.encode())
        with self.assertRaisesRegex(ValueError, "already installed"):
            self.install(package, release, blob)

    def test_failed_or_interrupted_update_keeps_previous_selection_and_can_retry(self):
        blob, release = self.package(1)
        self.install(self.root, release, blob)
        store = self.root / updates.STORE
        blob, release = self.package(2)
        for content in (blob[:-1], bytes(len(blob)), blob + b"extra"):
            with self.assertRaises(ValueError):
                self.install(store / "A", release, content)
        with self.assertRaises(OSError):
            self.install(store / "A", release, blob, runtime_error=OSError("cannot start"))
        with patch.object(updates.os, "replace", side_effect=PermissionError("busy")):
            with self.assertRaises(PermissionError):
                self.install(store / "A", release, blob)
        self.assertEqual((store / "current").read_text(), "A")
        self.install(store / "A", release, blob)
        self.assertEqual((store / "current").read_text(), "B")

    def test_build_10_upgrades_to_public_version_1_0(self):
        (self.root / updates.STAMP).write_text("10")
        self.assertEqual(updates.installed_label(self.root), "Build 10")
        blob, release = self.package(11, version="1.0")
        self.install(self.root, release, blob)
        package = self.root / updates.STORE / "A"
        self.assertEqual(updates.installed_build(package), 11)
        self.assertEqual(updates.installed_label(package), "Version 1.0")
        for path in self.data.iterdir():
            self.assertEqual(path.read_bytes(), path.name.encode())

    def test_unexpected_package_paths_and_version_are_rejected(self):
        for path in (
            "Player data/server.sqlite3",
            "Application/../../lost",
            "Application/f:ile",
            r"Application/..\outside",
        ):
            blob, release = self.package(1, path)
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "Unexpected path"):
                self.install(self.root, release, blob)
        blob, release = self.package(1)
        wrong = updates.Release(2, release.url, release.size, release.sha256)
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.install(self.root, wrong, blob)
        self.assertFalse((self.root / updates.STORE / "current").exists())

    def test_only_the_newest_published_windows_package_is_offered(self):
        def metadata(build):
            tag = f"launcher-win-{build}"
            url = f"https://github.com/{updates.REPOSITORY}/releases/download/{tag}/{updates.ASSET}"
            asset = dict(
                state="uploaded",
                size=64,
                name=updates.ASSET,
                digest="sha256:" + "1" * 64,
                browser_download_url=url,
            )
            return dict(tag_name=tag, draft=False, assets=[asset])

        older, newer, draft = metadata(9), metadata(10), metadata(11)
        draft["draft"] = True
        with patch.object(
            updates,
            "urlopen",
            side_effect=[
                io.BytesIO(
                    json.dumps([older, draft] + [dict(tag_name="other", draft=False)] * 98).encode()
                ),
                io.BytesIO(json.dumps([newer]).encode()),
            ],
        ):
            self.assertEqual(updates.latest_release().build, 10)
        newer["assets"][0]["digest"] = None
        with patch.object(
            updates, "urlopen", return_value=io.BytesIO(json.dumps([newer, older]).encode())
        ):
            with self.assertRaisesRegex(ValueError, "no verified Windows package"):
                updates.latest_release()
        with patch.object(updates, "urlopen", return_value=io.BytesIO(b"[]")):
            self.assertIsNone(updates.latest_release())
        stable, preview = metadata(11), metadata(12)
        stable["name"] = "Windows launcher 1.0"
        preview["prerelease"] = True
        with patch.object(
            updates, "urlopen", return_value=io.BytesIO(json.dumps([preview, stable]).encode())
        ):
            release = updates.latest_release()
        self.assertEqual(release.build, 11)
        self.assertEqual(release.label, "Version 1.0")


class LauncherImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = self.root / "profile/state"
        self.path = self.root / "backup.zip"
        database = self.root / "server.sqlite3"
        db = sqlite3.connect(database)
        try:
            db.execute("CREATE TABLE imported_account (id INTEGER PRIMARY KEY)")
            db.execute("INSERT INTO imported_account VALUES (1)")
            db.commit()
        finally:
            db.close()
        self.data = database.read_bytes()

    def archive(self, checksum):
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("server.sqlite3", self.data)
            archive.writestr("server.sqlite3.sha256", checksum + "  server.sqlite3\n")

    def test_import_only_once(self):
        self.archive(hashlib.sha256(self.data).hexdigest())
        import_account(self.path, self.destination)
        self.assertEqual(self.data, (self.destination / "server.sqlite3").read_bytes())
        with self.assertRaisesRegex(ValueError, "already has"):
            import_account(self.path, self.destination)

    def test_retry_after_bad_hash(self):
        self.archive("0" * 64)
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            import_account(self.path, self.destination)
        self.assertFalse(self.destination.exists())
        self.archive(hashlib.sha256(self.data).hexdigest())
        import_account(self.path, self.destination)

    def test_bad_content_preserves_profile(self):
        manifest = self.root / "content-manifest.json"
        manifest.write_text("{}")
        with self.assertRaises(ValueError):
            install_content(manifest, self.destination)
        self.assertFalse(self.destination.exists())


class LauncherPlayTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.session = Session(root)
        self.session.state.mkdir(parents=True)
        (self.session.state / "server.sqlite3").touch()
        self.cli = root / "mumu-cli.exe"
        self.cli.touch()
        self.target = (2, "Test")
        self.status = Mock()
        self.connect = stack.enter_context(patch.object(sessions, "connect_device"))
        self.device = self.connect.return_value
        self.device.name = "Test"
        self.component = PACKAGE + "/com.unity3d.player.UnityPlayerActivity"
        stack.enter_context(patch.object(sessions, "content_status", return_value="test"))
        stack.enter_context(patch.object(sessions, "require_free_ports"))
        stack.enter_context(patch.object(sessions, "preflight"))
        stack.enter_context(patch.object(sessions.socket, "create_connection"))
        stack.enter_context(patch.object(self.session, "prepare_cert"))
        stack.enter_context(patch.object(self.session, "spawn", side_effect=self.spawn))
        stack.enter_context(
            patch.object(
                sessions, "active_services", return_value=[(10100,), (18081,), (19100,), (19881,)]
            )
        )
        self.session.logs.mkdir()

    def spawn(self, name, args):
        process = Mock()
        process.poll.return_value = None
        self.session.workers[name] = process
        (self.session.logs / (name + ".log")).write_text(
            "BRIDGE READY:" if name == "bridge" else ""
        )

    def play(self):
        self.session.start(self.cli, self.target, self.status, launch_game=True)

    def test_play_opens_only_the_selected_package_after_readiness(self):
        def adb(*args):
            if "dumpsys" in args:
                return b"versionName=3.57.0\nversionCode=431"
            self.assertEqual(self.session.panel_port, 17658)
            self.assertIn("bridge", self.session.workers)
            if "resolve-activity" in args:
                self.assertEqual(args[-2:], ("-p", PACKAGE))
                return ("priority=0\r\n" + self.component + "\r\n").encode()
            self.assertIn("start", args)
            self.assertEqual(args[-2:], ("-n", self.component))
            return b"Starting: Intent\r\nStatus: ok\r\nComplete"

        self.device.adb.side_effect = adb
        self.play()
        self.connect.assert_called_once_with(self.cli, self.target)
        self.assertEqual(self.device.adb.call_count, 3)
        self.session.stop()
        with self.assertRaisesRegex(RuntimeError, "Start a local MuMu session"):
            self.session.open_game()

    def test_server_only_starts_without_contacting_android(self):
        self.session.start(self.cli, None, self.status, launch_game=True)
        self.assertEqual(set(self.session.workers), {"game", "cdn"})
        self.assertEqual(self.session.panel_port, 19658)
        self.connect.assert_not_called()
        self.session.stop()

    def test_app_launch_failure_keeps_session_and_retries_only_the_app(self):
        self.device.adb.side_effect = [
            b"versionName=3.57.0\nversionCode=431",
            b"another.package/.Activity",
            self.component.encode(),
            b"Status: timeout",
            self.component.encode(),
            b"Status: ok",
        ]
        with self.assertRaises(SessionIssue) as first:
            self.play()
        self.assertEqual(first.exception.action, "Retry opening game")
        self.assertEqual(self.device.adb.call_count, 2)
        with self.assertRaisesRegex(SessionIssue, "timeout"):
            self.session.open_game()
        self.session.open_game()
        self.assertEqual(self.session.panel_port, 17658)
        self.connect.assert_called_once()
        self.session.stop()

    def test_unavailable_instance_and_game_offer_matching_actions(self):
        self.connect.side_effect = ValueError("Start the selected Android instance first")
        with self.assertRaises(SessionIssue) as offline:
            self.play()
        self.assertEqual(offline.exception.action, "Refresh MuMu")
        self.connect.side_effect = None
        self.device.adb.return_value = b"Unable to find package"
        with self.assertRaises(SessionIssue) as missing:
            self.play()
        self.assertEqual(missing.exception.action, "Install APK files")
        self.assertFalse(self.session.workers)

    def test_service_timeout_names_the_log_and_never_opens_android(self):
        self.device.adb.return_value = b"versionName=3.57.0\nversionCode=431"
        for stage, log in enumerate(("game", "cdn", "bridge")):
            with (
                self.subTest(log=log),
                patch.object(
                    self.session,
                    "wait_for",
                    side_effect=[None] * stage + [TimeoutError("timed out")],
                ),
            ):
                with self.assertRaises(SessionIssue) as failure:
                    self.play()
                self.assertEqual(failure.exception.action, "Open log")
                self.assertEqual(failure.exception.log, self.session.logs / (log + ".log"))
                self.assertFalse(self.session.workers)
                self.assertIsNone(self.session.panel_port)
        self.assertTrue(all(call.args[1] == "dumpsys" for call in self.device.adb.call_args_list))


class LauncherDeviceTests(unittest.TestCase):
    @patch("guardian_tales.launcher.session.connect_device")
    def test_drive_archive_installs_base_and_split_together(self, connect):
        installed = []

        def adb(*args, **kwargs):
            if args[:2] == ("shell", "pm"):
                return b""
            if args[0] == "install-multiple":
                self.assertEqual(args[1:3], ("--pkg", "com.kakaogames.gdts"))
                installed.extend(map(Path, args[3:]))
                self.assertEqual([p.read_bytes() for p in installed], [b"base", b"arm64"])
                return b"Success"
            return b"versionName=3.57.0\nversionCode=431 minSdk=28"

        connect.return_value.adb.side_effect = adb
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "guardian tales 3.57.0.APKS"
            with zipfile.ZipFile(bundle, "w") as archive:
                archive.writestr("split_config.arm64_v8a.apk", b"arm64")
                archive.writestr("metadata.json", b"{}")
                archive.writestr("base.apk", b"base")
            self.assertIn("verified", install_apks("cli", (2, "Test"), [str(bundle)]))
        self.assertEqual(len(installed), 2)
        self.assertFalse(any(p.exists() for p in installed))

    def test_multiple_variants_or_mixed_inputs_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "game.apks"
            with zipfile.ZipFile(bundle, "w") as archive:
                archive.writestr("one/base.apk", b"first")
                archive.writestr("two/base.apk", b"second")
            for selection in ([bundle], [bundle, "loose.apk"]):
                with self.subTest(selection=selection), self.assertRaises(ValueError):
                    with apk_files(selection):
                        self.fail("An ambiguous set reached the install step")

    @patch("guardian_tales.launcher.session.connect_device")
    def test_existing_install_is_verified_and_retained(self, connect):
        device = connect.return_value
        device.adb.side_effect = [
            b"package:/installed/base.apk",
            b"versionName=3.57.0\nversionCode=431 minSdk=28",
        ]
        self.assertIn("already installed", install_apks("cli", (2, "Test"), ["base.apk"]))
        self.assertEqual([call.args[0] for call in device.adb.call_args_list], ["shell", "shell"])

    @patch("guardian_tales.launcher.session.connect_device")
    def test_missing_game_installs_selected_split_set_and_checks_build(self, connect):
        device = Mock()
        connect.return_value = device
        device.adb.side_effect = [b"", b"Success", b"versionName=3.57.0\nversionCode=431 minSdk=28"]
        install_apks("cli", (2, "Test"), ["base.apk", "arm64.apk"])
        device.adb.assert_any_call(
            "install-multiple", "--pkg", "com.kakaogames.gdts", "base.apk", "arm64.apk"
        )
