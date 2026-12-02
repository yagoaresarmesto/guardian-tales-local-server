# SPDX-License-Identifier: Apache-2.0
"""Signed local Co-op Expedition room offers, native match descriptors and results."""

import json
import unittest

from guardian_tales.modes.expedition import coop_practice as practice
from guardian_tales.modes.expedition import coop_room as lobby
from tests.campaign import test_coop_room as rooms


class SoloPracticeTests(unittest.TestCase):
    def setUp(self):
        self.client = rooms.CoopRoomTests()
        self.client.setUp()
        self.addCleanup(self.client.tearDown)
        self.marker = self.client.references / practice.MARKER

    def ready(self, room, seq):
        body = {"roomId": room["RoomId"], "ready": True}
        self.assertEqual(self.client.call(body, lobby.READY, seq), {})
        return [(p.api, json.loads(p.body)) for p in self.client.session.take_pushes()]

    def enter(self, seq=70, test=False):
        return self.client.send(lobby.CREATE, dict(rooms.MAKE, testMode=test), seq)

    @staticmethod
    def end(match, result):
        return {
            "coopId": match["CoopId"],
            "result": result,
            "elapsedMilliseconds": 45000,
            "coopExpeditionResult": {
                "MvpUserId": match["HostUserId"],
                "UseSkillCount": 2,
                "GroggyCount": 0,
                "Slots": [{"Score": 130, "ClearRank": 2}, {"Score": 0, "ClearRank": 0}, {}, {}],
            },
        }

    def test_solo_shape_and_scoreless_retries_after_reconnect(self):
        original = self.client.store.account.profile()
        room = self.enter(test=True)
        pushes = self.ready(room, 71)
        self.assertEqual([path for path, _ in pushes], [lobby.PUSH_ROOM, practice.PUSH])
        roster, match = pushes[0][1], pushes[1][1]
        self.assertEqual(
            match,
            {
                "Mode": 7,
                "CoopId": 1,
                "HostUserId": original["User"]["Id"],
                "StageId": rooms.NORMAL,
                "IsBotMatch": False,
                "Secret": 0,
                "CoopServerAddr": None,
                "Slots": roster["Slots"],
                "Observers": [],
            },
        )
        self.assertEqual(match["Slots"][1:], [None] * 3)
        self.assertEqual(match["Slots"][0]["User"]["Characters"][0]["Weapon1"], 1)
        self.assertEqual(self.ready(room, 71), pushes)
        self.client.reject(practice.END, self.end(match, 1), 72)
        self.client.reject(practice.START, {"coopId": 2}, 72)
        self.assertEqual(self.client.call({"coopId": 1}, practice.START, 72), {})
        self.assertEqual(self.ready(room, 71), [pushes[0]])
        self.client.open_session(reconnect=True)
        self.assertEqual(self.client.call({"coopId": 1}, practice.START, 72), {})
        self.client.reject(practice.END, self.end(match, "unknown"), 73)
        invalid = self.end(match, 1)
        invalid["coopExpeditionResult"]["MvpUserId"] = 99999
        self.client.reject(practice.END, invalid, 73)
        expected = {"RewardState": 0, "AddedCoopPoint": 0, "AddedItems": []}
        settled = self.end(match, 1)
        self.assertEqual(self.client.call(settled, practice.END, 73), expected)
        self.assertEqual(self.client.call(settled, practice.END, 73), expected)
        self.assertEqual(self.client.call(settled, practice.END, 74), expected)
        self.client.reject(practice.END, self.end(match, 3), 75)
        self.client.reject(practice.START, {"coopId": 1}, 75)
        self.assertEqual(self.ready(room, 71), [pushes[0]])
        self.assertEqual(self.client.store.account.profile(), original)

    def test_opt_in_and_expired_offers(self):
        room = self.enter()
        self.assertEqual([k for k, _ in self.ready(room, 71)], [lobby.PUSH_ROOM])
        self.marker.touch()
        self.assertEqual([k for k, _ in self.ready(room, 71)], [lobby.PUSH_ROOM])
        offer = self.ready(room, 72)[1][1]
        self.client.send(
            lobby.CHARACTER, {"roomId": room["RoomId"], "class": "Tanker", "slotId": 1}, 73
        )
        self.client.reject(practice.START, {"coopId": offer["CoopId"]}, 74)
        replacement = self.ready(room, 75)[1][1]
        self.assertNotEqual(offer["CoopId"], replacement["CoopId"])
        self.assertEqual(replacement["Slots"][0]["CoopExpeditionClass"], 2)
        self.assertEqual([k for k, _ in self.ready(room, 72)], [lobby.PUSH_ROOM])
        self.client.reject(practice.START, {"coopId": offer["CoopId"]}, 74)
        self.client.send(lobby.LEAVE, None, 76)
        self.client.reject(practice.START, {"coopId": replacement["CoopId"]}, 77)
        renewed = self.enter(78)
        match = self.ready(renewed, 79)[1][1]
        self.assertEqual(self.client.call({"coopId": match["CoopId"]}, practice.START, 80), {})
        lost = self.end(match, "Defeated")
        self.assertEqual(self.client.call(lost, practice.END, 81)["RewardState"], 0)

    def test_rechallenge_after_private_settlement_reopens_one_lobby(self):
        original = self.client.store.account.profile()
        self.marker.touch()
        room = self.enter()
        retry = {"roomId": room["RoomId"], "stageId": rooms.NORMAL, "class": 1, "slotId": 0}
        self.client.reject(lobby.RECHALLENGE, retry, 77)
        first = self.ready(room, 71)[1][1]
        self.client.call({"coopId": first["CoopId"]}, practice.START, 72)
        self.client.reject(lobby.RECHALLENGE, retry, 77)
        self.client.call(self.end(first, "Defeated"), practice.END, 73)
        self.client.open_session(reconnect=True)
        self.client.reject(lobby.RECHALLENGE, dict(retry, roomId="other"), 77)
        self.client.reject(lobby.RECHALLENGE, dict(retry, stageId=rooms.HARD), 77)
        self.client.reject(lobby.RECHALLENGE, dict(retry, slotId=True), 77)
        self.client.reject(lobby.RECHALLENGE, dict(retry, **{"class": "Healer"}), 77)
        self.assertEqual(self.client.call(retry, lobby.RECHALLENGE, 77), {})
        roster, transition = self.client.session.take_pushes()
        self.assertEqual((roster.api, transition.api), (lobby.PUSH_ROOM, lobby.PUSH_JOINED))
        value = json.loads(roster.body)
        self.assertEqual(value["RoomId"], room["RoomId"])
        self.assertFalse(value["Slots"][0]["IsReady"])
        self.assertEqual(json.loads(transition.body), {"Mode": 7, "Success": True, "Error": None})
        self.assertEqual(self.client.call(retry, lobby.RECHALLENGE, 77), {})
        self.assertEqual(self.client.session.take_pushes(), (roster, transition))
        self.client.reject(lobby.RECHALLENGE, retry, 78)
        second = self.ready(value, 79)[1][1]
        self.assertNotEqual(first["CoopId"], second["CoopId"])
        self.assertEqual(self.client.call(retry, lobby.RECHALLENGE, 77), {})
        self.assertFalse(self.client.session.take_pushes())
        self.client.call({"coopId": second["CoopId"]}, practice.START, 80)
        self.assertEqual(
            self.client.call(self.end(second, "Victory"), practice.END, 81)["RewardState"], 0
        )
        self.client.send(lobby.LEAVE, None, 82)
        self.assertEqual(self.client.call(retry, lobby.RECHALLENGE, 77), {})
        self.assertFalse(self.client.session.take_pushes())
        self.assertEqual(self.client.store.account.profile(), original)
