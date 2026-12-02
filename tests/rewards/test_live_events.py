# SPDX-License-Identifier: Apache-2.0
"""Live-event entry reads saved families without resetting or awarding anything."""

import copy
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from guardian_tales.campaigns.story_quests import save_profile
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.rewards import (
    achievements,
    live_bingo,
    live_gacha,
    live_marble,
    live_points,
    live_roulette,
    return_event,
)
from guardian_tales.rewards import live_event_rewards as claims
from guardian_tales.rewards.live_events import EVENT_MAPS, ROUTE
from guardian_tales.runtime.bootstrap import BootstrapSession, GuestStore, read_json_body
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import Packet, PacketError, encode_packet
from guardian_tales.settlement.village import MAX_REVISION
from tests.account.test_snapshots import request, synthetic_snapshot


class LiveEventTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = GuestStore(self.db)
        self.session = BootstrapSession(self.store)
        self.signin = {"AuthKind": 0, "AccessToken": "synthetic", "Reconnect": False}
        self.session.handle(request("/auth/sign-in", self.signin))

    def call(self, body=None, route=ROUTE):
        return read_json_body(
            parse_packet(encode_packet(self.session.handle(request(route, body))))
        )

    def save(self, profile):
        self.db.execute("UPDATE local_account SET profile=?", (json.dumps(profile),))
        self.db.commit()

    def imported(self):
        profile = synthetic_snapshot()["profile"]
        events = profile["UserEvent"]
        events["RoadmapEvents"] = {"7": {"Id": 7, "Points": 90, "ClaimedRewardNodeIds": [12]}}
        events["BingoEvents"] = {
            "9": {"Id": 9, "Coin": 3, "Round": 1, "CellNumbers": [4, 2], "MarkedIndices": [0]}
        }
        self.db.execute(
            "INSERT INTO imported_account VALUES(1,?,?,?,?)", ("0" * 64, "synthetic", "{}", "{}")
        )
        self.save(profile)
        return profile

    def assert_read(self, profile, body=None):
        before = list(self.db.iterdump())
        writes = self.db.total_changes
        self.assertEqual(self.call(body), {"UserEvent": profile["UserEvent"]})
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, writes)

    def reject(self, body=None):
        before = list(self.db.iterdump())
        writes = self.db.total_changes
        with self.assertRaises(PacketError):
            self.call(body)
        self.assertEqual(list(self.db.iterdump()), before)
        self.assertEqual(self.db.total_changes, writes)

    def test_fresh_null_empty_and_empty_transport_bodies_return_existing_empty_event_state(self):
        profile = self.store.account.profile()
        self.assert_read(profile)
        self.assert_read(profile, {})
        packet = parse_packet(encode_packet(Packet(0, b"", body_type=0, api=ROUTE, sequence_id=31)))
        before = self.db.total_changes
        value = read_json_body(parse_packet(encode_packet(self.session.handle(packet))))
        self.assertEqual(value, {"UserEvent": profile["UserEvent"]})
        self.assertEqual(self.db.total_changes, before)

    def test_imported_roadmap_and_bingo_are_preserved_without_rewards_or_new_records(self):
        profile = self.imported()
        profile["UserEvent"]["SyntheticMetadata"] = {"Preserve": [1, 2]}
        self.save(profile)
        self.assert_read(profile)
        self.assertEqual(self.store.account.profile(), profile)
        response = self.call()
        response["UserEvent"]["RoadmapEvents"]["7"]["Points"] = 0
        self.assertEqual(self.store.account.profile(), profile)

    def test_achievement_history_and_world_rankings_are_read_only(self):
        profile = self.store.account.profile()
        record = profile["UserAchievement"]
        before = self.db.total_changes
        self.assertEqual(
            self.call(route=achievements.ENTER),
            {"LastChecked": record["LastChecked"], "UserAchievement": record},
        )
        self.assertEqual(self.db.total_changes, before)

        profile = self.imported()
        profile["UserAchievement"].update(
            ASId=5, Points=650, Rewarded=1, Trophies=[1], LastChecked="2024-12-01T10:00:00Z"
        )
        member = {
            "UserId": profile["User"]["Id"],
            "Name": profile["User"]["Name"],
            "Cas": 2,
            "Achievement": {"Id": 5, "Points": 650, "Rewarded": 1},
        }
        profile["GuildMember"] = member
        self.save(profile)
        before = self.db.total_changes
        self.assertEqual(
            self.call({}, route=achievements.ENTER),
            {
                "LastChecked": "2024-12-01T10:00:00Z",
                "UserAchievement": profile["UserAchievement"],
                "GuildMember": member,
            },
        )
        self.assertEqual(self.call(route=achievements.RANKINGS), {"Rankings": {}})
        self.assertEqual(self.store.account.profile(), profile)
        self.assertEqual(self.db.total_changes, before)

    def test_achievement_reads_reject_foreign_records_and_unexpected_arguments(self):
        profile = self.imported()
        profile["UserAchievement"]["UserId"] += 1
        self.save(profile)
        before = self.db.total_changes
        with self.assertRaises(PacketError):
            self.call(route=achievements.ENTER)
        for route in achievements.ROUTES:
            with self.assertRaises(PacketError):
                self.call({"ASId": 5}, route=route)
            with self.assertRaises(PacketError):
                BootstrapSession(self.store).handle(request(route))
        self.assertEqual(self.db.total_changes, before)

    def test_all_native_event_families_and_nullable_return_record_are_read_without_mutation(self):
        profile = self.store.account.profile()
        for index, name in enumerate(EVENT_MAPS, 1):
            profile["UserEvent"][name] = {str(index): {"Id": index, "Synthetic": {"Counter": 4}}}
        profile["UserEvent"]["ReturnEvent"] = {"Id": 18, "SyntheticClaimedDays": [1]}
        self.save(profile)
        self.assert_read(profile)

    def test_request_parameters_and_wrong_body_types_reject_without_writes(self):
        self.imported()
        for body in ([], [1], False, 0, "", {"Id": 1}, {"SeasonId": 7}, {"Claim": True}):
            with self.subTest(body=body):
                self.reject(body)

    def test_missing_foreign_or_invalid_parent_state_rejects_and_maximum_revision_is_readable(self):
        original = self.imported()
        for mutate in (
            lambda p: p.update(UserEvent=None),
            lambda p: p["UserEvent"].update(UserId=1),
            lambda p: p["UserEvent"].update(UserId=True),
            lambda p: p["UserEvent"].update(Cas=-1),
            lambda p: p["UserEvent"].update(Cas=True),
            lambda p: p["UserEvent"].update(Cas=MAX_REVISION + 1),
        ):
            profile = copy.deepcopy(original)
            mutate(profile)
            self.save(profile)
            self.reject()
        profile = copy.deepcopy(original)
        profile["UserEvent"]["Cas"] = MAX_REVISION
        del profile["UserEvent"]["LiveEvents"]
        self.save(profile)
        self.assert_read(profile)

    def test_malformed_map_and_record_identities_reject_without_repairing_saved_state(self):
        original = self.imported()
        for value in (
            None,
            [],
            {"07": {"Id": 7}},
            {"7": None},
            {"7": {"Id": True}},
            {"7": {"Id": 8}},
            {"0": {"Id": 0}},
        ):
            profile = copy.deepcopy(original)
            profile["UserEvent"]["RoadmapEvents"] = value
            self.save(profile)
            self.reject()
        profile = copy.deepcopy(original)
        profile["UserEvent"]["ReturnEvent"] = []
        self.save(profile)
        self.reject()

    def test_reopen_and_reconnect_read_current_progress_instead_of_caching_an_earlier_response(
        self,
    ):
        profile = self.imported()
        self.assert_read(profile)
        profile["UserEvent"]["RoadmapEvents"]["7"]["Points"] += 4
        profile["UserEvent"]["Cas"] += 1
        self.save(profile)
        self.store = GuestStore(self.db)
        self.session = BootstrapSession(self.store)
        self.session.handle(request("/auth/sign-in", {**self.signin, "Reconnect": True}))
        self.assert_read(profile)

    def test_authentication_mutation_boundary_and_existing_pass_reads(self):
        with self.assertRaises(PacketError):
            BootstrapSession(self.store).handle(request(ROUTE))
        profile = self.imported()
        self.assert_read(profile)
        before = list(self.db.iterdump())
        for route in ("/live-event/claim-point-rewards", "/live-event/clear-missions"):
            with self.assertRaises(PacketError):
                self.session.handle(request(route))
        for route, section in (
            ("/guardian-pass/enter", "UserGuardianPass"),
            ("/festival-pass/enter", "UserFestivalPass"),
        ):
            value = read_json_body(parse_packet(encode_packet(self.session.handle(request(route)))))
            self.assertEqual(value, {section: profile[section]})
        self.assertEqual(list(self.db.iterdump()), before)


class EventClaims(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        self.now = datetime.now(timezone.utc)
        past = (self.now - timedelta(days=8)).isoformat()
        tomorrow = (self.now + timedelta(days=1)).isoformat()
        later = (self.now + timedelta(days=90)).isoformat()
        self.rewards = [{"ItemId": 70001, "Amount": 4}]
        tables = {
            "seasondate": {
                "EventPeriod": [
                    {"Id": 22, "From": past, "To": later},
                    {"Id": 33, "From": past, "To": past, "RewardUntil": tomorrow},
                    {
                        "Id": 44,
                        "From": past,
                        "To": tomorrow,
                        "RewardUntil": (self.now + timedelta(days=4)).isoformat(),
                    },
                ]
            },
            "s3returnevents": {
                "ReturnEvents": [
                    {
                        "Id": 4,
                        "SeasonId": 22,
                        "Days": 14,
                        "RewardDays": 16,
                        "TargetRequireQuestId": 27,
                        "ReturnDaysMin": 56,
                        "ReturnDaysMax": 60,
                    }
                ],
                "ReturnDayRewards": [
                    {"EventId": 4, "Day": d, "Rewards": self.rewards} for d in (1, 2)
                ],
                "Missions": [
                    {
                        "Id": i,
                        "EventId": 4,
                        "Type": "GarageClear",
                        "GroupId": group,
                        "ResetType": reset,
                        "Value": threshold,
                        "ReturnPointRewards": 40,
                        "Rewards": self.rewards,
                    }
                    for i, group, reset, threshold in (
                        (80, 80, "Daily", 1),
                        (90, 90, "None", 1),
                        (91, 90, "None", 3),
                    )
                ],
                "ReturnShop": [
                    {
                        "Id": 45,
                        "EventId": 4,
                        "UseDynamicLimit": True,
                        "ExchangeLimitCount": 2,
                        "Price": 10,
                        "Rewards": self.rewards,
                    }
                ],
            },
            "liveevent": {
                "AttendanceEvents": [
                    {"Id": 2, "SeasonId": 22, "Target": "New", "ValidWIthinDays": 30, "Days": 3}
                ],
                "AttendanceDayRewards": [
                    {"EventId": 2, "Day": 1, "Rewards": self.rewards},
                    {"EventId": 2, "Day": 2, "Rewards": [{"ItemId": 90011, "Amount": 1}]},
                    {"EventId": 2, "Day": 3, "Rewards": [{"ItemId": 90057, "Amount": 2}]},
                ],
            },
            "s3roadmapevents": {
                "Constants": {
                    "RemainRoadmapPointExchangeGoldRate": 200,
                    "RemainRoadmapPointExchangePerPoint": 10,
                },
                "RoadmapEvents": [{"Id": 3, "SeasonId": 33}],
                "RoadmapPointRewards": [
                    {
                        "EventId": 3,
                        "NodeId": k,
                        "NextNodeIds": targets,
                        "Cost": 10,
                        "Rewards": self.rewards,
                    }
                    for k, targets in ((100, [101]), (101, [102]), (102, None))
                ],
            },
            "items": [
                {"Id": 70001, "Type": "goods"},
                {
                    "Id": 90057,
                    "Type": "gachaitem",
                    "BoxType": "DropItemList",
                    "DropItems": {"FixedItems": self.rewards},
                },
                {
                    "Id": 90011,
                    "Type": "gachaitem",
                    "BoxType": "Weapon",
                    "WeaponType": "All",
                    "ExclusiveProbability": 1,
                    "Rarity": 4,
                    "OriginRarity": 4,
                },
                *[
                    {
                        "Id": i,
                        "Type": "weapon",
                        "WeaponType": "Bow",
                        "ExclusiveCharacterId": hero,
                        "Rarity": 4,
                        "OriginRarity": 4,
                        "Summonable": True,
                        "Limited": False,
                    }
                    for i, hero in ((900001, 0), (900002, 120))
                ],
            ],
        }
        tables["s3bingoevents"] = {
            "BingoEvents": [{"Id": 23, "SeasonId": 33}],
            "BingoRounds": [
                {
                    "EventId": 23,
                    "Round": n,
                    "CellRewardIds": list(range(1, 26)),
                    "DrawCost": 5,
                    "FixedDrawCost": 10,
                    "SkipCost": 30,
                }
                for n in (1, 2)
            ],
            "BingoCellRewards": [
                {"Id": i, "Rewards": [{"ItemId": 70001, "Amount": i}]} for i in range(1, 26)
            ],
            "BingoPatterns": [{"Id": 1, "Pattern": [0, 1, 2, 3, 4]}],
            "BingoPatternCompleteRewards": [
                {"EventId": 23, "Round": n, "PatternId": 1, "Rewards": self.rewards} for n in (1, 2)
            ],
        }
        tables["s3marbleevents"] = {
            "MarbleEvents": [{"Id": 26, "SeasonId": 33}],
            "MarbleConstants": {
                "TileCount": 24,
                "MaxTileLevel": 5,
                "MultiDiceLimit": 5,
                "DiceCost": 500,
                "SpecialDiceCost": 600,
            },
            "MarbleTiles": [{"Order": i, "Type": t} for i, t in enumerate([0, 1, 1] + [2] * 21)],
            "MarbleLapsRewards": [
                {
                    "EventId": 26,
                    "Laps": lap,
                    "Phase": lap,
                    "Rewards": [{"ItemId": 70001, "Amount": 10 * lap}],
                }
                for lap in (1, 2, 3)
            ],
            "MarbleMonopolyRewards": [{"EventId": 26, "Type": 1, "Rewards": self.rewards}],
            "MarbleBasicRewards": [
                {
                    "EventId": 26,
                    "Phase": phase,
                    "Rewards": {
                        "Candidate": {
                            "MinCount": 1,
                            "MaxCount": 1,
                            "Items": [
                                {"Probability": 1, "Item": {"ItemId": 70001, "Amount": phase}}
                            ],
                        }
                    },
                }
                for phase in (1, 2, 3)
            ],
        }
        tables["s3gachaevents"] = {
            "GiantGachaMachineEvents": [{"Id": 18, "SeasonId": 33}],
            "GiantGachaMachineDrawRewards": [
                {
                    "EventId": 18,
                    "MachineId": machine,
                    "CapsuleId": 18000 + machine,
                    "Probability": 1,
                    "Rewards": [{"ItemId": 70001, "Amount": machine}],
                }
                for machine in (1, 2, 3)
            ],
            "GiantGachaMachineGiveawayRewards": [
                {
                    "EventId": 18,
                    "GiveawayId": 120,
                    "Price": 8,
                    "PurchasableCount": 2,
                    "Rewards": [{"ItemId": 90010, "Amount": 1}],
                }
            ],
        }
        tables["items"].append(
            {
                "Id": 90010,
                "Type": "gachaitem",
                "BoxType": "Weapon",
                "WeaponType": "All",
                "Rarity": 4,
                "OriginRarity": 3,
                "ExclusiveProbability": 1,
            }
        )
        tables["items"].extend(
            {
                "Id": w,
                "Type": "weapon",
                "WeaponType": "Bow",
                "OriginRarity": 3,
                "Rarity": r,
                "Limited": False,
                "Summonable": base,
                "NameWithoutRarity": "bow_ex",
                "ExclusiveCharacterId": 121,
            }
            for w, r, base in ((900003, 3, True), (900004, 4, False))
        )
        tables["turntable"] = {
            "TurntableEvents": [{"Id": 1, "SeasonId": 22, "CostPaidGem": [0, 300, 300, 600]}],
            "TurntableRewards": [
                {
                    "Id": i,
                    "EventId": 1,
                    "IsFixedProbability": fixed,
                    "Probability": prob,
                    "Rewards": [{"ItemId": item, "Amount": 1}],
                }
                for i, prob, fixed, item in (
                    (1, 60, False, 70001),
                    (2, 36, False, 340011),
                    (3, 2, True, 300030),
                    (4, 2, True, 70001),
                )
            ],
        }
        tables["items"].extend(
            [{"Id": 340011, "Type": "MyRoomMedia"}, {"Id": 300030, "Type": "StickerPack"}]
        )
        tables["s3liveevents"] = {
            "LiveEvents": [{"Id": 38, "SeasonId": 44}],
            "LivePointRewards": [
                {
                    "EventId": 38,
                    "Step": i,
                    "Points": points,
                    "RewardCash": coin,
                    "Rewards": self.rewards,
                }
                for i, points, coin in ((1, 0, 0), (2, 30, 3), (3, 50, 5), (4, 80, 2))
            ],
            "Shops": [
                {
                    "EventId": 38,
                    "ShopId": i,
                    "Cash": price,
                    "PurchasePeriod": period,
                    "PurchaseForEventPeriod": during,
                    "PurchaseLimitCount": limit,
                    "Rewards": self.rewards,
                }
                for i, price, period, during, limit in (
                    (1, 2, "Daily", True, 2),
                    (2, 1, "None", False, 3),
                    (3, 1, "None", False, 0),
                )
            ],
        }
        source = []
        for key, value in tables.items():
            raw = json.dumps(value)
            source.extend([key, raw, "1", digest(raw.encode())])
        (directory / "static_data_get.bin").write_bytes(
            compress(("\n".join(source) + "\n").encode())
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = GuestStore(self.db, directory)
        self.account = self.store.account
        self.session = BootstrapSession(self.store)
        self.seq = 0
        self.call("/auth/sign-in", {"AuthKind": 0, "AccessToken": "local", "Reconnect": False})

    def call(self, route, body=None, seq=None):
        self.seq += 1
        packet = request(route, body)
        packet["sequence_id"] = seq or self.seq
        return read_json_body(parse_packet(encode_packet(self.session.handle(packet))))

    def imported(self, points):
        profile = synthetic_snapshot()["profile"]
        profile["UserEvent"]["RoadmapEvents"] = {
            "3": {"Id": 3, "ClaimedRewardNodeIds": [], "Points": points}
        }
        with self.db:
            save_profile(self.account, profile)
            self.db.execute(
                "INSERT INTO imported_account VALUES(1,?,?,?,?)", ("0" * 64, "test", "{}", "{}")
            )
        return profile

    def bingo(self, marked, coins=120, round_no=1):
        profile = self.imported(0)
        profile["UserEvent"]["BingoEvents"] = {
            "23": {
                "Id": 23,
                "Coin": coins,
                "Round": round_no,
                "CellNumbers": list(range(25, 0, -1)),
                "MarkedIndices": marked,
            }
        }
        with self.db:
            save_profile(self.account, profile)

    def test_gacha_draw_and_prize_shop_preserve_machine_inventory_on_replay(self):
        profile = self.imported(0)
        event = {"EventId": 18}
        profile["UserEvent"]["GiantGachaMachineEvents"] = {
            "18": {"Id": 18, "Coin": 11, "Capsule": 0, "PurchasedGiveawayCount": {"120": 1}}
        }
        with self.db:
            save_profile(self.account, profile)
        buy = {**event, "GiveawayId": 120}
        with self.assertRaises(PacketError):
            self.call(live_gacha.BUY, buy)
        one = self.call(live_gacha.DRAW, {**event, "MachineId": 1, "Count": 1})
        self.assertEqual(one["Capsules"], [18001])
        multi = {**event, "MachineId": 3, "Count": 10}
        ten = self.call(live_gacha.DRAW, multi)
        seq = self.seq
        self.assertEqual(ten["Capsules"], [18003] * 10)
        self.assertEqual([x["Amount"] for x in ten["AddedItems"]], [3] * 10)
        state = ten["UserEvent"]["GiantGachaMachineEvents"]["18"]
        self.assertEqual((state["Coin"], state["Capsule"]), (0, 11))
        claimed = self.call(live_gacha.BUY, buy)
        state = claimed["UserEvent"]["GiantGachaMachineEvents"]["18"]
        self.assertEqual((state["Capsule"], state["PurchasedGiveawayCount"]), (3, {"120": 2}))
        self.assertEqual(claimed["AddedItems"][0]["ItemId"], 900004)
        self.assertEqual(
            self.call(live_gacha.BUY, buy, self.seq)["AddedItems"], claimed["AddedItems"]
        )
        replay = self.call(live_gacha.DRAW, multi, seq)
        self.assertEqual(replay["Capsules"], ten["Capsules"])
        self.assertEqual(replay["UserEvent"], claimed["UserEvent"])
        before = self.db.total_changes
        for route, args in (
            (live_gacha.BUY, buy),
            (live_gacha.DRAW, multi),
            (live_gacha.DRAW, {**multi, "MachineId": 4}),
            (live_gacha.DRAW, {**multi, "Count": 5}),
        ):
            with self.assertRaises(PacketError):
                self.call(route, args)
        with self.assertRaises(ValueError):
            live_gacha.handle(
                self.account, live_gacha.BUY, buy, "after", self.now + timedelta(days=4)
            )
        self.assertEqual(self.db.total_changes, before)

    def test_roulette_keeps_costume_odds_and_redistributes_ordinary_prizes(self):
        p = claims.definitions(self.account)["roulette_prizes"][1]
        self.assertEqual(live_roulette.prize_weights(list(p.values())), [60, 36, 2, 2])
        self.assertEqual(live_roulette.prize_weights([p[2], p[3], p[4]]), [96, 2, 2])
        self.assertEqual(live_roulette.prize_weights([p[3], p[4]]), [2, 2])
        weights = live_roulette.prize_weights([p[1], p[2], p[3]])
        self.assertEqual(weights[2], 2)
        self.assertAlmostEqual(weights[0] / weights[1], 60 / 36)

    def ordinary(self, points=60, cash=20):
        profile = self.imported(0)
        profile["UserEvent"]["LiveEvents"] = {
            "38": {
                "Id": 38,
                "Points": points,
                "Cash": cash,
                "ClaimedRewardStep": 0,
                "PurchaseCounter": {},
            }
        }
        with self.db:
            save_profile(self.account, profile)

    def test_live_milestones_use_cumulative_points_and_only_pay_earned_steps(self):
        self.ordinary()
        event = {"EventId": 38}
        with self.assertRaises(PacketError):
            self.call(live_points.CLAIM, {**event, "Step": 3})
        zero = self.call(live_points.CLAIM, {**event, "Step": 1})
        self.assertEqual(zero["AddedItems"][0]["Amount"], 4)
        all_earned = self.call(live_points.ALL, event)
        seq = self.seq
        state = all_earned["UserEvent"]["LiveEvents"]["38"]
        self.assertEqual((state["Cash"], state["ClaimedRewardStep"], state["Points"]), (28, 3, 60))
        self.assertEqual(len(all_earned["AddedItems"]), 2)
        self.assertFalse(self.call(live_points.ALL, event)["AddedItems"])
        self.assertEqual(
            self.call(live_points.ALL, event, seq)["AddedItems"], all_earned["AddedItems"]
        )
        with self.assertRaises(PacketError):
            self.call(live_points.CLAIM, {**event, "Step": 4})

    def test_live_shop_periods_caps_rollover_and_grace_cash(self):
        self.ordinary()
        event = {"EventId": 38}
        one = {**event, "BuyShopId": 1, "Count": 2}
        first = self.call(live_points.BUY, one)
        self.assertEqual(first["UserEvent"]["LiveEvents"]["38"]["Cash"], 16)
        with self.assertRaises(PacketError):
            self.call(live_points.BUY, one)
        right_after_reset = (self.now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        next_day = live_points.handle(
            self.account, live_points.BUY, one, "rollover", right_after_reset
        )
        self.assertEqual(next_day["UserEvent"]["LiveEvents"]["38"]["Cash"], 12)
        grace = self.now + timedelta(days=2)
        with self.assertRaises(ValueError):
            live_points.handle(self.account, live_points.BUY, one, "grace-daily", grace)
        shop = {**event, "BuyShopId": 2, "Count": 3}
        bought = self.call(live_points.BUY, shop)
        self.assertEqual(bought["AddedItems"][0]["Amount"], 12)
        self.assertEqual(
            self.call(live_points.BUY, shop, self.seq)["AddedItems"], bought["AddedItems"]
        )
        with self.assertRaises(PacketError):
            self.call(live_points.BUY, shop)
        unlimited = live_points.handle(
            self.account,
            live_points.BUY,
            {**event, "BuyShopId": 3, "Count": 9},
            "grace-unlimited",
            grace,
        )
        self.assertEqual(unlimited["UserEvent"]["LiveEvents"]["38"]["Cash"], 0)
        with self.assertRaises(PacketError):
            self.call(live_points.BUY, {**event, "BuyShopId": 3, "Count": 1})
        with self.assertRaises(ValueError):
            live_points.handle(
                self.account, live_points.ALL, event, "expired", self.now + timedelta(days=5)
            )

    def test_roulette_free_spin_paid_batch_and_last_prize_persist_on_retry(self):
        profile = self.imported(0)
        profile["UserEvent"]["TurntableEvents"] = {"1": {"Id": 1, "ClaimedRewards": []}}
        paid = next((x for x in profile["User"]["Assets"] if x["Id"] == 70002), None)
        if paid is None:
            paid = {"Id": 70002, "Amount": 0, "Spent": 0}
            profile["User"]["Assets"].append(paid)
        paid.update(Amount=600, Spent=5)
        with self.db:
            save_profile(self.account, profile)
        route = live_roulette.ROUTE
        one = {"eventId": 1, "count": 1}
        with patch.object(live_roulette.RNG, "choices", side_effect=lambda pool, **kw: [pool[0]]):
            free = self.call(route, one)
            self.assertEqual(free["RewardsTurntableIds"], [1])
            self.assertEqual(
                next(x for x in free["User"]["Assets"] if x["Id"] == 70002)["Amount"], 600
            )
            batch = self.call(route, {**one, "count": 2})
        seq = self.seq
        self.assertEqual(batch["RewardsTurntableIds"], [2, 3])
        self.assertIn(300030, batch["UserStickerPacks"])
        self.assertTrue(any(x["ItemId"] == 340011 for x in batch["User"]["ItemMiscs"]))
        paid = next(x for x in batch["User"]["Assets"] if x["Id"] == 70002)
        self.assertEqual((paid["Amount"], paid["Spent"]), (0, 605))
        before = self.db.total_changes
        with self.assertRaises(PacketError):
            self.call(route, one)
        with self.assertRaises(PacketError):
            self.call(route, {"EventId": 1, "count": 1})
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(
            self.call(route, {**one, "count": 2}, seq)["AddedItems"], batch["AddedItems"]
        )
        profile = self.account.profile()
        next(x for x in profile["User"]["Assets"] if x["Id"] == 70002)["Amount"] = 600
        with self.db:
            save_profile(self.account, profile)
        last = self.call(route, one)
        self.assertEqual(last["UserEvent"]["TurntableEvents"]["1"]["ClaimedRewards"], [1, 2, 3, 4])
        with self.assertRaises(PacketError):
            self.call(route, one)
        with self.assertRaises(ValueError):
            live_roulette.handle(self.account, route, one, "ended", self.now + timedelta(days=120))

    def marble(self, distance=0, points=5000, levels=None):
        profile = self.imported(0)
        profile["UserEvent"]["MarbleEvents"] = {
            "26": {
                "Id": 26,
                "Points": points,
                "SumNumber": distance,
                "TileLevels": levels if levels is not None else [0] * 24,
                "ClaimedRewardLaps": 0,
                "ClaimedRewardMonopoly": [],
            }
        }
        with self.db:
            save_profile(self.account, profile)

    def test_marble_dice_charge_once_upgrade_landings_and_follow_lap_phase(self):
        self.marble(distance=44, levels=[0, 4] + [0] * 22)
        body = {"EventId": 26, "Count": 5}
        with patch.object(live_marble.RNG, "randint", side_effect=[2, 2, 1, 6, 6]):
            rolled = self.call(live_marble.DRAW, body)
        seq = self.seq
        self.assertEqual(rolled["DrawNumbers"], [2, 2, 1, 6, 6])
        self.assertEqual([r["Amount"] for r in rolled["AddedItems"]], [1, 2, 2, 2, 2])
        board = rolled["UserEvent"]["MarbleEvents"]["26"]
        self.assertEqual((board["Points"], board["SumNumber"]), (2500, 61))
        self.assertEqual([board["TileLevels"][i] for i in (0, 1, 7, 13, 22)], [0, 5, 1, 1, 1])
        with self.assertRaises(PacketError):
            self.call(live_marble.FIXED, {"EventId": 26, "Number": 1})
        with patch.object(live_marble.RNG, "randint", return_value=6):
            self.call(live_marble.DRAW, {"EventId": 26, "Count": 1})
        self.assertEqual(self.call(live_marble.DRAW, body, seq)["AddedItems"], rolled["AddedItems"])
        self.assertEqual(self.account.profile()["UserEvent"]["MarbleEvents"]["26"]["Points"], 2000)

    def test_marble_individual_all_laps_and_monopoly_retry_same_rewards(self):
        self.marble(distance=72, levels=[0, 4, 5] + [0] * 21)
        event = {"EventId": 26}
        with self.assertRaises(PacketError):
            self.call(live_marble.MONOPOLY, {**event, "TileType": 1})
        with self.assertRaises(PacketError):
            self.call(live_marble.LAP, {**event, "laps": 2})
        subtotal = self.call(live_marble.LAP, {**event, "laps": 1})
        self.assertEqual([r["Amount"] for r in subtotal["AddedItems"]], [10])
        final = self.call(live_marble.ALL_LAPS, event)
        self.assertEqual([r["Amount"] for r in final["AddedItems"]], [20, 30])
        self.assertEqual(final["UserEvent"]["MarbleEvents"]["26"]["ClaimedRewardLaps"], 3)
        self.assertFalse(self.call(live_marble.ALL_LAPS, event)["AddedItems"])
        single = self.call(live_marble.FIXED, {**event, "Number": 1})
        board = single["UserEvent"]["MarbleEvents"]["26"]
        self.assertEqual(
            (board["Points"], board["TileLevels"][1], single["DrawNumbers"]), (4400, 5, [1])
        )
        args = {**event, "TileType": 1}
        paid = self.call(live_marble.MONOPOLY, args)
        seq = self.seq
        self.assertEqual(paid["UserEvent"]["MarbleEvents"]["26"]["ClaimedRewardMonopoly"], [1])
        self.assertEqual(paid["AddedItems"][0]["Amount"], 4)
        self.assertFalse(self.call(live_marble.MONOPOLY, args)["AddedItems"])
        self.assertEqual(
            self.call(live_marble.MONOPOLY, args, seq)["AddedItems"], paid["AddedItems"]
        )

    def test_marble_invalid_dice_currency_lap_and_expired_board_are_read_only(self):
        self.marble(points=499)
        before = self.db.total_changes
        for route, args in (
            (live_marble.DRAW, {"Count": 1}),
            (live_marble.DRAW, {"Count": 2}),
            (live_marble.FIXED, {"Number": 7}),
            (live_marble.DRAW, {"Count": True}),
            (live_marble.LAP, {"laps": 1}),
            (live_marble.LAP, {"Laps": 1}),
        ):
            with self.assertRaises(PacketError):
                self.call(route, {"EventId": 26, **args})
        with self.assertRaises(ValueError):
            live_marble.handle(
                self.account,
                live_marble.ALL_LAPS,
                {"EventId": 26},
                "past",
                self.now + timedelta(days=4),
            )
        self.assertEqual(self.db.total_changes, before)

    def test_bingo_number_and_position_rewards_retry_and_paid_skip(self):
        self.bingo([0, 1, 2, 3])
        body = {"EventId": 23, "Number": 21}
        result = self.call(live_bingo.FIXED, body)
        original_seq = self.seq
        self.assertEqual(result["DrawNumbers"], [21])
        board = result["UserEvent"]["BingoEvents"]["23"]
        self.assertEqual((board["MarkedIndices"], board["Coin"]), (list(range(5)), 110))
        self.assertEqual([r["Amount"] for r in result["AddedItems"]], [21, 4])
        with self.assertRaises(PacketError):
            self.call(live_bingo.FIXED, body)
        draw = self.call(live_bingo.DRAW, {"EventId": 23, "Count": 5})
        self.assertEqual(len(set(draw["DrawNumbers"])), 5)
        self.assertTrue(set(draw["DrawNumbers"]).isdisjoint(range(21, 26)))
        skip = self.call(live_bingo.SKIP, {"EventId": 23})
        board = skip["UserEvent"]["BingoEvents"]["23"]
        self.assertEqual((board["Round"], board["MarkedIndices"], board["Coin"]), (2, [], 55))
        self.assertEqual(sorted(board["CellNumbers"]), list(range(1, 26)))
        self.assertEqual(skip["AddedItems"], [])
        retry = self.call(live_bingo.FIXED, body, original_seq)
        self.assertEqual((retry["DrawNumbers"], retry["AddedItems"]), ([21], result["AddedItems"]))
        self.assertEqual(retry["UserEvent"], skip["UserEvent"])

    def test_bingo_last_ball_advances_repeating_bonus_and_expired_board_is_preserved(self):
        self.bingo(list(range(24)), coins=5, round_no=8)
        draw = {"EventId": 23, "Count": 1}
        before = self.db.total_changes
        for route, args in (
            (live_bingo.DRAW, {"EventId": 23, "Count": 5}),
            (live_bingo.FIXED, {"EventId": 23, "Number": 1}),
            (live_bingo.SKIP, {"EventId": 23}),
            (live_bingo.DRAW, {"EventId": 23, "Count": True}),
        ):
            with self.assertRaises(PacketError):
                self.call(route, args)
        with self.assertRaises(ValueError):
            live_bingo.handle(
                self.account, live_bingo.DRAW, draw, "expired", self.now + timedelta(days=5)
            )
        self.assertEqual(self.db.total_changes, before)
        result = self.call(live_bingo.DRAW, draw)
        self.assertEqual(result["DrawNumbers"], [1])
        board = result["UserEvent"]["BingoEvents"]["23"]
        self.assertEqual((board["Coin"], board["Round"], board["MarkedIndices"]), (0, 9, []))
        self.assertEqual([r["Amount"] for r in result["AddedItems"]], [1])

    def test_return_requires_a_qualified_absence_and_tracks_earned_mission_progress(self):
        with self.db:
            self.db.execute("INSERT INTO prologue_selection VALUES(1,?,?)", ("Local", "{}"))
            self.db.execute(
                "UPDATE guest SET last_sign_in=?", ((self.now - timedelta(days=70)).isoformat(),)
            )
        auth = {"AuthKind": 0, "AccessToken": "local", "Reconnect": False}
        self.call("/auth/sign-in", auth)
        self.assertIsNone(self.account.profile()["UserEvent"]["ReturnEvent"])
        profile = self.account.profile()
        profile["UserProgress"]["QuestProgresses"] = [{"Id": 27, "Grade": 0}]
        with self.db:
            save_profile(self.account, profile)
            self.db.execute(
                "UPDATE guest SET last_sign_in=?", ((self.now - timedelta(days=70)).isoformat(),)
            )
        self.call("/auth/sign-in", auth)
        state = self.account.profile()["UserEvent"]["ReturnEvent"]
        self.assertEqual((state["Id"], state["InactiveDays"], state["Point"]), (4, 70, 0))
        first = self.call(return_event.DAY, {"day": 1})
        seq = self.seq
        self.assertEqual(
            first["AddedItems"], self.call(return_event.DAY, {"day": 1}, seq)["AddedItems"]
        )
        self.assertFalse(self.call(return_event.DAY, {"day": 1})["AddedItems"])
        with self.assertRaises(PacketError):
            self.call(return_event.DAY, {"day": 2})
        with self.assertRaises(PacketError):
            self.call(return_event.MISSION, {"missionIds": [80]})
        profile = self.account.profile()
        profile["UserRecord"]["GarageClearCount"] += 1
        with self.db:
            save_profile(self.account, profile)
        refreshed = self.call(ROUTE)
        self.assertEqual(refreshed["UserMission"]["Event"]["80"]["Value"], 1)
        with self.assertRaises(PacketError):
            self.call(return_event.MISSION, {"missionIds": [80, 91]})
        grant = self.call(return_event.MISSION, {"missionIds": [80, 90]})
        self.assertEqual(grant["UserEvent"]["ReturnEvent"]["Point"], 80)
        self.assertFalse(grant["UserMission"]["Event"]["90"]["Rewarded"])
        seq = self.seq
        self.assertEqual(
            grant["AddedItems"],
            self.call(return_event.MISSION, {"missionIds": [80, 90]}, seq)["AddedItems"],
        )
        self.assertFalse(self.call(return_event.MISSION, {"missionIds": [80, 90]})["AddedItems"])
        shop = {"rewardId": 45, "amount": 5}
        with self.assertRaises(PacketError):
            self.call(return_event.SHOP, {**shop, "amount": 7})
        late = self.now + timedelta(days=18)
        result = return_event.handle(self.account, return_event.SHOP, shop, "purchase", late)
        self.assertEqual(
            (result["UserEvent"]["ReturnEvent"]["Point"], result["AddedItems"][0]["Amount"]),
            (30, 20),
        )
        self.assertEqual(
            result["AddedItems"],
            return_event.handle(self.account, return_event.SHOP, shop, "purchase", late)[
                "AddedItems"
            ],
        )
        with self.assertRaises(ValueError):
            return_event.handle(self.account, return_event.DAY, {"day": 2}, "day2", late)
        with self.assertRaises(ValueError):
            return_event.handle(
                self.account,
                return_event.SHOP,
                {**shop, "amount": 1},
                "late",
                self.now + timedelta(days=31),
            )

    def test_return_import_keeps_original_enrollment_and_daily_expiry(self):
        profile = self.imported(19)
        with self.db:
            self.db.execute(
                "UPDATE guest SET last_sign_in=?", ((self.now - timedelta(days=90)).isoformat(),)
            )
        self.call("/auth/sign-in", {"AuthKind": 0, "AccessToken": "local", "Reconnect": False})
        with self.assertRaises(PacketError):
            self.call(return_event.DAY, {"day": 1})
        profile["UserProgress"]["QuestProgresses"] = [{"Id": 27, "Grade": 0}]
        profile["UserEvent"]["ReturnEvent"] = {
            "Id": 4,
            "UserId": profile["User"]["Id"],
            "DateStart": (self.now - timedelta(days=2)).isoformat(),
            "InactiveDays": 56,
            "LastAttendanceDate": (self.now - timedelta(days=1)).isoformat(),
            "ClaimedRewardDay": 1,
            "Point": 3,
            "Purchase": {},
        }
        profile["UserMission"]["Event"]["80"] = {
            "Id": 80,
            "Value": 1,
            "Rewarded": False,
            "RewardedIds": None,
            "ExpireAt": (self.now - timedelta(hours=1)).isoformat(),
        }
        with self.db:
            save_profile(self.account, profile)
        expired = self.call(return_event.MISSION, {"missionIds": [80]})
        self.assertTrue(expired["DateChanged"])
        self.assertFalse(expired["AddedItems"])
        self.assertEqual(expired["UserEvent"]["ReturnEvent"]["Point"], 3)
        self.assertEqual(self.call(return_event.DAY, {"day": 2})["AddedItems"][0]["Amount"], 4)

    def test_selected_nodes_can_arrive_unsorted_and_grace_exchange_is_retry_safe(self):
        self.imported(67)
        event = {"EventId": 3}
        select = {**event, "NodeIds": [102, 101]}
        with self.assertRaises(PacketError):
            self.call(claims.SELECTED, select)
        with self.assertRaises(PacketError):
            self.call(claims.EXCHANGE, event)
        first = self.call(claims.NODE, {**event, "NodeId": 100})
        self.assertEqual(first["UserEvent"]["RoadmapEvents"]["3"]["Points"], 57)
        self.assertFalse(self.call(claims.NODE, {**event, "NodeId": 100})["AddedItems"])
        later = self.call(claims.SELECTED, select)
        seq = self.seq
        self.assertEqual(len(later["AddedItems"]), 2)
        self.assertEqual(self.call(claims.SELECTED, select, seq)["AddedItems"], later["AddedItems"])
        exchanged = self.call(claims.EXCHANGE, event)
        self.assertEqual(exchanged["AddedItems"][0]["Amount"], 600)
        self.assertEqual(exchanged["UserEvent"]["RoadmapEvents"]["3"]["Points"], 7)
        self.assertFalse(self.call(claims.EXCHANGE, event)["AddedItems"])
        with self.assertRaises(ValueError):
            claims.handle(
                self.account, claims.EXCHANGE, event, "expired", self.now + timedelta(days=2)
            )

    def test_insufficient_total_rolls_back_whole_batch_and_import_does_not_enroll(self):
        self.imported(19)
        before = self.account.profile()
        self.assertFalse(self.call(ROUTE)["UserEvent"]["AttendanceEvents"])
        with self.assertRaises(PacketError):
            self.call(claims.SELECTED, {"EventId": 3, "NodeIds": [101, 100]})
        with self.assertRaises(PacketError):
            self.call(claims.ATTENDANCE, {"EventId": 2, "Day": 1})
        self.assertEqual(before, self.account.profile())

    def test_new_guest_enrolls_and_claims_only_one_day_at_a_time(self):
        self.assertFalse(self.call(ROUTE)["UserEvent"]["AttendanceEvents"])
        with self.db:
            self.db.execute("INSERT INTO prologue_selection VALUES(1,?,?)", ("Local", "{}"))
        fetched = self.call("/auth/fetch-account")
        self.assertEqual(fetched["UserEvent"]["AttendanceEvents"]["2"]["ClaimedRewardDay"], 0)
        self.assertEqual(self.call(ROUTE)["UserEvent"], fetched["UserEvent"])
        body = {"EventId": 2, "Day": 1}
        first = self.call(claims.ATTENDANCE, body)
        seq = self.seq
        self.assertEqual(first["AddedItems"][0]["Amount"], 4)
        self.assertEqual(first["AddedItems"], self.call(claims.ATTENDANCE, body, seq)["AddedItems"])
        self.assertFalse(self.call(claims.ATTENDANCE, body)["AddedItems"])
        with self.assertRaises(PacketError):
            self.call(claims.ATTENDANCE, {**body, "Day": 2})
        tomorrow = self.now + timedelta(days=1)
        second = claims.handle(self.account, claims.ATTENDANCE, {**body, "Day": 2}, "d2", tomorrow)
        self.assertEqual(second["AddedItems"][0]["ItemId"], 900002)
        self.assertEqual(
            second["AddedItems"],
            claims.handle(self.account, claims.ATTENDANCE, {**body, "Day": 2}, "d2", tomorrow)[
                "AddedItems"
            ],
        )
        third = claims.handle(
            self.account, claims.ATTENDANCE, {**body, "Day": 3}, "d3", tomorrow + timedelta(days=1)
        )
        self.assertEqual(third["AddedItems"][0]["Amount"], 8)
        with self.assertRaises(ValueError):
            claims.handle(
                self.account,
                claims.ATTENDANCE,
                {**body, "Day": 3},
                "out-of-age",
                self.now + timedelta(days=30),
            )
