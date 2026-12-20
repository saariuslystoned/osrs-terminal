"""End-to-end integration tests wiring real LiveBackend -> CLI, HTTP RPC, MCP, and TUI.

Covers v0.1 + v0.2 contracts:
1. mode="mock": zero-file end-to-end flow across CLI, HTTP JSON-RPC, MCP stdio (15 tools), and TUI.
2. mode="live-trace" + synthetic Atlas SQLite: large trace EOF-seek parsing -> CLI, RPC, MCP, TUI.
3. mode="rpc" v0.2 contract:
   - Bloat guard: 500 zero-action scenery objects -> `status --json` stays < 4 KB while
     `entities --name sedridor` finds exact substring match.
   - SSE-backed `wait_until` (`tile_within=...` and `chat=...`) via CLI, RPC, and MCP.
   - Scoped micro-endpoints (`player`, `dialogue`, `menu`, `varbits`) across CLI, RPC, and MCP.
   - `scorecard` anomaly detection + JSONL + replay fixture capture with zero token leakage.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import stat
import struct
import tempfile
import threading
import time
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

from osrs_terminal import cli, mcp_server, rpc_server, tui
from osrs_terminal.backend import LiveBackend
from osrs_terminal.models import COL_LOC
from osrs_terminal.rpc_client import RuneLiteRpcClient


def _create_mini_atlas(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            high_alch INTEGER NOT NULL DEFAULT 0,
            ge_tradeable INTEGER NOT NULL DEFAULT 0,
            members INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE npcs (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE locs (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE quests (row_id INTEGER PRIMARY KEY, quest_id INTEGER NOT NULL, name TEXT NOT NULL);
        CREATE TABLE areas (id INTEGER PRIMARY KEY, clean_name TEXT NOT NULL);
        CREATE TABLE regions (
            region_id INTEGER NOT NULL,
            plane INTEGER NOT NULL,
            region_x INTEGER NOT NULL,
            region_z INTEGER NOT NULL,
            min_x INTEGER NOT NULL,
            min_z INTEGER NOT NULL,
            area_label TEXT NOT NULL DEFAULT '',
            col_flags_zlib BLOB NOT NULL,
            safespot_zlib BLOB NOT NULL,
            PRIMARY KEY (region_id, plane)
        );
        CREATE TABLE world_pois (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            region_id INTEGER NOT NULL,
            plane INTEGER NOT NULL,
            world_x INTEGER NOT NULL,
            world_y INTEGER NOT NULL,
            loc_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            loc_type INTEGER NOT NULL DEFAULT 10,
            rotation INTEGER NOT NULL DEFAULT 0,
            actions_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE VIRTUAL TABLE search_fts USING fts5(
            kind UNINDEXED,
            entity_id UNINDEXED,
            title,
            subtitle,
            body,
            tokenize = 'unicode61 remove_diacritics 2'
        );
        """
    )
    conn.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [("schema_version", "freerunescape.atlas.v1"), ("regions_decoded", "1"), ("world_pois_stored", "2")],
    )
    conn.execute("INSERT INTO items (id, name, high_alch, ge_tradeable, members) VALUES (385, 'Shark', 60, 1, 1)")
    conn.execute("INSERT INTO npcs (id, name) VALUES (3077, 'Hans')")
    conn.execute("INSERT INTO locs (id, name) VALUES (10355, 'Bank booth')")

    flags = [0] * 4096
    safe = bytearray(4096)
    # Place a wall at (3224, 3218) in region 12850 (3200..3263, 3200..3263)
    flags[(3224 - 3200) * 64 + (3218 - 3200)] = COL_LOC
    col_blob = zlib.compress(struct.pack("<4096I", *flags))
    safe_blob = zlib.compress(bytes(safe))
    conn.execute(
        """INSERT INTO regions (region_id, plane, region_x, region_z, min_x, min_z, area_label, col_flags_zlib, safespot_zlib)
           VALUES (12850, 0, 50, 50, 3200, 3200, 'Lumbridge Integration Zone', ?, ?)""",
        (col_blob, safe_blob),
    )
    conn.executemany(
        """INSERT INTO world_pois (region_id, plane, world_x, world_y, loc_id, name, category, actions_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (12850, 0, 3226, 3218, 10355, "Bank booth", "bank", '["Bank"]'),
            (12850, 0, 3240, 3207, 409, "Altar", "altar", '["Pray-at"]'),
        ],
    )
    conn.executemany(
        "INSERT INTO search_fts (kind, entity_id, title, subtitle, body) VALUES (?, ?, ?, ?, ?)",
        [
            ("item", 385, "Shark", "Item #385", "Heals 20 hitpoints"),
            ("npc", 3077, "Hans", "NPC #3077", "Lumbridge castle courtyard"),
        ],
    )
    conn.commit()
    conn.close()


class TestIntegrationMockMode(unittest.TestCase):
    def test_mock_backend_end_to_end_cli_rpc_mcp_tui(self) -> None:
        # 1. CLI across all read-only commands in mock mode (including v0.2 commands)
        for argv, must_contain in (
            (["--mode", "mock", "status", "--json"], '"mock"'),
            (["--mode", "mock", "status", "--fields", "tick,player", "--json"], '"player"'),
            (["--mode", "mock", "status"], "Status: OK | source=mock"),
            (["--mode", "mock", "look", "--no-color"], "OSRS Terminal | src=mock (LIVE)"),
            (["--mode", "mock", "entities", "--name", "han", "--json"], '"Hans"'),
            (["--mode", "mock", "player", "--json"], '"Lumbridge Castle"'),
            (["--mode", "mock", "dialogue", "--json"], '"input_prompt"'),
            (["--mode", "mock", "menu", "--json"], '"menu"'),
            (["--mode", "mock", "varbits", "62", "107", "--json"], '"varbits"'),
            (["--mode", "mock", "wait", "--until", "tick=+1", "--timeout", "1", "--poll-ms", "20", "--json"], '"matched": true'),
            (["--mode", "mock", "poi", "bank"], "[bank]"),
            (["--mode", "mock", "route", "varrock"], "Route -> Varrock: OK"),
            (["--mode", "mock", "search", "whip"], "Abyssal whip"),
            (["--mode", "mock", "tile", "3222", "3218"], "Lumbridge Castle"),
            (["--mode", "mock", "price", "shark", "--offline"], "Shark"),
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(argv)
            out = buf.getvalue()
            self.assertEqual(rc, 0, f"CLI failed for {argv}: {out}")
            self.assertIn(must_contain, out, f"Unexpected output for {argv}:\n{out}")

        # Verify route formatting never leaks raw Python list into steps count
        route_buf = io.StringIO()
        with contextlib.redirect_stdout(route_buf):
            cli.main(["--mode", "mock", "route", "varrock"])
        self.assertNotIn("['Head", route_buf.getvalue())

        # 2. HTTP JSON-RPC server + Origin guard wired to real LiveBackend(mode="mock")
        backend = LiveBackend(mode="mock")
        server = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def _post_rpc(method: str, params: dict[str, Any] | None = None, origin: str | None = None) -> tuple[int, dict[str, Any]]:
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode("utf-8")
                hdrs = {"Content-Type": "application/json"}
                if origin is not None:
                    hdrs["Origin"] = origin
                req = Request(f"http://127.0.0.1:{port}/rpc", data=body, method="POST", headers=hdrs)
                try:
                    with urlopen(req, timeout=3) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except HTTPError as err:
                    return err.code, json.loads(err.read().decode("utf-8"))

            for method, params in (
                ("health", {}),
                ("state.get", {"compact": True, "fields": ["tick", "player"]}),
                ("state.wait", {"predicates": ["tick=+1"], "timeout_s": 1.0, "poll_interval_ms": 20}),
                ("player.get", {}),
                ("dialogue.get", {}),
                ("menu.get", {}),
                ("varbits.get", {"ids": [62, 107]}),
                ("scorecard.run", {"duration_s": 0.05, "poll_interval_ms": 50}),
                ("entities.list", {"radius": 20, "name": "han", "actionable": True}),
                ("collision.grid", {"radius_x": 5, "radius_y": 3}),
                ("poi.nearest", {"query": "bank", "limit": 2}),
                ("atlas.search", {"query": "whip"}),
                ("tile.inspect", {"x": 3222, "y": 3218}),
                ("route.plan", {"dest": "grand_exchange"}),
                ("ge.price", {"item": "shark", "offline": True}),
            ):
                code, resp = _post_rpc(method, params)
                self.assertEqual(code, 200)
                self.assertNotIn("error", resp, f"RPC {method} failed: {resp}")

            # Reject evil and explicit blank Origin headers
            for bad_origin in ("https://evil.example", "http://127.0.0.1.evil.example", "null", ""):
                code, _ = _post_rpc("health", {}, origin=bad_origin)
                self.assertEqual(code, 403, f"Expected 403 for Origin={bad_origin!r}")

            # 3. MCP stdio wired to real LiveBackend(mode="mock")
            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_health", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "osrs_look", "arguments": {"radius_x": 5, "radius_y": 3}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "osrs_plan_route", "arguments": {"dest": "varrock"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "osrs_ge_price", "arguments": {"item": "shark", "offline": True}}},
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "osrs_player", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "osrs_dialogue", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "osrs_menu", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "osrs_varbits", "arguments": {"ids": [62]}}},
                {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "osrs_wait", "arguments": {"predicates": ["tick=+1"], "timeout_s": 1.0, "poll_interval_ms": 20}}},
                {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "osrs_scorecard", "arguments": {"duration_s": 0.05, "poll_interval_ms": 50}}},
            ]
            mcp_out = io.StringIO()
            rc = mcp_server.run_mcp_stdio(
                backend,
                stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"),
                stdout=mcp_out,
            )
            self.assertEqual(rc, 0)
            resps = {r["id"]: r for r in (json.loads(line) for line in mcp_out.getvalue().splitlines() if line.strip())}
            self.assertEqual(resps[1]["result"]["protocolVersion"], "2024-11-05")
            self.assertEqual(resps[1]["result"]["serverInfo"]["version"], "0.3.12")
            self.assertEqual(len(resps[2]["result"]["tools"]), 54)
            self.assertTrue(json.loads(resps[3]["result"]["content"][0]["text"])["ok"])
            self.assertIn("OSRS Terminal | src=mock", resps[4]["result"]["content"][0]["text"])
            self.assertTrue(json.loads(resps[5]["result"]["content"][0]["text"])["ok"])
            self.assertEqual(json.loads(resps[6]["result"]["content"][0]["text"])["item_id"], 385)
            self.assertEqual(json.loads(resps[7]["result"]["content"][0]["text"])["area_label"], "Lumbridge Castle")
            self.assertIn("input_prompt", json.loads(resps[8]["result"]["content"][0]["text"]))
            self.assertIn("menu", json.loads(resps[9]["result"]["content"][0]["text"]))
            self.assertIn("varbits", json.loads(resps[10]["result"]["content"][0]["text"]))
            self.assertTrue(json.loads(resps[11]["result"]["content"][0]["text"])["matched"])
            self.assertGreaterEqual(json.loads(resps[12]["result"]["content"][0]["text"])["samples"], 1)

            # 4. TUI REPL & Watch wired to real LiveBackend(mode="mock")
            watch_buf = io.StringIO()
            self.assertEqual(tui.run_watch(backend, interval_ms=50, color=False, max_frames=1, stream=watch_buf), 0)
            self.assertIn("Lumbridge Castle", watch_buf.getvalue())

            repl_outputs: list[str] = []
            repl_cmds = iter(["health", "player", "dialogue", "menu", "varbits 62", "route varrock", "poi bank", "tile", "price shark --offline", "quit"])
            self.assertEqual(
                tui.run_repl(backend, color=False, input_fn=lambda _: next(repl_cmds), output_fn=repl_outputs.append),
                0,
            )
            repl_text = "\n".join(repl_outputs)
            self.assertIn("Route -> Varrock: OK", repl_text)
            self.assertNotIn("['Head", repl_text)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            backend.close()


class TestIntegrationLiveTraceAndAtlas(unittest.TestCase):
    def test_live_trace_eof_seek_and_atlas_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            atlas_path = tmp_path / "atlas.sqlite"
            _create_mini_atlas(atlas_path)

            trace_dir = tmp_path / "traces"
            trace_dir.mkdir()
            trace_file = trace_dir / "npc-target-1795758456999-integ.jsonl"
            now_ms = int(time.time() * 1000)

            with trace_file.open("w", encoding="utf-8") as fh:
                for i in range(900):
                    fh.write(
                        json.dumps(
                            {
                                "schema": "freerunescape.npc-target.v1",
                                "ts_ms": now_ms - 500_000 + i,
                                "tick": i,
                                "event": "sample",
                                "logged_in": True,
                                "player_tile": [3000, 3000, 0],
                                "pad": "z" * 100,
                            }
                        )
                        + "\n"
                    )
                fh.write(
                    json.dumps(
                        {
                            "schema": "freerunescape.npc-target.v1",
                            "ts_ms": now_ms - 120,
                            "tick": 8842,
                            "event": "sample",
                            "target_name": "Hans",
                            "logged_in": True,
                            "player_tile": [3222, 3218, 0],
                            "player_vitals": {"hp": 11, "base_hp": 11, "prayer": 1, "base_prayer": 1, "run_energy_percent": 94.0},
                            "carried_supplies": {"coins": 777, "stamina_potion_doses": 0, "agility_potion_doses": 0},
                            "npcs": [{"id": 3077, "index": 5, "world_tile": [3221, 3218, 0]}],
                            "object_options": [{"id": 10355, "option": "Bank", "world_tile": [3226, 3218, 0]}],
                            "named_options": [{"id": 3077, "option": "Talk-to", "action_type": "NPC_FIRST_OPTION"}],
                            "entity_options": [],
                            "menu_open": False,
                            "first_menu_action_type": "NPC_FIRST_OPTION",
                            "canvas_size": [765, 503],
                            "viewport": [4, 4, 512, 334],
                            "camera_yaw_pitch": [100, 200],
                            "awt_canvas_origin_in_window": [0, 28],
                            "awt_focus_owner": True,
                        }
                    )
                    + "\n"
                )

            self.assertGreater(trace_file.stat().st_size, 100_000)

            base_flags = [
                "--mode", "live-trace",
                "--trace-dir", str(trace_dir),
                "--atlas-db", str(atlas_path),
                "--no-wikisync",
            ]

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main([*base_flags, "status", "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["health"]["source"], "live-trace")
            self.assertEqual(payload["snapshot"]["tick"], 8842)
            self.assertEqual(payload["snapshot"]["area_label"], "Lumbridge Integration Zone")
            self.assertEqual(payload["snapshot"]["npcs"][0]["name"], "Hans")

            look_buf = io.StringIO()
            with contextlib.redirect_stdout(look_buf):
                rc = cli.main([*base_flags, "look", "--no-color"])
            self.assertEqual(rc, 0)
            look_out = look_buf.getvalue()
            self.assertIn("src=live-trace (LIVE)", look_out)
            self.assertIn("tick=8842", look_out)
            self.assertIn("Lumbridge Integration Zone", look_out)
            self.assertIn("#", look_out)  # Wall from Atlas SQLite at (3224, 3218)
            self.assertIn("H", look_out)  # Hans NPC

            # BFS route around the wall at (3224, 3218) -> (3226, 3218)
            route_buf = io.StringIO()
            with contextlib.redirect_stdout(route_buf):
                rc = cli.main([*base_flags, "route", "bank"])
            self.assertEqual(rc, 0)
            route_text = route_buf.getvalue()
            self.assertIn("Bank booth", route_text)
            self.assertNotIn("['Head", route_text)

            # Inspect blocked tile shows collision flag info
            tile_buf = io.StringIO()
            with contextlib.redirect_stdout(tile_buf):
                rc = cli.main([*base_flags, "tile", "3224", "3218"])
            self.assertEqual(rc, 0)
            self.assertIn("walkable: False", tile_buf.getvalue())
            self.assertIn("LOC", tile_buf.getvalue())


class TestIntegrationV02RpcContract(unittest.TestCase):
    """Proves v0.2 bloat guard, SSE wait_until, micro-endpoints, and scorecard anomalies."""

    def setUp(self) -> None:
        self.token = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90"
        expected_auth = f"Bearer {self.token}"

        # Shared mutable stub state so SSE wait_until & scorecard can observe transitions
        self.state: dict[str, Any] = {
            "tick": 9123,
            "tile": [3104, 9571, 0],
            "destination": None,
            "dest_remaining": None,
            "is_running": True,
            "hp": 45,
            "focus_owner": True,
            "sse_mode": "tile",  # "tile" | "chat" | "dest_remaining"
            "recent_chat": [{"ts_ms": 1000, "tick": 9120, "type": "GAMEMESSAGE", "text": "Welcome to Old School RuneScape."}],
            "dismissible_npcs": [],
            "hitsplats": [],
            "include_door": True,
            "dialogue_override": None,
            "next_sse_dialogue": None,
            "animation": -1,
            "is_idle": True,
            "idle_ticks": 3,
            "active_tab": 3,
            "tabs": {"combat": [527, 168, 33, 36], "inventory": [626, 168, 33, 36]},
            "inventory_override": None,
            "recent_xp_drops": [],
            "extra_objects": [],
            "ge_override": None,
            "bank_override": None,
            "makex_override": None,
            "varbit_diffs": [],
            "entities_cache_hit": True,
            "entities_build_us": 145,
            "spells_override": None,
            "prayer_override": None,
            "ground_items_override": [],
            "extra_npcs": [],
            "interacting_override": "DEFAULT",
            "special_attack_pct": 100,
            "special_attack_enabled": False,
            "equipment_override": None,
            "poh_override": None,
            "ui_modals_override": None,
            "shift_drop_enabled": True,
            "selected_widget": {"selected": False, "item_id": -1, "slot": -1, "name": None},
            "travel_ui_override": None,
            "farming_override": None,
            "shop_override": None,
            "clue_override": None,
            "slayer_override": {"task_id": 15, "remaining": 42, "master_id": 3, "master_name": "Vannaka"},
        }
        self.base_ts_ms = int(time.time() * 1000) - 5000
        base_ts_ms = self.base_ts_ms
        state_ref = self.state

        # 500 zero-action static scenery objects + 1 actionable door + 1 Archmage Sedridor NPC
        scenery_objects = [
            {
                "id": 50000 + i,
                "name": f"Wall Brick {i}",
                "tile": [3100 + (i % 20), 9565 + (i // 20), 0],
                "actions": [],
                "canvas_point": None,
                "clickbox": None,
                "pointer_in_hull": False,
            }
            for i in range(500)
        ]
        actionable_door = {
            "id": 23972,
            "name": "Door",
            "tile": [3107, 9571, 0],
            "actions": ["Open"],
            "canvas_point": [280, 190],
            "clickbox": [270, 175, 20, 30],
            "pointer_in_hull": False,
        }
        sedridor_npc = {
            "id": 11432,
            "index": 17,
            "name": "Archmage Sedridor",
            "combat_level": 0,
            "tile": [3105, 9571, 0],
            "actions": ["Talk-to"],
            "canvas_point": [250, 180],
            "clickbox": [240, 160, 20, 40],
            "hull_points": [[250, 180], [250, 170], [244, 176], [256, 176]],
            "in_viewport": True,
            "is_moving": True,
            "orientation": 512,
            "distance": 1,
            "pointer_in_hull": True,
        }

        class _V02PluginStub(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return

                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)
                now_ms = int(time.time() * 1000)

                if path == "/v1/health":
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state_ref["tick"], "logged_in": True, "world": 302})
                elif path == "/v1/player":
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": now_ms,
                            "tick": state_ref["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {
                                "tile": list(state_ref["tile"]),
                                "hp": state_ref["hp"],
                                "max_hp": 50,
                                "prayer": 31,
                                "max_prayer": 43,
                                "run_energy": 87.5,
                                "animation": state_ref["animation"],
                                "is_idle": state_ref["is_idle"],
                                "idle_ticks": state_ref["idle_ticks"],
                                "interacting": (
                                    {"kind": "npc", "id": 11432, "index": 17, "name": "Archmage Sedridor"}
                                    if state_ref["interacting_override"] == "DEFAULT"
                                    else state_ref["interacting_override"]
                                ),
                                "destination": list(state_ref["destination"]) if state_ref["destination"] else None,
                                "dest_remaining": state_ref["dest_remaining"],
                                "is_running": state_ref["is_running"],
                                "slayer": dict(state_ref["slayer_override"]),
                            },
                            "slayer": dict(state_ref["slayer_override"]),
                        }
                    )
                elif path == "/v1/dialogue":
                    dlg_payload = state_ref["dialogue_override"] or {
                        "open": True,
                        "speaker": "Archmage Sedridor",
                        "text": "Welcome, adventurer!",
                        "options": ["Tell me about runes."],
                    }
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": now_ms,
                            "tick": state_ref["tick"],
                            "dialogue": dlg_payload,
                            "input_prompt": {"open": True, "input_type": 7, "title": "Enter amount:", "value": "500"},
                        }
                    )
                elif path == "/v1/menu":
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": now_ms,
                            "tick": state_ref["tick"],
                            "client_pointer": [250, 180],
                            "menu": {
                                "open": True,
                                "box": [220, 160, 150, 50],
                                "first_entry": {
                                    "option": "Talk-to",
                                    "target": "Archmage Sedridor",
                                    "type": "NPC_FIRST_OPTION",
                                    "id": 11432,
                                    "param0": 0,
                                    "param1": 0,
                                    "is_walk_only": False,
                                    "kind": "npc",
                                },
                                "entries": [
                                    {
                                        "option": "Talk-to",
                                        "target": "Archmage Sedridor",
                                        "type": "NPC_FIRST_OPTION",
                                        "id": 11432,
                                        "param0": 0,
                                        "param1": 0,
                                        "row_box": [220, 180, 150, 15],
                                    }
                                ],
                            },
                            "last_selection": {
                                "ts_ms": base_ts_ms,
                                "tick": state_ref["tick"],
                                "option": "Talk-to",
                                "target": "Archmage Sedridor",
                                "type": "NPC_FIRST_OPTION",
                                "id": 11432,
                                "param0": 0,
                                "param1": 0,
                                "is_walk_only": False,
                            },
                        }
                    )
                elif path == "/v1/varbits":
                    ids_raw = (qs.get("ids") or [""])[0]
                    vb = {x.strip(): (1 if x.strip() == "62" else 42) for x in ids_raw.split(",") if x.strip()}
                    self._json({"schema": "osrs-terminal.rpc.v1", "ts_ms": now_ms, "tick": state_ref["tick"], "varbits": vb})
                elif path == "/v1/varbit-diffs":
                    since_tick = int((qs.get("since_tick") or ["0"])[0])
                    limit_q = int((qs.get("limit") or ["50"])[0])
                    filtered = [d for d in state_ref["varbit_diffs"] if int(d.get("tick", 0)) >= since_tick][-limit_q:]
                    self._json({"schema": "osrs-terminal.rpc.v1", "ts_ms": now_ms, "tick": state_ref["tick"], "diffs": filtered})
                elif path == "/v1/inventory":
                    inv_items = state_ref["inventory_override"] if state_ref["inventory_override"] is not None else [
                        {"slot": 0, "id": 995, "name": "Coins", "qty": 12345, "stackable": True, "noted": False, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]},
                    ]
                    used = len(inv_items)
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": now_ms,
                            "tick": state_ref["tick"],
                            "inventory": inv_items,
                            "inventory_meta": {"used_slots": used, "free_slots": max(0, 28 - used), "is_full": used >= 28, "is_empty": used == 0},
                            "active_tab": state_ref["active_tab"],
                            "tabs": dict(state_ref["tabs"]),
                            "shift_drop_enabled": state_ref["shift_drop_enabled"],
                            "selected_widget": dict(state_ref["selected_widget"]),
                        }
                    )
                elif path == "/v1/ge":
                    ge_payload = dict(state_ref["ge_override"]) if isinstance(state_ref["ge_override"], dict) else {
                        "open": False,
                        "mode": "closed",
                        "collect_box": None,
                        "slots": [{"slot": i, "state": "EMPTY", "item_id": 0, "item_name": "", "total_qty": 0, "qty_sold": 0, "price": 0, "spent": 0, "slot_box": None, "buy_box": None, "sell_box": None} for i in range(8)],
                        "setup": {"active": False, "confirm_box": None, "back_box": None, "controls": []},
                        "search_results": [],
                        "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
                        "inventory_coins": 12345,
                    }
                    ge_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    ge_payload.setdefault("ts_ms", now_ms)
                    ge_payload.setdefault("tick", state_ref["tick"])
                    ge_payload.setdefault("logged_in", True)
                    self._json(ge_payload)
                elif path == "/v1/bank":
                    bank_payload = dict(state_ref["bank_override"]) if isinstance(state_ref["bank_override"], dict) else {
                        "open": False,
                        "withdraw_mode": "1",
                        "withdraw_as_note": False,
                        "controls": {},
                        "visible_items": [],
                        "total_items": 0,
                        "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
                    }
                    name_q = (qs.get("name") or [""])[0].strip().lower()
                    if name_q:
                        bank_payload["visible_items"] = [
                            it for it in (bank_payload.get("visible_items") or [])
                            if name_q in str(it.get("name") or "").lower()
                        ]
                    bank_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    bank_payload.setdefault("ts_ms", now_ms)
                    bank_payload.setdefault("tick", state_ref["tick"])
                    bank_payload.setdefault("logged_in", True)
                    self._json(bank_payload)
                elif path == "/v1/makex":
                    mx_payload = dict(state_ref["makex_override"]) if isinstance(state_ref["makex_override"], dict) else {
                        "open": False,
                        "title": "",
                        "items": [],
                    }
                    mx_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    mx_payload.setdefault("ts_ms", now_ms)
                    mx_payload.setdefault("tick", state_ref["tick"])
                    mx_payload.setdefault("logged_in", True)
                    self._json(mx_payload)
                elif path == "/v1/spells":
                    sp_payload = dict(state_ref["spells_override"]) if isinstance(state_ref["spells_override"], dict) else {
                        "spellbook": "standard",
                        "magic_level": 60,
                        "magic_boosted": 60,
                        "magic_tab_open": True,
                        "magic_tab_box": [692, 168, 33, 36],
                        "alch_cooldown_ticks": 0,
                        "spells": [
                            {"name": "High Level Alchemy", "widget_id": 14286888, "box": [685, 315, 24, 24]},
                            {"name": "Varrock Teleport", "widget_id": 14286868, "box": [605, 265, 24, 24]},
                        ],
                    }
                    sp_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    sp_payload.setdefault("ts_ms", now_ms)
                    sp_payload.setdefault("tick", state_ref["tick"])
                    sp_payload.setdefault("logged_in", True)
                    self._json(sp_payload)
                elif path == "/v1/prayer":
                    pr_payload = dict(state_ref["prayer_override"]) if isinstance(state_ref["prayer_override"], dict) else {
                        "prayer_points": 31,
                        "prayer_max": 43,
                        "prayer_tab_open": True,
                        "prayer_tab_box": [659, 168, 33, 36],
                        "quick_prayer_active": False,
                        "quick_prayer_orb_box": [540, 82, 26, 26],
                        "active_prayers": [],
                        "prayers": [
                            {"name": "Protect from Magic", "active": False, "box": [560, 290, 32, 32]},
                            {"name": "Protect from Missiles", "active": False, "box": [597, 290, 32, 32]},
                            {"name": "Protect from Melee", "active": False, "box": [634, 290, 32, 32]},
                        ],
                    }
                    pr_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    pr_payload.setdefault("ts_ms", now_ms)
                    pr_payload.setdefault("tick", state_ref["tick"])
                    pr_payload.setdefault("logged_in", True)
                    self._json(pr_payload)
                elif path == "/v1/equipment":
                    eq_items = (
                        list(state_ref["equipment_override"])
                        if state_ref["equipment_override"] is not None
                        else [
                            {
                                "slot": 2,
                                "slot_name": "amulet",
                                "id": 1712,
                                "name": "Amulet of glory(4)",
                                "qty": 1,
                                "actions": ["Edgeville", "Karamja", "Draynor Village", "Al Kharid", "Remove"],
                                "slot_box": [626, 249, 36, 36],
                            }
                        ]
                    )
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": now_ms,
                            "tick": state_ref["tick"],
                            "logged_in": True,
                            "equipment_tab_open": True,
                            "equipment_tab_box": [659, 168, 33, 36],
                            "equipment": eq_items,
                        }
                    )
                elif path == "/v1/poh":
                    poh_payload = dict(state_ref["poh_override"]) if isinstance(state_ref["poh_override"], dict) else {
                        "mode": "closed",
                        "house_board": {"open": False, "visit_last_box": None, "hosts": []},
                        "portal_nexus": {"open": False, "entries": []},
                        "jewellery_box": {"open": False, "entries": []},
                    }
                    poh_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    poh_payload.setdefault("ts_ms", now_ms)
                    poh_payload.setdefault("tick", state_ref["tick"])
                    poh_payload.setdefault("logged_in", True)
                    self._json(poh_payload)
                elif path == "/v1/ui-modals":
                    mod_payload = dict(state_ref["ui_modals_override"]) if isinstance(state_ref["ui_modals_override"], dict) else {
                        "in_cutscene": False,
                        "quest_scroll": {"open": False, "title": "", "close_box": None},
                        "welcome_screen": {"open": False, "play_box": None},
                        "world_switcher": {"open": False, "current_world": 302, "worlds": []},
                    }
                    world_q = (qs.get("world") or [""])[0].strip()
                    if world_q.isdigit() and isinstance(mod_payload.get("world_switcher"), dict):
                        ws_copy = dict(mod_payload["world_switcher"])
                        ws_copy["worlds"] = [w for w in (ws_copy.get("worlds") or []) if int(w.get("world", 0)) == int(world_q)]
                        mod_payload["world_switcher"] = ws_copy
                    mod_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    mod_payload.setdefault("ts_ms", now_ms)
                    mod_payload.setdefault("tick", state_ref["tick"])
                    mod_payload.setdefault("logged_in", True)
                    self._json(mod_payload)
                elif path == "/v1/travel-ui":
                    tu_payload = dict(state_ref["travel_ui_override"]) if isinstance(state_ref["travel_ui_override"], dict) else {
                        "active_ui": "none",
                        "fairy_ring": {
                            "open": False,
                            "current_code": "AIP",
                            "dials": {
                                "left": {"varbit": 3985, "raw": 0, "letter": "A", "cw_box": None, "ccw_box": None},
                                "middle": {"varbit": 3986, "raw": 0, "letter": "I", "cw_box": None, "ccw_box": None},
                                "right": {"varbit": 3987, "raw": 0, "letter": "P", "cw_box": None, "ccw_box": None},
                            },
                            "confirm_box": None,
                            "travel_log_open": False,
                            "travel_log_entries": [],
                        },
                        "spirit_tree": {"open": False, "title": "", "options": []},
                        "glider": {"open": False, "destinations": []},
                        "charter": {"open": False, "destinations": []},
                    }
                    tu_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    tu_payload.setdefault("ts_ms", now_ms)
                    tu_payload.setdefault("tick", state_ref["tick"])
                    tu_payload.setdefault("logged_in", True)
                    self._json(tu_payload)
                elif path == "/v1/farming-state":
                    fm_payload = dict(state_ref["farming_override"]) if isinstance(state_ref["farming_override"], dict) else {
                        "region_id": 11062,
                        "patches": [],
                        "birdhouses": [],
                    }
                    fm_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    fm_payload.setdefault("ts_ms", now_ms)
                    fm_payload.setdefault("tick", state_ref["tick"])
                    fm_payload.setdefault("logged_in", True)
                    self._json(fm_payload)
                elif path == "/v1/shop":
                    sh_payload = dict(state_ref["shop_override"]) if isinstance(state_ref["shop_override"], dict) else {
                        "open": False,
                        "title": "",
                        "items": [],
                        "buy_mode": 1,
                    }
                    sh_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    sh_payload.setdefault("ts_ms", now_ms)
                    sh_payload.setdefault("tick", state_ref["tick"])
                    sh_payload.setdefault("logged_in", True)
                    self._json(sh_payload)
                elif path == "/v1/clue":
                    cl_payload = dict(state_ref["clue_override"]) if isinstance(state_ref["clue_override"], dict) else {
                        "open": False,
                        "kind": "none",
                        "text_lines": [],
                        "map_widget_id": None,
                        "puzzle": None,
                    }
                    cl_payload.setdefault("schema", "osrs-terminal.rpc.v1")
                    cl_payload.setdefault("ts_ms", now_ms)
                    cl_payload.setdefault("tick", state_ref["tick"])
                    cl_payload.setdefault("logged_in", True)
                    self._json(cl_payload)
                elif path == "/v1/snapshot":
                    inv_items = state_ref["inventory_override"] if state_ref["inventory_override"] is not None else [
                        {"slot": 0, "id": 995, "name": "Coins", "qty": 12345, "stackable": True, "noted": False, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]},
                    ]
                    used = len(inv_items)
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": now_ms,
                            "tick": state_ref["tick"],
                            "logged_in": True,
                            "world": 302,
                            "client_pointer": [250, 180],
                            "player": {
                                "tile": list(state_ref["tile"]),
                                "hp": state_ref["hp"],
                                "max_hp": 50,
                                "prayer": 31,
                                "max_prayer": 43,
                                "run_energy": 87.5,
                                "animation": state_ref["animation"],
                                "is_idle": state_ref["is_idle"],
                                "idle_ticks": state_ref["idle_ticks"],
                                "interacting": (
                                    {"kind": "npc", "id": 11432, "index": 17, "name": "Archmage Sedridor"}
                                    if state_ref["interacting_override"] == "DEFAULT"
                                    else state_ref["interacting_override"]
                                ),
                                "destination": list(state_ref["destination"]) if state_ref["destination"] else None,
                                "dest_remaining": state_ref["dest_remaining"],
                                "is_running": state_ref["is_running"],
                            },
                            "skills": {"Hitpoints": {"level": 50, "boosted": state_ref["hp"], "xp": 101333}},
                            "inventory": inv_items,
                            "inventory_meta": {"used_slots": used, "free_slots": max(0, 28 - used), "is_full": used >= 28, "is_empty": used == 0},
                            "active_tab": state_ref["active_tab"],
                            "tabs": dict(state_ref["tabs"]),
                            "recent_xp_drops": list(state_ref["recent_xp_drops"]),
                            "recent_varbit_diffs": list(state_ref["varbit_diffs"][-10:]),
                            "equipment": [{"slot": 3, "id": 1323, "qty": 1}],
                            "bank": {"open": False, "last_seen_tick": 9000, "items": []},
                            "ge_offers": [],
                            "menu": {
                                "open": True,
                                "box": [220, 160, 150, 50],
                                "first_entry": {
                                    "option": "Talk-to",
                                    "target": "Archmage Sedridor",
                                    "type": "NPC_FIRST_OPTION",
                                    "id": 11432,
                                    "param0": 0,
                                    "param1": 0,
                                    "is_walk_only": False,
                                    "kind": "npc",
                                },
                                "entries": [{"option": "Talk-to", "target": "Archmage Sedridor", "type": "NPC_FIRST_OPTION", "id": 11432, "param0": 0, "param1": 0, "row_box": [220, 180, 150, 15]}],
                            },
                            "last_selection": {
                                "ts_ms": base_ts_ms,
                                "tick": state_ref["tick"],
                                "option": "Talk-to",
                                "target": "Archmage Sedridor",
                                "type": "NPC_FIRST_OPTION",
                                "id": 11432,
                                "param0": 0,
                                "param1": 0,
                                "is_walk_only": False,
                            },
                            "dialogue": state_ref["dialogue_override"] or {"open": False, "speaker": None, "text": None, "options": []},
                            "makex": dict(state_ref["makex_override"]) if isinstance(state_ref["makex_override"], dict) else {"open": False, "title": "", "items": []},
                            "ui_modals": {
                                "in_cutscene": bool((state_ref["ui_modals_override"] or {}).get("in_cutscene", False)),
                                "quest_scroll_open": bool(((state_ref["ui_modals_override"] or {}).get("quest_scroll") or {}).get("open", False)),
                                "welcome_open": bool(((state_ref["ui_modals_override"] or {}).get("welcome_screen") or {}).get("open", False)),
                                "world_switcher_open": bool(((state_ref["ui_modals_override"] or {}).get("world_switcher") or {}).get("open", False)),
                                "poh_mode": str((state_ref["poh_override"] or {}).get("mode", "closed")),
                            },
                            "shift_drop_enabled": state_ref["shift_drop_enabled"],
                            "selected_widget": dict(state_ref["selected_widget"]),
                            "input_prompt": {"open": True, "input_type": 7, "title": "Enter amount:", "value": "500"},
                            "recent_chat": list(state_ref["recent_chat"]),
                            "dismissible_npcs": list(state_ref["dismissible_npcs"]),
                            "combat": {
                                "in_combat": bool(state_ref["hitsplats"]),
                                "attackers": [],
                                "recent_hitsplats": list(state_ref["hitsplats"]),
                                "special_attack_pct": int(state_ref["special_attack_pct"]),
                                "special_attack_enabled": bool(state_ref["special_attack_enabled"]),
                                "spec_orb_box": [540, 148, 26, 26],
                                "auto_retaliate": True,
                            },
                            "window": {
                                "canvas_size": [765, 503],
                                "viewport": [4, 4, 512, 334],
                                "canvas_origin_in_window": [0, 28],
                                "screen_origin": [100, 120],
                                "window_bounds": [100, 92, 765, 531],
                                "stretched_size": [765, 503],
                                "input_ready": state_ref["focus_owner"],
                                "stretched": False,
                                "focus_owner": state_ref["focus_owner"],
                                "camera_yaw_pitch": [512, 256],
                            },
                        }
                    )
                elif path == "/v1/entities":
                    # Intentionally return ALL 500 zero-action scenery objects even when actionable=true
                    # to prove LiveBackend + CLI enforce compact/actionable filtering client-side too!
                    actionable_q = (qs.get("actionable") or ["true"])[0].lower() != "false"
                    name_q = (qs.get("name") or [""])[0].strip().lower()
                    objs = list(state_ref["extra_objects"]) + ([actionable_door] if state_ref.get("include_door", True) else []) + scenery_objects
                    if actionable_q:
                        # Still include a mix or return all to test client-side bloat guard:
                        # simulate a v0.1 server ignoring actionable param by returning all 501 objects!
                        pass
                    npcs = [sedridor_npc] + list(state_ref["extra_npcs"])
                    gitems = list(state_ref["ground_items_override"])
                    if name_q:
                        npcs = [n for n in npcs if name_q in n["name"].lower()]
                        objs = [o for o in objs if name_q in o["name"].lower()]
                        gitems = [g for g in gitems if name_q in str(g.get("name") or "").lower()]
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state_ref["tick"],
                            "logged_in": True,
                            "radius": int((qs.get("radius") or ["20"])[0]),
                            "npcs": npcs,
                            "objects": objs,
                            "ground_items": gitems,
                            "cache_hit": bool(state_ref["entities_cache_hit"]),
                            "build_us": int(state_ref["entities_build_us"]),
                        }
                    )
                elif path == "/v1/project":
                    tiles_raw = (qs.get("tiles") or [""])[0]
                    px, py, pp = state_ref["tile"]
                    projs = []
                    for tok in tiles_raw.replace("|", ";").split(";"):
                        tok = tok.strip()
                        if not tok:
                            continue
                        parts = [int(p) for p in tok.split(",")]
                        tx, ty = parts[0], parts[1]
                        tp = parts[2] if len(parts) >= 3 else pp
                        dist = max(abs(tx - px), abs(ty - py))
                        in_scene = dist <= 52
                        on_mm = dist <= 16
                        projs.append(
                            {
                                "tile": [tx, ty, tp],
                                "in_scene": in_scene,
                                "distance": dist,
                                "minimap_point": [640 + (tx - px) * 4, 80 - (ty - py) * 4] if on_mm else None,
                                "on_minimap": on_mm,
                                "canvas_point": [260 + (tx - px) * 20, 180 - (ty - py) * 20] if dist <= 12 else None,
                                "in_viewport": dist <= 12,
                            }
                        )
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": now_ms,
                            "tick": state_ref["tick"],
                            "exact": True,
                            "player_tile": list(state_ref["tile"]),
                            "camera_yaw_pitch": [512, 256],
                            "projections": projs,
                        }
                    )
                elif path == "/v1/collision":
                    flags = [[0] * 5 for _ in range(5)]
                    flags[2][4] = COL_LOC
                    self._json({"schema": "osrs-terminal.rpc.v1", "tick": state_ref["tick"], "origin": [3102, 9569], "plane": 0, "width": 5, "height": 5, "flags": flags})
                elif path == "/v1/events":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b'event: connected\ndata: {"schema":"osrs-terminal.rpc.v1"}\n\n')
                    self.wfile.flush()
                    if state_ref["sse_mode"] == "tile":
                        state_ref["tick"] += 1
                        state_ref["tile"] = [3106, 9571, 0]
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "tick", "tick": state_ref["tick"], "tile": [3106, 9571, 0]}
                        self.wfile.write(f"id: 1\nevent: tick\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "chat":
                        state_ref["tick"] += 1
                        msg_text = "I can't reach that."
                        state_ref["recent_chat"].append({"ts_ms": now_ms, "tick": state_ref["tick"], "type": "GAMEMESSAGE", "text": msg_text})
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "chat", "tick": state_ref["tick"], "chat_type": "GAMEMESSAGE", "message": msg_text}
                        self.wfile.write(f"id: 2\nevent: chat\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "dest_remaining":
                        state_ref["tick"] += 1
                        state_ref["tile"] = [3111, 9571, 0]
                        state_ref["destination"] = [3115, 9571, 0]
                        state_ref["dest_remaining"] = 4
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "tick", "tick": state_ref["tick"], "tile": [3111, 9571, 0]}
                        self.wfile.write(f"id: 3\nevent: tick\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "dialogue_advance" and state_ref["next_sse_dialogue"] is not None:
                        state_ref["tick"] += 1
                        nxt = state_ref["next_sse_dialogue"]
                        state_ref["dialogue_override"] = nxt
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "dialogue", "tick": state_ref["tick"], **nxt}
                        self.wfile.write(f"id: 4\nevent: dialogue\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "idle_ticks":
                        state_ref["tick"] += 1
                        state_ref["animation"] = -1
                        state_ref["is_idle"] = True
                        state_ref["idle_ticks"] = 2
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "tick", "tick": state_ref["tick"], "tile": list(state_ref["tile"]), "animation": -1, "is_idle": True, "idle_ticks": 2}
                        self.wfile.write(f"id: 5\nevent: tick\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "xp_drop":
                        state_ref["tick"] += 1
                        drop = {"ts_ms": now_ms, "tick": state_ref["tick"], "skill": "Mining", "xp_delta": 18, "xp_total": 1200, "level": 10}
                        state_ref["recent_xp_drops"].append(drop)
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "xp_drop", **drop}
                        self.wfile.write(f"id: 6\nevent: xp_drop\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "makex_open":
                        state_ref["tick"] += 1
                        mx = {
                            "open": True,
                            "title": "What would you like to smelt?",
                            "items": [
                                {"key": "1", "index": 1, "item_id": 2349, "name": "Bronze bar", "box": [40, 380, 72, 64], "is_default_space": True},
                                {"key": "2", "index": 2, "item_id": 2351, "name": "Iron bar", "box": [120, 380, 72, 64], "is_default_space": False},
                            ],
                        }
                        state_ref["makex_override"] = mx
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "makex", "tick": state_ref["tick"], **mx}
                        self.wfile.write(f"id: 7\nevent: makex\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "varbit_diff":
                        state_ref["tick"] += 1
                        vd = {
                            "ts_ms": now_ms,
                            "tick": state_ref["tick"],
                            "varbit_id": 62,
                            "varp_id": 63,
                            "old_val": 0,
                            "new_val": 1,
                        }
                        state_ref["varbit_diffs"].append(vd)
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "varbit_diff", **vd}
                        self.wfile.write(f"id: 8\nevent: varbit_diff\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "cutscene_end":
                        state_ref["tick"] += 1
                        if isinstance(state_ref["ui_modals_override"], dict):
                            state_ref["ui_modals_override"]["in_cutscene"] = False
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "cutscene", "tick": state_ref["tick"], "in_cutscene": False}
                        self.wfile.write(f"id: 9\nevent: cutscene\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    elif state_ref["sse_mode"] == "plane_change":
                        state_ref["tick"] += 1
                        old_p = state_ref["tile"][2]
                        state_ref["tile"] = [state_ref["tile"][0], state_ref["tile"][1], 1]
                        ev = {"schema": "osrs-terminal.rpc.v1", "type": "plane_change", "tick": state_ref["tick"], "old_plane": old_p, "plane": 1, "tile": list(state_ref["tile"])}
                        self.wfile.write(f"id: 10\nevent: plane_change\ndata: {json.dumps(ev)}\n\n".encode("utf-8"))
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

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _V02PluginStub)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

        self.tmp = tempfile.TemporaryDirectory()
        self.disc = Path(self.tmp.name) / "osrs-terminal-rpc.json"
        self.disc.write_text(
            json.dumps(
                {
                    "port": self.port,
                    "token": self.token,
                    "pid": os.getpid(),
                    "started_at_ms": int(time.time() * 1000),
                    "schema": "osrs-terminal.rpc.v1",
                }
            ),
            encoding="utf-8",
        )
        os.chmod(self.disc, 0o600)
        self.assertEqual(stat.S_IMODE(self.disc.stat().st_mode), 0o600)

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _make_backend(self) -> LiveBackend:
        backend = LiveBackend(mode="rpc", atlas_db="", wikisync=False)
        backend._rpc = RuneLiteRpcClient(discovery_paths=[self.disc])
        return backend

    def test_bloat_guard_and_substring_entity_search(self) -> None:
        backend = self._make_backend()
        try:
            # 1. `status --json` stays compact (< 4 KB) despite 500 zero-action scenery objects
            status_buf = io.StringIO()
            with contextlib.redirect_stdout(status_buf):
                rc = cli.main(["status", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            raw = status_buf.getvalue()
            self.assertNotIn(self.token, raw)
            self.assertLess(len(raw.encode("utf-8")), 4096, f"Compact status bloated to {len(raw)} bytes!")
            parsed = json.loads(raw)
            self.assertEqual(len(parsed["snapshot"]["objects"]), 1)
            self.assertEqual(parsed["snapshot"]["objects"][0]["name"], "Door")

            # 2. `entities --name sedridor` finds Archmage Sedridor via substring match + v0.2.1 geometry
            ent_buf = io.StringIO()
            with contextlib.redirect_stdout(ent_buf):
                rc = cli.main(["entities", "--name", "sedridor", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            ent = json.loads(ent_buf.getvalue())
            self.assertEqual(len(ent["npcs"]), 1)
            self.assertEqual(ent["npcs"][0]["name"], "Archmage Sedridor")
            self.assertTrue(ent["npcs"][0]["pointer_in_hull"])
            self.assertEqual(len(ent["npcs"][0]["hull_points"]), 4)
            self.assertTrue(ent["npcs"][0]["in_viewport"])
            self.assertTrue(ent["npcs"][0]["is_moving"])
            self.assertEqual(ent["npcs"][0]["distance"], 1)

            ent_txt_buf = io.StringIO()
            with contextlib.redirect_stdout(ent_txt_buf):
                rc = cli.main(["entities", "--name", "sedridor"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertIn("pts=4", ent_txt_buf.getvalue())
            self.assertIn("[MOVING]", ent_txt_buf.getvalue())

            # 3. TUI renders v0.2 panels cleanly without dict repr or token leakage
            frame = tui.render_frame(backend, radius_x=4, radius_y=2, color=False)
            self.assertIn("Target: Archmage Sedridor", frame)
            self.assertNotIn("{'kind'", frame)
            self.assertIn("[INPUT]", frame)
            self.assertIn("Enter amount:", frame)
            self.assertNotIn(self.token, frame)
        finally:
            backend.close()

    def test_sse_wait_until_tile_and_chat_and_micro_endpoints(self) -> None:
        backend = self._make_backend()
        try:
            # 1. SSE wait_until tile_within via CLI
            self.state["sse_mode"] = "tile"
            w1_buf = io.StringIO()
            with contextlib.redirect_stdout(w1_buf):
                rc = cli.main(["wait", "--until", "tile_within=3106,9571,0,1", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            w1 = json.loads(w1_buf.getvalue())
            self.assertTrue(w1["matched"])
            self.assertEqual(w1["predicate"], "tile_within=3106,9571,0,1")
            self.assertEqual(w1["end_tile"], [3106, 9571, 0])

            # 2. SSE wait_until chat=<substr> via CLI
            self.state["sse_mode"] = "chat"
            w2_buf = io.StringIO()
            with contextlib.redirect_stdout(w2_buf):
                rc = cli.main(["wait", "--until", "chat=can't reach", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            w2 = json.loads(w2_buf.getvalue())
            self.assertTrue(w2["matched"])
            self.assertEqual(w2["predicate"], "chat=can't reach")

            # 3. Micro-endpoints across CLI, HTTP JSON-RPC, and MCP
            for cmd_argv, check in (
                (["player", "--json"], lambda d: d["world"] == 302 and d["player"]["hp"] == 45),
                (["dialogue", "--json"], lambda d: d["dialogue"]["speaker"] == "Archmage Sedridor" and d["input_prompt"]["value"] == "500"),
                (["menu", "--json"], lambda d: d["client_pointer"] == [250, 180] and d["menu"]["first_entry"]["kind"] == "npc"),
                (["varbits", "62", "107", "--json"], lambda d: d["varbits"]["62"] == 1 and d["varbits"]["107"] == 42),
            ):
                cbuf = io.StringIO()
                with contextlib.redirect_stdout(cbuf):
                    rc = cli.main(cmd_argv, backend=backend)
                self.assertEqual(rc, 0)
                data = json.loads(cbuf.getvalue())
                self.assertTrue(check(data), f"CLI {cmd_argv} failed: {data}")
                self.assertNotIn(self.token, cbuf.getvalue())

            # HTTP JSON-RPC server micro-endpoints
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("player.get", {}, lambda r: r["world"] == 302),
                    ("dialogue.get", {}, lambda r: r["input_prompt"]["open"] is True),
                    ("menu.get", {}, lambda r: r["last_selection"]["option"] == "Talk-to"),
                    ("varbits.get", {"ids": [62, 107]}, lambda r: r["varbits"]["62"] == 1),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        raw_rpc = resp.read().decode("utf-8")
                        self.assertNotIn(self.token, raw_rpc)
                        self.assertTrue(check(json.loads(raw_rpc)["result"]))
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            # MCP stdio micro-endpoints
            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_player", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_dialogue", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_menu", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "osrs_varbits", "arguments": {"ids": [62, 107]}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertEqual(by_id[1]["world"], 302)
            self.assertEqual(by_id[2]["input_prompt"]["value"], "500")
            self.assertEqual(by_id[3]["menu"]["first_entry"]["option"], "Talk-to")
            self.assertEqual(by_id[4]["varbits"]["107"], 42)
        finally:
            backend.close()

    def test_scorecard_anomaly_detection_and_replay_capture(self) -> None:
        # Trigger focus_lost + random_event_dismissible + unexpected_damage
        self.state["focus_owner"] = False
        self.state["dismissible_npcs"] = [{"id": 5432, "index": 9, "name": "Frog", "tile": [3105, 9571, 0]}]
        self.state["hitsplats"] = [{"ts_ms": 123456, "tick": 9123, "amount": 4, "type": "DAMAGE_ME"}]

        backend = self._make_backend()
        try:
            out_jsonl = Path(self.tmp.name) / "telemetry.jsonl"
            replay_dir = Path(self.tmp.name) / "replays"
            sc_buf = io.StringIO()
            with contextlib.redirect_stdout(sc_buf):
                rc = cli.main(
                    [
                        "scorecard",
                        "--duration", "0.1",
                        "--poll-ms", "50",
                        "--out", str(out_jsonl),
                        "--replay-dir", str(replay_dir),
                        "--json",
                    ],
                    backend=backend,
                )
            self.assertEqual(rc, 0)
            sc_raw = sc_buf.getvalue()
            self.assertNotIn(self.token, sc_raw)
            sc = json.loads(sc_raw)
            self.assertGreaterEqual(sc["samples"], 1)
            self.assertGreaterEqual(sc["focus_loss_count"], 1)
            self.assertEqual(sc["dismissible_events_seen"], 1)
            self.assertEqual(sc["combat_hits_taken"], 1)
            kinds = {a["kind"] for a in sc["anomalies"]}
            self.assertTrue({"focus_lost", "random_event_dismissible", "unexpected_damage"}.issubset(kinds))

            self.assertTrue(out_jsonl.is_file())
            jsonl_text = out_jsonl.read_text(encoding="utf-8")
            self.assertNotIn(self.token, jsonl_text)

            replay_files = list(replay_dir.glob("anomaly-*.json"))
            self.assertGreaterEqual(len(replay_files), 3)
            sample_replay = json.loads(replay_files[0].read_text(encoding="utf-8"))
            self.assertEqual(sample_replay["schema"], "osrs-terminal.replay.v1")
            self.assertNotIn(self.token, json.dumps(sample_replay))
        finally:
            backend.close()

    def test_basement_npc_replay_fixture_cli_rpc_and_mcp(self) -> None:
        fixture = Path(__file__).resolve().parent / "fixtures" / "basement_npc_replay.jsonl"
        self.assertTrue(fixture.is_file())

        # 1. CLI `replay-npc` (JSON + text)
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            rc = cli.main(["replay-npc", str(fixture), "--target", "Archmage Sedridor", "--json"])
        self.assertEqual(rc, 0)
        report = json.loads(out_buf.getvalue())
        self.assertTrue(report["entered_room"])
        self.assertTrue(report["reached_dialogue"])
        self.assertEqual(report["room_to_dialogue_s"], 6.6)
        self.assertEqual(report["cancel_count"], 1)
        self.assertEqual(report["walk_instead_of_talk_count"], 1)
        self.assertGreaterEqual(report["moving_samples"], 2)
        self.assertEqual(report["verified_named_row_selection"]["option"], "Talk-to")
        self.assertEqual(report["verified_named_row_selection"]["tick"], 109)

        txt_buf = io.StringIO()
        with contextlib.redirect_stdout(txt_buf):
            rc = cli.main(["replay-npc", str(fixture), "--target", "Archmage Sedridor"])
        self.assertEqual(rc, 0)
        self.assertIn("room_to_dialogue_s=6.6s", txt_buf.getvalue())
        self.assertIn("verified_selection: Talk-to Archmage Sedridor (tick=109)", txt_buf.getvalue())

        # 2. JSON-RPC `npc.replay` + MCP `osrs_replay_npc`
        backend = self._make_backend()
        try:
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                body = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "npc.replay",
                        "params": {"trace_path": str(fixture), "target": "Archmage Sedridor", "radius": 12},
                    }
                ).encode("utf-8")
                req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                with urlopen(req, timeout=3) as resp:
                    rpc_res = json.loads(resp.read().decode("utf-8"))["result"]
                self.assertTrue(rpc_res["reached_dialogue"])
                self.assertEqual(rpc_res["room_to_dialogue_s"], 6.6)
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_req = {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {"name": "osrs_replay_npc", "arguments": {"trace_path": str(fixture), "target": "Archmage Sedridor"}},
            }
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO(json.dumps(mcp_req) + "\n"), stdout=mcp_out),
                0,
            )
            mcp_res = json.loads(json.loads(mcp_out.getvalue().strip())["result"]["content"][0]["text"])
            self.assertTrue(mcp_res["reached_dialogue"])
            self.assertEqual(mcp_res["cancel_count"], 1)
            self.assertEqual(mcp_res["walk_instead_of_talk_count"], 1)
        finally:
            backend.close()

    def test_v022_project_next_hop_dest_remaining_wait_and_stop_and_go_scorecard(self) -> None:
        from osrs_terminal.models import WorldSnapshot
        from osrs_terminal.scorecard import ScorecardTracker

        backend = self._make_backend()
        try:
            # 1. `osrs-term project` -> exact /v1/project projection via CLI, JSON-RPC, and MCP
            proj_buf = io.StringIO()
            with contextlib.redirect_stdout(proj_buf):
                rc = cli.main(["project", "3106,9571", "3108,9571,0", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            proj = json.loads(proj_buf.getvalue())
            self.assertTrue(proj["exact"])
            self.assertEqual(len(proj["projections"]), 2)
            self.assertTrue(proj["projections"][0]["on_minimap"])
            self.assertIsNotNone(proj["projections"][0]["minimap_point"])
            self.assertNotIn(self.token, proj_buf.getvalue())

            # 2. `osrs-term next-hop` across obstacle, queue_next_hop, keep_moving, and arrived
            # 2a. obstacle (closed door at 3107,9571 lies on path to 3120,9571)
            self.state["include_door"] = True
            self.state["tile"] = [3104, 9571, 0]
            self.state["destination"] = None
            self.state["dest_remaining"] = None
            nh_obs_buf = io.StringIO()
            with contextlib.redirect_stdout(nh_obs_buf):
                rc = cli.main(["next-hop", "3120,9571,0", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            nh_obs = json.loads(nh_obs_buf.getvalue())
            self.assertEqual(nh_obs["status"], "obstacle")
            self.assertEqual(nh_obs["obstacle"]["action"], "Open")

            # 2b. queue_next_hop (no door, stationary -> projects next waypoint <=14t ahead)
            self.state["include_door"] = False
            nh_q_buf = io.StringIO()
            with contextlib.redirect_stdout(nh_q_buf):
                rc = cli.main(["next-hop", "3130,9571,0", "--lead", "5", "--hop", "12", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            nh_q = json.loads(nh_q_buf.getvalue())
            self.assertEqual(nh_q["status"], "queue_next_hop")
            self.assertTrue(nh_q["projection"]["exact"])
            self.assertTrue(nh_q["projection"]["on_minimap"])
            self.assertIn("dest_remaining<=5", nh_q["recommended_wait"])

            # 2c. keep_moving (dest_remaining=9 > lead=5, moving toward 3130,9571)
            self.state["destination"] = [3113, 9571, 0]
            self.state["dest_remaining"] = 9
            nh_km_buf = io.StringIO()
            with contextlib.redirect_stdout(nh_km_buf):
                rc = cli.main(["next-hop", "3130,9571,0", "--lead", "5", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            nh_km = json.loads(nh_km_buf.getvalue())
            self.assertEqual(nh_km["status"], "keep_moving")
            self.assertEqual(nh_km["dest_remaining"], 9)

            # 2d. arrived (within arrive_radius=2)
            self.state["tile"] = [3129, 9571, 0]
            self.state["destination"] = None
            self.state["dest_remaining"] = None
            nh_arr_buf = io.StringIO()
            with contextlib.redirect_stdout(nh_arr_buf):
                rc = cli.main(["next-hop", "3130,9571,0", "--arrive", "2", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(nh_arr_buf.getvalue())["status"], "arrived")

            # 3. SSE `wait --until dest_remaining<=5`
            self.state["tile"] = [3104, 9571, 0]
            self.state["destination"] = [3115, 9571, 0]
            self.state["dest_remaining"] = 11
            self.state["sse_mode"] = "dest_remaining"
            w_buf = io.StringIO()
            with contextlib.redirect_stdout(w_buf):
                rc = cli.main(["wait", "--until", "dest_remaining<=5", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            w_res = json.loads(w_buf.getvalue())
            self.assertTrue(w_res["matched"])
            self.assertEqual(w_res["predicate"], "dest_remaining<=5")
            self.assertEqual(w_res["deltas"]["dest_remaining"], 4)

            # 4. JSON-RPC `tiles.project` & `route.next_hop` + MCP `osrs_project_tiles` & `osrs_next_hop`
            self.state["destination"] = None
            self.state["dest_remaining"] = None
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("tiles.project", {"tiles": [[3112, 9571, 0]]}, lambda r: r["exact"] is True and r["projections"][0]["on_minimap"]),
                    ("route.next_hop", {"dest": [3130, 9571, 0], "lead_tiles": 5, "hop_tiles": 12}, lambda r: r["status"] == "queue_next_hop"),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        self.assertTrue(check(json.loads(resp.read().decode("utf-8"))["result"]))
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_project_tiles", "arguments": {"tiles": [[3112, 9571, 0]]}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_next_hop", "arguments": {"dest": [3130, 9571, 0]}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertTrue(by_id[1]["exact"])
            self.assertEqual(by_id[2]["status"], "queue_next_hop")

            # 5. Scorecard `moving_ratio` & `stop_and_go_gap` anomaly
            tracker = ScorecardTracker()
            tracker.record(WorldSnapshot(source="rpc", connected=True, logged_in=True, tick=1, player={"x": 3100, "y": 9570, "plane": 0, "hp": 10}), now_s=0.0)
            tracker.record(WorldSnapshot(source="rpc", connected=True, logged_in=True, tick=2, player={"x": 3102, "y": 9570, "plane": 0, "hp": 10}), now_s=0.6)
            tracker.record(WorldSnapshot(source="rpc", connected=True, logged_in=True, tick=7, player={"x": 3102, "y": 9570, "plane": 0, "hp": 10}), now_s=3.6)
            anomalies = tracker.record(WorldSnapshot(source="rpc", connected=True, logged_in=True, tick=8, player={"x": 3104, "y": 9570, "plane": 0, "hp": 10}), now_s=4.2)
            self.assertTrue(any(a["kind"] == "stop_and_go_gap" for a in anomalies))
            summary = tracker.summary()
            self.assertGreater(summary["moving_ratio"], 0.0)
            self.assertGreaterEqual(summary["inter_hop_gap_max_s"], 3.0)
        finally:
            backend.close()

    def test_v023_five_panel_dialogue_fast_skip_sse_and_cache_cli_rpc_mcp(self) -> None:
        from osrs_terminal.dialogue import DialogueCache, compute_dialogue_hash

        cache_path = Path(self.tmp.name) / "dialogue-cache.json"
        cache = DialogueCache(cache_path)
        cache.record("Archmage Sedridor", "rune_mysteries", continue_count=3, options_seen=["I'm looking for the head wizard."], duration_s=4.2)
        self.assertEqual(stat.S_IMODE(cache_path.stat().st_mode), 0o600)

        p1_continue = {
            "open": True,
            "kind": "continue",
            "widget_group": 231,
            "is_please_wait": False,
            "speaker": "Archmage Sedridor",
            "text": "Welcome adventurer, to the world-renowned Wizards' Tower.",
            "options": [],
            "option_items": [],
            "continue_box": [180, 445, 160, 18],
            "dialogue_hash": compute_dialogue_hash(kind="continue", widget_group=231, speaker="Archmage Sedridor", text="Welcome adventurer, to the world-renowned Wizards' Tower.", options=[]),
        }
        p2_wait = {
            "open": True,
            "kind": "please_wait",
            "widget_group": 231,
            "is_please_wait": True,
            "speaker": "Archmage Sedridor",
            "text": "Welcome adventurer, to the world-renowned Wizards' Tower.",
            "options": [],
            "option_items": [],
            "continue_box": [180, 445, 160, 18],
            "dialogue_hash": compute_dialogue_hash(kind="please_wait", widget_group=231, speaker="Archmage Sedridor", text="Welcome adventurer, to the world-renowned Wizards' Tower.", options=[]),
        }
        p3_options = {
            "open": True,
            "kind": "options",
            "widget_group": 219,
            "is_please_wait": False,
            "speaker": None,
            "text": "Select an Option",
            "options": ["Nothing thanks, I'm just looking around.", "I'm looking for the head wizard."],
            "option_items": [
                {"key": "1", "index": 1, "text": "Nothing thanks, I'm just looking around.", "box": [120, 390, 260, 18]},
                {"key": "2", "index": 2, "text": "I'm looking for the head wizard.", "box": [120, 412, 260, 18]},
            ],
            "continue_box": None,
            "dialogue_hash": compute_dialogue_hash(kind="options", widget_group=219, speaker=None, text="Select an Option", options=["Nothing thanks, I'm just looking around.", "I'm looking for the head wizard."]),
        }
        p4_msgbox = {
            "open": True,
            "kind": "continue",
            "widget_group": 229,
            "is_please_wait": False,
            "speaker": None,
            "text": "Archmage Sedridor hands you a research package.",
            "options": [],
            "option_items": [],
            "continue_box": [180, 445, 160, 18],
            "dialogue_hash": compute_dialogue_hash(kind="continue", widget_group=229, speaker=None, text="Archmage Sedridor hands you a research package.", options=[]),
        }
        p5_closed = {
            "open": False,
            "kind": "closed",
            "widget_group": None,
            "is_please_wait": False,
            "speaker": None,
            "text": None,
            "options": [],
            "option_items": [],
            "continue_box": None,
            "dialogue_hash": None,
        }

        backend = self._make_backend()
        try:
            self.state["sse_mode"] = "dialogue_advance"
            panels = [p1_continue, p2_wait, p3_options, p4_msgbox, p5_closed]
            expected = [
                ("advance", "press_space", "Space"),
                ("wait", "wait_tick", None),
                ("choose", "press_key", "2"),
                ("advance", "press_space", "Space"),
                ("done", "none", None),
            ]

            self.state["dialogue_override"] = panels[0]
            for idx, (exp_status, exp_action, exp_key) in enumerate(expected):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli.main(
                        ["dialogue-next", "--preset", "rune_mysteries", "--cache-path", str(cache_path), "--json"],
                        backend=backend,
                    )
                self.assertEqual(rc, 0)
                step = json.loads(buf.getvalue())
                self.assertEqual(step["status"], exp_status)
                self.assertEqual(step["action"], exp_action)
                self.assertEqual(step["key"], exp_key)
                if idx == 0:
                    self.assertTrue(step["prediction"]["known"])
                    self.assertEqual(step["prediction"]["expected_continues"], 3)
                if idx == 2:
                    self.assertIn("head wizard", step["matched_option"].lower())

                # Advance to next panel via SSE `wait --until dialogue_advance`
                if idx + 1 < len(panels):
                    self.state["next_sse_dialogue"] = panels[idx + 1]
                    wbuf = io.StringIO()
                    with contextlib.redirect_stdout(wbuf):
                        rc = cli.main(["wait", "--until", "dialogue_advance", "--timeout", "3", "--json"], backend=backend)
                    self.assertEqual(rc, 0)
                    wres = json.loads(wbuf.getvalue())
                    self.assertTrue(wres["matched"])
                    self.assertEqual(wres["predicate"], "dialogue_advance")

            # Verify JSON-RPC `dialogue.next` + MCP `osrs_dialogue_next`
            self.state["dialogue_override"] = p3_options
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                body = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "dialogue.next",
                        "params": {"preset": "rune_mysteries"},
                    }
                ).encode("utf-8")
                req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                with urlopen(req, timeout=3) as resp:
                    rpc_res = json.loads(resp.read().decode("utf-8"))["result"]
                self.assertEqual(rpc_res["status"], "choose")
                self.assertEqual(rpc_res["key"], "2")
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_req = {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "osrs_dialogue_next", "arguments": {"preset": "rune_mysteries"}},
            }
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO(json.dumps(mcp_req) + "\n"), stdout=mcp_out),
                0,
            )
            mcp_res = json.loads(json.loads(mcp_out.getvalue().strip())["result"]["content"][0]["text"])
            self.assertEqual(mcp_res["status"], "choose")
            self.assertEqual(mcp_res["key"], "2")
        finally:
            backend.close()

    def test_v030_inventory_inv_next_object_next_and_skilling_waits(self) -> None:
        self.state["inventory_override"] = [
            {"slot": 0, "id": 1267, "name": "Iron pickaxe", "qty": 1, "stackable": False, "noted": False, "actions": ["Wield", "Drop"], "slot_box": [563, 213, 36, 32]},
            {"slot": 1, "id": 995, "name": "Coins", "qty": 500, "stackable": True, "noted": False, "actions": ["Drop"], "slot_box": [605, 213, 36, 32]},
            {"slot": 2, "id": 385, "name": "Shark", "qty": 1, "stackable": False, "noted": False, "actions": ["Eat", "Drop"], "slot_box": [647, 213, 36, 32]},
            {"slot": 4, "id": 436, "name": "Copper ore", "qty": 1, "stackable": False, "noted": False, "actions": ["Drop"], "slot_box": [563, 249, 36, 32]},
            {"slot": 5, "id": 436, "name": "Copper ore", "qty": 1, "stackable": False, "noted": False, "actions": ["Drop"], "slot_box": [605, 249, 36, 32]},
        ]
        self.state["extra_objects"] = [
            {
                "id": 11161,
                "name": "Copper rocks",
                "tile": [3105, 9571, 0],
                "distance": 1,
                "actions": ["Mine", "Prospect"],
                "canvas_point": [260, 185],
                "clickbox": [248, 170, 24, 30],
                "hull_points": [[260, 185], [260, 178], [254, 184]],
                "in_viewport": True,
                "pointer_in_hull": False,
            }
        ]
        backend = self._make_backend()
        try:
            # 1. `osrs-term inventory --json`
            inv_buf = io.StringIO()
            with contextlib.redirect_stdout(inv_buf):
                rc = cli.main(["inventory", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            inv = json.loads(inv_buf.getvalue())
            self.assertEqual(inv["inventory_meta"]["used_slots"], 5)
            self.assertEqual(inv["inventory_meta"]["free_slots"], 23)
            self.assertEqual(inv["active_tab"], 3)
            self.assertNotIn(self.token, inv_buf.getvalue())

            # 2. `inv-next drop_all --keep pickaxe --keep coins --keep shark`
            da_buf = io.StringIO()
            with contextlib.redirect_stdout(da_buf):
                rc = cli.main(["inv-next", "drop_all", "--keep", "pickaxe", "--keep", "coins", "--keep", "shark", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            da = json.loads(da_buf.getvalue())
            self.assertEqual(da["status"], "ready")
            self.assertTrue(da["shift_click"])
            self.assertEqual([b["slot"] for b in da["batch_slots"]], [4, 5])

            # 3. `inv-next eat` (ready on tab 3, switch_tab on tab 0)
            eat_buf = io.StringIO()
            with contextlib.redirect_stdout(eat_buf):
                rc = cli.main(["inv-next", "eat", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            eat = json.loads(eat_buf.getvalue())
            self.assertEqual(eat["status"], "ready")
            self.assertEqual(eat["item_name"], "Shark")
            self.assertEqual(eat["slot_box"], [647, 213, 36, 32])

            self.state["active_tab"] = 0
            sw_buf = io.StringIO()
            with contextlib.redirect_stdout(sw_buf):
                rc = cli.main(["inv-next", "eat", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            sw = json.loads(sw_buf.getvalue())
            self.assertEqual(sw["status"], "switch_tab")
            self.assertEqual(sw["key"], "Escape")
            self.assertEqual(sw["tab_box"], [626, 168, 33, 36])
            self.state["active_tab"] = 3

            # 4. `object-next` across interact, busy, and inventory_full
            self.state["animation"] = -1
            self.state["is_idle"] = True
            self.state["idle_ticks"] = 3
            ob1_buf = io.StringIO()
            with contextlib.redirect_stdout(ob1_buf):
                rc = cli.main(["object-next", "copper", "--action", "Mine", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            ob1 = json.loads(ob1_buf.getvalue())
            self.assertEqual(ob1["status"], "interact")
            self.assertEqual(ob1["action_verb"], "Mine")
            self.assertEqual(len(ob1["aim_points"]), 3)

            self.state["animation"] = 625
            self.state["is_idle"] = False
            self.state["idle_ticks"] = 0
            ob2_buf = io.StringIO()
            with contextlib.redirect_stdout(ob2_buf):
                rc = cli.main(["object-next", "copper", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(ob2_buf.getvalue())["status"], "busy")

            # 5. SSE `wait --until idle_ticks=2` & `wait --until xp_drop=Mining`
            self.state["sse_mode"] = "idle_ticks"
            wi_buf = io.StringIO()
            with contextlib.redirect_stdout(wi_buf):
                rc = cli.main(["wait", "--until", "idle_ticks=2", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            wi = json.loads(wi_buf.getvalue())
            self.assertTrue(wi["matched"])
            self.assertEqual(wi["predicate"], "idle_ticks=2")

            self.state["sse_mode"] = "xp_drop"
            wx_buf = io.StringIO()
            with contextlib.redirect_stdout(wx_buf):
                rc = cli.main(["wait", "--until", "xp_drop=Mining", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            wx = json.loads(wx_buf.getvalue())
            self.assertTrue(wx["matched"])
            self.assertEqual(wx["predicate"], "xp_drop=Mining")

            # 6. `object-next` inventory_full (28 slots)
            self.state["inventory_override"] = [
                {"slot": s, "id": 436, "name": "Copper ore", "qty": 1, "stackable": False, "noted": False, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]}
                for s in range(28)
            ]
            ob3_buf = io.StringIO()
            with contextlib.redirect_stdout(ob3_buf):
                rc = cli.main(["object-next", "copper", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(ob3_buf.getvalue())["status"], "inventory_full")

            # 7. JSON-RPC `inventory.get`/`inventory.next`/`object.next` + MCP `osrs_inventory`/`osrs_inv_next`/`osrs_object_next`
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("inventory.get", {}, lambda r: r["inventory_meta"]["is_full"] is True),
                    ("inventory.next", {"op": "drop_all"}, lambda r: r["status"] == "ready" and len(r["batch_slots"]) == 28),
                    ("object.next", {"name": "copper", "stop_when_full": False}, lambda r: r["status"] == "interact"),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        self.assertTrue(check(json.loads(resp.read().decode("utf-8"))["result"]))
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_inventory", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_inv_next", "arguments": {"op": "drop_all"}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_object_next", "arguments": {"name": "copper", "stop_when_full": False}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertTrue(by_id[1]["inventory_meta"]["is_full"])
            self.assertEqual(len(by_id[2]["batch_slots"]), 28)
            self.assertEqual(by_id[3]["status"], "interact")

            # 8. Offline `osrs-term alpha --offline --json`, JSON-RPC `market.alpha`, and MCP `osrs_alpha_scan`
            a_buf = io.StringIO()
            with contextlib.redirect_stdout(a_buf):
                rc = cli.main(["alpha", "--offline", "--budget", "15000000", "--limit", "5", "--json"])
            self.assertEqual(rc, 0)
            alpha = json.loads(a_buf.getvalue())
            self.assertEqual(alpha["schema"], "osrs-terminal.alpha.v1")
            self.assertTrue(alpha["offline"])
            self.assertTrue(alpha["flips"])
            self.assertTrue(alpha["high_alch"])
            self.assertTrue(alpha["decanting"])
            self.assertTrue(alpha["sets"])
            self.assertTrue(alpha["processing_and_clues"]["clues"])

            a_mcp_req = {
                "jsonrpc": "2.0",
                "id": 23,
                "method": "tools/call",
                "params": {"name": "osrs_alpha_scan", "arguments": {"category": "all", "budget_gp": 15000000, "limit": 5, "offline": True}},
            }
            a_mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO(json.dumps(a_mcp_req) + "\n"), stdout=a_mcp_out),
                0,
            )
            a_mcp_res = json.loads(json.loads(a_mcp_out.getvalue().strip())["result"]["content"][0]["text"])
            self.assertEqual(a_mcp_res["schema"], "osrs-terminal.alpha.v1")
            self.assertTrue(a_mcp_res["offline"])
        finally:
            backend.close()

    def test_v031_ge_bank_makex_end_to_end_cli_rpc_mcp(self) -> None:
        backend = self._make_backend()
        try:
            # 1. GE end-to-end: overview -> search -> offer_setup (qty/bump) -> confirm -> collect
            self.state["ge_override"] = {
                "open": True,
                "mode": "overview",
                "collect_box": [410, 56, 82, 22],
                "slots": [
                    {
                        "slot": 0,
                        "state": "EMPTY",
                        "item_id": 0,
                        "item_name": "",
                        "total_qty": 0,
                        "qty_sold": 0,
                        "price": 0,
                        "spent": 0,
                        "slot_box": [32, 92, 110, 108],
                        "buy_box": [40, 130, 44, 44],
                        "sell_box": [92, 130, 44, 44],
                    },
                    {
                        "slot": 1,
                        "state": "BOUGHT",
                        "item_id": 556,
                        "item_name": "Air rune",
                        "total_qty": 1000,
                        "qty_sold": 1000,
                        "price": 5,
                        "spent": 5000,
                        "slot_box": [148, 92, 110, 108],
                        "buy_box": None,
                        "sell_box": None,
                    },
                ],
                "setup": {"active": False, "confirm_box": None, "back_box": None, "controls": []},
                "search_results": [],
                "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
                "inventory_coins": 250000,
            }
            ge_buf = io.StringIO()
            with contextlib.redirect_stdout(ge_buf):
                rc = cli.main(["ge", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, ge_buf.getvalue())
            self.assertEqual(json.loads(ge_buf.getvalue())["mode"], "overview")

            # overview -> open_slot (buy_box)
            gn1 = io.StringIO()
            with contextlib.redirect_stdout(gn1):
                rc = cli.main(["ge-next", "buy", "--item", "Shark", "--qty", "100", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            s1 = json.loads(gn1.getvalue())
            self.assertEqual(s1["status"], "open_slot")
            self.assertEqual(s1["click_box"], [40, 130, 44, 44])

            # search -> select_search_result
            self.state["ge_override"]["mode"] = "search"
            self.state["ge_override"]["search_results"] = [
                {"item_id": 385, "name": "Shark", "box": [40, 390, 140, 32]},
            ]
            gn2 = io.StringIO()
            with contextlib.redirect_stdout(gn2):
                rc = cli.main(["ge-next", "buy", "--item", "Shark", "--qty", "100", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            s2 = json.loads(gn2.getvalue())
            self.assertEqual(s2["status"], "select_search_result")
            self.assertEqual(s2["item_id"], 385)
            self.assertEqual(s2["click_box"], [40, 390, 140, 32])

            # offer_setup -> set_quantity -> bump_price (+5%) -> confirm
            self.state["ge_override"]["mode"] = "offer_setup"
            self.state["ge_override"]["setup"] = {
                "active": True,
                "selected_item_id": 385,
                "selected_item_name": "Shark",
                "offer_type": "buy",
                "current_qty": 1,
                "current_price": 750,
                "guide_price": 750,
                "confirm_box": [196, 276, 132, 34],
                "back_box": [24, 286, 32, 24],
                "controls": [
                    {"label": "...", "action": "Enter quantity", "box": [188, 178, 36, 22]},
                    {"label": "+5%", "action": "+5%", "box": [404, 178, 36, 22]},
                    {"label": "Confirm", "action": "Confirm", "box": [196, 276, 132, 34]},
                ],
            }
            gn3 = io.StringIO()
            with contextlib.redirect_stdout(gn3):
                rc = cli.main(["ge-next", "buy", "--item", "Shark", "--qty", "100", "--bump", "5", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(gn3.getvalue())["status"], "set_quantity")

            self.state["ge_override"]["setup"]["current_qty"] = 100
            gn4 = io.StringIO()
            with contextlib.redirect_stdout(gn4):
                rc = cli.main(["ge-next", "buy", "--item", "Shark", "--qty", "100", "--bump", "5", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            s4 = json.loads(gn4.getvalue())
            self.assertEqual(s4["status"], "bump_price")
            self.assertEqual(s4["click_box"], [404, 178, 36, 22])

            self.state["ge_override"]["setup"]["current_price"] = 788
            gn5 = io.StringIO()
            with contextlib.redirect_stdout(gn5):
                rc = cli.main(["ge-next", "buy", "--item", "Shark", "--qty", "100", "--bump", "5", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            s5 = json.loads(gn5.getvalue())
            self.assertEqual(s5["status"], "confirm")
            self.assertTrue(s5["verified_draft"])
            self.assertEqual(s5["click_box"], [196, 276, 132, 34])

            # collect -> collect_box
            gn6 = io.StringIO()
            with contextlib.redirect_stdout(gn6):
                rc = cli.main(["ge-next", "collect", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            s6 = json.loads(gn6.getvalue())
            self.assertEqual(s6["status"], "collect")
            self.assertEqual(s6["click_box"], [410, 56, 82, 22])
            self.assertEqual(s6["ready_slots"], [1])

            # 2. Bank end-to-end: deposit_all, toggle_note, set_quantity_mode, withdraw_item, close
            self.state["bank_override"] = {
                "open": True,
                "withdraw_mode": "1",
                "withdraw_as_note": False,
                "controls": {
                    "deposit_inventory_box": [430, 296, 36, 36],
                    "deposit_equipment_box": [468, 296, 36, 36],
                    "search_box": [392, 296, 36, 36],
                    "close_box": [482, 12, 21, 21],
                    "note_toggle_box": [126, 296, 48, 24],
                    "qty_1_box": [186, 296, 24, 24],
                    "qty_5_box": [212, 296, 24, 24],
                    "qty_10_box": [238, 296, 24, 24],
                    "qty_x_box": [264, 296, 24, 24],
                    "qty_all_box": [290, 296, 24, 24],
                },
                "visible_items": [
                    {"slot": 0, "id": 1511, "name": "Logs", "qty": 450, "box": [73, 82, 36, 32]},
                    {"slot": 1, "id": 436, "name": "Copper ore", "qty": 200, "box": [121, 82, 36, 32]},
                ],
                "total_items": 2,
                "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
            }
            bk_buf = io.StringIO()
            with contextlib.redirect_stdout(bk_buf):
                rc = cli.main(["bank", "--name", "copper", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, bk_buf.getvalue())
            bk = json.loads(bk_buf.getvalue())
            self.assertEqual(len(bk["visible_items"]), 1)
            self.assertEqual(bk["visible_items"][0]["name"], "Copper ore")

            bn1 = io.StringIO()
            with contextlib.redirect_stdout(bn1):
                rc = cli.main(["bank-next", "deposit_all", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(bn1.getvalue())["click_box"], [430, 296, 36, 36])

            # Withdraw noted + all: step 1 toggle_note, step 2 set_quantity_mode, step 3 withdraw_item
            bn2 = io.StringIO()
            with contextlib.redirect_stdout(bn2):
                rc = cli.main(["bank-next", "withdraw", "--item", "Logs", "--qty", "all", "--noted", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            b2 = json.loads(bn2.getvalue())
            self.assertEqual(b2["status"], "toggle_note")
            self.assertEqual(b2["click_box"], [126, 296, 48, 24])

            self.state["bank_override"]["withdraw_as_note"] = True
            bn3 = io.StringIO()
            with contextlib.redirect_stdout(bn3):
                rc = cli.main(["bank-next", "withdraw", "--item", "Logs", "--qty", "all", "--noted", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            b3 = json.loads(bn3.getvalue())
            self.assertEqual(b3["status"], "set_quantity_mode")
            self.assertEqual(b3["click_box"], [290, 296, 24, 24])

            self.state["bank_override"]["withdraw_mode"] = "all"
            bn4 = io.StringIO()
            with contextlib.redirect_stdout(bn4):
                rc = cli.main(["bank-next", "withdraw", "--item", "Logs", "--qty", "all", "--noted", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            b4 = json.loads(bn4.getvalue())
            self.assertEqual(b4["status"], "withdraw_item")
            self.assertEqual(b4["item_name"], "Logs")
            self.assertEqual(b4["click_box"], [73, 82, 36, 32])

            # 3. Make-X end-to-end: SSE wait --until makex_open -> makex & makex-next (Space default + item "2")
            self.state["makex_override"] = {"open": False, "title": "", "items": []}
            self.state["sse_mode"] = "makex_open"
            wmx = io.StringIO()
            with contextlib.redirect_stdout(wmx):
                rc = cli.main(["wait", "--until", "makex_open", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            wmx_res = json.loads(wmx.getvalue())
            self.assertTrue(wmx_res["matched"])
            self.assertEqual(wmx_res["predicate"], "makex_open")

            mx_buf = io.StringIO()
            with contextlib.redirect_stdout(mx_buf):
                rc = cli.main(["makex", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(mx_buf.getvalue())["open"])

            mxn1 = io.StringIO()
            with contextlib.redirect_stdout(mxn1):
                rc = cli.main(["makex-next", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            m1 = json.loads(mxn1.getvalue())
            self.assertEqual(m1["status"], "start_makex")
            self.assertEqual(m1["key"], "Space")
            self.assertEqual(m1["matched_item"], "Bronze bar")

            mxn2 = io.StringIO()
            with contextlib.redirect_stdout(mxn2):
                rc = cli.main(["makex-next", "--item", "Iron bar", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            m2 = json.loads(mxn2.getvalue())
            self.assertEqual(m2["status"], "start_makex")
            self.assertEqual(m2["key"], "2")
            self.assertEqual(m2["matched_item"], "Iron bar")

            # 4. JSON-RPC (ge.get/next, bank.get/next, makex.get/next) + MCP (6 new tools)
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("ge.get", {}, lambda r: r["open"] is True and r["mode"] == "offer_setup"),
                    ("ge.next", {"action": "collect"}, lambda r: r["status"] == "collect"),
                    ("bank.get", {"name": "logs"}, lambda r: r["open"] is True and len(r["visible_items"]) == 1),
                    ("bank.next", {"action": "withdraw", "item": "Logs", "qty": "all", "noted": True}, lambda r: r["status"] == "withdraw_item"),
                    ("makex.get", {}, lambda r: r["open"] is True and len(r["items"]) == 2),
                    ("makex.next", {}, lambda r: r["status"] == "start_makex" and r["key"] == "Space"),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        raw_rpc = resp.read().decode("utf-8")
                        self.assertNotIn(self.token, raw_rpc)
                        self.assertTrue(check(json.loads(raw_rpc)["result"]), f"RPC {method} failed: {raw_rpc}")
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_ge", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_ge_next", "arguments": {"action": "collect"}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_bank", "arguments": {"name": "logs"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "osrs_bank_next", "arguments": {"action": "withdraw", "item": "Logs", "qty": "all", "noted": True}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "osrs_makex", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "osrs_makex_next", "arguments": {"item": "Iron bar"}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertEqual(by_id[1]["mode"], "offer_setup")
            self.assertEqual(by_id[2]["status"], "collect")
            self.assertEqual(by_id[3]["visible_items"][0]["name"], "Logs")
            self.assertEqual(by_id[4]["status"], "withdraw_item")
            self.assertTrue(by_id[5]["open"])
            self.assertEqual(by_id[6]["key"], "2")
        finally:
            backend.close()

    def test_v032_scene_cache_varbit_diffs_sse_and_diff_transcript_cli_rpc_mcp(self) -> None:
        backend = self._make_backend()
        try:
            # 1. `/v1/entities` exposes `cache_hit` + `build_us` in CLI JSON and TUI text
            ent_buf = io.StringIO()
            with contextlib.redirect_stdout(ent_buf):
                rc = cli.main(["entities", "--name", "sedridor", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            ent = json.loads(ent_buf.getvalue())
            self.assertTrue(ent["cache_hit"])
            self.assertEqual(ent["build_us"], 145)

            ent_txt = io.StringIO()
            with contextlib.redirect_stdout(ent_txt):
                rc = cli.main(["entities", "--name", "sedridor"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertIn("cache_hit=True", ent_txt.getvalue())
            self.assertIn("build_us=145", ent_txt.getvalue())

            # 2. SSE `wait --until varbit_change=62` + `/v1/varbit-diffs` -> CLI `varbit-diffs`
            self.state["varbit_diffs"] = []
            self.state["sse_mode"] = "varbit_diff"
            w_buf = io.StringIO()
            with contextlib.redirect_stdout(w_buf):
                rc = cli.main(["wait", "--until", "varbit_change=62", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            w_res = json.loads(w_buf.getvalue())
            self.assertTrue(w_res["matched"])
            self.assertEqual(w_res["predicate"], "varbit_change=62")
            self.assertNotIn(self.token, w_buf.getvalue())

            vd_buf = io.StringIO()
            with contextlib.redirect_stdout(vd_buf):
                rc = cli.main(["varbit-diffs", "--since-tick", "0", "--limit", "10", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            vd_res = json.loads(vd_buf.getvalue())
            self.assertEqual(vd_res["source"], "rpc")
            self.assertEqual(len(vd_res["diffs"]), 1)
            self.assertEqual(vd_res["diffs"][0]["varbit_id"], 62)
            self.assertEqual(vd_res["diffs"][0]["new_val"], 1)

            # 3. `osrs-term record` emits 0 bytes on unchanged/idle ticks
            idle_log = Path(self.tmp.name) / "idle.log"
            idle_jsonl = Path(self.tmp.name) / "idle.jsonl"
            rec_idle = io.StringIO()
            with contextlib.redirect_stdout(rec_idle):
                rc = cli.main(
                    [
                        "record",
                        "--duration", "0.12",
                        "--poll-ms", "40",
                        "--out", str(idle_log),
                        "--jsonl", str(idle_jsonl),
                        "--json",
                    ],
                    backend=backend,
                )
            self.assertEqual(rc, 0)
            idle_summary = json.loads(rec_idle.getvalue())
            self.assertEqual(idle_summary["schema"], "osrs-terminal.transcript.v1")
            self.assertEqual(idle_summary["bytes_written"], 0)
            self.assertEqual(idle_summary["lines_written"], 0)
            self.assertEqual(idle_summary["estimated_kb_per_hr"], 0.0)
            self.assertEqual(idle_log.read_text(encoding="utf-8"), "")
            self.assertEqual(idle_jsonl.read_text(encoding="utf-8"), "")

            # 4. `osrs-term record` captures live state mutation with compact diff lines & estimated_kb_per_hr
            act_log = Path(self.tmp.name) / "active.log"
            act_jsonl = Path(self.tmp.name) / "active.jsonl"

            def _mutate_mid_record() -> None:
                time.sleep(0.06)
                self.state["tick"] += 1
                self.state["tile"] = [3107, 9571, 0]
                self.state["varbit_diffs"].append(
                    {"ts_ms": int(time.time() * 1000), "tick": self.state["tick"], "varbit_id": 62, "varp_id": 63, "old_val": 1, "new_val": 2}
                )

            mutator = threading.Thread(target=_mutate_mid_record, daemon=True)
            mutator.start()
            rec_act = io.StringIO()
            with contextlib.redirect_stdout(rec_act):
                rc = cli.main(
                    [
                        "record",
                        "--duration", "0.22",
                        "--poll-ms", "30",
                        "--out", str(act_log),
                        "--jsonl", str(act_jsonl),
                        "--json",
                    ],
                    backend=backend,
                )
            mutator.join(timeout=2)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, rec_act.getvalue())
            act_summary = json.loads(rec_act.getvalue())
            self.assertGreaterEqual(act_summary["lines_written"], 1)
            self.assertGreater(act_summary["bytes_written"], 0)
            self.assertGreater(act_summary["estimated_kb_per_hr"], 0.0)
            log_text = act_log.read_text(encoding="utf-8")
            self.assertIn("MOVE ", log_text)
            self.assertIn("VARBIT 62: 1->2", log_text)
            self.assertNotIn(self.token, log_text)
            jsonl_lines = [json.loads(l) for l in act_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertGreaterEqual(len(jsonl_lines), 1)
            self.assertIn("d", jsonl_lines[0])

            # 5. JSON-RPC (`varbits.diffs`, `transcript.record`) + MCP (`osrs_varbit_diffs`, `osrs_record_transcript`)
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("varbits.diffs", {"since_tick": 0, "limit": 10}, lambda r: len(r["diffs"]) >= 2),
                    ("transcript.record", {"duration_s": 0.05, "poll_interval_ms": 25}, lambda r: r["schema"] == "osrs-terminal.transcript.v1" and r["bytes_written"] == 0),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        raw_rpc = resp.read().decode("utf-8")
                        self.assertNotIn(self.token, raw_rpc)
                        self.assertTrue(check(json.loads(raw_rpc)["result"]), f"RPC {method} failed: {raw_rpc}")
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_varbit_diffs", "arguments": {"since_tick": 0, "limit": 10}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_record_transcript", "arguments": {"duration_s": 0.05, "poll_interval_ms": 25}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertGreaterEqual(len(by_id[1]["diffs"]), 2)
            self.assertEqual(by_id[2]["schema"], "osrs-terminal.transcript.v1")
            self.assertEqual(by_id[2]["bytes_written"], 0)
        finally:
            backend.close()

    def test_v033_spells_alch_prayer_loot_and_combat_end_to_end_cli_rpc_mcp(self) -> None:
        self.state["inventory_override"] = [
            {"slot": 0, "id": 561, "name": "Nature rune", "qty": 200, "stackable": True, "noted": False, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]},
            {"slot": 1, "id": 385, "name": "Shark", "qty": 1, "stackable": False, "noted": False, "actions": ["Eat", "Drop"], "slot_box": [605, 213, 36, 32]},
            {"slot": 11, "id": 1319, "name": "Rune 2h sword", "qty": 1, "stackable": False, "noted": True, "actions": ["Drop"], "slot_box": [689, 285, 36, 32]},
        ]
        self.state["extra_npcs"] = [
            {
                "id": 7206,
                "index": 42,
                "name": "Sand Crab",
                "combat_level": 15,
                "tile": [3106, 9571, 0],
                "actions": ["Attack"],
                "canvas_point": [295, 195],
                "clickbox": [280, 180, 30, 30],
                "hull_points": [[295, 195], [290, 190], [300, 190]],
                "in_viewport": True,
                "is_moving": False,
                "orientation": 0,
                "distance": 2,
                "pointer_in_hull": False,
            }
        ]
        backend = self._make_backend()
        try:
            # 1. `/v1/spells` -> `spells` & `spell-next high_alch` (slot-11 aligned + cooldown)
            sp_buf = io.StringIO()
            with contextlib.redirect_stdout(sp_buf):
                rc = cli.main(["spells", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, sp_buf.getvalue())
            self.assertEqual(json.loads(sp_buf.getvalue())["spellbook"], "standard")

            sn1 = io.StringIO()
            with contextlib.redirect_stdout(sn1):
                rc = cli.main(["spell-next", "high_alch", "--alch-slot", "11", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            s1 = json.loads(sn1.getvalue())
            self.assertEqual(s1["status"], "cast_on_item")
            self.assertTrue(s1["slot_aligned"])
            self.assertEqual(s1["target_slot"], 11)
            self.assertEqual(s1["spell_box"], [685, 315, 24, 24])
            self.assertEqual(s1["target_slot_box"], [689, 285, 36, 32])

            self.state["spells_override"] = {
                "spellbook": "standard",
                "magic_level": 60,
                "magic_boosted": 60,
                "magic_tab_open": True,
                "magic_tab_box": [692, 168, 33, 36],
                "alch_cooldown_ticks": 3,
                "spells": [{"name": "High Level Alchemy", "widget_id": 14286888, "box": [685, 315, 24, 24]}],
            }
            sn2 = io.StringIO()
            with contextlib.redirect_stdout(sn2):
                rc = cli.main(["spell-next", "high_alch", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            s2 = json.loads(sn2.getvalue())
            self.assertEqual(s2["status"], "cooldown")
            self.assertEqual(s2["wait_ticks"], 3)

            # 2. `/v1/prayer` -> `prayer` & `prayer-next` (quick + Protect from Melee)
            pr_buf = io.StringIO()
            with contextlib.redirect_stdout(pr_buf):
                rc = cli.main(["prayer", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(pr_buf.getvalue())["prayer_points"], 31)

            pn1 = io.StringIO()
            with contextlib.redirect_stdout(pn1):
                rc = cli.main(["prayer-next", "--quick", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            p1 = json.loads(pn1.getvalue())
            self.assertEqual(p1["status"], "toggle_quick_prayer")
            self.assertEqual(p1["click_box"], [540, 82, 26, 26])

            pn2 = io.StringIO()
            with contextlib.redirect_stdout(pn2):
                rc = cli.main(["prayer-next", "--pray", "Protect from Melee", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            p2 = json.loads(pn2.getvalue())
            self.assertEqual(p2["status"], "toggle_prayer")
            self.assertEqual(p2["prayer"], "Protect from Melee")
            self.assertEqual(p2["click_box"], [634, 290, 32, 32])

            # 3. `loot-next`: Mark of grace always beats higher GP; then GE/HA value wins
            self.state["ground_items_override"] = [
                {"id": 1319, "name": "Rune 2h sword", "qty": 1, "ha_price": 38400, "tile": [3105, 9571, 0], "distance": 1, "canvas_point": [265, 190]},
                {"id": 11849, "name": "Mark of grace", "qty": 1, "ha_price": 0, "tile": [3106, 9571, 0], "distance": 2, "canvas_point": [280, 192]},
            ]
            lt1 = io.StringIO()
            with contextlib.redirect_stdout(lt1):
                rc = cli.main(["loot-next", "--min-gp", "500", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            l1 = json.loads(lt1.getvalue())
            self.assertEqual(l1["status"], "loot")
            self.assertEqual(l1["item_name"], "Mark of grace")
            self.assertTrue(l1["always_priority"])

            self.state["ground_items_override"] = [
                {"id": 1319, "name": "Rune 2h sword", "qty": 1, "ha_price": 38400, "tile": [3105, 9571, 0], "distance": 1, "canvas_point": [265, 190]},
                {"id": 526, "name": "Bones", "qty": 1, "ha_price": 1, "tile": [3104, 9571, 0], "distance": 0, "canvas_point": [250, 180]},
            ]
            lt2 = io.StringIO()
            with contextlib.redirect_stdout(lt2):
                rc = cli.main(["loot-next", "--min-gp", "500", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            l2 = json.loads(lt2.getvalue())
            self.assertEqual(l2["status"], "loot")
            self.assertEqual(l2["item_name"], "Rune 2h sword")
            self.assertGreaterEqual(l2["est_value_gp"], 38400)

            # 4. `combat-next`: eat -> enable_prayer -> enable_spec -> attack
            self.state["interacting_override"] = None
            # 4a. Low HP -> eat first
            self.state["hp"] = 20
            cb1 = io.StringIO()
            with contextlib.redirect_stdout(cb1):
                rc = cli.main(["combat-next", "--target", "Sand Crab", "--eat-pct", "0.55", "--protect", "melee", "--spec-at", "50", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            c1 = json.loads(cb1.getvalue())
            self.assertEqual(c1["status"], "eat")
            self.assertEqual(c1["item_name"], "Shark")

            # 4b. Healthy HP, Protect from Melee off -> enable_prayer
            self.state["hp"] = 45
            cb2 = io.StringIO()
            with contextlib.redirect_stdout(cb2):
                rc = cli.main(["combat-next", "--target", "Sand Crab", "--eat-pct", "0.55", "--protect", "melee", "--spec-at", "50", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(cb2.getvalue())["status"], "enable_prayer")

            # 4c. Prayer active, spec >= 50% & not enabled -> enable_spec
            self.state["prayer_override"] = {
                "prayer_points": 31,
                "prayer_max": 43,
                "prayer_tab_open": True,
                "prayer_tab_box": [659, 168, 33, 36],
                "quick_prayer_active": False,
                "quick_prayer_orb_box": [540, 82, 26, 26],
                "active_prayers": ["PROTECT_FROM_MELEE"],
                "prayers": [{"name": "Protect from Melee", "active": True, "box": [634, 290, 32, 32]}],
            }
            cb3 = io.StringIO()
            with contextlib.redirect_stdout(cb3):
                rc = cli.main(["combat-next", "--target", "Sand Crab", "--eat-pct", "0.55", "--protect", "melee", "--spec-at", "50", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            c3 = json.loads(cb3.getvalue())
            self.assertEqual(c3["status"], "enable_spec")
            self.assertEqual(c3["click_box"], [540, 148, 26, 26])

            # 4d. Spec enabled -> attack Sand Crab
            self.state["special_attack_enabled"] = True
            cb4 = io.StringIO()
            with contextlib.redirect_stdout(cb4):
                rc = cli.main(["combat-next", "--target", "Sand Crab", "--eat-pct", "0.55", "--protect", "melee", "--spec-at", "50", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            c4 = json.loads(cb4.getvalue())
            self.assertEqual(c4["status"], "attack")
            self.assertEqual(c4["npc_name"], "Sand Crab")
            self.assertEqual(len(c4["aim_points"]), 3)

            # 5. JSON-RPC + MCP across all 6 new v0.3.3 endpoints/tools
            self.state["spells_override"] = None
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("spells.get", {}, lambda r: r["spellbook"] == "standard"),
                    ("spells.next", {"spell": "high_alch", "alch_slot": 11}, lambda r: r["status"] == "cast_on_item"),
                    ("prayer.get", {}, lambda r: r["prayer_points"] == 31),
                    ("prayer.next", {"quick": True}, lambda r: r["status"] == "toggle_quick_prayer"),
                    ("loot.next", {"min_value_gp": 500}, lambda r: r["status"] == "loot" and r["item_name"] == "Rune 2h sword"),
                    ("combat.next", {"target": "Sand Crab"}, lambda r: r["status"] == "attack" and r["npc_name"] == "Sand Crab"),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        raw_rpc = resp.read().decode("utf-8")
                        self.assertNotIn(self.token, raw_rpc)
                        self.assertTrue(check(json.loads(raw_rpc)["result"]), f"RPC {method} failed: {raw_rpc}")
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_spells", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_spell_next", "arguments": {"spell": "high_alch", "alch_slot": 11}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_prayer", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "osrs_prayer_next", "arguments": {"quick": True}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "osrs_loot_next", "arguments": {"min_value_gp": 500}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "osrs_combat_next", "arguments": {"target": "Sand Crab"}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertEqual(by_id[1]["spellbook"], "standard")
            self.assertEqual(by_id[2]["status"], "cast_on_item")
            self.assertEqual(by_id[3]["prayer_points"], 31)
            self.assertEqual(by_id[4]["status"], "toggle_quick_prayer")
            self.assertEqual(by_id[5]["item_name"], "Rune 2h sword")
            self.assertEqual(by_id[6]["npc_name"], "Sand Crab")
        finally:
            backend.close()

    def test_v034_equipment_teleport_next_and_ge_reprice_end_to_end_cli_rpc_mcp(self) -> None:
        self.state["tile"] = [3222, 3218, 0]  # Lumbridge
        self.state["equipment_override"] = [
            {
                "slot": 2,
                "slot_name": "amulet",
                "id": 1712,
                "name": "Amulet of glory(4)",
                "qty": 1,
                "actions": ["Edgeville", "Karamja", "Draynor Village", "Al Kharid", "Remove"],
                "slot_box": [626, 249, 36, 36],
            }
        ]
        self.state["inventory_override"] = [
            {"slot": 0, "id": 8013, "name": "Teleport to house", "qty": 5, "stackable": True, "noted": False, "actions": ["Break", "Outside", "Drop"], "slot_box": [563, 213, 36, 32]},
        ]
        self.state["ge_override"] = {
            "open": True,
            "mode": "overview",
            "collect_box": [410, 56, 82, 22],
            "slots": [
                {
                    "slot": 0,
                    "state": "BUYING",
                    "item_id": 385,
                    "item_name": "Shark",
                    "total_qty": 100,
                    "qty_sold": 10,
                    "price": 100,
                    "spent": 1000,
                    "slot_box": [32, 92, 110, 108],
                    "buy_box": None,
                    "sell_box": None,
                }
            ],
            "setup": {"active": False, "confirm_box": None, "back_box": None, "controls": []},
            "search_results": [],
            "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
            "inventory_coins": 500000,
        }
        backend = self._make_backend()
        try:
            # 1. `/v1/equipment` -> CLI `equipment --json`
            eq_buf = io.StringIO()
            with contextlib.redirect_stdout(eq_buf):
                rc = cli.main(["equipment", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, eq_buf.getvalue())
            eq = json.loads(eq_buf.getvalue())
            self.assertTrue(eq["equipment_tab_open"])
            self.assertEqual(eq["equipment"][0]["slot_name"], "amulet")
            self.assertEqual(eq["equipment"][0]["name"], "Amulet of glory(4)")
            self.assertIn("Draynor Village", eq["equipment"][0]["actions"])

            # 2. Worn Glory `teleport-next draynor --json`
            tp1_buf = io.StringIO()
            with contextlib.redirect_stdout(tp1_buf):
                rc = cli.main(["teleport-next", "draynor", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            tp1 = json.loads(tp1_buf.getvalue())
            self.assertEqual(tp1["status"], "teleport")
            self.assertEqual(tp1["next_action"]["item_source"], "equipment")
            self.assertEqual(tp1["next_action"]["option"], "Draynor Village")
            self.assertEqual(tp1["next_action"]["slot_box"], [626, 249, 36, 36])
            self.assertLess(tp1["query_ms"], 10.0)

            # 3. W330 House tab `teleport-next ardougne --json`
            tp2_buf = io.StringIO()
            with contextlib.redirect_stdout(tp2_buf):
                rc = cli.main(["teleport-next", "ardougne", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            tp2 = json.loads(tp2_buf.getvalue())
            self.assertEqual(tp2["status"], "teleport")
            self.assertEqual(tp2["next_action"]["mode"], "poh_tab")
            self.assertEqual(tp2["next_action"]["item_source"], "inventory")
            self.assertGreater(tp2["time_saved_s"], 50.0)

            # 4. `ge-reprice --offline --json` flags stale BUYING Shark offer
            rp_buf = io.StringIO()
            with contextlib.redirect_stdout(rp_buf):
                rc = cli.main(["ge-reprice", "--offline", "--bump", "5", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, rp_buf.getvalue())
            rp = json.loads(rp_buf.getvalue())
            self.assertEqual(rp["schema"], "osrs-terminal.ge_reprice.v1")
            self.assertEqual(rp["status"], "reprice_needed")
            self.assertEqual(rp["stale_count"], 1)
            self.assertEqual(rp["stale_offers"][0]["item_name"], "Shark")
            self.assertEqual(rp["stale_offers"][0]["abort_box"], [32, 92, 110, 108])
            self.assertGreater(rp["stale_offers"][0]["suggested_price"], 100)

            # 5. JSON-RPC (`equipment.get`, `teleport.next`, `ge.reprice`) + MCP (3 new tools -> 40 total)
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("equipment.get", {}, lambda r: r["equipment"][0]["slot_name"] == "amulet"),
                    ("teleport.next", {"dest": "draynor"}, lambda r: r["status"] == "teleport" and r["next_action"]["item_source"] == "equipment"),
                    ("ge.reprice", {"offline": True, "bump_pct": 5}, lambda r: r["status"] == "reprice_needed" and r["stale_count"] == 1),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        raw_rpc = resp.read().decode("utf-8")
                        self.assertNotIn(self.token, raw_rpc)
                        self.assertTrue(check(json.loads(raw_rpc)["result"]), f"RPC {method} failed: {raw_rpc}")
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_equipment", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_teleport_next", "arguments": {"dest": "ardougne"}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_ge_reprice", "arguments": {"offline": True, "bump_pct": 5}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertEqual(by_id[1]["equipment"][0]["name"], "Amulet of glory(4)")
            self.assertEqual(by_id[2]["next_action"]["mode"], "poh_tab")
            self.assertEqual(by_id[3]["stale_count"], 1)
        finally:
            backend.close()

    def test_v035_ge_batch_zero_screenshot_end_to_end_cli_rpc_mcp(self) -> None:
        backend = self._make_backend()
        try:
            def _empty_slots() -> list[dict[str, Any]]:
                return [
                    {
                        "slot": i,
                        "state": "EMPTY",
                        "item_id": 0,
                        "item_name": "",
                        "total_qty": 0,
                        "qty_sold": 0,
                        "price": 0,
                        "spent": 0,
                        "slot_box": [32 + (i % 4) * 116, 92 + (i // 4) * 114, 110, 108],
                        "buy_box": [40 + (i % 4) * 116, 130 + (i // 4) * 114, 44, 44],
                        "sell_box": [92 + (i % 4) * 116, 130 + (i // 4) * 114, 44, 44],
                    }
                    for i in range(8)
                ]

            def _run_batch(*extra: str) -> dict[str, Any]:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli.main(["ge-batch", "--item", "Teleport to house:10", "--bump", "5", *extra, "--json"], backend=backend)
                self.assertEqual(rc, 0)
                self.assertNotIn(self.token, buf.getvalue())
                return json.loads(buf.getvalue())

            # 1. overview -> open_slot
            self.state["ge_override"] = {
                "open": True,
                "mode": "overview",
                "collect_box": [410, 56, 82, 22],
                "collect_to_bank_box": [452, 56, 40, 22],
                "collect_to_inv_box": [410, 56, 40, 22],
                "slots": _empty_slots(),
                "setup": {"active": False, "confirm_box": None, "back_box": None, "controls": []},
                "search_results": [],
                "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
                "inventory_coins": 500000,
            }
            r1 = _run_batch()
            self.assertEqual(r1["batch_status"], "place_next")
            self.assertEqual(r1["step"]["status"], "open_slot")
            self.assertEqual(r1["step"]["click_box"], [40, 130, 44, 44])

            # 2. search with stale query -> type_search(needs_clear=True)
            self.state["ge_override"]["mode"] = "search"
            self.state["ge_override"]["input_prompt"] = {"open": True, "input_type": 14, "title": "What would you like to buy?", "value": "monkfish"}
            r2 = _run_batch()
            self.assertEqual(r2["batch_status"], "place_next")
            self.assertEqual(r2["step"]["status"], "type_search")
            self.assertTrue(r2["step"]["needs_clear"])
            self.assertEqual(r2["step"]["current_query"], "monkfish")

            # 3. offer_setup: choose_item -> set_quantity -> bump_price -> confirm(verified_draft=True)
            self.state["ge_override"]["mode"] = "offer_setup"
            self.state["ge_override"]["collect_box"] = None
            self.state["ge_override"]["collect_to_bank_box"] = None
            self.state["ge_override"]["collect_to_inv_box"] = None
            self.state["ge_override"]["input_prompt"] = {"open": False, "input_type": 0, "title": "", "value": ""}
            self.state["ge_override"]["setup"] = {
                "active": True,
                "selected_item_id": -1,
                "selected_item_name": None,
                "offer_type": "buy",
                "selected_slot": 0,
                "offer_qty": 0,
                "offer_price": 0,
                "guide_price": 0,
                "total_cost": 0,
                "choose_item_box": [82, 90, 40, 36],
                "qty_input_box": [188, 178, 36, 22],
                "price_input_box": [360, 178, 36, 22],
                "price_plus_5_box": [404, 178, 36, 22],
                "price_minus_5_box": [316, 178, 36, 22],
                "guide_price_box": [360, 148, 36, 22],
                "confirm_box": [184, 268, 152, 40],
                "back_box": [35, 276, 30, 23],
                "controls": [],
            }
            r3 = _run_batch()
            self.assertEqual(r3["step"]["status"], "choose_item")
            self.assertEqual(r3["step"]["click_box"], [82, 90, 40, 36])

            self.state["ge_override"]["setup"].update(
                {
                    "selected_item_id": 8013,
                    "selected_item_name": "Teleport to house",
                    "offer_qty": 1,
                    "offer_price": 1000,
                    "guide_price": 1000,
                    "total_cost": 1000,
                }
            )
            r4 = _run_batch()
            self.assertEqual(r4["step"]["status"], "set_quantity")
            self.assertEqual(r4["step"]["click_box"], [188, 178, 36, 22])

            self.state["ge_override"]["setup"].update({"offer_qty": 10, "total_cost": 10000})
            r5 = _run_batch()
            self.assertEqual(r5["step"]["status"], "bump_price")
            self.assertEqual(r5["step"]["click_box"], [404, 178, 36, 22])

            self.state["ge_override"]["setup"].update({"offer_price": 1050, "total_cost": 10500})
            r6 = _run_batch()
            self.assertEqual(r6["step"]["status"], "confirm")
            self.assertTrue(r6["step"]["verified_draft"])
            self.assertEqual(r6["step"]["draft"]["item_id"], 8013)
            self.assertEqual(r6["step"]["draft"]["qty"], 10)
            self.assertEqual(r6["step"]["draft"]["price"], 1050)
            self.assertEqual(r6["step"]["draft"]["total_cost"], 10500)
            self.assertEqual(r6["step"]["click_box"], [184, 268, 152, 40])

            # 4. Filled in offer_setup -> click_back -> overview collect_to_bank -> complete
            self.state["ge_override"]["slots"][0].update(
                {"state": "BOUGHT", "item_id": 8013, "item_name": "Teleport to house", "total_qty": 10, "qty_sold": 10, "price": 1050, "spent": 10500}
            )
            r7 = _run_batch()
            self.assertEqual(r7["batch_status"], "collect")
            self.assertEqual(r7["step"]["status"], "click_back")
            self.assertEqual(r7["step"]["click_box"], [35, 276, 30, 23])

            self.state["ge_override"]["mode"] = "overview"
            self.state["ge_override"]["collect_to_bank_box"] = [452, 56, 40, 22]
            self.state["ge_override"]["collect_to_inv_box"] = [410, 56, 40, 22]
            r8 = _run_batch()
            self.assertEqual(r8["batch_status"], "collect")
            self.assertEqual(r8["step"]["status"], "collect")
            self.assertEqual(r8["step"]["collect_target"], "bank")
            self.assertEqual(r8["step"]["click_box"], [452, 56, 40, 22])

            # 5. JSON-RPC `ge.batch` + MCP `osrs_ge_batch` (41 tools total)
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                body = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "ge.batch",
                        "params": {"items": [{"item": "Teleport to house", "qty": 10}], "to_bank": True, "default_bump_pct": 5},
                    }
                ).encode("utf-8")
                req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                with urlopen(req, timeout=3) as resp:
                    raw_rpc = resp.read().decode("utf-8")
                    self.assertNotIn(self.token, raw_rpc)
                    rpc_res = json.loads(raw_rpc)["result"]
                self.assertEqual(rpc_res["batch_status"], "collect")
                self.assertEqual(rpc_res["step"]["click_box"], [452, 56, 40, 22])
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            # Empty slots: `plan_ge_batch([])` -> complete; MCP `osrs_ge_batch` with active list -> place_next
            self.state["ge_override"]["slots"] = _empty_slots()
            self.assertEqual(backend.ge_batch([])["batch_status"], "complete")

            mcp_req = {
                "jsonrpc": "2.0",
                "id": 41,
                "method": "tools/call",
                "params": {"name": "osrs_ge_batch", "arguments": {"items": [{"item": "Teleport to house", "qty": 10}], "to_bank": True, "default_bump_pct": 10}},
            }
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO(json.dumps(mcp_req) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            mcp_res = json.loads(json.loads(mcp_out.getvalue().strip())["result"]["content"][0]["text"])
            self.assertEqual(mcp_res["batch_status"], "place_next")
            self.assertEqual(mcp_res["step"]["status"], "open_slot")
        finally:
            backend.close()

    def test_v036_poh_bank_batch_modals_and_shift_use_on_batch_cli_rpc_mcp(self) -> None:
        backend = self._make_backend()
        try:
            # 1. `/v1/poh`: house_board (visit_last + require_altar), portal_nexus, jewellery_box
            self.state["poh_override"] = {
                "mode": "house_board",
                "house_board": {
                    "open": True,
                    "visit_last_box": [340, 290, 120, 24],
                    "hosts": [
                        {"index": 0, "host_name": "MaxHost330", "gilded_altar": True, "nexus": True, "jewellery_box": True, "pool": True, "enter_box": [420, 110, 60, 18]},
                    ],
                },
                "portal_nexus": {"open": False, "entries": []},
                "jewellery_box": {"open": False, "entries": []},
            }
            p_buf = io.StringIO()
            with contextlib.redirect_stdout(p_buf):
                rc = cli.main(["poh", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, p_buf.getvalue())
            self.assertEqual(json.loads(p_buf.getvalue())["mode"], "house_board")

            pn1 = io.StringIO()
            with contextlib.redirect_stdout(pn1):
                rc = cli.main(["poh-next", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(pn1.getvalue())["status"], "visit_last")

            pn2 = io.StringIO()
            with contextlib.redirect_stdout(pn2):
                rc = cli.main(["poh-next", "--altar", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            r_altar = json.loads(pn2.getvalue())
            self.assertEqual(r_altar["status"], "enter_host")
            self.assertEqual(r_altar["host_name"], "MaxHost330")

            self.state["poh_override"] = {
                "mode": "portal_nexus",
                "house_board": {"open": False, "visit_last_box": None, "hosts": []},
                "portal_nexus": {"open": True, "entries": [{"key": "3", "label": "Ardougne", "box": [120, 150, 160, 18]}]},
                "jewellery_box": {"open": False, "entries": []},
            }
            pn3 = io.StringIO()
            with contextlib.redirect_stdout(pn3):
                rc = cli.main(["poh-next", "--target", "Ardougne", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            r_nex = json.loads(pn3.getvalue())
            self.assertEqual(r_nex["status"], "select_nexus")
            self.assertEqual(r_nex["key"], "3")

            self.state["poh_override"] = {
                "mode": "jewellery_box",
                "house_board": {"open": False, "visit_last_box": None, "hosts": []},
                "portal_nexus": {"open": False, "entries": []},
                "jewellery_box": {"open": True, "entries": [{"key": "a", "label": "Edgeville", "category": "Glory", "box": [140, 210, 130, 18]}]},
            }
            pn4 = io.StringIO()
            with contextlib.redirect_stdout(pn4):
                rc = cli.main(["poh-next", "--target", "Edgeville", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            r_jb = json.loads(pn4.getvalue())
            self.assertEqual(r_jb["status"], "select_jewellery")
            self.assertEqual(r_jb["key"], "a")

            # 2. `bank-batch` with `withdraw_x_value=14` reuse (`already_set_x=True`)
            self.state["inventory_override"] = [
                {"slot": 0, "id": 995, "name": "Coins", "qty": 500, "stackable": True, "noted": False, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]},
            ]
            self.state["bank_override"] = {
                "open": True,
                "withdraw_mode": "x",
                "withdraw_x_value": 14,
                "withdraw_as_note": False,
                "active_bank_tab": 0,
                "tabs": [{"index": 0, "name": "View all items", "box": [60, 40, 36, 32]}],
                "controls": {
                    "deposit_inventory_box": [430, 296, 36, 36],
                    "close_box": [482, 12, 21, 21],
                    "note_toggle_box": [126, 296, 48, 24],
                    "qty_x_box": [264, 296, 24, 24],
                },
                "visible_items": [
                    {"slot": 0, "id": 227, "name": "Vial of water", "qty": 100, "box": [73, 82, 36, 32]},
                ],
                "total_items": 1,
                "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
            }
            bb1 = io.StringIO()
            with contextlib.redirect_stdout(bb1):
                rc = cli.main(["bank-batch", "--item", "Vial of water:14", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(bb1.getvalue())["batch_status"], "deposit_all")

            self.state["inventory_override"] = []
            bb2 = io.StringIO()
            with contextlib.redirect_stdout(bb2):
                rc = cli.main(["bank-batch", "--item", "Vial of water:14", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            r_bb2 = json.loads(bb2.getvalue())
            self.assertEqual(r_bb2["batch_status"], "withdraw_next")
            self.assertTrue(r_bb2["already_set_x"])
            self.assertEqual(r_bb2["withdraw_x_value"], 14)

            # 3. `shift_drop_enabled=False` warning + `selected_widget` shortcut + `use_on_batch`
            self.state["shift_drop_enabled"] = False
            self.state["selected_widget"] = {"selected": True, "item_id": 227, "slot": 0, "name": "Vial of water"}
            self.state["inventory_override"] = [
                {"slot": 0, "id": 227, "name": "Vial of water", "qty": 1, "actions": ["Use", "Drop"], "slot_box": [563, 213, 36, 32]},
                {"slot": 1, "id": 227, "name": "Vial of water", "qty": 1, "actions": ["Use", "Drop"], "slot_box": [605, 213, 36, 32]},
                {"slot": 2, "id": 257, "name": "Ranarr weed", "qty": 1, "actions": ["Use", "Drop"], "slot_box": [647, 213, 36, 32]},
                {"slot": 3, "id": 257, "name": "Ranarr weed", "qty": 1, "actions": ["Use", "Drop"], "slot_box": [689, 213, 36, 32]},
            ]
            sd_buf = io.StringIO()
            with contextlib.redirect_stdout(sd_buf):
                rc = cli.main(["inv-next", "drop_all", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            sd_res = json.loads(sd_buf.getvalue())
            self.assertFalse(sd_res["shift_click"])
            self.assertEqual(sd_res["warning"], "shift_drop_disabled_in_settings")

            uo_buf = io.StringIO()
            with contextlib.redirect_stdout(uo_buf):
                rc = cli.main(["inv-next", "use_on", "--item", "Vial of water", "--target", "Ranarr weed", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(uo_buf.getvalue())["source_already_selected"])

            uob_buf = io.StringIO()
            with contextlib.redirect_stdout(uob_buf):
                rc = cli.main(["inv-next", "use_on_batch", "--item", "Vial of water", "--target", "Ranarr weed", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            uob = json.loads(uob_buf.getvalue())
            self.assertEqual(uob["status"], "ready")
            self.assertEqual(len(uob["batch_pairs"]), 2)

            # 4. `/v1/ui-modals` priority: in_cutscene (+ SSE cutscene_end) -> quest_scroll -> welcome_screen -> world_switcher 330 -> clear
            self.state["ui_modals_override"] = {
                "in_cutscene": True,
                "quest_scroll": {"open": True, "title": "You have completed Waterfall Quest!", "close_box": [470, 38, 22, 22]},
                "welcome_screen": {"open": True, "play_box": [275, 295, 220, 80]},
                "world_switcher": {
                    "open": True,
                    "current_world": 302,
                    "worlds": [
                        {
                            "world": 330,
                            "members": True,
                            "players": 1400,
                            "activity": "House Party",
                            "world_types": ["MEMBERS"],
                            "metadata_source": "world_list",
                            "box": [560, 240, 150, 16],
                        }
                    ],
                },
            }
            m1 = io.StringIO()
            with contextlib.redirect_stdout(m1):
                rc = cli.main(["modal-next", "--world", "330", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(m1.getvalue())["status"], "wait_cutscene")

            # SSE `wait --until cutscene_end` flips in_cutscene -> False
            self.state["sse_mode"] = "cutscene_end"
            wc = io.StringIO()
            with contextlib.redirect_stdout(wc):
                rc = cli.main(["wait", "--until", "cutscene_end", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(wc.getvalue())["matched"])

            m2 = io.StringIO()
            with contextlib.redirect_stdout(m2):
                rc = cli.main(["modal-next", "--world", "330", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(m2.getvalue())["status"], "close_quest_scroll")

            self.state["ui_modals_override"]["quest_scroll"]["open"] = False
            m3 = io.StringIO()
            with contextlib.redirect_stdout(m3):
                rc = cli.main(["modal-next", "--world", "330", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(m3.getvalue())["status"], "click_play")

            self.state["ui_modals_override"]["welcome_screen"]["open"] = False
            m4 = io.StringIO()
            with contextlib.redirect_stdout(m4):
                rc = cli.main(["modal-next", "--world", "330", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            r_m4 = json.loads(m4.getvalue())
            self.assertEqual(r_m4["status"], "select_world")
            self.assertEqual(r_m4["world"], 330)
            self.assertEqual(r_m4["click_box"], [560, 240, 150, 16])

            # 5. JSON-RPC (`poh.get/next`, `bank.batch`, `modals.get/next`) + MCP (5 new tools -> 46 total)
            self.state["inventory_override"] = []
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("poh.get", {}, lambda r: r["mode"] == "jewellery_box"),
                    ("poh.next", {"target": "Edgeville"}, lambda r: r["status"] == "select_jewellery"),
                    ("bank.batch", {"items": [{"item": "Vial of water", "qty": 14}], "deposit_first": False}, lambda r: r["batch_status"] == "withdraw_next" and r["already_set_x"]),
                    ("modals.get", {"world": 330}, lambda r: r["world_switcher"]["worlds"][0]["world"] == 330),
                    ("modals.next", {"target_world": 330}, lambda r: r["status"] == "select_world"),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        raw_rpc = resp.read().decode("utf-8")
                        self.assertNotIn(self.token, raw_rpc)
                        self.assertTrue(check(json.loads(raw_rpc)["result"]), f"RPC {method} failed: {raw_rpc}")
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_poh", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_poh_next", "arguments": {"target": "Edgeville"}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_bank_batch", "arguments": {"items": [{"item": "Vial of water", "qty": 14}], "deposit_first": False}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "osrs_modals", "arguments": {"world": 330}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "osrs_modal_next", "arguments": {"target_world": 330}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertEqual(by_id[1]["mode"], "jewellery_box")
            self.assertEqual(by_id[2]["status"], "select_jewellery")
            self.assertEqual(by_id[3]["batch_status"], "withdraw_next")
            self.assertEqual(by_id[4]["world_switcher"]["worlds"][0]["world"], 330)
            self.assertEqual(by_id[5]["status"], "select_world")
        finally:
            backend.close()

    def test_v037_quest_travel_uis_end_to_end_cli_rpc_mcp(self) -> None:
        backend = self._make_backend()
        try:
            # 1. Fairy Ring: travel_log direct click -> dial rotation -> click_confirm
            self.state["travel_ui_override"] = {
                "active_ui": "fairy_ring",
                "fairy_ring": {
                    "open": True,
                    "current_code": "AIP",
                    "dials": {
                        "left": {"varbit": 3985, "raw": 0, "letter": "A", "cw_box": [70, 180, 40, 28], "ccw_box": [115, 180, 40, 28]},
                        "middle": {"varbit": 3986, "raw": 0, "letter": "I", "cw_box": [210, 180, 40, 28], "ccw_box": [255, 180, 40, 28]},
                        "right": {"varbit": 3987, "raw": 0, "letter": "P", "cw_box": [350, 180, 40, 28], "ccw_box": [395, 180, 40, 28]},
                    },
                    "confirm_box": [196, 268, 120, 32],
                    "travel_log_open": True,
                    "travel_log_entries": [{"code": "DKR", "label": "Edgeville", "favorite": True, "box": [560, 220, 150, 18]}],
                },
                "spirit_tree": {"open": False, "title": "", "options": []},
                "glider": {"open": False, "destinations": []},
                "charter": {"open": False, "destinations": []},
            }
            tu_buf = io.StringIO()
            with contextlib.redirect_stdout(tu_buf):
                rc = cli.main(["travel-ui", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, tu_buf.getvalue())
            self.assertEqual(json.loads(tu_buf.getvalue())["active_ui"], "fairy_ring")

            # Travel log hit -> click_travel_log
            fn1 = io.StringIO()
            with contextlib.redirect_stdout(fn1):
                rc = cli.main(["travel-ui-next", "--target", "Edgeville", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            r1 = json.loads(fn1.getvalue())
            self.assertEqual(r1["status"], "click_travel_log")
            self.assertEqual(r1["code"], "DKR")
            self.assertEqual(r1["click_box"], [560, 220, 150, 18])

            # Not in travel log (CKS) -> minimal dial rotation <= 2 clicks per dial
            fn2 = io.StringIO()
            with contextlib.redirect_stdout(fn2):
                rc = cli.main(["travel-ui-next", "--target", "CKS", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            r2 = json.loads(fn2.getvalue())
            self.assertEqual(r2["status"], "turn_dial")
            self.assertEqual(r2["code"], "CKS")
            self.assertLessEqual(r2["clicks"], 2)

            # Already dialled to DKR -> click_confirm
            self.state["travel_ui_override"]["fairy_ring"]["current_code"] = "DKR"
            self.state["travel_ui_override"]["fairy_ring"]["dials"]["left"].update({"raw": 1, "letter": "D"})
            self.state["travel_ui_override"]["fairy_ring"]["dials"]["middle"].update({"raw": 2, "letter": "K"})
            self.state["travel_ui_override"]["fairy_ring"]["dials"]["right"].update({"raw": 2, "letter": "R"})
            fn3 = io.StringIO()
            with contextlib.redirect_stdout(fn3):
                rc = cli.main(["travel-ui-next", "DKR", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            r3 = json.loads(fn3.getvalue())
            self.assertEqual(r3["status"], "click_confirm")
            self.assertEqual(r3["click_box"], [196, 268, 120, 32])

            # 2. Spirit Tree (Widget 187) -> press_key
            self.state["travel_ui_override"] = {
                "active_ui": "spirit_tree",
                "fairy_ring": {"open": False, "current_code": "DKR", "dials": {}, "confirm_box": None, "travel_log_open": False, "travel_log_entries": []},
                "spirit_tree": {"open": True, "title": "Spirit Tree Locations", "options": [{"hotkey": "1", "label": "Tree Gnome Village", "enabled": True, "box": [120, 140, 220, 18]}]},
                "glider": {"open": False, "destinations": []},
                "charter": {"open": False, "destinations": []},
            }
            st_buf = io.StringIO()
            with contextlib.redirect_stdout(st_buf):
                rc = cli.main(["travel-ui-next", "--target", "Tree Gnome Village", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            rst = json.loads(st_buf.getvalue())
            self.assertEqual(rst["status"], "press_key")
            self.assertEqual(rst["key"], "1")

            # 3. Gnome Glider (Widget 138) -> click_destination
            self.state["travel_ui_override"] = {
                "active_ui": "glider",
                "fairy_ring": {"open": False, "current_code": "DKR", "dials": {}, "confirm_box": None, "travel_log_open": False, "travel_log_entries": []},
                "spirit_tree": {"open": False, "title": "", "options": []},
                "glider": {"open": True, "destinations": [{"name": "Kar-Hewo", "location": "Al Kharid", "code": "Kar-Hewo", "box": [310, 210, 60, 40]}]},
                "charter": {"open": False, "destinations": []},
            }
            gl_buf = io.StringIO()
            with contextlib.redirect_stdout(gl_buf):
                rc = cli.main(["travel-ui-next", "--target", "Al Kharid", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            rgl = json.loads(gl_buf.getvalue())
            self.assertEqual(rgl["status"], "click_destination")
            self.assertEqual(rgl["click_box"], [310, 210, 60, 40])

            # 4. Charter Ship (Widget 72): click_destination (enough coins) & insufficient_coins
            self.state["travel_ui_override"] = {
                "active_ui": "charter",
                "fairy_ring": {"open": False, "current_code": "DKR", "dials": {}, "confirm_box": None, "travel_log_open": False, "travel_log_entries": []},
                "spirit_tree": {"open": False, "title": "", "options": []},
                "glider": {"open": False, "destinations": []},
                "charter": {"open": True, "destinations": [{"name": "Brimhaven", "fare_gp": 1600, "enabled": True, "box": [180, 190, 90, 22]}]},
            }
            self.state["inventory_override"] = [
                {"slot": 0, "id": 995, "name": "Coins", "qty": 5000, "stackable": True, "noted": False, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]},
            ]
            ch1 = io.StringIO()
            with contextlib.redirect_stdout(ch1):
                rc = cli.main(["travel-ui-next", "--target", "Brimhaven", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(ch1.getvalue())["status"], "click_destination")

            self.state["inventory_override"] = [
                {"slot": 0, "id": 995, "name": "Coins", "qty": 200, "stackable": True, "noted": False, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]},
            ]
            ch2 = io.StringIO()
            with contextlib.redirect_stdout(ch2):
                rc = cli.main(["travel-ui-next", "--target", "Brimhaven", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(ch2.getvalue())["status"], "insufficient_coins")

            # 5. JSON-RPC (`travel_ui.get`, `travel_ui.next`) + MCP (`osrs_travel_ui`, `osrs_travel_ui_next` -> 48 tools)
            self.state["inventory_override"] = [
                {"slot": 0, "id": 995, "name": "Coins", "qty": 5000, "stackable": True, "noted": False, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]},
            ]
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("travel_ui.get", {}, lambda r: r["active_ui"] == "charter"),
                    ("travel_ui.next", {"target": "Brimhaven"}, lambda r: r["status"] == "click_destination" and r["fare_gp"] == 1600),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        raw_rpc = resp.read().decode("utf-8")
                        self.assertNotIn(self.token, raw_rpc)
                        self.assertTrue(check(json.loads(raw_rpc)["result"]), f"RPC {method} failed: {raw_rpc}")
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_travel_ui", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_travel_ui_next", "arguments": {"target": "Brimhaven"}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertEqual(by_id[1]["active_ui"], "charter")
            self.assertEqual(by_id[2]["status"], "click_destination")
        finally:
            backend.close()

    def test_v039_farming_shop_clue_anvil_slayer_minigame_and_plane_wait_cli_rpc_mcp(self) -> None:
        backend = self._make_backend()
        try:
            # 1. `/v1/farming-state` -> `farming`, `farm-next` (harvest), `farm-next --birdhouses` (dismantle)
            self.state["farming_override"] = {
                "region_id": 11062,
                "patches": [
                    {"slot": "herb", "varbit": 4774, "raw": 8, "state": "ready", "crop": "Ranarr", "stage": 8},
                    {"slot": "flower", "varbit": 4773, "raw": 0, "state": "empty", "crop": None, "stage": 0},
                ],
                "birdhouses": [
                    {"location": "verdant_south", "varp": 1626, "raw": 15, "state": "ready", "tier": "Maple"},
                    {"location": "verdant_north", "varp": 1627, "raw": 14, "state": "seeded", "tier": "Maple"},
                ],
            }
            fm_buf = io.StringIO()
            with contextlib.redirect_stdout(fm_buf):
                rc = cli.main(["farming", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertNotIn(self.token, fm_buf.getvalue())
            self.assertEqual(json.loads(fm_buf.getvalue())["region_id"], 11062)

            fn1 = io.StringIO()
            with contextlib.redirect_stdout(fn1):
                rc = cli.main(["farm-next", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(fn1.getvalue())["status"], "harvest")

            fn2 = io.StringIO()
            with contextlib.redirect_stdout(fn2):
                rc = cli.main(["farm-next", "--birdhouses", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            rbh = json.loads(fn2.getvalue())
            self.assertEqual(rbh["status"], "dismantle_birdhouse")
            self.assertEqual(rbh["location"], "verdant_south")

            # 2. `/v1/makex` Smithing Anvil (Group 312)
            self.state["makex_override"] = {
                "open": True,
                "interface": "anvil",
                "title": "What would you like to make?",
                "bar_count": 5,
                "qty_mode": "all",
                "items": [
                    {"index": 1, "key": "1", "item_id": 1075, "name": "Bronze platelegs", "bars_required": 3, "eligible": True, "box": [120, 140, 48, 48], "is_default_space": False},
                ],
            }
            anv_buf = io.StringIO()
            with contextlib.redirect_stdout(anv_buf):
                rc = cli.main(["makex-next", "--item", "Bronze platelegs", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            ranv = json.loads(anv_buf.getvalue())
            self.assertEqual(ranv["status"], "click_craft")
            self.assertEqual(ranv["click_box"], [120, 140, 48, 48])

            # 3. `/v1/shop` (Group 300) -> `shop` & `shop-next --action buy --item Feather --qty 50`
            self.state["shop_override"] = {
                "open": True,
                "title": "Gerrant's Fishy Business",
                "buy_mode": 50,
                "items": [
                    {"slot": 0, "item_id": 314, "name": "Feather", "qty": 1000, "box": [84, 96, 36, 32]},
                ],
            }
            sh_buf = io.StringIO()
            with contextlib.redirect_stdout(sh_buf):
                rc = cli.main(["shop-next", "--action", "buy", "--item", "Feather", "--qty", "50", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            rsh = json.loads(sh_buf.getvalue())
            self.assertEqual(rsh["status"], "buy_item")
            self.assertEqual(rsh["option"], "Buy 50")
            self.assertEqual(rsh["click_box"], [84, 96, 36, 32])

            # 4. `/v1/clue` 5x5 Sliding Puzzle Box (Group 306) -> `clue-next` deterministic click_box
            # 2 moves away from solved: swap blank(24) <- 23 <- 22
            tiles = list(range(24)) + [-1]
            tiles[24], tiles[23] = tiles[23], tiles[24]
            tiles[23], tiles[22] = tiles[22], tiles[23]
            tile_boxes = [[100 + (i % 5) * 40, 60 + (i // 5) * 40, 36, 36] for i in range(25)]
            self.state["clue_override"] = {
                "open": True,
                "kind": "puzzle_box",
                "text_lines": [],
                "map_widget_id": None,
                "puzzle": {"tiles": tiles, "empty_index": 22, "tile_boxes": tile_boxes},
            }
            cl_buf = io.StringIO()
            with contextlib.redirect_stdout(cl_buf):
                rc = cli.main(["clue-next", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            rcl = json.loads(cl_buf.getvalue())
            self.assertEqual(rcl["status"], "click_puzzle_tile")
            self.assertEqual(rcl["next_tile_index"], 23)
            self.assertEqual(rcl["click_box"], tile_boxes[23])
            self.assertEqual(rcl["remaining_moves"], 2)

            # 5. `/v1/player` Slayer task + `/v1/travel-ui` Minigame Tab + SSE `wait --until plane=1`
            pl_buf = io.StringIO()
            with contextlib.redirect_stdout(pl_buf):
                rc = cli.main(["player", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            rpl = json.loads(pl_buf.getvalue())
            self.assertEqual(rpl["slayer"]["remaining"], 42)
            self.assertEqual(rpl["slayer"]["master_name"], "Vannaka")

            self.state["travel_ui_override"] = {
                "active_ui": "minigame_tab",
                "fairy_ring": {"open": False, "current_code": "AIP", "dials": {}, "confirm_box": None, "travel_log_open": False, "travel_log_entries": []},
                "spirit_tree": {"open": False, "title": "", "options": []},
                "glider": {"open": False, "destinations": []},
                "charter": {"open": False, "destinations": []},
                "minigame_tab": {
                    "open": True,
                    "selected_activity": "Pest Control",
                    "dropdown_box": [570, 220, 140, 20],
                    "teleport_box": [580, 420, 120, 24],
                    "cooldown_s": 0,
                    "activities": [{"name": "Pest Control", "box": [570, 240, 140, 16]}],
                },
            }
            mg_buf = io.StringIO()
            with contextlib.redirect_stdout(mg_buf):
                rc = cli.main(["travel-ui-next", "--target", "Pest Control", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            rmg = json.loads(mg_buf.getvalue())
            self.assertEqual(rmg["status"], "click_teleport")
            self.assertEqual(rmg["click_box"], [580, 420, 120, 24])

            self.state["tile"] = [3104, 9571, 0]
            self.state["sse_mode"] = "plane_change"
            wp_buf = io.StringIO()
            with contextlib.redirect_stdout(wp_buf):
                rc = cli.main(["wait", "--until", "plane=1", "--timeout", "3", "--json"], backend=backend)
            self.assertEqual(rc, 0)
            rwp = json.loads(wp_buf.getvalue())
            self.assertTrue(rwp["matched"])
            self.assertEqual(rwp["predicate"], "plane=1")

            # 6. JSON-RPC (`farming.get/next`, `shop.get/next`, `clue.get/next`) + MCP (6 new tools -> 54 total)
            rpc_srv = rpc_server.create_rpc_server(backend, host="127.0.0.1", port=0)
            rpc_port = rpc_srv.server_address[1]
            rpc_t = threading.Thread(target=rpc_srv.serve_forever, daemon=True)
            rpc_t.start()
            try:
                for method, params, check in (
                    ("farming.get", {}, lambda r: r["region_id"] == 11062),
                    ("farming.next", {"birdhouses": True}, lambda r: r["status"] == "dismantle_birdhouse"),
                    ("shop.get", {}, lambda r: r["open"] is True),
                    ("shop.next", {"action": "buy", "item": "Feather", "qty": 50}, lambda r: r["status"] == "buy_item"),
                    ("clue.get", {}, lambda r: r["kind"] == "puzzle_box"),
                    ("clue.next", {}, lambda r: r["status"] == "click_puzzle_tile" and r["next_tile_index"] == 23),
                ):
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                    req = Request(f"http://127.0.0.1:{rpc_port}/rpc", data=body, method="POST", headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=3) as resp:
                        raw_rpc = resp.read().decode("utf-8")
                        self.assertNotIn(self.token, raw_rpc)
                        self.assertTrue(check(json.loads(raw_rpc)["result"]), f"RPC {method} failed: {raw_rpc}")
            finally:
                rpc_srv.shutdown()
                rpc_srv.server_close()
                rpc_t.join(timeout=2)

            mcp_reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "osrs_farming", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "osrs_farm_next", "arguments": {"birdhouses": True}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_shop", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "osrs_shop_next", "arguments": {"action": "buy", "item": "Feather", "qty": 50}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "osrs_clue", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "osrs_clue_next", "arguments": {}}},
            ]
            mcp_out = io.StringIO()
            self.assertEqual(
                mcp_server.run_mcp_stdio(backend, stdin=io.StringIO("\n".join(json.dumps(r) for r in mcp_reqs) + "\n"), stdout=mcp_out),
                0,
            )
            self.assertNotIn(self.token, mcp_out.getvalue())
            by_id = {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in (json.loads(l) for l in mcp_out.getvalue().splitlines() if l.strip())}
            self.assertEqual(by_id[1]["region_id"], 11062)
            self.assertEqual(by_id[2]["status"], "dismantle_birdhouse")
            self.assertTrue(by_id[3]["open"])
            self.assertEqual(by_id[4]["option"], "Buy 50")
            self.assertEqual(by_id[5]["kind"], "puzzle_box")
            self.assertEqual(by_id[6]["next_tile_index"], 23)
        finally:
            backend.close()


if __name__ == "__main__":
    unittest.main()
