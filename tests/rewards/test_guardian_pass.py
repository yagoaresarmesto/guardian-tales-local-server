# SPDX-License-Identifier: Apache-2.0
"""Pass rewards and their claim receipt must survive retries without double grants."""

import json
import sqlite3
import unittest

from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards.guardian_pass import CLAIM, MISSIONS, SKIP
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import PacketError, parse_packet
from guardian_tales.runtime.protocol import Packet, encode_packet
from tests.village.test_village_harvest import VillageFixture


class GuardianPassProgressTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        season = {
            "Constants": {"ExpPerLevel": 600, "LevelSkipCost": 200},
            "Seasons": [{"Id": 58, "MaxLevel": 3, "InfiniteMode": True}],
            "Missions": [
                {"Id": i, "GroupId": 7, "PassSeasonId": 58, "Value": n, "PassExperience": 600}
                for i, n in [(7, 3), (8, 10), (9, 20)]
            ],
            "Rewards": [
                {
                    "SeasonId": 58,
                    "Level": n,
                    "FreeRewards": [{"ItemId": 70001, "Amount": n}],
                    "GoldRewards": [{"ItemId": 70001, "Amount": 2 * n}],
                    "PlatinumRewards": [{"ItemId": 320002, "Amount": 1}],
                }
                for n in range(1, 5)
            ],
        }
        tables = {"pass2": season, "items": [{"Id": 320002, "Type": "selectionbox"}]}
        parts = []
        for name, value in tables.items():
            content = json.dumps(value)
            parts.append(f"{name}\n{content}\n1\n{digest(content.encode())}\n")
        (self.references / "static_data_get.bin").write_bytes(compress("".join(parts).encode()))
        profile = self.store.account.profile()
        profile["UserGuardianPass"].update(
            SeasonId=58,
            Experience=150,
            PassType=2,
            Claimed=dict(Free=0, Gold=0, Platinum=0, ExtraExp=0),
            Missions={"7": dict(Id=7, Value=10, Rewarded=False, RewardedIds=[])},
        )
        self.asset(profile, 70003).update(Amount=1000, Spent=0)
        self.save_profile(profile)

    def test_native_mission_skip_and_owned_tracks_survive_retries(self):
        before = self.store.account.profile()
        claim = self.call({"missionIds": [7, 7]}, MISSIONS, 22)
        self.assertEqual(claim["UserGuardianPass"]["Experience"], 750)
        skip = self.call({"level": 3}, SKIP, 23)
        self.assertEqual(skip["UserGuardianPass"]["Experience"], 1350)
        self.open_session(reconnect=True)
        self.assertEqual(self.call({"level": 3}, SKIP, 23), skip)
        self.assertEqual(self.asset(self.store.account.profile(), 70003)["Amount"], 800)
        loot = self.call({}, CLAIM, 24)
        amounts = {r["ItemId"]: r["Amount"] for r in loot["AddedItems"]}
        self.assertEqual(amounts, {70001: 18, 320002: 3})
        self.assertEqual(
            self.asset(self.store.account.profile(), 70001)["Amount"],
            self.asset(before, 70001)["Amount"] + 18,
        )
        self.assertEqual(self.call({}, CLAIM, 24), loot)
        self.assertEqual(self.call({}, CLAIM, 25)["AddedItems"], [])
        self.call({"missionIds": [8]}, MISSIONS, 26)
        bonus = self.call({}, CLAIM, 27)
        self.assertEqual(
            {r["ItemId"]: r["Amount"] for r in bonus["AddedItems"]}, {70001: 12, 320002: 1}
        )
        self.assertEqual(bonus["UserGuardianPass"]["Claimed"]["Platinum"], 4)

    def test_incomplete_expired_and_unaffordable_requests_do_not_change_save(self):
        profile = self.store.account.profile()
        for body, route in [({"missionIds": [7, 9]}, MISSIONS), ({"level": 4}, SKIP)]:
            with self.assertRaises(PacketError):
                self.call(body, route)
            self.assertEqual(profile, self.store.account.profile())
        self.asset(profile, 70003)["Amount"] = 1
        self.asset(profile, 70002)["Amount"] = 0
        profile["UserGuardianPass"]["Missions"]["7"]["ExpireAt"] = "2020-01-01T00:00:00Z"
        self.save_profile(profile)
        for body, route in [({"missionIds": [7]}, MISSIONS), ({"level": 2}, SKIP)]:
            with self.assertRaises(PacketError):
                self.call(body, route)
            self.assertEqual(self.store.account.profile(), profile)

    def test_only_owned_reward_track_granted(self):
        profile = self.store.account.profile()
        profile["UserGuardianPass"]["PassType"] = 0
        self.save_profile(profile)
        claim = self.call({}, CLAIM)
        self.assertEqual([(r["ItemId"], r["Amount"]) for r in claim["AddedItems"]], [(70001, 1)])
        self.assertEqual(
            claim["UserGuardianPass"]["Claimed"], dict(Free=1, Gold=0, Platinum=0, ExtraExp=0)
        )


class FirstGuardianPassTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.store = GuestStore(self.db)
        self.account = self.store.account
        self.account.complete_prologue(
            "lab",
            {
                "IsMale": True,
                "VoiceType": 1,
                "Weapon1ItemId": 9010010,
                "Weapon2ItemId": 9080010,
                "BobLindaQuestGrade": 0,
            },
        )
        self.profile = self.account.profile()
        self.session = BootstrapSession(self.store)
        self.session.signed_in = True

    def tearDown(self):
        self.db.close()

    def save(self):
        self.db.execute("UPDATE local_account SET profile=?", (json.dumps(self.profile),))
        self.db.commit()

    def claim(self, body=None):
        packet = Packet(
            0,
            json.dumps(body).encode() if body is not None else b"",
            body_type=1 if body is not None else 0,
            sequence_id=5,
            api="/guardian-pass/claim-all",
        )
        response = self.session.handle(parse_packet(encode_packet(packet)))
        return read_json_body(parse_packet(encode_packet(response)))

    def test_reward_initializes_only_free_claim_and_survives_retry_and_reopening(self):
        response = self.claim()
        expected = json.loads(json.dumps(self.profile))
        next(a for a in expected["User"]["Assets"] if a["Id"] == 70032)["Amount"] += 30
        expected["User"]["Cas"] += 1
        expected["UserGuardianPass"]["SeasonId"] = 58
        expected["UserGuardianPass"]["Claimed"]["Free"] = 1
        expected["UserGuardianPass"]["Cas"] += 1
        self.assertEqual(self.account.profile(), expected)
        self.assertEqual(response["AddedItems"], [{"Id": 0, "ItemId": 70032, "Amount": 30}])
        self.assertEqual(response["UserGuardianPass"], expected["UserGuardianPass"])
        self.assertEqual(self.claim({}), response)
        self.assertEqual(GuestStore(self.db).account.claim_guardian_pass(None), response)
        self.assertEqual(self.account.profile(), expected)
        self.assertEqual(
            self.db.execute("SELECT season_id,level FROM guardian_pass_claims").fetchall(),
            [(58, 1)],
        )

    def test_parameters_sign_in_and_account_creation_are_checked_before_grant(self):
        for body in ([], False, 0, "", {"SeasonId": 58}, {"PassType": 1}):
            with self.subTest(body=body), self.assertRaises(PacketError):
                self.claim(body)
        self.session.signed_in = False
        with self.assertRaises(PacketError):
            self.claim()
        self.assertEqual(self.account.profile(), self.profile)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM guardian_pass_claims").fetchone(), (0,)
        )
        with sqlite3.connect(":memory:") as empty_db:
            with self.assertRaises(ValueError):
                GuestStore(empty_db).account.claim_guardian_pass(None)

    def test_other_seasons_paid_passes_and_progress_are_rejected_unchanged(self):
        original = json.loads(json.dumps(self.profile))
        for patch in (
            {"SeasonId": 59},
            {"SeasonId": False},
            {"Experience": 1},
            {"Experience": False},
            {"PassType": 1},
            {"PassType": False},
            {"PurchasedGoldPass": True},
            {"Missions": {"1": 1}},
            {"FreeRewardClaimedList": [1]},
            {"Claimed": {"Free": 0, "Gold": 1, "Platinum": 0, "ExtraExp": 0}},
            {"Claimed": {"Free": False, "Gold": 0, "Platinum": 0, "ExtraExp": 0}},
        ):
            self.profile = json.loads(json.dumps(original))
            self.profile["UserGuardianPass"].update(patch)
            self.save()
            with self.subTest(patch=patch), self.assertRaises(PacketError):
                self.claim()
            self.assertEqual(self.account.profile(), self.profile)

    def test_inconsistent_receipts_and_write_failure_cannot_grant(self):
        self.profile["UserGuardianPass"]["Claimed"]["Free"] = 1
        self.save()
        with self.assertRaises(PacketError):
            self.claim()
        self.assertEqual(self.account.profile(), self.profile)
        self.profile["UserGuardianPass"]["Claimed"]["Free"] = 0
        self.save()
        self.db.execute(
            "CREATE TRIGGER reject_pass BEFORE UPDATE ON local_account BEGIN SELECT RAISE(ABORT, 'test'); END"
        )
        self.db.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.claim()
        self.assertEqual(self.account.profile(), self.profile)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM guardian_pass_claims").fetchone(), (0,)
        )
        self.db.execute("DROP TRIGGER reject_pass")
        self.db.commit()
        self.claim()
        saved = self.account.profile()
        self.db.execute("UPDATE guardian_pass_claims SET rewards='[]'")
        self.db.commit()
        with self.assertRaises(PacketError):
            self.claim()
        self.assertEqual(self.account.profile(), saved)
