"""Unit tests for v0.3.7 Quest Travel UIs (Fairy Rings, Spirit Trees, Gliders, Charter Ships)."""

from __future__ import annotations

import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from osrs_terminal import (
    FAIRY_RING_CODES,
    FAIRY_RING_WHEELS,
    CharterState,
    FairyRingState,
    GliderState,
    LiveBackend,
    RuneLiteRpcClient,
    SpiritTreeState,
    TravelUiState,
    __version__,
    decode_fairy_ring_code,
    decode_fairy_ring_dial,
    plan_travel_ui_step,
)


class TestTravelUiModelsAndDecoders(unittest.TestCase):
    def test_version_and_fairy_ring_varbit_decoders(self) -> None:
        self.assertEqual(__version__, "0.3.12")
        # Exact OSRS varbit wheel mapping:
        # 3985 left: 0=A, 1=D, 2=C, 3=B
        # 3986 middle: 0=I, 1=L, 2=K, 3=J
        # 3987 right: 0=P, 1=S, 2=R, 3=Q
        self.assertEqual(FAIRY_RING_WHEELS["left"], ("A", "D", "C", "B"))
        self.assertEqual(FAIRY_RING_WHEELS["middle"], ("I", "L", "K", "J"))
        self.assertEqual(FAIRY_RING_WHEELS["right"], ("P", "S", "R", "Q"))

        self.assertEqual(decode_fairy_ring_code(0, 0, 0), "AIP")
        self.assertEqual(decode_fairy_ring_code(1, 2, 2), "DKR")
        self.assertEqual(decode_fairy_ring_code(2, 2, 1), "CKS")
        self.assertEqual(decode_fairy_ring_code(3, 3, 3), "BJQ")
        self.assertEqual(decode_fairy_ring_dial("left", 4), "A")
        self.assertEqual(FAIRY_RING_CODES["edgeville"], "DKR")

    def test_travel_ui_dataclass_roundtrip(self) -> None:
        raw = {
            "schema": "osrs-terminal.rpc.v1",
            "ts_ms": 123456789,
            "tick": 4200,
            "logged_in": True,
            "active_ui": "fairy_ring",
            "fairy_ring": {
                "open": True,
                "current_code": "DKR",
                "dials": {
                    "left": {"varbit": 3985, "raw": 1, "letter": "D", "cw_box": [10, 20, 30, 30], "ccw_box": [40, 20, 30, 30]},
                    "middle": {"varbit": 3986, "raw": 2, "letter": "K", "cw_box": [110, 20, 30, 30], "ccw_box": [140, 20, 30, 30]},
                    "right": {"varbit": 3987, "raw": 2, "letter": "R", "cw_box": [210, 20, 30, 30], "ccw_box": [240, 20, 30, 30]},
                },
                "confirm_box": [180, 260, 120, 32],
                "travel_log_open": True,
                "travel_log_entries": [{"code": "DKR", "label": "Edgeville", "favorite": True, "box": [560, 240, 150, 18]}],
            },
            "spirit_tree": {"open": False, "title": "", "options": []},
            "glider": {"open": False, "destinations": []},
            "charter": {"open": False, "destinations": []},
        }
        st = TravelUiState.from_dict(raw, source="rpc")
        self.assertEqual(st.active_ui, "fairy_ring")
        self.assertIsInstance(st.fairy_ring, FairyRingState)
        self.assertIsInstance(st.spirit_tree, SpiritTreeState)
        self.assertIsInstance(st.glider, GliderState)
        self.assertIsInstance(st.charter, CharterState)
        d = st.to_dict()
        self.assertEqual(d["fairy_ring"]["current_code"], "DKR")
        self.assertEqual(d["fairy_ring"]["confirm_box"], [180, 260, 120, 32])


class TestPlanTravelUiStep(unittest.TestCase):
    def _fairy_state(
        self,
        *,
        left_raw: int = 0,
        mid_raw: int = 0,
        right_raw: int = 0,
        log_entries: list[dict[str, Any]] | None = None,
    ) -> TravelUiState:
        code = decode_fairy_ring_code(left_raw, mid_raw, right_raw)
        return TravelUiState.from_dict(
            {
                "active_ui": "fairy_ring",
                "fairy_ring": {
                    "open": True,
                    "current_code": code,
                    "dials": {
                        "left": {"varbit": 3985, "raw": left_raw, "letter": code[0], "cw_box": [10, 100, 25, 25], "ccw_box": [40, 100, 25, 25]},
                        "middle": {"varbit": 3986, "raw": mid_raw, "letter": code[1], "cw_box": [110, 100, 25, 25], "ccw_box": [140, 100, 25, 25]},
                        "right": {"varbit": 3987, "raw": right_raw, "letter": code[2], "cw_box": [210, 100, 25, 25], "ccw_box": [240, 100, 25, 25]},
                    },
                    "confirm_box": [180, 260, 120, 32],
                    "travel_log_open": bool(log_entries),
                    "travel_log_entries": list(log_entries or []),
                },
            },
            source="rpc",
        )

    def test_closed_returns_not_open(self) -> None:
        r = plan_travel_ui_step(TravelUiState(), "DKR")
        self.assertEqual(r["status"], "not_open")
        self.assertEqual(r["active_ui"], "none")

    def test_fairy_ring_travel_log_shortcut_minimal_dials_and_confirm(self) -> None:
        # 1. Direct travel log hit (location name "edgeville" -> DKR) skips turning dials
        st_log = self._fairy_state(
            left_raw=0, mid_raw=0, right_raw=0,  # AIP
            log_entries=[{"code": "DKR", "label": "Edgeville", "favorite": True, "box": [560, 240, 150, 18]}],
        )
        r_log = plan_travel_ui_step(st_log, "edgeville")
        self.assertEqual(r_log["status"], "click_travel_log")
        self.assertEqual(r_log["code"], "DKR")
        self.assertEqual(r_log["click_box"], [560, 240, 150, 18])

        # 2. Without travel log entry: AIP (0,0,0) -> BJQ (3,3,3) MUST choose 1 CCW click per dial (not 3 CW clicks!)
        st_dials = self._fairy_state(left_raw=0, mid_raw=0, right_raw=0)
        r_ccw = plan_travel_ui_step(st_dials, "BJQ")
        self.assertEqual(r_ccw["status"], "turn_dial")
        self.assertEqual(r_ccw["code"], "BJQ")
        self.assertEqual(r_ccw["dial"], "left")
        self.assertEqual(r_ccw["direction"], "ccw")
        self.assertEqual(r_ccw["clicks"], 1)
        self.assertEqual(r_ccw["click_box"], [40, 100, 25, 25])
        self.assertEqual(r_ccw["total_clicks_remaining"], 3)
        self.assertEqual(len(r_ccw["dial_plan"]), 3)
        for d in r_ccw["dial_plan"]:
            self.assertEqual(d["direction"], "ccw")
            self.assertEqual(d["clicks"], 1)

        # 3. AIP (0,0,0) -> DKR (1,2,2): left=1 cw, middle=2 cw, right=2 cw (max 2 clicks each)
        r_dkr = plan_travel_ui_step(st_dials, "DKR")
        self.assertEqual(r_dkr["status"], "turn_dial")
        self.assertEqual(r_dkr["dial"], "left")
        self.assertEqual(r_dkr["direction"], "cw")
        self.assertEqual(r_dkr["clicks"], 1)
        self.assertEqual(r_dkr["click_box"], [10, 100, 25, 25])
        self.assertEqual(r_dkr["total_clicks_remaining"], 5)
        for d in r_dkr["dial_plan"]:
            self.assertLessEqual(d["clicks"], 2)

        # 4. Already dialled to DKR -> click_confirm directly (even when travel log entry exists!)
        st_ready = self._fairy_state(
            left_raw=1, mid_raw=2, right_raw=2,
            log_entries=[{"code": "DKR", "label": "Edgeville", "favorite": True, "box": [560, 240, 150, 18]}],
        )
        r_conf = plan_travel_ui_step(st_ready, "DKR")
        self.assertEqual(r_conf["status"], "click_confirm")
        self.assertEqual(r_conf["code"], "DKR")
        self.assertEqual(r_conf["click_box"], [180, 260, 120, 32])

        # 5. Invalid code
        self.assertEqual(plan_travel_ui_step(st_dials, "ZZZ")["status"], "invalid_target")

    def test_spirit_tree_glider_and_charter_planners(self) -> None:
        # 1. Spirit Tree (187): hotkey press_key, click_row fallback, locked, not_found
        st_tree = {
            "active_ui": "spirit_tree",
            "spirit_tree": {
                "open": True,
                "title": "Spirit Tree Locations",
                "options": [
                    {"hotkey": "1", "label": "Tree Gnome Village", "enabled": True, "box": [60, 90, 200, 18]},
                    {"hotkey": "2", "label": "Grand Exchange", "enabled": True, "box": [60, 110, 200, 18]},
                    {"hotkey": "", "label": "Farming Guild", "enabled": True, "box": [60, 130, 200, 18]},
                    {"hotkey": "5", "label": "Prifddinas", "enabled": False, "box": [60, 150, 200, 18]},
                ],
            },
        }
        r_key = plan_travel_ui_step(st_tree, "grand exchange")
        self.assertEqual(r_key["status"], "press_key")
        self.assertEqual(r_key["key"], "2")
        self.assertEqual(r_key["click_box"], [60, 110, 200, 18])

        r_hk = plan_travel_ui_step(st_tree, "1")
        self.assertEqual(r_hk["status"], "press_key")
        self.assertEqual(r_hk["label"], "Tree Gnome Village")

        r_row = plan_travel_ui_step(st_tree, "farming guild")
        self.assertEqual(r_row["status"], "click_row")
        self.assertEqual(r_row["click_box"], [60, 130, 200, 18])

        self.assertEqual(plan_travel_ui_step(st_tree, "prifddinas")["status"], "locked")
        self.assertEqual(plan_travel_ui_step(st_tree, "nowhere")["status"], "not_found")

        # 2. Gnome Glider (138): match by name or location
        st_glider = {
            "active_ui": "glider",
            "glider": {
                "open": True,
                "destinations": [
                    {"name": "Ta Quir Priw", "location": "Grand Tree", "code": "Gnome", "box": [120, 80, 48, 36]},
                    {"name": "Kar-Hewo", "location": "Al Kharid", "code": "Desert", "box": [340, 220, 48, 36]},
                ],
            },
        }
        r_gl = plan_travel_ui_step(st_glider, "al kharid")
        self.assertEqual(r_gl["status"], "click_destination")
        self.assertEqual(r_gl["name"], "Kar-Hewo")
        self.assertEqual(r_gl["click_box"], [340, 220, 48, 36])
        self.assertEqual(plan_travel_ui_step(st_glider, "mars")["status"], "not_found")

        # 3. Charter Ship (72): fare_gp check, enabled check, click_destination
        st_charter = {
            "active_ui": "charter",
            "charter": {
                "open": True,
                "destinations": [
                    {"name": "Brimhaven", "fare_gp": 1600, "enabled": True, "box": [200, 180, 70, 22]},
                    {"name": "Port Tyras", "fare_gp": 3200, "enabled": False, "box": [100, 140, 70, 22]},
                ],
            },
        }
        r_poor = plan_travel_ui_step(st_charter, "brimhaven", inventory_coins=500)
        self.assertEqual(r_poor["status"], "insufficient_coins")
        self.assertEqual(r_poor["deficit_gp"], 1100)

        r_ok = plan_travel_ui_step(st_charter, "brimhaven", inventory_coins=5000)
        self.assertEqual(r_ok["status"], "click_destination")
        self.assertEqual(r_ok["fare_gp"], 1600)
        self.assertEqual(r_ok["click_box"], [200, 180, 70, 22])

        self.assertEqual(plan_travel_ui_step(st_charter, "tyras", inventory_coins=5000)["status"], "locked")


class TestTravelUiRpcAndBackend(unittest.TestCase):
    def test_v1_travel_ui_rpc_client_and_live_backend(self) -> None:
        token = "v037secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"
        state: dict[str, Any] = {"coins": 2000, "active_ui": "charter"}

        class _V037Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": 2500, "logged_in": True, "world": 330})
                elif self.path.startswith("/v1/travel-ui"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": 2500,
                            "logged_in": True,
                            "active_ui": state["active_ui"],
                            "fairy_ring": {
                                "open": state["active_ui"] == "fairy_ring",
                                "current_code": "AIP",
                                "dials": {
                                    "left": {"varbit": 3985, "raw": 0, "letter": "A", "cw_box": [10, 100, 25, 25], "ccw_box": [40, 100, 25, 25]},
                                    "middle": {"varbit": 3986, "raw": 0, "letter": "I", "cw_box": [110, 100, 25, 25], "ccw_box": [140, 100, 25, 25]},
                                    "right": {"varbit": 3987, "raw": 0, "letter": "P", "cw_box": [210, 100, 25, 25], "ccw_box": [240, 100, 25, 25]},
                                },
                                "confirm_box": [180, 260, 120, 32],
                                "travel_log_open": False,
                                "travel_log_entries": [],
                            },
                            "spirit_tree": {"open": False, "title": "", "options": []},
                            "glider": {"open": False, "destinations": []},
                            "charter": {
                                "open": state["active_ui"] == "charter",
                                "destinations": [{"name": "Brimhaven", "fare_gp": 1600, "enabled": True, "box": [200, 180, 70, 22]}],
                            },
                        }
                    )
                elif self.path.startswith("/v1/inventory"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": 2500,
                            "inventory": [{"slot": 0, "id": 995, "name": "Coins", "qty": state["coins"]}],
                            "inventory_meta": {"used_slots": 1, "free_slots": 27, "is_full": False, "is_empty": False},
                            "active_tab": 3,
                            "tabs": {},
                        }
                    )
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": 2500,
                            "logged_in": True,
                            "world": 330,
                            "player": {"tile": [3040, 3192, 0], "hp": 70, "max_hp": 70, "prayer": 50, "max_prayer": 70, "run_energy": 100},
                            "skills": {},
                            "inventory": [{"slot": 0, "id": 995, "name": "Coins", "qty": state["coins"]}],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {"open": False},
                            "window": {"canvas_size": [765, 503], "viewport": [4, 4, 512, 334], "focus_owner": True},
                        }
                    )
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V037Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                tu = backend.travel_ui()
                self.assertEqual(tu["source"], "rpc")
                self.assertEqual(tu["active_ui"], "charter")

                # Charter with enough coins -> click_destination
                r_ok = backend.travel_ui_next("brimhaven")
                self.assertEqual(r_ok["status"], "click_destination")
                self.assertEqual(r_ok["fare_gp"], 1600)

                # Charter with insufficient coins -> insufficient_coins
                state["coins"] = 100
                r_low = backend.travel_ui_next("brimhaven")
                self.assertEqual(r_low["status"], "insufficient_coins")

                # Fairy ring via backend.travel_ui_next("DKR")
                state["active_ui"] = "fairy_ring"
                r_fr = backend.travel_ui_next("DKR")
                self.assertEqual(r_fr["status"], "turn_dial")
                self.assertEqual(r_fr["dial"], "left")
                self.assertEqual(r_fr["direction"], "cw")
                self.assertEqual(r_fr["clicks"], 1)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

        # Mock mode graceful fallback
        with LiveBackend(mode="mock", atlas_db="", wikisync=False) as mb:
            mt = mb.travel_ui()
            self.assertEqual(mt["source"], "mock")
            self.assertEqual(mt["active_ui"], "none")
            self.assertEqual(mb.travel_ui_next("DKR")["status"], "not_open")

    def test_skills_necklace_menu_new_947_and_woodcutting_guild_teleport(self) -> None:
        from osrs_terminal.teleport import plan_teleport_route

        st_menu_new = {
            "active_ui": "spirit_tree",
            "spirit_tree": {
                "open": True,
                "title": "Where would you like to teleport to?",
                "options": [
                    {"hotkey": "1", "label": "Fishing Guild", "enabled": True, "box": [180, 140, 100, 16]},
                    {"hotkey": "2", "label": "Mining Guild", "enabled": True, "box": [180, 158, 100, 16]},
                    {"hotkey": "3", "label": "Crafting Guild", "enabled": True, "box": [180, 176, 100, 16]},
                    {"hotkey": "4", "label": "Cooking Guild", "enabled": True, "box": [290, 140, 100, 16]},
                    {"hotkey": "5", "label": "Woodcutting Guild", "enabled": True, "box": [290, 158, 100, 16]},
                    {"hotkey": "6", "label": "Farming Guild", "enabled": True, "box": [290, 176, 100, 16]},
                ],
            },
        }
        r_wc = plan_travel_ui_step(st_menu_new, "Woodcutting Guild")
        self.assertEqual(r_wc["status"], "press_key")
        self.assertEqual(r_wc["key"], "5")

        r_alias = plan_travel_ui_step(st_menu_new, "wc guild")
        self.assertEqual(r_alias["status"], "press_key")
        self.assertEqual(r_alias["key"], "5")

        # teleport-next must resolve "Woodcutting Guild" via Skills necklace(4)
        tp = plan_teleport_route(
            {"player": {"x": 3222, "y": 3218, "plane": 0, "run_energy": 100}, "world": 330},
            {"inventory": [{"slot": 0, "id": 11968, "name": "Skills necklace(4)", "qty": 1, "box": [563, 213, 36, 32]}]},
            {"worn": []},
            {"spells": []},
            dest="Woodcutting Guild",
        )
        self.assertEqual(tp["status"], "teleport")
        self.assertEqual(tp["dest"], "woodcutting_guild")
        self.assertIn("Skills necklace", str(tp.get("next_action") or ""))


if __name__ == "__main__":
    unittest.main()
