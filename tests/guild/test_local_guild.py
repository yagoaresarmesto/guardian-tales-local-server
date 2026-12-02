# SPDX-License-Identifier: Apache-2.0
"""Verify local guild membership and settings through the signed API."""

import json
import unittest

from guardian_tales.modes.guild import guild_local as local
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class LocalGuildTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        constants = json.dumps(
            {"GuildCreationCost": 20_000, "ChangeGuildNameCost": 2_000, "GuildNoticeCount": 3}
        )
        (self.references / "static_data_get.bin").write_bytes(
            compress(f"constants\n{constants}\n1\n{digest(constants.encode())}\n".encode())
        )
        profile = self.store.account.profile()
        for row in profile["User"]["Assets"]:
            if row["Id"] in (70001, 70002, 70003):
                row["Amount"] = 25_000
        self.save_profile(profile)
        self.registration = dict(
            Name="Local Practice", Emblem=1, Introduce="", IsPublic=False, MinLevel=0
        )

    def test_create_update_and_disband_a_local_guild_without_double_charging(self):
        self.assertEqual(self.call({"Name": self.registration["Name"]}, local.CHECK, 81), {})
        created = self.call(self.registration, local.CREATE, 82)
        self.assertEqual(created["Guild"]["Name"], self.registration["Name"])
        self.assertEqual(created["GuildMember"]["Type"], 10)
        self.assertEqual(self.call(self.registration, local.CREATE, 82), created)
        with self.assertRaises(PacketError):
            self.call(self.registration, local.CREATE, 83)
        with self.assertRaises(PacketError):
            self.call({}, local.LEAVE, 84)
        changed = self.call(
            {"Introduce": "Practice roster", "IsPublic": True, "Emblem": 5}, local.INFORMATION, 85
        )
        self.assertEqual(changed["Guild"]["Introduce"], "Practice roster")
        notice = self.call({"Notice": "Legacy line"}, local.NOTICE, 86)
        self.assertEqual(notice["Guild"]["Notice"], "Legacy line")
        notes = {"Notice": ["Hello", "Welcome"], "RepresentativeNotice": 1}
        self.call({"Notices": notes}, local.NOTICES, 87)
        renamed = self.call({"Name": "Local Lab"}, local.RENAME, 88)
        self.assertEqual(renamed["Guild"]["Name"], "Local Lab")
        balances = {r["Id"]: r["Amount"] for r in renamed["User"]["Assets"]}
        self.assertEqual(
            (balances[70001], balances[70002], balances[70003]), (5_000, 23_000, 25_000)
        )
        self.open_session(reconnect=True)
        view = self.call(None, "/guild/get-my-guild", 89)
        self.assertEqual(view["Guild"], renamed["Guild"])
        self.assertEqual(view["Guild"]["Notices"], notes)
        cleared = self.call(None, local.DISBAND, 90)
        self.assertIsNone(cleared["Guild"])
        self.assertEqual(cleared["GuildMember"]["GuildId"], 0)
        self.assertEqual(self.call(None, "/guild/get-my-guild", 91)["GuildMembers"], [])

    def test_leaving_an_imported_membership_requires_own_member_and_preserves_progress(self):
        profile = self.store.account.profile()
        profile["GuildMember"] = {
            "UserId": profile["User"]["Id"],
            "GuildId": 3,
            "Type": 1,
            "Cas": 3,
            "Name": profile["User"]["Name"],
            "AttendanceCount": 12,
        }
        self.save_profile(profile)
        before = self.store.account.profile()
        for route, body in ((local.DISBAND, None), (local.RENAME, {"Name": "Local Lab"})):
            with self.assertRaises(PacketError):
                self.call(body, route, 92)
        self.assertEqual(self.store.account.profile(), before)
        departed = self.call(None, local.LEAVE, 93)
        self.assertIsNone(departed["Guild"])
        self.assertEqual(departed["GuildMember"]["AttendanceCount"], 12)
        self.assertEqual(self.store.account.profile()["User"], before["User"])

    def test_imported_application_and_expulsion_can_be_dismissed_once(self):
        for route, original, expected in (
            (local.CANCEL_APPLICATION, local.APPLICANT, local.APPLICATION_CANCELLED),
            (local.ACK_EXPULSION, local.EXPELLED, local.EXPULSION_ACKNOWLEDGED),
        ):
            with self.subTest(route=route):
                profile = self.store.account.profile()
                before = "2026-01-01T10:00:00+00:00"
                profile["GuildMember"] = {
                    "UserId": profile["User"]["Id"],
                    "GuildId": 3,
                    "Type": original,
                    "Cas": 3,
                    "TypeAt": before,
                }
                self.save_profile(profile)
                sequence = 105 if route == local.CANCEL_APPLICATION else 107
                result = self.call(None, route, sequence)
                dismissed = result["GuildMember"]
                self.assertEqual((dismissed["GuildId"], dismissed["Type"]), (0, expected))
                self.assertIsNone(result["Guild"])
                if route == local.ACK_EXPULSION:
                    self.assertEqual(dismissed["TypeAt"], before)
                self.assertEqual(self.call(None, route, sequence + 1)["GuildMember"], dismissed)
