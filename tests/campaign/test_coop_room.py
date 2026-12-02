# SPDX-License-Identifier: Apache-2.0
"""Co-op Expedition private lobby selections over the signed client dispatcher."""

import json
import unittest

from guardian_tales.modes.expedition import coop_presets, coop_room
from guardian_tales.modes.guild.raid_static import compress, digest
from guardian_tales.runtime.packet_reader import parse_packet
from guardian_tales.runtime.protocol import Packet, PacketError, encode_packet
from tests.village.test_village_harvest import VillageFixture

NORMAL, HARD, SECOND = 320010001, 320011001, 320011002
MAKE = {"stageId": NORMAL, "isPrivate": True, "class": 1, "slotId": 0}


class CoopRoomTests(VillageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        common = dict(
            ChapterId=1,
            Event=["CoopExpeditionEscape"],
            EntryClearedQuestId=38,
            EntryGuardianLevel=30,
        )
        stages = [
            dict(common, Id=NORMAL, IsOpened=True, CoopExDifficulty="Normal"),
            dict(common, Id=HARD, IsOpened=True, CoopExDifficulty="Hard"),
            dict(common, Id=SECOND, IsOpened=False, CoopExDifficulty="Hard"),
        ]
        tables = {
            "coopexpedition": {"Chapters": [{"Id": 1}], "Narratives": [{"Id": 1, "ChapterId": 1}]},
            "stages": stages,
            "items": [],
            "guildemojidata": [{"Id": 1}],
            "guardianlevel": {
                "GuardianLevel": [{"Level": 1, "TotalExp": 100}, {"Level": 30, "TotalExp": 1000}]
            },
        }
        source = []
        for key, value in tables.items():
            raw = json.dumps(value)
            source.extend([key, raw, "1", digest(raw.encode())])
        (self.references / "static_data_get.bin").write_bytes(
            compress(("\n".join(source) + "\n").encode())
        )
        profile = self.store.account.profile()
        profile["User"]["GuardianExperience"] = 1000
        profile["UserProgress"]["QuestProgresses"] = [{"Id": 38, "Grade": 0}]
        self.save_profile(profile)
        self.call(
            {
                "slots": {
                    "0": {"Dealer": {"Id": 1, "Weapon1": 1}},
                    "1": {"Tanker": {"Id": 1, "Weapon1": 2}},
                }
            },
            coop_presets.APPLY,
            40,
        )

    def send(self, route, body, seq):
        self.assertEqual(self.call(body, route, seq), {})
        pushes = self.session.take_pushes()
        if not pushes:
            return None
        transitions = {
            coop_room.CREATE: coop_room.PUSH_CREATED,
            coop_room.JOIN: coop_room.PUSH_JOINED,
        }
        self.assertEqual(len(pushes), 2 if route in transitions else 1)
        if route in transitions:
            transition = pushes[1]
            self.assertEqual(
                (
                    transition.packet_type,
                    transition.api,
                    transition.sequence_id,
                    transition.body_type,
                ),
                (2, transitions[route], 0, 1),
            )
            self.assertEqual(
                json.loads(transition.body), {"Mode": 7, "Success": True, "Error": None}
            )
        parsed = parse_packet(encode_packet(pushes[0]))
        self.assertEqual(
            (
                parsed["version"],
                parsed["api"],
                parsed["packet_type"],
                parsed["result_type"],
                parsed["sequence_id"],
                parsed["body_type"],
                parsed["reliable_type"],
            ),
            (1, coop_room.PUSH_ROOM, 2, 0, 0, 1, 0),
        )
        return json.loads(pushes[0].body)

    def reject(self, route, body, seq):
        before = list(self.db.iterdump())
        with self.assertRaises(PacketError):
            self.call(body, route, seq)
        self.assertFalse(self.session.take_pushes())
        self.assertEqual(list(self.db.iterdump()), before)

    def unlock_challenge(self):
        profile = self.store.account.profile()
        profile["UserCoopExpedition"] = {
            "StageStates": {str(NORMAL): 5, str(SECOND): 1},
            "Narratives": [1],
        }
        self.save_profile(profile)

    def test_create_push_contains_selected_owned_gear_and_ready_is_lobby_only(self):
        original = self.store.account.profile()
        room = self.send(coop_room.CREATE, MAKE, 51)
        code = room["RoomId"]
        self.assertTrue(room["IsPrivate"])
        self.assertEqual(
            (room["StageId"], room["Mode"], room["HostUserId"]), (NORMAL, 7, original["User"]["Id"])
        )
        self.assertEqual(room["Slots"][1:], [None] * 3)
        user = room["Slots"][0]["User"]
        self.assertEqual(user["Party"]["Characters"], [1])
        self.assertEqual([r["Id"] for r in user["ItemWeapons"]], [1])
        self.assertNotIn("Assets", user)
        selected = self.send(coop_room.CHARACTER, {"roomId": code, "class": 2, "slotId": 1}, 52)
        member = selected["Slots"][0]
        self.assertEqual(member["CoopExpeditionClass"], 2)
        self.assertEqual(member["User"]["Characters"][0]["Weapon1"], 2)
        self.assertEqual([r["Id"] for r in member["User"]["ItemWeapons"]], [2])
        self.assertEqual(
            member["Avatar"]["CharacterId"], original["User"]["Characters"][0]["CharacterId"]
        )
        ready = self.send(coop_room.READY, {"roomId": code, "ready": True}, 53)
        self.assertTrue(ready["Slots"][0]["IsReady"])
        self.assertIsNone(ready["ForceStartAt"])
        self.assertNotIn("CoopId", ready)
        self.assertNotIn("CoopServerAddr", ready)
        self.assertEqual(self.store.account.profile(), original)
        self.open_session(reconnect=True)
        self.assertEqual(self.send(coop_room.CREATE, MAKE, 51), ready)
        self.assertEqual(self.send(coop_room.READY, {"roomId": code, "ready": True}, 53), ready)
        self.assertFalse(
            self.send(coop_room.READY, {"roomId": code, "ready": False}, 54)["Slots"][0]["IsReady"]
        )
        self.assertIsNone(self.send(coop_room.LEAVE, None, 55))
        self.assertIsNone(self.send(coop_room.LEAVE, None, 55))
        self.assertIsNone(self.send(coop_room.CREATE, MAKE, 51))
        self.reject(coop_room.READY, {"roomId": code, "ready": True}, 56)
        reopened = self.send(coop_room.CREATE, MAKE, 57)
        self.assertNotEqual(reopened["RoomId"], code)
        self.reject(coop_room.READY, {"roomId": code, "ready": True}, 58)
        renamed = self.send(
            coop_room.CHARACTER, {"roomId": reopened["RoomId"], "class": "Tanker", "slotId": 1}, 59
        )
        self.assertEqual(renamed["Slots"][0]["CoopExpeditionClass"], 2)
        self.assertIsNone(self.send(coop_room.LEAVE, None, 55))
        self.assertEqual(self.send(coop_room.CREATE, MAKE, 57), renamed)

    def test_challenge_host_stage_selection_respects_local_clears_and_narratives(self):
        self.reject(coop_room.CREATE, dict(MAKE, stageId=HARD), 51)
        self.unlock_challenge()
        room = self.send(coop_room.CREATE, dict(MAKE, stageId=HARD), 51)
        self.assertFalse(room["IsTestMode"])
        self.assertEqual(room["Slots"][0]["ClearedStageIds"], [NORMAL])
        selected = {"RoomId": room["RoomId"], "StageId": SECOND}
        self.reject(coop_room.STAGE, dict(selected, RoomId="foreign"), 52)
        self.reject(coop_room.STAGE, dict(selected, StageId=NORMAL), 52)
        self.reject(coop_room.STAGE, dict(selected, StageId=888), 52)
        self.reject(coop_room.STAGE, {"roomId": room["RoomId"], "stageId": SECOND}, 52)
        self.send(coop_room.READY, {"roomId": room["RoomId"], "ready": True}, 53)
        response = self.send(coop_room.STAGE, selected, 54)
        self.assertEqual(response["StageId"], SECOND)
        self.assertFalse(response["Slots"][0]["IsReady"])
        self.assertEqual(self.send(coop_room.STAGE, selected, 54), response)
        self.reject(coop_room.STAGE, dict(selected, StageId=HARD), 54)

    def test_invalid_loadout_room_flags_and_story_prerequisite_rollback(self):
        self.reject(coop_room.CREATE, dict(MAKE, isPrivate=False), 51)
        self.reject(coop_room.CREATE, dict(MAKE, slotId=5), 51)
        self.reject(coop_room.CREATE, dict(MAKE, slotId=True), 51)
        self.reject(coop_room.CREATE, dict(MAKE, testMode=0), 51)
        self.reject(coop_room.CREATE, dict(MAKE, stageId=SECOND), 51)
        room = self.send(coop_room.CREATE, MAKE, 51)
        self.reject(coop_room.STAGE, {"StageId": HARD, "RoomId": room["RoomId"]}, 52)
        self.reject(coop_room.READY, {"ready": 1, "roomId": room["RoomId"]}, 52)
        self.reject(coop_room.CHARACTER, {"class": 3, "slotId": 0, "roomId": room["RoomId"]}, 52)
        profile = self.store.account.profile()
        profile["UserProgress"]["QuestProgresses"] = []
        self.save_profile(profile)
        self.reject(coop_room.CREATE, MAKE, 52)

    def test_room_code_rejoins_own_room_after_reconnect_and_closed_codes_get_a_response(self):
        created = self.send(coop_room.CREATE, MAKE, 61)
        code = {"roomId": created["RoomId"]}
        self.send(coop_room.READY, {**code, "ready": True}, 62)
        self.open_session(reconnect=True)
        self.assertEqual(self.call(code, coop_room.LOOKUP, 63), {"StageId": NORMAL})
        self.assertFalse(self.session.take_pushes())

        selection = {
            **code,
            "class": 2,
            "slotId": 1,
            "byRecruiting": False,
            "stageId": NORMAL,
            "testMode": False,
        }
        resumed = self.send(coop_room.JOIN, selection, 64)
        self.assertEqual(resumed["RoomId"], created["RoomId"])
        self.assertEqual(resumed["Slots"][0]["CoopExpeditionClass"], 2)
        self.assertFalse(resumed["Slots"][0]["IsReady"])
        self.assertEqual(self.send(coop_room.JOIN, selection, 64), resumed)
        self.send(coop_room.LEAVE, None, 65)
        request = Packet(
            0, json.dumps(code).encode(), body_type=1, api=coop_room.LOOKUP, sequence_id=66
        )
        response = self.session.handle(parse_packet(encode_packet(request)))
        self.assertEqual((response.result_type, response.error), (1, "ERROR_PLAYROOM_NOT_FOUND"))
        self.assertFalse(self.session.take_pushes())

    def test_room_discovery_and_local_signals_keep_private_stage_state(self):
        created = self.send(coop_room.CREATE, MAKE, 71)
        code = {"roomId": created["RoomId"]}
        before = self.store.account.profile()
        for i, stage in enumerate((-1, 0, NORMAL), 72):
            self.assertEqual(
                self.call({"stageId": stage}, coop_room.ROOM_LIST, i), {"RoomList": []}
            )
        self.reject(coop_room.ROOM_LIST, {"stageId": True}, 75)
        self.reject(coop_room.CHAT, {**code, "message": " "}, 75)
        self.reject(coop_room.ANIMATE, {**code, "emojiId": 9999, "direction": "None"}, 75)
        self.reject(coop_room.ANIMATE, {**code, "emojiId": -1, "direction": "invalid"}, 75)
        owner = before["User"]["Id"]
        events = (
            (
                coop_room.CHAT,
                {"message": "Ready for practice"},
                {"Message": "Ready for practice"},
                "chat",
            ),
            (
                coop_room.ANIMATE,
                {"emojiId": -1, "direction": "Left"},
                {"EmojiId": -1, "Direction": "Left"},
                "animate",
            ),
            (
                coop_room.ANIMATE,
                {"emojiId": 1, "direction": "None"},
                {"EmojiId": 1, "Direction": "None"},
                "animate",
            ),
        )
        for i, (route, payload, expected, suffix) in enumerate(events, 76):
            self.assertEqual(self.call({**code, **payload}, route, i), {})
            (push,) = self.session.take_pushes()
            self.assertEqual(
                (push.api, push.packet_type, push.sequence_id), (f"/push/cooproom/{suffix}", 2, 0)
            )
            self.assertEqual(json.loads(push.body), {"SenderUserId": owner, **expected})
            self.assertEqual(self.call({**code, **payload}, route, i), {})
            self.assertFalse(self.session.take_pushes())
        self.assertNotIn("Ready for practice", "\n".join(self.db.iterdump()))
        self.assertEqual(self.send(coop_room.CREATE, MAKE, 71), created)
        self.assertEqual(self.store.account.profile(), before)
