# SPDX-License-Identifier: Apache-2.0

import hashlib
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from guardian_tales.launcher.session import apk_files, install_apks
from guardian_tales.launcher.setup import import_account, install_content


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
