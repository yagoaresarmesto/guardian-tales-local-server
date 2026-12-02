# SPDX-License-Identifier: Apache-2.0
"""Verify the old lobby initializes once and stays independent of modern Heavenhold."""

import json
import unittest

from guardian_tales.campaigns.campaign import STAGE_CLEARED, STAGE_OPENED
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from guardian_tales.settlement.legacy_heavenhold import ENTER, RESOURCE
from tests.village.test_village_harvest import VillageFixture


class LegacyHeavenholdTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        catalog = {
            "heavenholddeploydata": [
                {"Id": 100001, "Level": 1, "BuildingType": "Inn"},
                {"Id": 910001, "Level": 1, "BuildingType": "LandmarkSpot"},
                {"Id": 200200, "DeployType": "Portal"},
            ],
            "heavenholdspot": [
                {"Id": 39, "SpecId": 910001, "X": 17, "Y": 28},
                {"Id": 136, "SpecId": 200200, "X": 0, "Y": 0},
            ],
            "unlockfeature": [
                {"Id": 6, "Type": "StageClear", "Value": {"Default": 110010014}},
                {"Id": 96, "Type": "StageOpen", "Value": {"Default": 100190001}},
            ],
        }
        source = ""
        for key, value in catalog.items():
            content = json.dumps(value)
            source += f"{key}\n{content}\n1\n{digest(content.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))

    def save_stage(self, ident, progress):
        p = self.store.account.profile()
        p["UserProgress"]["StageStates"][str(ident)] = progress
        self.save_profile(p)

    def test_signed_entry_keeps_an_independent_legacy_state_through_reconnect(self):
        self.save_stage(110010014, STAGE_CLEARED)
        main_profile = self.store.account.profile()
        captured_reads = self.db.execute("SELECT startup_reads FROM imported_account").fetchone()
        payload = self.call({"IsPartial": False, "LastLobbyShopUpdated": None}, ENTER, 75)
        state = payload[RESOURCE]
        self.assertEqual(payload["PrincessAlarm"], 0)
        self.assertEqual([x["SpecId"] for x in state["DeployData"]], [100001, 200200])
        self.open_session(reconnect=True)
        before = self.db.total_changes
        self.assertEqual(
            self.call(
                {"IsPartial": True, "LastLobbyShopUpdated": state["NextShopRefreshTime"]}, ENTER, 76
            ),
            payload,
        )
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(self.store.account.profile(), main_profile)
        self.assertEqual(
            self.db.execute("SELECT startup_reads FROM imported_account").fetchone(), captured_reads
        )

    def test_rejects_bad_cache_hint_or_ineligible_story_progress(self):
        with self.assertRaises(PacketError):
            self.call({}, ENTER)
        self.save_stage(110010014, STAGE_CLEARED)
        for bad in (
            {"IsPartial": 0, "LastLobbyShopUpdated": None},
            {"IsPartial": True, "LastLobbyShopUpdated": "bad"},
        ):
            with self.subTest(bad=bad), self.assertRaises(PacketError):
                self.call(bad, ENTER)
        self.save_stage(100190001, STAGE_OPENED)
        with self.assertRaises(PacketError):
            self.call({}, ENTER)
        self.assertIsNone(
            self.db.execute(
                "SELECT name FROM sqlite_master WHERE name='legacy_heavenhold_state'"
            ).fetchone()
        )
