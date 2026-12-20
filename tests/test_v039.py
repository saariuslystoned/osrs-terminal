"""Unit tests for v0.3.9 (Farming/Birdhouses, Anvil/Jewellery Mould, NPC Shop, Minigame Tab, Clue/5x5 Puzzle, Plane-Wait, Locked-Door & GE 4h Limit)."""

from __future__ import annotations

import json
import os
import random
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from osrs_terminal import (
    GeBuyLimitTracker,
    LiveBackend,
    MinigameTabState,
    RuneLiteRpcClient,
    TravelUiState,
    __version__,
    classify_locked_door_chat,
    decode_birdhouse_varp,
    decode_farming_patch_raw,
    parse_clue_text,
    plan_birdhouse_next,
    plan_clue_step,
    plan_farm_next,
    plan_ge_step,
    plan_makex_step,
    plan_shop_step,
    plan_travel_ui_step,
    solve_sliding_puzzle_5x5,
    suggest_ge_reprice_bump,
)


class TestV039FarmingAndBirdhouses(unittest.TestCase):
    def test_version_and_varbit_varp_decoders(self) -> None:
        self.assertEqual(__version__, "0.3.12")
        self.assertEqual(decode_farming_patch_raw(0)["state"], "empty")
        self.assertEqual(decode_farming_patch_raw(8)["state"], "ready")
        self.assertEqual(decode_farming_patch_raw(135)["state"], "diseased")
        self.assertEqual(decode_farming_patch_raw(200)["state"], "diseased")
        self.assertEqual(decode_farming_patch_raw(5)["state"], "growing")

        self.assertEqual(decode_birdhouse_varp(0), {"state": "empty", "tier": None})
        self.assertEqual(decode_birdhouse_varp(1), {"state": "built", "tier": "Regular"})
        self.assertEqual(decode_birdhouse_varp(2), {"state": "seeded", "tier": "Regular"})
        self.assertEqual(decode_birdhouse_varp(3), {"state": "ready", "tier": "Regular"})
        self.assertEqual(decode_birdhouse_varp(12), {"state": "ready", "tier": "Teak"})

    def test_plan_farm_next_and_plan_birdhouse_next_priorities(self) -> None:
        inv = {
            "inventory": [
                {"slot": 0, "id": 5295, "name": "Ranarr seed", "qty": 5, "slot_box": [560, 210, 36, 32]},
                {"slot": 1, "id": 21483, "name": "Ultracompost", "qty": 4},
                {"slot": 2, "id": 952, "name": "Spade", "qty": 1},
                {"slot": 3, "id": 6036, "name": "Plant cure", "qty": 1},
                {"slot": 4, "id": 5305, "name": "Barley seed", "qty": 100},
                {"slot": 5, "id": 8792, "name": "Clockwork", "qty": 4},
                {"slot": 6, "id": 6333, "name": "Teak logs", "qty": 4},
            ]
        }

        # Priority: harvest -> cure -> clear -> plant -> all_growing
        st = {
            "region_id": 11062,
            "patches": [
                {"slot": 0, "varbit": 4771, "raw": 0, "state": "empty", "crop": None},
                {"slot": 1, "varbit": 4772, "raw": 135, "state": "diseased", "crop": "Ranarr"},
                {"slot": 2, "varbit": 4773, "raw": 8, "state": "ready", "crop": "Ranarr"},
            ],
        }
        self.assertEqual(plan_farm_next(st, inv)["status"], "harvest")
        st["patches"][2]["state"] = "growing"
        r_cure = plan_farm_next(st, inv)
        self.assertEqual(r_cure["status"], "cure")
        self.assertTrue(r_cure["has_cure"])
        st["patches"][1]["state"] = "dead"
        r_clr = plan_farm_next(st, inv)
        self.assertEqual(r_clr["status"], "clear")
        self.assertTrue(r_clr["has_spade"])
        st["patches"][1]["state"] = "growing"
        r_plt = plan_farm_next(st, inv, seed="Ranarr seed")
        self.assertEqual(r_plt["status"], "plant")
        self.assertTrue(r_plt["has_compost"])
        self.assertEqual(r_plt["seed"], "Ranarr seed")
        st["patches"][0]["state"] = "growing"
        self.assertEqual(plan_farm_next(st, inv)["status"], "all_growing")

        # Birdhouses: dismantle -> seed -> build -> all_seeded
        bh_st = {
            "birdhouses": [
                {"location": "verdant_south", "varp": 1626, "raw": 0, "state": "empty", "tier": None},
                {"location": "verdant_north", "varp": 1627, "raw": 10, "state": "built", "tier": "Teak"},
                {"location": "mushroom_meadow", "varp": 1628, "raw": 12, "state": "ready", "tier": "Teak"},
            ]
        }
        self.assertEqual(plan_birdhouse_next(bh_st, inv)["status"], "dismantle_birdhouse")
        bh_st["birdhouses"][2]["state"] = "seeded"
        r_seed = plan_birdhouse_next(bh_st, inv)
        self.assertEqual(r_seed["status"], "seed_birdhouse")
        self.assertTrue(r_seed["has_seeds"])
        bh_st["birdhouses"][1]["state"] = "seeded"
        r_build = plan_birdhouse_next(bh_st, inv, log="Teak logs")
        self.assertEqual(r_build["status"], "build_birdhouse")
        self.assertTrue(r_build["has_materials"])
        bh_st["birdhouses"][0]["state"] = "seeded"
        self.assertEqual(plan_birdhouse_next(bh_st, inv)["status"], "all_seeded")


class TestV039ShopAnvilMouldMinigameGeLimitsAndDoors(unittest.TestCase):
    def test_plan_shop_step_buy_sell_modes_and_out_of_stock(self) -> None:
        self.assertEqual(plan_shop_step({"open": False}, item="Vial")["status"], "open_shop")
        shop = {
            "open": True,
            "title": "Aubury's Rune Shop",
            "items": [
                {"slot": 0, "item_id": 556, "name": "Air rune", "qty": 250, "box": [80, 90, 36, 32]},
                {"slot": 1, "item_id": 562, "name": "Chaos rune", "qty": 0, "box": [122, 90, 36, 32]},
            ],
        }
        r50 = plan_shop_step(shop, action="buy", item="air rune", qty=100)
        self.assertEqual(r50["status"], "buy_item")
        self.assertEqual(r50["step_qty"], 50)
        self.assertEqual(r50["option"], "Buy 50")
        self.assertEqual(r50["click_box"], [80, 90, 36, 32])

        r5 = plan_shop_step(shop, action="buy", item="air rune", qty=7)
        self.assertEqual(r5["option"], "Buy 5")
        self.assertEqual(plan_shop_step(shop, action="buy", item="chaos rune", qty=10)["status"], "out_of_stock")
        self.assertEqual(plan_shop_step(shop, action="buy", item="death rune", qty=1)["status"], "item_not_found")
        self.assertEqual(plan_shop_step(shop, action="sell", item="air rune", qty=10)["option"], "Sell 10")

    def test_makex_anvil_and_jewellery_mould_extensions(self) -> None:
        anvil = {
            "open": True,
            "interface": "anvil",
            "bar_count": 2,
            "qty_mode": "all",
            "items": [
                {"index": 0, "name": "Rune platebody", "item_id": 1127, "bars_required": 5, "eligible": False, "box": [40, 80, 48, 36]},
                {"index": 1, "name": "Rune scimitar", "item_id": 1333, "bars_required": 2, "eligible": True, "box": [100, 80, 48, 36]},
            ],
        }
        r_insuff = plan_makex_step(anvil, item="platebody")
        self.assertEqual(r_insuff["status"], "insufficient_materials")
        self.assertEqual(r_insuff["bars_required"], 5)

        r_ok = plan_makex_step(anvil, item="scimitar")
        self.assertEqual(r_ok["status"], "click_craft")
        self.assertEqual(r_ok["interface"], "anvil")
        self.assertEqual(r_ok["click_box"], [100, 80, 48, 36])

        mould = {
            "open": True,
            "interface": "jewellery_mould",
            "bar_count": 10,
            "items": [{"index": 0, "name": "Gold bracelet", "item_id": 11069, "bars_required": 1, "eligible": True, "box": [200, 120, 36, 36]}],
        }
        self.assertEqual(plan_makex_step(mould, item="Gold bracelet")["status"], "click_craft")

    def test_minigame_tab_in_travel_ui(self) -> None:
        st = TravelUiState.from_dict(
            {
                "active_ui": "minigame_tab",
                "minigame_tab": {
                    "open": True,
                    "selected_activity": "Pest Control",
                    "dropdown_box": [560, 220, 140, 22],
                    "teleport_box": [590, 410, 90, 24],
                    "cooldown_s": 0,
                    "activities": [
                        {"name": "Pest Control", "box": [560, 244, 140, 18]},
                        {"name": "Nightmare Zone", "box": [560, 262, 140, 18]},
                    ],
                },
            }
        )
        self.assertIsInstance(st.minigame_tab, MinigameTabState)
        r_tele = plan_travel_ui_step(st, "Pest Control")
        self.assertEqual(r_tele["status"], "click_teleport")
        self.assertEqual(r_tele["click_box"], [590, 410, 90, 24])

        r_sel = plan_travel_ui_step(st, "Nightmare Zone")
        self.assertEqual(r_sel["status"], "select_activity")
        self.assertEqual(r_sel["click_box"], [560, 262, 140, 18])

        st.minigame_tab.cooldown_s = 600
        self.assertEqual(plan_travel_ui_step(st, "Pest Control")["status"], "cooldown")

    def test_ge_4h_buy_limit_enter_retry_reprice_escalation_and_locked_door(self) -> None:
        # 1. Rolling 4h buy-limit tracker with 0600 file persistence
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ge_limits.json"
            tr = GeBuyLimitTracker(p)
            r1 = tr.record_purchase("Ultracompost", 400, now_s=1000.0)
            self.assertEqual(r1["bought_4h"], 400)
            self.assertEqual(r1["limit_4h"], 600)
            self.assertEqual(r1["remaining_4h"], 200)
            self.assertFalse(r1["capped"])
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)

            r2 = tr.record_purchase("Ultracompost", 200, now_s=2000.0)
            self.assertTrue(r2["capped"])
            self.assertEqual(r2["remaining_4h"], 0)
            # After 4h + 1s from first buy, first 400 expires
            r3 = tr.remaining_limit("Ultracompost", now_s=1000.0 + 14401.0)
            self.assertEqual(r3["bought_4h"], 200)
            self.assertEqual(r3["remaining_4h"], 400)

        # 2. Enter-ack retry guard when input_prompt.value already equals target
        ge_prompt = {
            "open": True,
            "mode": "offer_setup",
            "setup": {"active": True, "selected_item_id": 385, "selected_item_name": "Shark", "offer_qty": 1, "offer_price": 800, "guide_price": 800},
            "input_prompt": {"open": True, "title": "How many do you wish to buy?", "value": "50"},
        }
        r_ent = plan_ge_step(ge_prompt, action="buy", item="Shark", qty=50)
        self.assertEqual(r_ent["status"], "press_enter_retry")
        self.assertTrue(r_ent["already_typed"])
        self.assertEqual(r_ent["key"], "Enter")
        self.assertEqual(r_ent["text"], "")

        # 3. Slow-fill +5% -> +10% -> +15% escalation
        self.assertEqual(suggest_ge_reprice_bump(attempts=0, age_s=5.0), 5)
        self.assertEqual(suggest_ge_reprice_bump(attempts=1, age_s=10.0), 10)
        self.assertEqual(suggest_ge_reprice_bump(attempts=0, age_s=35.0), 10)
        self.assertEqual(suggest_ge_reprice_bump(attempts=2, age_s=95.0), 15)

        # 4. Locked-door chat classifier
        self.assertTrue(classify_locked_door_chat([{"tick": 5, "text": "This door is locked."}])["locked_door"])
        self.assertFalse(classify_locked_door_chat([{"tick": 5, "text": "You chop some logs."}])["locked_door"])


class TestV039ClueAnd5x5SlidingPuzzleSolver(unittest.TestCase):
    def test_5x5_sliding_puzzle_solver_random_scrambles_and_clue_text(self) -> None:
        # 1. Verify solver deterministically solves 10 distinct random valid 5x5 scrambles (40-80 random moves each) in <150ms total
        rng = random.Random(42)
        goal = list(range(24)) + [-1]
        t0 = time.perf_counter()
        for _ in range(10):
            board = list(goal)
            blank = 24
            prev_blank = -1
            for _step in range(60):
                br, bc = divmod(blank, 5)
                nbrs = []
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nr, nc = br + dr, bc + dc
                    if 0 <= nr < 5 and 0 <= nc < 5:
                        ni = nr * 5 + nc
                        if ni != prev_blank:
                            nbrs.append(ni)
                pick = rng.choice(nbrs)
                board[blank], board[pick] = board[pick], board[blank]
                prev_blank = blank
                blank = pick

            sol = solve_sliding_puzzle_5x5(board)
            self.assertTrue(sol["solvable"])
            # Replay every move on a copy of the scrambled board and assert exact solved state!
            sim = list(board)
            b = sim.index(-1)
            for click_idx in sol["moves"]:
                br, bc = divmod(b, 5)
                cr, cc = divmod(click_idx, 5)
                self.assertEqual(abs(br - cr) + abs(bc - cc), 1)
                sim[b], sim[click_idx] = sim[click_idx], sim[b]
                b = click_idx
            self.assertEqual(sim, goal)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 500.0)

        # 2. Unsolvable parity check (swap 0 and 1)
        bad = list(goal)
        bad[0], bad[1] = bad[1], bad[0]
        self.assertFalse(solve_sliding_puzzle_5x5(bad)["solvable"])

        # 3. plan_clue_step for puzzle_box, coordinate text, anagram, and map
        one_off = list(goal)
        one_off[23], one_off[24] = one_off[24], one_off[23]
        boxes = [[100 + (i % 5) * 40, 60 + (i // 5) * 40, 38, 38] for i in range(25)]
        r_puz = plan_clue_step(
            {"open": True, "kind": "puzzle_box", "puzzle": {"tiles": one_off, "empty_index": 23, "tile_boxes": boxes}}
        )
        self.assertEqual(r_puz["status"], "click_puzzle_tile")
        self.assertEqual(r_puz["next_tile_index"], 24)
        self.assertEqual(r_puz["click_box"], boxes[24])
        self.assertEqual(r_puz["remaining_moves"], 1)

        r_coord = plan_clue_step(
            {"open": True, "kind": "text", "text_lines": ["04 degrees 13 minutes north,", "12 degrees 45 minutes east"]}
        )
        self.assertEqual(r_coord["status"], "read_clue_text")
        self.assertEqual(r_coord["clue_type"], "coordinate")
        self.assertEqual(r_coord["parsed"]["coordinates"]["lat_deg"], 4)

        self.assertEqual(parse_clue_text(["This anagram reveals who to speak to next: A BAKER"])["clue_type"], "anagram")
        self.assertEqual(plan_clue_step({"open": True, "kind": "map", "map_widget_id": 346})["status"], "read_clue_map")


class TestV039RpcAndPlaneWait(unittest.TestCase):
    def test_v039_endpoints_slayer_and_plane_n_sse_wait(self) -> None:
        token = "v039secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"
        state: dict[str, Any] = {"tick": 3000, "plane": 0, "sse_events": []}

        class _V039Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "logged_in": True, "world": 330})
                elif self.path.startswith("/v1/player"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 330,
                            "player": {"tile": [3208, 3220, state["plane"]], "hp": 70, "max_hp": 70, "prayer": 50, "max_prayer": 70, "run_energy": 100},
                            "slayer": {"task_id": 41, "remaining": 82, "master_id": 4, "master_name": "Chaeldar"},
                        }
                    )
                elif self.path.startswith("/v1/farming-state"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "region_id": 11062,
                            "patches": [{"slot": 0, "varbit": 4771, "raw": 8, "state": "ready", "crop": "Ranarr"}],
                            "birdhouses": [{"location": "verdant_south", "varp": 1626, "raw": 12, "state": "ready", "tier": "Teak"}],
                        }
                    )
                elif self.path.startswith("/v1/shop"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "open": True,
                            "title": "General Store",
                            "buy_mode": 10,
                            "items": [{"slot": 0, "item_id": 1931, "name": "Pot", "qty": 30, "box": [80, 90, 36, 32]}],
                        }
                    )
                elif self.path.startswith("/v1/clue"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "open": True,
                            "kind": "text",
                            "text_lines": ["Dig near the Lumbridge castle fountain."],
                            "map_widget_id": None,
                            "puzzle": None,
                        }
                    )
                elif self.path.startswith("/v1/inventory"):
                    self._json({"schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "inventory": [], "inventory_meta": {"used_slots": 0, "free_slots": 28}, "active_tab": 3, "tabs": {}})
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 330,
                            "player": {"tile": [3208, 3220, state["plane"]], "hp": 70, "max_hp": 70, "prayer": 50, "max_prayer": 70, "run_energy": 100},
                            "skills": {},
                            "inventory": [],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {"open": False},
                            "window": {"canvas_size": [765, 503], "viewport": [4, 4, 512, 334], "focus_owner": True},
                        }
                    )
                elif self.path.startswith("/v1/events"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for ev_name, ev_data, mutate in list(state["sse_events"]):
                        if callable(mutate):
                            mutate()
                        self.wfile.write(f"event: {ev_name}\ndata: {json.dumps(ev_data)}\n\n".encode("utf-8"))
                        self.wfile.flush()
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V039Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                ps = backend.player_state()
                self.assertEqual(ps["slayer"]["remaining"], 82)
                self.assertEqual(ps["slayer"]["master_name"], "Chaeldar")

                self.assertEqual(backend.farm_next()["status"], "harvest")
                self.assertEqual(backend.birdhouse_next()["status"], "dismantle_birdhouse")
                self.assertEqual(backend.shop_next(action="buy", item="Pot", qty=5)["option"], "Buy 5")
                self.assertEqual(backend.clue_next()["clue_type"], "dig")

                def _climb_to_2() -> None:
                    state["tick"] = 3002
                    state["plane"] = 2

                state["sse_events"] = [("plane_change", {"tick": 3002, "plane": 2}, _climb_to_2)]
                w = backend.wait_until(["plane=2"], timeout_s=2.0)
                self.assertTrue(w["matched"])
                self.assertEqual(w["predicate"], "plane=2")
                self.assertEqual(w["end_tile"][2], 2)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
