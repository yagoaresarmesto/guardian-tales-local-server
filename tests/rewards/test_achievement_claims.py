# SPDX-License-Identifier: Apache-2.0
"""Verify historical Achievement claims through signed dispatch."""

import json
import unittest
from datetime import datetime, timedelta, timezone

from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import achievement_claims as claims
from guardian_tales.runtime.protocol import PacketError
from tests.village.test_village_harvest import VillageFixture


class AchievementClaimTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime.now(timezone.utc)
        dates = {
            "From": (self.now - timedelta(days=1)).isoformat(),
            "To": (self.now + timedelta(days=1)).isoformat(),
        }
        catalog = {
            "seasondate": {"EventPeriod": [{"Id": 15, **dates}, {"Id": 16, **dates}]},
            "achievements": {
                "Seasons": [{"Id": 5, "SeasonId": 15}],
                "Missions": [
                    {
                        "Id": 221,
                        "GroupId": 220,
                        "Type": "BossRushScore",
                        "Point": 100,
                        "Value": 400000,
                        "ASId": 5,
                        "SeasonDateId": 16,
                    },
                    {
                        "Id": 222,
                        "GroupId": 224,
                        "Type": "UseStamina",
                        "Point": 120,
                        "Value": 500,
                        "ASId": 5,
                        "SeasonDateId": 16,
                    },
                ],
                "Rewards": [
                    {
                        "Id": tier,
                        "ASId": 5,
                        "Point": tier,
                        "Rewards": [{"ItemId": 70001, "Amount": gold}],
                    }
                    for tier, gold in ((100, 1000), (200, 2000))
                ],
                "GuildRewards": [
                    {
                        "Id": 4,
                        "ASId": 5,
                        "Point": 100,
                        "Rewards": [{"ItemId": 70001, "Amount": 300}],
                    }
                ],
                "TrophyData": [{"Id": 4, "ASId": 5, "ClaimedMissionId": 221}],
            },
            "items": [{"Id": 70001, "Type": "goods"}],
        }
        source = ""
        for key, value in catalog.items():
            content = json.dumps(value)
            source += f"{key}\n{content}\n1\n{digest(content.encode())}\n"
        (self.references / "static_data_get.bin").write_bytes(compress(source.encode()))
        profile = self.store.account.profile()
        profile["UserAchievement"].update(
            ASId=5,
            Points=0,
            Rewarded=0,
            Missions={
                "220": {"Id": 220, "Value": 999, "Rewarded": False, "RewardedIds": []},
                "224": {"Id": 224, "Value": 490, "Rewarded": False, "RewardedIds": []},
            },
        )
        self.save_profile(profile)

    def test_batch_is_atomic_and_trophy_requires_its_claimed_mission(self):
        before = self.store.account.profile()
        with self.assertRaises(PacketError):
            self.call({"TrophyId": 4}, claims.TROPHY, 81)
        with self.assertRaises(PacketError):
            self.call({"MissionIds": [221, 222]}, claims.MISSIONS, 82)
        self.assertEqual(self.store.account.profile(), before)
        payload = self.call({"MissionIds": [221]}, claims.MISSIONS, 83)
        self.assertEqual(payload["UserAchievement"]["Points"], 100)
        self.assertEqual(payload["UserAchievement"]["Missions"]["220"]["RewardedIds"], [221])
        unlocked = self.call({"TrophyId": 4}, claims.TROPHY, 84)["UserAchievement"]
        self.assertEqual(unlocked["Trophies"], [4])
        self.assertEqual(self.call({"TrophyId": 4}, claims.TROPHY, 85)["UserAchievement"], unlocked)

    def test_claim_all_payable_tiers_once_and_enforce_season_end(self):
        profile = self.store.account.profile()
        profile["UserAchievement"]["Points"] = 220
        self.save_profile(profile)
        with self.assertRaises(PacketError):
            self.call({"Points": 250}, claims.REWARDS, 91)
        result = self.call({"Points": 220}, claims.REWARDS, 92)
        self.assertEqual(result["UserAchievement"]["Rewarded"], 200)
        self.assertEqual([r["Amount"] for r in result["AddedItems"]], [1000, 2000])
        self.assertEqual(self.call({"Points": 220}, claims.REWARDS, 92), result)
        self.open_session(reconnect=True)
        self.assertEqual(self.call({"Points": 220}, claims.REWARDS, 93)["AddedItems"], [])
        with self.assertRaises(ValueError):
            claims.handle(
                self.store.account,
                claims.REWARDS,
                {"Points": 220},
                "expired",
                self.now + timedelta(days=2),
            )

    def test_local_guild_uses_this_members_earned_points_and_separate_claim_history(self):
        body = {"Points": 100}
        with self.assertRaises(PacketError):
            self.call(body, claims.GUILD_REWARDS, 99)
        profile = self.store.account.profile()
        profile["GuildMember"] = {
            "UserId": profile["User"]["Id"],
            "Cas": 0,
            "GuildId": 8,
            "Achievement": {"Id": 4, "Points": 10, "Rewarded": 0},
        }
        self.save_profile(profile)
        with self.assertRaises(PacketError):
            self.call(body, claims.GUILD_REWARDS, 100)
        reward = self.call({"MissionIds": [221]}, claims.MISSIONS, 101)
        self.assertEqual(reward["Guild"]["Achievement"], {"Id": 5, "Points": 100})
        result = self.call(body, claims.GUILD_REWARDS, 102)
        self.assertEqual(result["GuildMember"]["Achievement"]["Rewarded"], 100)
        self.assertEqual(result["UserAchievement"]["Rewarded"], 0)
        self.assertEqual(result["AddedItems"][0]["Amount"], 300)
        self.assertEqual(self.call(body, claims.GUILD_REWARDS, 103)["AddedItems"], [])
        self.assertEqual(self.call(body, claims.REWARDS, 104)["AddedItems"][0]["Amount"], 1000)
