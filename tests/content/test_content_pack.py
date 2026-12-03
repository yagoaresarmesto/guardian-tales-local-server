# SPDX-License-Identifier: Apache-2.0
"""Synthetic complete-content releases import safely without touching a save."""

import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from guardian_tales.content.content_pack import (
    CORE_REFERENCES,
    INITIAL_ZIP,
    build,
    check,
    import_pack,
)
from guardian_tales.launcher.setup import (
    content_pending,
    content_status,
    install_content,
    retry_content,
)


class ContentPackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.reference = self.folder / "reference"
        self.reference.mkdir()
        for name in CORE_REFERENCES:
            (self.reference / name).write_bytes(b"synthetic reference " + name.encode())
        # An externally overridden player template must not enter a content release.
        (self.reference / "new_guest_profile.json").write_text('{"private": true}')
        self.root = self.folder / "preserved/resources/files"
        self.root.mkdir(parents=True)
        rows = []
        files = {
            "Android.index": b"synthetic index",
            "GameScript/demo.encrypted": b"script",
            "AssetBundles/Android/ondemand/demo/tiles": b"bundle",
            "media/demo.png": b"image",
            "KpUser.dat": b"excluded account",
            "il2cpp/global-metadata.dat": b"excluded metadata",
        }
        for name, data in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        with zipfile.ZipFile(self.root / INITIAL_ZIP, "w") as archive:
            for name in ("Android.index", "GameScript/demo.encrypted"):
                archive.writestr(name, files[name])
        archive_path = self.root / "AssetBundles/Android/ondemand/demo.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("demo/tiles", files["AssetBundles/Android/ondemand/demo/tiles"])
        for path in self.root.rglob("*"):
            if path.is_file():
                rows.append(
                    {
                        "path": "resources/files/" + path.relative_to(self.root).as_posix(),
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    }
                )
        (self.root.parent.parent / "manifest.json").write_text(json.dumps({"files": rows}))
        self.release = self.folder / "release"

    def tearDown(self):
        self.temp.cleanup()

    def prepare(self):
        return build(self.reference, [self.root], self.release, "synthetic-content")

    def test_launcher_preflight_stops_before_reading_any_archive(self):
        with patch("guardian_tales.content.content_pack.MAX_PART_BYTES", 1600):
            manifest = self.prepare()
        destination = self.folder / "local/client-data"
        source = self.release / "content-manifest.json"
        with patch("guardian_tales.launcher.setup.import_pack") as importer:
            with patch(
                "guardian_tales.launcher.setup.shutil.disk_usage", return_value=Mock(free=0)
            ):
                with self.assertRaisesRegex(ValueError, "Not enough space"):
                    install_content(source, destination)
            with patch.object(Path, "rename", side_effect=PermissionError("blocked")):
                with self.assertRaisesRegex(ValueError, "create and rename"):
                    install_content(source, destination)
            path_limit = OSError("Filename too long")
            path_limit.winerror = 206
            with patch.object(Path, "rename", side_effect=path_limit):
                with self.assertRaisesRegex(ValueError, "shorter path"):
                    install_content(source, destination)
            (self.release / manifest["parts"][0]["name"]).write_bytes(b"partial")
            with self.assertRaisesRegex(ValueError, manifest["parts"][0]["name"]):
                install_content(source, destination)
            for part in manifest["parts"][:2]:
                (self.release / part["name"]).unlink()
            with self.assertRaises(ValueError) as raised:
                install_content(source, destination)
            for part in manifest["parts"][:2]:
                self.assertIn(part["name"], str(raised.exception))
            importer.assert_not_called()
        self.assertFalse(content_pending(destination))
        self.assertFalse(destination.exists())

    def test_launcher_recovers_verified_pack_after_restart_without_source_parts(self):
        manifest = self.prepare()
        destination = self.folder / "local/client-data"
        source = self.release / "content-manifest.json"
        save = self.folder / "save.zip"
        db = sqlite3.connect(self.folder / "server.sqlite3")
        db.execute("CREATE TABLE imported_account (id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO imported_account VALUES (1)")
        db.commit()
        db.close()
        data = (self.folder / "server.sqlite3").read_bytes()
        with zipfile.ZipFile(save, "w") as archive:
            archive.writestr("server.sqlite3", data)
            archive.writestr("server.sqlite3.sha256", hashlib.sha256(data).hexdigest())
        events = []
        rename = Path.rename

        def lock_final_move(path, target):
            if target == destination:
                raise PermissionError("locked")
            return rename(path, target)

        with patch.object(Path, "rename", lock_final_move):
            with self.assertRaisesRegex(OSError, "Retry installation"):
                install_content(
                    source, destination, progress=lambda *args: events.append(args), save=save
                )
            with self.assertRaisesRegex(OSError, "Retry installation"):
                retry_content(destination)
        self.assertFalse(destination.exists())
        self.assertTrue(content_pending(destination))
        for phase, total in (
            ("Checking ZIP parts", len(manifest["parts"])),
            ("Extracting pack files", len(manifest["payload"])),
            ("Expanding resources", 3),
            ("Verifying resources", len(manifest["resources"])),
            ("Verifying references", len(manifest["references"])),
        ):
            counts = [n for label, n, t in events if label == phase and t == total]
            self.assertEqual((counts[0], counts[-1]), (0, total))
            self.assertEqual(counts, sorted(counts))
        shutil.rmtree(self.release)
        with patch(
            "guardian_tales.launcher.setup.import_pack", side_effect=AssertionError("reimport")
        ):
            retry_content(Path(str(destination)))
        self.assertEqual(content_status(destination), manifest["content_id"])
        self.assertEqual((destination.parent / "state/server.sqlite3").read_bytes(), data)
        self.assertFalse(content_pending(destination))
        self.assertEqual(check(destination)["result"], "PASS")

    def test_launcher_keeps_existing_save_and_does_not_offer_incomplete_content(self):
        manifest = self.prepare()
        destination = self.folder / "local/client-data"
        state = destination.parent / "state"
        state.mkdir(parents=True)
        (state / "server.sqlite3").write_bytes(b"existing progress")
        source = self.release / "content-manifest.json"
        with patch("guardian_tales.launcher.setup.import_pack", side_effect=ValueError("bad hash")):
            with self.assertRaisesRegex(ValueError, "bad hash"):
                install_content(source, destination)
        self.assertFalse(content_pending(destination))
        self.assertFalse(destination.exists())
        install_content(source, destination)
        self.assertEqual(content_status(destination), manifest["content_id"])
        self.assertEqual((state / "server.sqlite3").read_bytes(), b"existing progress")

    def test_build_import_and_check_expand_archives_without_private_state(self):
        with patch("guardian_tales.content.content_pack.MAX_PART_BYTES", 1600):
            manifest = self.prepare()
        self.assertGreater(len(manifest["parts"]), 1)
        self.assertNotIn("reference/new_guest_profile.json", manifest["payload"])
        self.assertNotIn("KpUser.dat", manifest["resources"])
        self.assertNotIn("il2cpp/global-metadata.dat", manifest["resources"])
        self.assertNotIn("resources/files/GameScript/demo.encrypted", manifest["payload"])
        output = self.folder / "installed"
        report = import_pack(self.release / "content-manifest.json", output)
        self.assertEqual(report["result"], "PASS")
        self.assertEqual(check(output), report)
        self.assertEqual(
            (output / "resources/files/GameScript/demo.encrypted").read_bytes(), b"script"
        )
        self.assertEqual(
            (output / "resources/files/AssetBundles/Android/ondemand/demo/tiles").read_bytes(),
            b"bundle",
        )
        self.assertFalse((output / "state").exists())
        self.assertEqual(
            json.loads((output / "manifest.json").read_text())["files"][0]["path"].split("/")[:2],
            ["resources", "files"],
        )

    def test_part_tampering_is_detected_before_destination_is_created(self):
        manifest = self.prepare()
        part = self.release / manifest["parts"][0]["name"]
        part.write_bytes(part.read_bytes() + b"changed")
        output = self.folder / "installed"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            import_pack(self.release / "content-manifest.json", output)
        self.assertFalse(output.exists())

    def test_practice_catalogs_round_trip_without_saved_accounts_or_mode_selections(self):
        names = (
            "strings-bin-enUS",
            "attendance_mock_catalog.json",
            "basecamp_harvest_catalog.json",
            "guardian_mastery_catalog.json",
            "guardian_mastery_reset_catalog.json",
            "guild_meteor_entry_catalog.json",
            "guild_punchking_catalog.json",
            "guild_raid_entry_catalog.json",
            "imported_challenge_mission_catalog.json",
            "imported_hero_knowledge_catalog.json",
            "imported_training_catalog.json",
            "jewel_decompose_mock_catalog.json",
            "jewel_upgrade_mock_catalog.json",
            "orbital_completion_catalog.json",
            "orbital_entry_catalog.json",
            "orbital_preset_catalog.json",
            "relic_option_mock_catalog.json",
            "stamina_regen_catalog.json",
            "village_gift_mock_catalog.json",
            "village_harvest_catalog.json",
            "village_obstacle_mock_catalog.json",
            "weapon_engrave_mock_catalog.json",
            "weapon_enhance_debug_catalog.json",
            "weapon_limit_break_mock_catalog.json",
            "weapon_option_mock_catalog.json",
        )
        expected = {}
        for name in names:
            data = json.dumps({"synthetic_practice_catalog": name}).encode()
            (self.reference / name).write_bytes(data)
            expected[name] = data
        excluded = (
            "guild_raid_selection.json",
            "guild_punchking_selection.json",
            "guild_war_selection.json",
            "guild_war_static_" + "0" * 64 + ".bin",
            "guest_secrets.json",
            "server.sqlite3",
        )
        for name in excluded:
            (self.reference / name).write_bytes(b"synthetic private runtime state")
        manifest = self.prepare()
        for name in expected:
            self.assertIn(name, manifest["references"])
        for name in excluded:
            self.assertNotIn(name, manifest["references"])
            self.assertNotIn("reference/" + name, manifest["payload"])
        output = self.folder / "installed"
        self.assertEqual(
            import_pack(self.release / "content-manifest.json", output)["result"], "PASS"
        )
        for name, data in expected.items():
            self.assertEqual((output / "reference" / name).read_bytes(), data)
        for name in excluded:
            self.assertFalse((output / "reference" / name).exists())
        self.assertEqual(check(output)["result"], "PASS")

    def test_unsafe_manifest_paths_and_account_reference_are_rejected(self):
        self.prepare()
        path = self.release / "content-manifest.json"
        original = json.loads(path.read_text())
        for name in (
            "resources/files/../../escape",
            "reference/private.key",
            "reference/new_guest_profile.json",
            "resources/files/media/KpUser.dat",
            "resources/files/media/kpuser.dat",
            "resources/files/media/server.sqlite3-wal",
            "resources/files/media/private.p12",
        ):
            manifest = json.loads(json.dumps(original))
            manifest["payload"][name] = {"bytes": 0, "sha256": "0" * 64}
            path.write_text(json.dumps(manifest))
            with self.subTest(name=name), self.assertRaises(ValueError):
                import_pack(path, self.folder / "installed")

    def test_existing_data_or_save_is_never_overwritten(self):
        self.prepare()
        output = self.folder / "existing"
        output.mkdir()
        save = output / "save.txt"
        save.write_text("keep")
        with self.assertRaises(ValueError):
            import_pack(self.release / "content-manifest.json", output)
        self.assertEqual(save.read_text(), "keep")
        with self.assertRaises(ValueError):
            self.prepare()

    def test_duplicate_release_part_names_are_rejected_before_import(self):
        self.prepare()
        path = self.release / "content-manifest.json"
        manifest = json.loads(path.read_text())
        manifest["parts"].append(dict(manifest["parts"][0]))
        path.write_text(json.dumps(manifest))
        output = self.folder / "installed"
        with self.assertRaisesRegex(ValueError, "duplicate release part"):
            import_pack(path, output)
        self.assertFalse(output.exists())

    def test_check_detects_later_resource_change(self):
        self.prepare()
        output = self.folder / "installed"
        import_pack(self.release / "content-manifest.json", output)
        (output / "resources/files/media/demo.png").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "differs"):
            check(output)

    def test_missing_core_references_or_unsafe_archive_members_fail(self):
        missing = self.reference / "product_ids.bin"
        original = missing.read_bytes()
        missing.unlink()
        with self.assertRaises(ValueError):
            self.prepare()
        missing.write_bytes(original)
        with zipfile.ZipFile(self.root / INITIAL_ZIP, "w") as archive:
            archive.writestr("../escape", b"bad")
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertFalse(self.release.exists())
