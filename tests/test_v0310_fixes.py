"""Regression & property tests for Sprint A #2 (osrs-terminal v0.3.10 correctness fixes)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from osrs_terminal import (
    GeBuyLimitTracker,
    LiveBackend,
    RuneLiteRpcClient,
    __version__,
    plan_bank_batch,
    plan_bank_step,
    plan_combat_step,
    plan_ge_batch,
    plan_ge_step,
    plan_loot_step,
)
from osrs_terminal.backend import _is_safe_fixed_minimap_point, _select_hop_waypoint


class SprintA2CorrectnessTests(unittest.TestCase):
    def test_version_is_0_3_10(self) -> None:
        self.assertEqual(__version__, "0.3.12")

    def test_fetch_rpc_snapshot_preserves_post_teleport_entities_across_ticks(self) -> None:
        token = "teleport-coherence-token"
        state = {"snap_calls": 0}

        class _TeleportHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != f"Bearer {token}":
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/snapshot"):
                    state["snap_calls"] += 1
                    # Call 1 is tick 100 at (100,100); call 2 (refresh after tick delta) is tick 101 at (200,200)
                    tick = 100 if state["snap_calls"] == 1 else 101
                    tile = [100, 100, 0] if state["snap_calls"] == 1 else [200, 200, 0]
                    payload = {
                        "schema": "osrs-terminal.rpc.v1",
                        "tick": tick,
                        "logged_in": True,
                        "world": 330,
                        "player": {"tile": tile, "hp": 50, "max_hp": 50},
                    }
                    self._json(payload)
                elif self.path.startswith("/v1/entities"):
                    # Player teleported to (200,200) at tick 101 before entities GET
                    payload = {
                        "schema": "osrs-terminal.rpc.v1",
                        "tick": 101,
                        "logged_in": True,
                        "npcs": [
                            {
                                "id": 4181,
                                "index": 10,
                                "name": "Almera",
                                "tile": [201, 200, 0],
                                "distance": 1,
                                "actions": ["Talk-to"],
                            }
                        ],
                        "objects": [],
                        "ground_items": [],
                    }
                    self._json(payload)
                else:
                    self.send_response(404)
                    self.end_headers()

            def _json(self, obj: dict[str, Any]) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _TeleportHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)
                snap = backend.snapshot(compact=True, entity_radius=16)
                self.assertEqual(snap.tick, 101)
                self.assertEqual((snap.player["x"], snap.player["y"]), (200, 200))
                self.assertEqual(len(snap.npcs), 1)
                self.assertEqual(snap.npcs[0]["name"], "Almera")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

    def test_bank_batch_refuses_mixed_live_bank_and_mock_inventory_lobsters(self) -> None:
        backend = LiveBackend(mode="auto", atlas_db="", wikisync=False)
        # Simulate live RPC bank open, followed by inventory_state() falling back to synthetic mock (which has 4 Lobsters)
        backend.bank_state = lambda name=None: {  # type: ignore[method-assign]
            "source": "rpc",
            "open": True,
            "withdraw_mode": "1",
            "withdraw_as_note": False,
            "controls": {"close_box": [480, 10, 20, 20]},
            "visible_items": [{"slot": 0, "id": 379, "name": "Lobster", "qty": 50, "box": [100, 100, 32, 32]}],
        }
        backend.inventory_state = lambda: {  # type: ignore[method-assign]
            "source": "mock",
            "inventory": [{"slot": i, "id": 379, "name": "Lobster", "qty": 1} for i in range(4)],
        }
        res = backend.bank_batch([{"item": "Lobster", "qty": 4}], deposit_first=False)
        self.assertEqual(res["batch_status"], "source_changed")
        self.assertEqual(res["status"], "unavailable")
        self.assertIsNone(res["step"])

        res_step = backend.bank_next(action="withdraw", item="Lobster", qty="4")
        self.assertEqual(res_step["status"], "unavailable")
        self.assertIsNone(res_step["click_box"])

    def test_ge_confirm_rejects_wrong_side_zero_qty_zero_price_and_missing_confirm_box(self) -> None:
        base_ge = {
            "open": True,
            "mode": "offer_setup",
            "slots": [{"slot": i, "state": "EMPTY"} for i in range(8)],
            "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
            "setup": {
                "active": True,
                "selected_item_id": 385,
                "selected_item_name": "Shark",
                "offer_type": "sell",
                "selected_slot": 0,
                "offer_qty": 0,
                "offer_price": 0,
                "guide_price": 750,
                "qty_input_box": [198, 195, 35, 35],
                "price_input_box": [369, 195, 35, 35],
                "confirm_box": [184, 268, 152, 40],
                "back_box": [35, 276, 30, 23],
                "controls": [],
            },
        }
        # 1. Wrong side ('sell' open while requesting 'buy') -> MUST click_back, NEVER confirm!
        r_side = plan_ge_step(base_ge, action="buy", item="385", qty=4, price=800)
        self.assertEqual(r_side["status"], "click_back")
        self.assertEqual(r_side["click_box"], [35, 276, 30, 23])

        # 2. Correct side ('buy'), offer_qty=0 -> MUST set_quantity, NEVER confirm!
        ge_zero_qty = json.loads(json.dumps(base_ge))
        ge_zero_qty["setup"]["offer_type"] = "buy"
        r_qty = plan_ge_step(ge_zero_qty, action="buy", item="385", qty=4, price=800)
        self.assertEqual(r_qty["status"], "set_quantity")
        self.assertEqual(r_qty["target_qty"], 4)

        # 3. Correct side + qty=4, offer_price=0 -> MUST set_price, NEVER confirm!
        ge_zero_price = json.loads(json.dumps(ge_zero_qty))
        ge_zero_price["setup"]["offer_qty"] = 4
        r_price = plan_ge_step(ge_zero_price, action="buy", item="385", qty=4, price=800)
        self.assertEqual(r_price["status"], "set_price")
        self.assertEqual(r_price["target_price"], 800)

        # 4. Missing confirm_box -> verified_draft MUST be False
        ge_no_confirm = json.loads(json.dumps(ge_zero_price))
        ge_no_confirm["setup"]["offer_price"] = 800
        ge_no_confirm["setup"]["confirm_box"] = None
        r_noconf = plan_ge_step(ge_no_confirm, action="buy", item="385", qty=4, price=800)
        self.assertFalse(r_noconf["verified_draft"])

        # 5. All invariants satisfied -> verified_draft=True!
        ge_ok = json.loads(json.dumps(ge_no_confirm))
        ge_ok["setup"]["confirm_box"] = [184, 268, 152, 40]
        r_ok = plan_ge_step(ge_ok, action="buy", item="385", qty=4, price=800)
        self.assertEqual(r_ok["status"], "confirm")
        self.assertTrue(r_ok["verified_draft"])

    def test_plan_ge_batch_full_8_slots_with_remaining_never_reports_complete(self) -> None:
        full_slots = [
            {"slot": i, "state": "BUYING", "item_name": f"Other item {i}", "qty_sold": 0, "total_qty": 10}
            for i in range(8)
        ]
        ge_state = {"open": True, "mode": "overview", "slots": full_slots, "setup": {}}
        res = plan_ge_batch(ge_state, [{"item": "Shark", "qty": 50}])
        self.assertNotEqual(res["batch_status"], "complete")
        self.assertEqual(res["batch_status"], "slots_full")
        self.assertTrue(res["blocked"])
        self.assertEqual(res["progress"]["remaining"], 1)

    def test_bank_withdraw_x_requires_matching_withdraw_x_value(self) -> None:
        bank_state = {
            "open": True,
            "withdraw_mode": "x",
            "withdraw_as_note": False,
            "withdraw_x_value": 3,
            "controls": {"qty_x_box": [320, 300, 28, 22]},
            "visible_items": [{"slot": 0, "id": 385, "name": "Shark", "qty": 100, "box": [100, 100, 32, 32]}],
        }
        # Asking for 7 when stored X=3 MUST NOT return withdraw_item!
        step = plan_bank_step(bank_state, {"inventory": []}, action="withdraw", item="Shark", qty="7")
        self.assertEqual(step["status"], "configure_x")
        self.assertEqual(step["desired_x"], 7)
        self.assertEqual(step["current_x"], 3)

        batch = plan_bank_batch(bank_state, {"inventory": []}, [{"item": "Shark", "qty": 7}], deposit_first=False)
        self.assertEqual(batch["step"]["status"], "configure_x")
        self.assertFalse(batch["already_set_x"])

        # Once input prompt opens, prompt types 7 + Enter
        bank_prompt = dict(bank_state, input_prompt={"open": True, "input_type": 7, "title": "Enter amount:", "value": ""})
        step_type = plan_bank_step(bank_prompt, {"inventory": []}, action="withdraw", item="Shark", qty="7")
        self.assertEqual(step_type["status"], "type_x_quantity")
        self.assertEqual(step_type["text"], "7")

        # Once stored X == 7, withdraw_item is permitted
        bank_ok = dict(bank_state, withdraw_x_value=7)
        step_ok = plan_bank_step(bank_ok, {"inventory": []}, action="withdraw", item="Shark", qty="7")
        self.assertEqual(step_ok["status"], "withdraw_item")

    def test_combat_and_loot_empty_entities_list_does_not_resurrect_stale_snapshot(self) -> None:
        snap = {
            "player": {"x": 3222, "y": 3218, "plane": 0, "hp": 50, "max_hp": 50, "prayer": 43, "interacting": None},
            "combat": {"in_combat": False},
            "ground_items": [{"id": 11849, "name": "Mark of grace", "qty": 1, "tile": [3223, 3218, 0], "canvas_point": [260, 180]}],
            "npcs": [{"id": 3028, "name": "Goblin", "tile": [3223, 3218, 0], "actions": ["Attack"], "in_viewport": True}],
        }
        # Present-but-empty entities buckets MUST yield no_loot / no_target (never resurrect snapshot items!)
        loot = plan_loot_step(snap, {"ground_items": []}, {"inventory": []})
        self.assertEqual(loot["status"], "no_loot")

        combat = plan_combat_step(snap, {"inventory": []}, {}, {"npcs": []}, target="Goblin")
        self.assertEqual(combat["status"], "no_target")

    def test_varbits_rejects_more_than_64_distinct_ids(self) -> None:
        client = RuneLiteRpcClient(rpc_url="http://127.0.0.1:37800", token="dummy")
        with self.assertRaises(ValueError):
            client.varbits(range(1, 66))
        with self.assertRaises(ValueError):
            client.varbits([-1, 5])

    def test_select_hop_waypoint_never_synthesizes_post_plane_walk(self) -> None:
        start = (100, 100, 0)
        waypoints = [start, (100, 100, 1), (110, 100, 1)]
        hop = _select_hop_waypoint(start=start, goal=(110, 100, 1), waypoints=waypoints, hop_tiles=14)
        self.assertEqual(hop, start)

    def test_ge_buy_limit_tracker_two_instances_preserve_both_purchases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "ge-limits.json"
            tracker_a = GeBuyLimitTracker(cache_path=cache_path)
            tracker_b = GeBuyLimitTracker(cache_path=cache_path)
            now = 1_700_000_000.0
            tracker_a.record_purchase("shark", 2, now_s=now)
            tracker_b.record_purchase("shark", 3, now_s=now + 5.0)
            fresh = GeBuyLimitTracker(cache_path=cache_path)
            self.assertEqual(fresh.bought_in_window("shark", now_s=now + 10.0), 5)
            self.assertEqual(tracker_a.bought_in_window("shark", now_s=now + 10.0), 5)


    def test_bank_search_already_open_returns_type_bank_search_and_never_toggles_off(self) -> None:
        base_bank = {
            "open": True,
            "withdraw_mode": "1",
            "withdraw_as_note": False,
            "withdraw_x_value": 5,
            "controls": {"search_box": [294, 294, 46, 36], "qty_x_box": [220, 302, 25, 22]},
            "visible_items": [{"slot": 0, "id": 7946, "name": "Monkfish", "qty": 200, "box": [73, 83, 36, 32]}],
        }
        # Closed prompt -> click search_box
        step_closed = plan_bank_step(
            dict(base_bank, input_prompt={"open": False, "input_type": 0, "title": "", "value": ""}),
            {"inventory": []},
            action="withdraw",
            item="Prayer potion(4)",
            qty="1",
        )
        self.assertEqual(step_closed["status"], "search_bank")
        self.assertEqual(step_closed["click_box"], [294, 294, 46, 36])

        # Open bank search prompt (input_type=11) -> type directly without re-clicking Search toggle
        step_open = plan_bank_step(
            dict(
                base_bank,
                input_prompt={
                    "open": True,
                    "input_type": 11,
                    "title": "Show items whose names contain the following text:",
                    "value": "",
                },
            ),
            {"inventory": []},
            action="withdraw",
            item="Prayer potion(4)",
            qty="1",
        )
        self.assertEqual(step_open["status"], "type_bank_search")
        self.assertEqual(step_open["text"], "Prayer potion(4)")
        self.assertIsNone(step_open["click_box"])

        # Open bank search prompt must NOT be misclassified as type_x_quantity when qty is custom X
        step_x_search = plan_bank_step(
            dict(
                base_bank,
                withdraw_mode="x",
                withdraw_x_value=7,
                input_prompt={
                    "open": True,
                    "input_type": 11,
                    "title": "Show items whose names contain the following text:",
                    "value": "",
                },
            ),
            {"inventory": []},
            action="withdraw",
            item="Prayer potion(4)",
            qty="7",
        )
        self.assertEqual(step_x_search["status"], "type_bank_search")
        self.assertEqual(step_x_search["text"], "Prayer potion(4)")

        # Enter-amount prompt (input_type=7) must NOT return type_bank_search
        step_amt = plan_bank_step(
            dict(
                base_bank,
                input_prompt={"open": True, "input_type": 7, "title": "Enter amount:", "value": ""},
            ),
            {"inventory": []},
            action="withdraw",
            item="Prayer potion(4)",
            qty="1",
        )
        self.assertEqual(step_amt["status"], "search_bank")

    def test_fixed_minimap_point_rejects_orb_rims_and_accepts_inner_disc(self) -> None:
        # Center and moderate western/cardinal hops stay safely inside minimap
        self.assertTrue(_is_safe_fixed_minimap_point([643, 83], [765, 503]))
        self.assertTrue(_is_safe_fixed_minimap_point([603, 83], [765, 503]))  # 10 tiles west
        self.assertTrue(_is_safe_fixed_minimap_point([590, 83], [765, 503]))  # 13 tiles west
        # West orb strip (HP/Prayer/Run orbs x <= 577), Spec orb, Compass, Wiki/Map corner -> rejected
        self.assertFalse(_is_safe_fixed_minimap_point([575, 88], [765, 503]))  # Prayer orb rim
        self.assertFalse(_is_safe_fixed_minimap_point([560, 58], [765, 503]))  # HP orb
        self.assertFalse(_is_safe_fixed_minimap_point([592, 140], [765, 503]))  # Spec orb
        self.assertFalse(_is_safe_fixed_minimap_point([578, 28], [765, 503]))  # Compass
        self.assertFalse(_is_safe_fixed_minimap_point([705, 132], [765, 503]))  # World Map / Wiki
        self.assertFalse(_is_safe_fixed_minimap_point([643, 155], [765, 503]))  # >64px outside south rim
        # Resizable canvas bypasses fixed-mode orb check
        self.assertTrue(_is_safe_fixed_minimap_point([575, 88], [1280, 720]))


if __name__ == "__main__":
    unittest.main()
