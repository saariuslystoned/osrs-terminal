"""Regression guards for state, persistence, framing, and fail-closed recovery.

These checks fail on the pre-fix tree: farming bands disagree with the plugin
decoder, corrupt ledgers are replaced, and unbounded frame/trace reads proceed.
"""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from osrs_terminal.dialogue import DialogueCache
from osrs_terminal.farming import decode_farming_patch_raw, plan_farm_next
from osrs_terminal.live_bridge import encode_ws_frame, recv_ws_frame
from osrs_terminal.quest_guide import QUEST_REGISTRY, resolve_quest_guide
from osrs_terminal.rpc_client import RuneLiteRpcClient, rpc_snapshot_to_world
from osrs_terminal.scorecard import load_trace_frames

_ONE_MIB = 1024 * 1024
from osrs_terminal.trading import GeBuyLimitTracker


class _BufferSocket:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.bytes_read = 0

    def recv(self, count: int) -> bytes:
        take = self._data[:count]
        self._data = self._data[count:]
        self.bytes_read += len(take)
        return take


class FarmingStateMachineTests(unittest.TestCase):
    def test_patch_bands_match_plugin_decoder_and_drive_the_planner(self) -> None:
        ready = decode_farming_patch_raw(50)
        self.assertEqual(ready["state"], "ready")
        self.assertEqual(ready["crop"], "irit")
        self.assertEqual(ready["stage"], 4)
        self.assertEqual(decode_farming_patch_raw(34)["crop"], "ranarr")
        self.assertEqual(decode_farming_patch_raw(34)["state"], "growing")
        self.assertEqual(decode_farming_patch_raw(36)["state"], "ready")
        self.assertEqual(decode_farming_patch_raw(170)["state"], "dead")
        self.assertEqual(decode_farming_patch_raw(191)["state"], "dead")
        self.assertEqual(decode_farming_patch_raw(192)["state"], "diseased")
        self.assertEqual(decode_farming_patch_raw(200)["state"], "diseased")
        self.assertEqual(decode_farming_patch_raw(204)["state"], "dead")
        self.assertEqual(decode_farming_patch_raw(-1)["state"], "unknown")
        self.assertEqual(decode_farming_patch_raw(256)["state"], "unknown")
        self.assertEqual(decode_farming_patch_raw(float("nan"))["state"], "unknown")

        step = plan_farm_next({"region_id": 10548, "patches": [{"slot": 1, "raw": 50, **ready}]})
        self.assertEqual(step["status"], "harvest")
        self.assertEqual(step["crop"], "irit")

        dead = decode_farming_patch_raw(170)
        clear = plan_farm_next({"patches": [{"slot": 0, **dead}]})
        self.assertEqual(clear["status"], "clear")

        diseased = decode_farming_patch_raw(200)
        cure = plan_farm_next({"patches": [{"slot": 3, **diseased}]})
        self.assertEqual(cure["status"], "cure")


class PersistenceFailClosedTests(unittest.TestCase):
    def test_corrupt_ge_ledger_is_not_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ge-limits.json"
            original = "{not-json"
            path.write_text(original, encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                GeBuyLimitTracker(path)
            self.assertIn("corrupt", str(ctx.exception).lower())
            self.assertEqual(path.read_text(encoding="utf-8"), original)

            fresh_path = Path(tmp) / "later.json"
            tracker = GeBuyLimitTracker(fresh_path)
            fresh_path.write_text(original, encoding="utf-8")
            with self.assertRaises(ValueError) as later:
                tracker.record_purchase("shark", 3, now_s=1_700_000_000.0)
            self.assertIn("corrupt", str(later.exception).lower())
            self.assertEqual(fresh_path.read_text(encoding="utf-8"), original)

    def test_nonfinite_ge_rows_stay_out_of_the_buy_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ge-limits.json"
            now = 1_700_000_000.0
            path.write_text(
                json.dumps({"shark": [[now, "Infinity"], [now, 4]], "nature rune": [[now, 10]]}),
                encoding="utf-8",
            )
            tracker = GeBuyLimitTracker(path)
            self.assertEqual(tracker.bought_in_window("shark", now_s=now + 1), 4)
            self.assertEqual(tracker.bought_in_window("nature rune", now_s=now + 1), 10)
            tracker.record_purchase("shark", 1, now_s=now + 2)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["shark"], [[now, 4.0], [now + 2, 1.0]])
            self.assertEqual(saved["nature rune"], [[now, 10.0]])

    def test_corrupt_dialogue_cache_is_not_replaced_and_nan_stats_stay_finite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "dialogue-cache.json"
            original = "{broken"
            broken.write_text(original, encoding="utf-8")
            cache = DialogueCache(broken)
            with self.assertRaises(ValueError) as ctx:
                cache.record("Morgan", "vamp", continue_count=1)
            self.assertIn("corrupt", str(ctx.exception).lower())
            self.assertEqual(broken.read_text(encoding="utf-8"), original)

            numeric = Path(tmp) / "numeric.json"
            numeric.write_text(
                json.dumps(
                    {
                        "schema": "osrs-terminal.dialogue-cache.v1",
                        "entries": {
                            "morgan::vamp": {
                                "runs": 2,
                                "avg_continues": "NaN",
                                "avg_duration_s": "Infinity",
                                "options_seen": ["Yes."],
                            },
                            "broken::runs": {"runs": -1, "avg_continues": 3, "options_seen": []},
                        },
                    }
                ),
                encoding="utf-8",
            )
            numeric_cache = DialogueCache(numeric)
            predicted = numeric_cache.predict("Morgan", "vamp")
            self.assertTrue(predicted["known"])
            self.assertEqual(predicted["expected_continues"], 0)
            self.assertEqual(predicted["runs"], 2)
            recorded = numeric_cache.record("broken", "runs", continue_count=4, duration_s=1.0)
            self.assertEqual(recorded["runs"], 1)
            self.assertEqual(recorded["avg_continues"], 4.0)
            saved = json.loads(numeric.read_text(encoding="utf-8"))
            self.assertEqual(saved["entries"]["morgan::vamp"]["runs"], 2)


class FramingAndBoundsTests(unittest.TestCase):
    def test_websocket_frame_rejects_unbounded_lengths_before_reading_payload(self) -> None:
        payload = b"x" * 200
        sock = _BufferSocket(encode_ws_frame(payload, opcode=0x1, masked=False))
        self.assertEqual(recv_ws_frame(sock), (0x1, payload))

        huge = _BufferSocket(bytes([0x81, 127]) + struct.pack("!Q", 1024 * 1024 + 1) + b"payload-should-stay")
        with self.assertRaisesRegex(ConnectionError, "exceeds"):
            recv_ws_frame(huge)
        self.assertEqual(huge.bytes_read, 10)
        self.assertTrue(huge._data.startswith(b"payload-should-stay"))

        reserved = _BufferSocket(bytes([0x81, 127]) + struct.pack("!Q", 1 << 63))
        with self.assertRaisesRegex(ConnectionError, "reserved high bit"):
            recv_ws_frame(reserved)
        self.assertEqual(reserved.bytes_read, 10)

        control = _BufferSocket(bytes([0x89, 126]) + struct.pack("!H", 200))
        with self.assertRaisesRegex(ConnectionError, "control"):
            recv_ws_frame(control)

    def test_trace_loader_rejects_unbounded_lines_and_documents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pretty = Path(tmp) / "pretty.json"
            pretty.write_text(json.dumps({"frames": [{"tick": 1}, {"tick": 2}]}, indent=2), encoding="utf-8")
            self.assertEqual([frame["tick"] for frame in load_trace_frames(pretty)], [1, 2])

            line = Path(tmp) / "huge.jsonl"
            line.write_bytes(b"{" + b"x" * (_ONE_MIB + 2))
            with self.assertRaisesRegex(ValueError, "exceeds"):
                load_trace_frames(line)

            document = Path(tmp) / "huge-doc.json"
            document.write_text("{\n" + ("x" * (_ONE_MIB + 2)), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exceeds"):
                load_trace_frames(document)

    def test_rpc_body_and_sse_line_are_capped_and_nonfinite_snapshot_fields_fail_closed(self) -> None:
        body = b'{"ok":true,"pad":"' + (b"a" * _ONE_MIB) + b'"}'

        class _Resp:
            def __init__(self) -> None:
                self.status = 200
                self.amts: list[int] = []

            def read(self, amt: int = -1) -> bytes:
                self.amts.append(amt)
                if amt is None or amt < 0:
                    return body
                return body[:amt]

            def readline(self, amt: int = -1) -> bytes:
                self.amts.append(amt)
                return b""

        class _Conn:
            def __init__(self, *args: object, **kwargs: object) -> None:
                self.resp = _Resp()
                self.closed = False

            def request(self, *args: object, **kwargs: object) -> None:
                return None

            def getresponse(self) -> _Resp:
                return self.resp

            def close(self) -> None:
                self.closed = True

        holder: dict[str, _Conn] = {}

        def _build(*args: object, **kwargs: object) -> _Conn:
            conn = _Conn(*args, **kwargs)
            holder["conn"] = conn
            return conn

        client = RuneLiteRpcClient(rpc_url="http://127.0.0.1:37800")
        with mock.patch("osrs_terminal.rpc_client.http.client.HTTPConnection", side_effect=_build):
            with self.assertRaisesRegex(ConnectionError, "exceeds"):
                client.health()
        self.assertEqual(holder["conn"].resp.amts, [_ONE_MIB + 1])
        self.assertTrue(holder["conn"].closed)

        with mock.patch("osrs_terminal.rpc_client.http.client.HTTPConnection", side_effect=_build):
            self.assertEqual(list(client.iter_events(max_events=1)), [])
        self.assertEqual(holder["conn"].resp.amts, [_ONE_MIB + 1])

        snap = rpc_snapshot_to_world(
            {
                "player": {
                    "tile": [3200, 3200, 0],
                    "hp": 10,
                    "max_hp": 10,
                    "run_energy": float("nan"),
                    "dest_remaining": float("inf"),
                }
            }
        )
        self.assertEqual(snap.player["x"], 3200)
        self.assertEqual(snap.player["run_energy"], 0)
        self.assertEqual(snap.player["hp"], 10)
        self.assertIsNone(snap.player["dest_remaining"])
        with self.assertRaisesRegex(ValueError, "non-finite"):
            rpc_snapshot_to_world({"player": {"tile": [float("nan"), 3200, 0], "run_energy": 50}})


class QuestVarpCollisionTests(unittest.TestCase):
    def test_colliding_quest_varps_read_their_own_ids(self) -> None:
        self.assertEqual(QUEST_REGISTRY["The Grand Tree"]["varp_id"], 150)
        self.assertEqual(QUEST_REGISTRY["Tree Gnome Village"]["varp_id"], 111)
        self.assertEqual(QUEST_REGISTRY["Vampire Slayer"]["varp_id"], 178)
        self.assertEqual(QUEST_REGISTRY["Waterfall Quest"]["varp_id"], 65)
        self.assertEqual(QUEST_REGISTRY["Priest in Peril"]["varp_id"], 302)
        self.assertEqual(QUEST_REGISTRY["Fight Arena"]["varp_id"], 17)

        priest = resolve_quest_guide("priest in peril", live_state={"varbits": {"107": 1, "302": 0}})
        self.assertEqual(priest["stage_var"], {"kind": "varp", "id": 302})
        self.assertEqual(priest["stage_value"], 0)
        self.assertNotEqual(priest["quest_state"], "FINISHED")
        self.assertIn("King Roald", priest["current_step"])

        arena = resolve_quest_guide("fight arena", live_state={"varbits": {"29": 6, "17": 1}})
        self.assertEqual(arena["stage_var"]["id"], 17)
        self.assertEqual(arena["stage_value"], 1)
        self.assertNotEqual(arena["quest_state"], "FINISHED")
        self.assertIn("arena fights", arena["current_step"])

        tree = resolve_quest_guide("grand tree", live_state={"varbits": {"111": 4, "150": 1}})
        self.assertEqual(tree["stage_var"]["id"], 150)
        self.assertEqual(tree["stage_value"], 1)
        self.assertNotEqual(tree["quest_state"], "FINISHED")

        vampire = resolve_quest_guide("vamp slayer", live_state={"varbits": {"65": 4, "178": 1}})
        self.assertEqual(vampire["stage_var"]["id"], 178)
        self.assertEqual(vampire["stage_value"], 1)
        self.assertNotEqual(vampire["quest_state"], "FINISHED")


if __name__ == "__main__":
    unittest.main()
