# SPDX-License-Identifier: Apache-2.0
"""Signed profile board and sticker edits preserve owned packs and the game save."""

import json
import unittest

from guardian_tales.accounts.profile_stickers import BOARD, OPEN, STICKERS
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture

READ = "/user/get-user-profile-card"


class ProfileStickerTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        profile = self.store.account.profile()
        profile["UserStickerPacks"] = [301]
        self.save_profile(profile)
        self.user_id = profile["User"]["Id"]
        catalog = {
            "Boards": [{"Id": 1, "Pack": 301}, {"Id": 2, "Pack": 302}],
            "Stickers": [
                {"Id": 1, "Type": "Pixel", "Pack": 301},
                {"Id": 2, "Type": "Text", "Pack": 301},
                {"Id": 3, "Type": "Pixel", "Pack": 302},
            ],
            "Constants": {"MaxStickers": 20, "MaxTextStickers": 1},
        }
        source = json.dumps(catalog)
        blob = f"stickers\n{source}\n1\n{digest(source.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(blob.encode()))

    def sticker(self, spec, **extra):
        return dict(SpecId=spec, X=4, Y=-5, Z=100, Rotate=0, Reverse=-1, Depth=1, **extra)

    def test_board_and_stickers_persist_through_profile_read_and_reconnect(self):
        profile = self.store.account.profile()
        self.assertEqual(self.call(None, OPEN), {"UserStickerPacks": [301]})
        self.assertEqual(self.call({"boardId": 1}, BOARD, 80)["SelectedBoard"], 1)
        stickers = [self.sticker(1), self.sticker(2, Text="Hello")]
        self.call({"stickers": stickers}, STICKERS, 81)
        self.open_session(reconnect=True)
        payload = self.call({"UserId": self.user_id}, READ, 90)
        self.assertEqual(payload["UserProfileCard"]["SelectedBoard"], 1)
        self.assertEqual(payload["UserProfileCard"]["AttachedStickers"], stickers)
        self.assertEqual(self.store.account.profile(), profile)
        self.call({"stickers": []}, STICKERS, 82)
        self.assertEqual(self.call({"stickers": stickers}, STICKERS, 81)["AttachedStickers"], [])

    def test_unowned_or_malformed_designs_never_replace_the_saved_board(self):
        self.call({"boardId": 1}, BOARD, 80)
        before = list(self.db.iterdump())
        for route, data in (
            (BOARD, {"boardId": 2}),
            (BOARD, {"boardId": True}),
            (STICKERS, {"stickers": [self.sticker(3)]}),
            (STICKERS, {"stickers": [self.sticker(1, Text="invalid")]}),
            (STICKERS, {"stickers": [self.sticker(2), self.sticker(2)]}),
            (STICKERS, {"stickers": [self.sticker(1)] * 21}),
        ):
            with self.subTest(data=data), self.assertRaises(PacketError):
                self.call(data, route, 90)
            self.assertEqual(list(self.db.iterdump()), before)
