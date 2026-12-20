"""Unit tests for osrs-terminal bridge/backend layer (Python 3.12 stdlib only)."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import struct
import tempfile
import threading
import time
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from osrs_terminal import (
    DialogueCache,
    DiffTranscriptRecorder,
    NpcEncounterTracker,
    QUEST_DIALOGUE_PRESETS,
    TRAVEL_HUBS,
    __version__,
    format_diff_line,
    load_trace_frames,
    plan_bank_batch,
    plan_bank_step,
    plan_combat_step,
    plan_dialogue_step,
    plan_ge_batch,
    plan_ge_reprice,
    plan_ge_step,
    plan_inventory_op,
    plan_loot_step,
    plan_makex_step,
    plan_object_interact,
    plan_poh_step,
    plan_prayer_step,
    plan_spell_step,
    plan_teleport_route,
    plan_ui_modal_step,
    record_transcript,
    replay_npc_targeting,
)
from osrs_terminal.atlas_adapter import AtlasAdapter
from osrs_terminal.backend import LiveBackend, compute_ge_tax
from osrs_terminal.dialogue import normalize_dialogue
from osrs_terminal.scorecard import ScorecardTracker, run_scorecard
from osrs_terminal.live_bridge import (
    TraceTailer,
    WikiSyncClient,
    build_handshake_request,
    compute_accept_key,
    encode_ws_frame,
    fetch_wikisync_snapshot,
    read_tail_jsonl,
    recv_ws_frame,
    sanitize_wikisync_payload,
    verify_handshake_response,
)
from osrs_terminal.models import (
    COL_LOC,
    COL_WALL_E,
    COL_WALL_W,
    LANDMARKS,
    WorldSnapshot,
    decode_collision_flags,
)
from osrs_terminal.rpc_client import RuneLiteRpcClient


def _build_synthetic_atlas(db_path: Path) -> None:
    """Create a minimal Atlas SQLite DB matching /tmp/freerunescape-atlas/atlas.sqlite schema."""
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
        [
            ("schema_version", "freerunescape.atlas.v1"),
            ("regions_decoded", "1"),
            ("world_pois_stored", "3"),
            ("items", "2"),
        ],
    )
    conn.executemany(
        "INSERT INTO items (id, name, high_alch, ge_tradeable, members) VALUES (?, ?, ?, ?, ?)",
        [
            (4151, "Abyssal whip", 72000, 1, 1),
            (1265, "Bronze pickaxe", 1, 1, 0),
        ],
    )
    conn.execute("INSERT INTO npcs (id, name) VALUES (?, ?)", (815, "Duke Horacio"))
    conn.execute("INSERT INTO locs (id, name) VALUES (?, ?)", (10355, "Bank booth"))

    # Region 12850 (rx=50, rz=50 -> x=3200..3263, y=3200..3263)
    # Build a vertical wall at x=3224, y=3217..3220 (blocked by COL_LOC) with an opening at y=3221
    flags = [0] * 4096
    safe = bytearray(4096)
    for wy in range(3217, 3221):
        lx, ly = 3224 - 3200, wy - 3200
        flags[lx * 64 + ly] = COL_LOC
    # Also place a directional east wall on (3220, 3218)
    flags[(3220 - 3200) * 64 + (3218 - 3200)] = COL_WALL_E
    flags[(3221 - 3200) * 64 + (3218 - 3200)] = COL_WALL_W
    safe[(3222 - 3200) * 64 + (3218 - 3200)] = 0x03  # safe_1x1 + safe_2x2

    col_blob = zlib.compress(struct.pack("<4096I", *flags))
    safe_blob = zlib.compress(bytes(safe))

    conn.execute(
        """INSERT INTO regions (region_id, plane, region_x, region_z, min_x, min_z, area_label, col_flags_zlib, safespot_zlib)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (12850, 0, 50, 50, 3200, 3200, "Lumbridge Test Zone", col_blob, safe_blob),
    )

    conn.executemany(
        """INSERT INTO world_pois (region_id, plane, world_x, world_y, loc_id, name, category, actions_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (12850, 0, 3225, 3219, 10355, "Bank booth", "bank", '["Bank", "Collect"]'),
            (12850, 0, 3226, 3219, 10355, "Bank booth", "bank", '["Bank", "Collect"]'),  # clustered duplicate
            (12850, 0, 3243, 3207, 409, "Altar", "altar", '["Pray-at"]'),
        ],
    )

    conn.executemany(
        "INSERT INTO search_fts (kind, entity_id, title, subtitle, body) VALUES (?, ?, ?, ?, ?)",
        [
            ("item", 4151, "Abyssal whip", "Item #4151", "A weapon from the abyss."),
            ("npc", 815, "Duke Horacio", "NPC #815", "Duke of Lumbridge"),
            ("loc", 10355, "Bank booth", "Loc #10355", "Bank Collect"),
        ],
    )
    conn.commit()
    conn.close()


class TestMockMode(unittest.TestCase):
    def test_mock_backend_contract(self) -> None:
        with LiveBackend(mode="mock") as backend:
            health = backend.health()
            self.assertTrue(health["ok"])
            self.assertEqual(health["source"], "mock")
            self.assertTrue(health["connected"])
            self.assertTrue(health["logged_in"])

            snap = backend.snapshot()
            self.assertIsInstance(snap, WorldSnapshot)
            d = snap.to_dict()
            expected_keys = {
                "source",
                "connected",
                "logged_in",
                "stale_ms",
                "tick",
                "world",
                "area_label",
                "player",
                "skills",
                "inventory",
                "equipment",
                "ge_offers",
                "npcs",
                "objects",
                "ground_items",
                "menu",
                "dialogue",
                "window",
                "recent_events",
                "client_pointer",
                "last_selection",
                "input_prompt",
                "recent_chat",
                "dismissible_npcs",
                "combat",
                "inventory_meta",
                "active_tab",
                "tabs",
                "recent_xp_drops",
                "makex",
                "recent_varbit_diffs",
                "ui_modals",
                "safe_poh",
            }
            self.assertEqual(__version__, "0.3.12")
            self.assertEqual(set(d.keys()), expected_keys)
            self.assertFalse(d["safe_poh"])
            self.assertEqual(d["source"], "mock")
            self.assertIn("hp", d["player"])
            self.assertIn("run_energy", d["player"])
            self.assertIn("open", d["menu"])
            self.assertIn("open", d["dialogue"])

            ents = backend.entities(radius=20)
            self.assertEqual(set(ents.keys()), {"npcs", "objects", "ground_items"})
            self.assertGreaterEqual(len(ents["npcs"]), 1)

            ox, oy, grid = backend.collision_grid(radius_x=14, radius_y=7)
            self.assertEqual(ox, snap.player["x"] - 14)
            self.assertEqual(oy, snap.player["y"] - 7)
            self.assertEqual(len(grid), 15)
            self.assertEqual(len(grid[0]), 29)
            self.assertTrue(all(cell == 0 for row in grid for cell in row))

            pois = backend.nearest_poi("bank", limit=3)
            self.assertGreaterEqual(len(pois), 1)
            self.assertEqual(pois[0]["category"], "bank")

            hits = backend.search_atlas("whip", limit=5)
            self.assertGreaterEqual(len(hits), 1)
            self.assertEqual(hits[0]["id"], 4151)

            tile = backend.inspect_tile(3222, 3218)
            self.assertEqual(tile["x"], 3222)
            self.assertEqual(tile["y"], 3218)
            self.assertEqual(tile["area_label"], "Lumbridge Castle")

            # Verify all required landmarks route cleanly
            for landmark in (
                "lumbridge",
                "varrock",
                "grand_exchange",
                "falador",
                "draynor",
                "alkharid",
                "edgeville",
                "wizards_tower",
            ):
                self.assertIn(landmark, LANDMARKS)
                route = backend.plan_route(landmark)
                self.assertTrue(route["ok"], f"Failed route for {landmark}")
                self.assertTrue(route["waypoints"])

            price = backend.ge_price("Abyssal whip", offline=True)
            self.assertTrue(price["ok"])
            self.assertEqual(price["item_id"], 4151)
            self.assertEqual(price["source"], "offline_mock")
            self.assertGreater(price["high"], 0)
            self.assertEqual(price["ge_tax"], compute_ge_tax(price["high"], item_id=4151))

    def test_invalid_mode_raises(self) -> None:
        with self.assertRaises(ValueError):
            LiveBackend(mode="bogus")


class TestTraceTailer(unittest.TestCase):
    def test_large_file_seek_and_full_schema_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trace_dir = Path(tmp)
            trace_file = trace_dir / "npc-target-1795758456218-test.jsonl"
            now_ms = int(time.time() * 1000)

            # Write >150 KiB of old padding records so seek-near-EOF must skip the head
            with trace_file.open("w", encoding="utf-8") as fh:
                for i in range(1200):
                    fh.write(
                        json.dumps(
                            {
                                "schema": "freerunescape.npc-target.v1",
                                "ts_ms": now_ms - 600_000 + i,
                                "tick": i,
                                "event": "sample",
                                "logged_in": True,
                                "player_tile": [3000, 3000, 0],
                                "pad": "x" * 120,
                            }
                        )
                        + "\n"
                    )
                # Write GE offer event + menu_selected + final sample near EOF
                fh.write(
                    json.dumps(
                        {
                            "schema": "freerunescape.npc-target.v1",
                            "ts_ms": now_ms - 500,
                            "tick": 30234,
                            "event": "ge_offer_changed",
                            "logged_in": True,
                            "slot": 0,
                            "state": "BUYING",
                            "item_id": 4151,
                            "total_quantity": 2,
                            "quantity_sold": 1,
                            "price": 1500000,
                            "spent": 1500000,
                        }
                    )
                    + "\n"
                )
                fh.write(
                    json.dumps(
                        {
                            "schema": "freerunescape.npc-target.v1",
                            "ts_ms": now_ms - 250,
                            "tick": 30235,
                            "event": "menu_selected",
                            "logged_in": True,
                            "action_type": "NPC_FIRST_OPTION",
                            "option": "Talk-to",
                        }
                    )
                    + "\n"
                )
                fh.write(
                    json.dumps(
                        {
                            "schema": "freerunescape.npc-target.v1",
                            "ts_ms": now_ms - 100,
                            "tick": 30236,
                            "event": "sample",
                            "target_name": "Duke Horacio",
                            "logged_in": True,
                            "player_tile": [3209, 3223, 1],
                            "player_vitals": {
                                "hp": 11,
                                "base_hp": 11,
                                "run_energy_percent": 87.5,
                            },
                            "carried_supplies": {
                                "coins": 5432,
                                "stamina_potion_doses": 4,
                                "agility_potion_doses": 0,
                            },
                            "npcs": [
                                {
                                    "id": 815,
                                    "index": 26457,
                                    "world_tile": [3209, 3223, 1],
                                    "canvas_geometry_hint": [246, 169],
                                    "canvas_hull_bounds": [243, 163, 7, 13],
                                }
                            ],
                            "named_options": [
                                {"id": 815, "index": 26457, "option": "Talk-to", "action_type": "NPC_FIRST_OPTION"}
                            ],
                            "entity_options": [],
                            "object_options": [
                                {
                                    "id": 10355,
                                    "option": "Bank",
                                    "action_type": "GAME_OBJECT_FIRST_OPTION",
                                    "world_tile": [3208, 3220, 1],
                                }
                            ],
                            "menu_open": True,
                            "menu_box": [100, 120, 140, 80],
                            "first_menu_action_type": "NPC_FIRST_OPTION",
                            "canvas_size": [765, 503],
                            "viewport": [4, 4, 512, 334],
                            "camera_yaw_pitch": [1024, 300],
                            "awt_canvas_origin_in_window": [0, 28],
                            "awt_focus_owner": True,
                            "tracked_tile": {
                                "tile": "3207,3222,1",
                                "ground_item_ids": [995],
                                "objects": [],
                            },
                        }
                    )
                    + "\n"
                )

            self.assertGreater(trace_file.stat().st_size, 150_000)

            # Confirm tail reader reads only the tail window (not all 1200 old records)
            records = read_tail_jsonl(trace_file, tail_bytes=32768)
            self.assertLess(len(records), 400)
            self.assertEqual(records[-1]["tick"], 30236)

            with LiveBackend(mode="live-trace", trace_dir=str(trace_dir), atlas_db="", wikisync=False) as backend:
                snap = backend.snapshot()
                self.assertEqual(snap.source, "live-trace")
                self.assertTrue(snap.connected)
                self.assertTrue(snap.logged_in)
                self.assertEqual(snap.tick, 30236)
                self.assertEqual(snap.player["x"], 3209)
                self.assertEqual(snap.player["y"], 3223)
                self.assertEqual(snap.player["plane"], 1)
                self.assertEqual(snap.player["hp"], 11)
                self.assertEqual(snap.player["max_hp"], 11)
                self.assertEqual(snap.player["run_energy"], 88)
                self.assertEqual(snap.area_label, "Lumbridge Castle (2nd Floor)")
                self.assertEqual(len(snap.ge_offers), 1)
                self.assertEqual(snap.ge_offers[0]["item_id"], 4151)
                self.assertEqual(len(snap.npcs), 1)
                self.assertEqual(snap.npcs[0]["name"], "Duke Horacio")
                self.assertEqual(len(snap.objects), 1)
                self.assertEqual(len(snap.ground_items), 1)
                self.assertTrue(snap.menu["open"])
                self.assertEqual(snap.menu["box"], [100, 120, 140, 80])
                self.assertEqual(snap.window["origin"], [0, 28])
                self.assertTrue(any("GE slot 0" in ev for ev in snap.recent_events))
                self.assertEqual(snap.inventory[0]["qty"], 5432)


class TestMockHttpRpcServer(unittest.TestCase):
    def setUp(self) -> None:
        self.secret_token = "deadbeef0123456789abcdef01234567"
        expected_auth = f"Bearer {self.secret_token}"

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                origin = self.headers.get("Origin")
                if origin and origin not in ("http://localhost", "http://127.0.0.1"):
                    self.send_response(403)
                    self.end_headers()
                    return
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return

                if self.path.startswith("/v1/health"):
                    self._send_json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": 555, "logged_in": True, "world": 330})
                elif self.path.startswith("/v1/snapshot"):
                    self._send_json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": 555,
                            "logged_in": True,
                            "world": 330,
                            "player": {
                                "tile": [3165, 3487, 0],
                                "hp": 42,
                                "max_hp": 45,
                                "prayer": 30,
                                "max_prayer": 43,
                                "run_energy": 92,
                                "interacting": "Clerk",
                            },
                            "skills": {"Attack": {"level": 60, "boosted": 60, "xp": 273742}},
                            "inventory": [{"slot": 0, "id": 995, "qty": 100000}],
                            "equipment": [{"slot": "weapon", "id": 4151, "qty": 1}],
                            "ge_offers": [{"slot": 0, "state": "BOUGHT", "item_id": 4151, "total_qty": 1, "qty_sold": 1, "price": 1500000, "spent": 1500000}],
                            "menu": {"open": False, "box": None, "entries": [{"option": "Walk here", "target": "", "type": "WALK"}]},
                            "dialogue": {"open": True, "speaker": "Grand Exchange Clerk", "text": "Welcome!", "options": ["Exchange"]},
                            "window": {
                                "canvas_size": [765, 503],
                                "viewport": [4, 4, 512, 334],
                                "canvas_origin_in_window": [0, 28],
                                "focus_owner": True,
                                "camera_yaw_pitch": [512, 256],
                            },
                        }
                    )
                elif self.path.startswith("/v1/entities"):
                    self._send_json(
                        {
                            "npcs": [{"id": 2148, "index": 7, "name": "Grand Exchange Clerk", "tile": [3164, 3487, 0]}],
                            "objects": [{"id": 10061, "tile": [3165, 3488, 0], "actions": ["Exchange"]}],
                            "ground_items": [{"id": 995, "qty": 10, "tile": [3166, 3487, 0]}],
                        }
                    )
                elif self.path.startswith("/v1/collision"):
                    # 5x5 grid around (3165, 3487)
                    flags = [[0] * 5 for _ in range(5)]
                    flags[2][3] = COL_LOC  # tile (3166, 3487)
                    self._send_json({"origin": [3163, 3485], "plane": 0, "width": 5, "height": 5, "flags": flags})
                elif self.path.startswith("/v1/events"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(b"id: 1\nevent: tick\ndata: {\"tick\": 556}\n\n")
                    self.wfile.flush()
                else:
                    self.send_response(404)
                    self.end_headers()

            def _send_json(self, obj: dict[str, Any]) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def test_rpc_client_discovery_auth_sse_and_backend(self) -> None:
        # Non-loopback host must be refused
        with self.assertRaises(ValueError):
            RuneLiteRpcClient(rpc_url="http://198.51.100.10:37800")

        # Wrong token returns PermissionError (401)
        bad_client = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{self.port}", token="wrong")
        with self.assertRaises(PermissionError):
            bad_client.health()

        # Discovery JSON flow + zero token leakage
        with tempfile.TemporaryDirectory() as tmp:
            disc = Path(tmp) / "osrs-terminal-rpc.json"
            disc.write_text(
                json.dumps(
                    {
                        "port": self.port,
                        "token": self.secret_token,
                        "pid": os.getpid(),
                        "started_at_ms": int(time.time() * 1000),
                        "schema": "osrs-terminal.rpc.v1",
                    }
                ),
                encoding="utf-8",
            )
            client = RuneLiteRpcClient(discovery_paths=[disc])
            self.assertTrue(client.is_available())
            self.assertNotIn(self.secret_token, repr(client))
            self.assertNotIn(self.secret_token, json.dumps(client.status_summary()))

            events = list(client.iter_events(max_events=1, timeout=2.0))
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["event"], "tick")
            self.assertEqual(events[0]["data"]["tick"], 556)

            # LiveBackend with explicit RPC URL + injected discovery client
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{self.port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = client  # inject discovery-backed client
                snap = backend.snapshot()
                self.assertEqual(snap.source, "rpc")
                self.assertTrue(snap.connected)
                self.assertEqual(snap.world, 330)
                self.assertEqual(snap.area_label, "Grand Exchange")
                self.assertEqual(snap.player["hp"], 42)
                self.assertTrue(snap.dialogue["open"])
                self.assertEqual(snap.npcs[0]["x"], 3164)

                ox, oy, grid = backend.collision_grid(radius_x=2, radius_y=2)
                self.assertEqual((ox, oy), (3163, 3485))
                self.assertEqual(grid[2][3], COL_LOC)

                health = backend.health()
                self.assertNotIn(self.secret_token, json.dumps(health))


class TestWikiSyncFramingAndRedaction(unittest.TestCase):
    def test_sanitize_strips_all_identity_and_secret_fields(self) -> None:
        raw = {
            "_wsType": "GetPlayer",
            "sequenceId": 1,
            "username": "SecretPlayerName",
            "auth_token": "should-never-appear",
            "session_cookie": "bad",
            "payload": {
                "loadouts": [
                    {
                        "name": "RealRSNInLoadout",
                        "skills": {"atk": 60, "hp": 70, "prayer": 43},
                        "equipment": {"weapon": {"id": 4151, "name": "Abyssal whip"}},
                    }
                ]
            },
        }
        cleaned = sanitize_wikisync_payload(raw, include_player_hash=False)
        dumped = json.dumps(cleaned)
        self.assertNotIn("SecretPlayerName", dumped)
        self.assertNotIn("RealRSNInLoadout", dumped)
        self.assertNotIn("should-never-appear", dumped)
        self.assertNotIn("session_cookie", dumped)
        # Equipment item name & skills MUST survive
        self.assertEqual(cleaned["payload"]["loadouts"][0]["skills"]["atk"], 60)
        self.assertEqual(cleaned["payload"]["loadouts"][0]["equipment"]["weapon"]["name"], "Abyssal whip")

    def test_ws_handshake_and_frame_roundtrip_with_mock_server(self) -> None:
        req, sec_key = build_handshake_request("127.0.0.1", 37767)
        self.assertIn(b"Origin: http://localhost", req)
        accept = compute_accept_key(sec_key)
        resp = (
            f"HTTP/1.1 101 Switching Protocols\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
        self.assertTrue(verify_handshake_response(resp, sec_key))

        # Spin up a tiny loopback WebSocket server on an ephemeral port
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def _serve() -> None:
            conn, _ = srv.accept()
            with conn:
                hdr = conn.recv(4096).decode("latin-1")
                key = ""
                for line in hdr.split("\r\n"):
                    if line.lower().startswith("sec-websocket-key:"):
                        key = line.split(":", 1)[1].strip()
                acc = compute_accept_key(key)
                handshake = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {acc}\r\n\r\n"
                ).encode("ascii")
                conn.sendall(handshake)
                # Read client GetPlayer frame
                op, _ = recv_ws_frame(conn)
                if op != 0x1:
                    return
                # Send unsolicited UsernameChanged (should be skipped)
                conn.sendall(encode_ws_frame(json.dumps({"_wsType": "UsernameChanged", "username": "LeakMe"}).encode(), opcode=0x1, masked=False))
                # Send Ping (client should reply Pong)
                conn.sendall(encode_ws_frame(b"hi", opcode=0x9, masked=False))
                pong_op, pong_data = recv_ws_frame(conn)
                if pong_op != 0xA or pong_data != b"hi":
                    return
                # Send GetPlayer response (>126 bytes to exercise extended length framing)
                payload = {
                    "_wsType": "GetPlayer",
                    "sequenceId": 1,
                    "payload": {
                        "loadouts": [
                            {
                                "name": "DoNotLeakRSN",
                                "skills": {"atk": 50, "str": 55, "def": 45, "hp": 52, "prayer": 43, "magic": 59, "mining": 40},
                                "equipment": {"weapon": {"id": 4151}, "shield": {"id": 1171}},
                            }
                        ]
                    },
                }
                conn.sendall(encode_ws_frame(json.dumps(payload).encode("utf-8"), opcode=0x1, masked=False))

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        try:
            snap = fetch_wikisync_snapshot(port, timeout=2.0)
            self.assertNotIn("DoNotLeakRSN", json.dumps(snap))
            self.assertNotIn("LeakMe", json.dumps(snap))

            client = WikiSyncClient(ports=[port], timeout=2.0)
            client._cached = snap
            client._cached_at = time.monotonic()
            client._active_port = port
            skills, equipment = client.extract_skills_and_equipment(item_name_lookup=lambda i: "Abyssal whip" if i == 4151 else None)
            self.assertEqual(skills["Attack"]["level"], 50)
            self.assertEqual(skills["Hitpoints"]["level"], 52)
            self.assertEqual(equipment[0]["name"], "Abyssal whip")
        finally:
            t.join(timeout=2.0)
            srv.close()


class TestAtlasAdapter(unittest.TestCase):
    def test_collision_grid_inspect_poi_fts_and_bfs_detour(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "atlas.sqlite"
            _build_synthetic_atlas(db)

            adapter = AtlasAdapter(db)
            try:
                self.assertTrue(adapter.available)
                self.assertEqual(adapter.area_label(3222, 3218, 0), "Lumbridge Test Zone")

                ox, oy, grid = adapter.get_collision_grid(3222, 3218, 0, radius_x=3, radius_y=3)
                self.assertEqual((ox, oy), (3219, 3215))
                self.assertEqual(len(grid), 7)
                self.assertEqual(len(grid[0]), 7)
                # (3224, 3218) -> dx=5, dy=3 should have COL_LOC
                self.assertEqual(grid[3][5], COL_LOC)

                tile = adapter.inspect_tile(3222, 3218, 0)
                self.assertTrue(tile["found"])
                self.assertTrue(tile["walkable"])
                self.assertTrue(tile["safespot"]["safe_1x1"])
                self.assertTrue(tile["safespot"]["safe_2x2"])

                blocked = adapter.inspect_tile(3224, 3218, 0)
                self.assertFalse(blocked["walkable"])
                self.assertIn("LOC", decode_collision_flags(blocked["collision_flags"]))

                # Nearest bank should deduplicate the two adjacent bank booths
                banks = adapter.nearest_poi(3222, 3218, "bank", plane=0, limit=5)
                self.assertEqual(len(banks), 1)
                self.assertEqual(banks[0]["name"], "Bank booth")

                # FTS5 search + exact ID search
                hits = adapter.search("whip", kind="item", limit=5)
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["id"], 4151)

                id_hits = adapter.search("815", kind="npc", limit=5)
                self.assertEqual(id_hits[0]["title"], "Duke Horacio")

                # BFS route from (3222, 3218) to (3226, 3218) must detour around wall at x=3224, y=3217..3220
                route = adapter.plan_route((3222, 3218, 0), (3226, 3218, 0))
                self.assertTrue(route["ok"])
                self.assertEqual(route["method"], "atlas_bfs")
                # Must be longer than straight-line 4 tiles because of the wall detour
                self.assertGreater(route["distance_tiles"], 4)
                # Confirm no waypoint lands on the blocked wall tiles
                for wp in route["waypoints"]:
                    self.assertFalse(wp[0] == 3224 and 3217 <= wp[1] <= 3220)
            finally:
                adapter.close()

    def test_missing_atlas_is_graceful(self) -> None:
        adapter = AtlasAdapter("/tmp/does-not-exist-osrs-atlas-test.sqlite")
        self.assertFalse(adapter.available)
        ox, oy, grid = adapter.get_collision_grid(3222, 3218, 0, radius_x=2, radius_y=1)
        self.assertEqual((ox, oy), (3220, 3217))
        self.assertEqual(grid, [[0] * 5 for _ in range(3)])
        self.assertEqual(adapter.nearest_poi(3222, 3218, "bank"), [])
        self.assertEqual(adapter.search("whip"), [])


class TestV02BloatMicroEndpointsWaitRoutingScorecard(unittest.TestCase):
    def test_500_scenery_bloat_live_first_micro_endpoints_and_closed_door_routing(self) -> None:
        token = "v02secret0123456789abcdef01234567"
        expected_auth = f"Bearer {token}"
        state: dict[str, Any] = {
            "tick": 100,
            "tile": [3222, 3218, 0],
            "dialogue_open": False,
            "chat": [],
            "inv": [{"slot": 0, "id": 995, "qty": 10}],
            "last_selection": None,
            "sse_events": [],
        }

        scenery_500 = [
            {"id": 9000 + i, "name": f"Wall decor {i}", "tile": [3222 + (i % 10), 3218 + (i // 50), 0], "actions": []}
            for i in range(500)
        ]

        class _V02Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return

                if self.path.startswith("/v1/health"):
                    self._send_json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "logged_in": True, "world": 302})
                elif self.path.startswith("/v1/player"):
                    self._send_json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {
                                "tile": state["tile"],
                                "hp": 11,
                                "max_hp": 11,
                                "prayer": 1,
                                "max_prayer": 1,
                                "run_energy": 85,
                                "interacting": None,
                            },
                        }
                    )
                elif self.path.startswith("/v1/dialogue"):
                    self._send_json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "dialogue": {
                                "open": state["dialogue_open"],
                                "speaker": "Archmage Sedridor" if state["dialogue_open"] else None,
                                "text": "Ah, welcome!" if state["dialogue_open"] else None,
                                "options": ["Give talisman"] if state["dialogue_open"] else [],
                            },
                            "input_prompt": {"open": True, "input_type": 7, "title": "Enter amount:", "value": "50"},
                        }
                    )
                elif self.path.startswith("/v1/menu"):
                    self._send_json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "client_pointer": [250, 180],
                            "menu": {
                                "open": True,
                                "box": [200, 150, 140, 60],
                                "first_entry": {
                                    "option": "Talk-to",
                                    "target": "Archmage Sedridor",
                                    "type": "NPC_FIRST_OPTION",
                                    "id": 11432,
                                    "is_walk_only": False,
                                    "kind": "npc",
                                },
                                "entries": [
                                    {"option": "Talk-to", "target": "Archmage Sedridor", "type": "NPC_FIRST_OPTION", "row_box": [200, 165, 140, 15]}
                                ],
                            },
                            "last_selection": state["last_selection"],
                        }
                    )
                elif self.path.startswith("/v1/varbits"):
                    self._send_json({"schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "varbits": {"62": 1, "107": 4}})
                elif self.path.startswith("/v1/snapshot"):
                    self._send_json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {
                                "tile": state["tile"],
                                "hp": 11,
                                "max_hp": 11,
                                "prayer": 1,
                                "max_prayer": 1,
                                "run_energy": 85,
                                "interacting": None,
                            },
                            "skills": {"Hitpoints": {"level": 11, "boosted": 11, "xp": 1358}},
                            "inventory": state["inv"],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {
                                "open": state["dialogue_open"],
                                "speaker": "Archmage Sedridor" if state["dialogue_open"] else None,
                                "text": "Ah, welcome!" if state["dialogue_open"] else None,
                                "options": [],
                            },
                            "window": {"canvas_size": [765, 503], "viewport": [4, 4, 512, 334], "focus_owner": True, "input_ready": True},
                            "client_pointer": [250, 180],
                            "last_selection": state["last_selection"],
                            "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
                            "recent_chat": state["chat"],
                            "dismissible_npcs": [],
                            "combat": {"in_combat": False, "attackers": [], "recent_hitsplats": []},
                        }
                    )
                elif self.path.startswith("/v1/entities"):
                    # Intentionally return ALL 500 zero-action scenery objects even when actionable=true
                    # to prove LiveBackend enforces the compact/actionable guard locally too!
                    self._send_json(
                        {
                            "npcs": [
                                {"id": 11432, "index": 24640, "name": "Archmage Sedridor", "tile": [3223, 3218, 0], "actions": ["Talk-to"], "pointer_in_hull": True},
                                {"id": 815, "index": 12, "name": "", "tile": [3224, 3219, 0], "actions": ["Talk-to"]},  # blank name -> Atlas fallback
                            ],
                            "objects": [
                                # Live-first test: id=10355 is "Bank booth" in synthetic Atlas,
                                # but live client reports "Open coffin" with ["Search"] -> MUST NOT overwrite!
                                {"id": 10355, "name": "Open coffin", "tile": [3223, 3219, 0], "actions": ["Search"]},
                                # Closed door blocking path at (3223, 3218)
                                {"id": 23972, "name": "Door", "tile": [3223, 3218, 0], "actions": ["Open"]},
                                *scenery_500,
                            ],
                            "ground_items": [],
                        }
                    )
                elif self.path.startswith("/v1/collision"):
                    # Live collision blocks (3223, 3218) (closed door!) on 7x7 centered at (3222, 3218)
                    flags = [[0] * 7 for _ in range(7)]
                    flags[3][4] = COL_LOC  # (3223, 3218)
                    self._send_json({"origin": [3219, 3215], "plane": 0, "width": 7, "height": 7, "flags": flags})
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

            def _send_json(self, obj: dict[str, Any]) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V02Handler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                atlas_db = Path(tmp) / "atlas.sqlite"
                _build_synthetic_atlas(atlas_db)

                with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db=str(atlas_db), wikisync=False) as backend:
                    backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                    # 1. Bloat guard: 500 zero-action scenery objects dropped in compact=True (<4KB!)
                    compact_snap = backend.snapshot(compact=True)
                    compact_bytes = len(json.dumps(compact_snap.to_dict()).encode("utf-8"))
                    self.assertLess(compact_bytes, 4096)
                    self.assertEqual(len(compact_snap.objects), 2)

                    # Full snapshot keeps non-actionable objects up to limit=128
                    full_snap = backend.snapshot(compact=False)
                    self.assertEqual(len(full_snap.objects), 128)

                    # snapshot_fields returns exact subset
                    subset = backend.snapshot_fields(["tick", "player", "npcs"], compact=True)
                    self.assertEqual(set(subset.keys()), {"tick", "player", "npcs"})

                    # 2. Substring + actionable + tile entity filtering + live-first name precedence
                    sedridor = backend.entities(name="sedridor", actionable=True)
                    self.assertEqual(len(sedridor["npcs"]), 1)
                    self.assertEqual(sedridor["npcs"][0]["name"], "Archmage Sedridor")
                    self.assertEqual(len(sedridor["objects"]), 0)

                    # Live-first: id=10355 keeps live "Open coffin" instead of Atlas "Bank booth",
                    # while id=815 with blank live name gets enriched to "Duke Horacio" from Atlas!
                    all_act = backend.entities(actionable=True)
                    obj_by_id = {o["id"]: o for o in all_act["objects"]}
                    self.assertEqual(obj_by_id[10355]["name"], "Open coffin")
                    self.assertEqual(obj_by_id[10355]["actions"], ["Search"])
                    npc_by_id = {n["id"]: n for n in all_act["npcs"]}
                    self.assertEqual(npc_by_id[815]["name"], "Duke Horacio")

                    # Exact tile filter
                    on_tile = backend.entities(tile=(3223, 3218, 0), actionable=True)
                    self.assertEqual([o["id"] for o in on_tile["objects"]], [23972])

                    # 3. Scoped micro-endpoints
                    p_state = backend.player_state()
                    self.assertEqual(p_state["source"], "rpc")
                    self.assertEqual(p_state["player"]["x"], 3222)

                    d_state = backend.dialogue_state()
                    self.assertTrue(d_state["input_prompt"]["open"])
                    self.assertEqual(d_state["input_prompt"]["value"], "50")

                    m_state = backend.menu_state()
                    self.assertTrue(m_state["menu"]["open"])
                    self.assertEqual(m_state["menu"]["first_entry"]["option"], "Talk-to")

                    vb = backend.varbits([62, 107])
                    self.assertEqual(vb["varbits"], {"62": 1, "107": 4})

                    # 4. Live-collision closed-door obstacle detection in plan_route
                    route = backend.plan_route((3225, 3218, 0))
                    self.assertTrue(route["ok"])
                    self.assertTrue(any(o["kind"] == "door" and o["id"] == 23972 and o["action"] == "Open" for o in route["obstacles"]))
                    self.assertTrue(any("Open Door" in step for step in route["steps"]))

                    # 5. SSE-backed wait_until: tile_within
                    def _move_player() -> None:
                        state["tick"] = 102
                        state["tile"] = [3224, 3218, 0]

                    state["sse_events"] = [("tick", {"tick": 102}, _move_player)]
                    res_tile = backend.wait_until(["tile_within=3225,3218,0,1"], timeout_s=2.0)
                    self.assertTrue(res_tile["matched"])
                    self.assertEqual(res_tile["predicate"], "tile_within=3225,3218,0,1")
                    self.assertEqual(res_tile["end_tile"], [3224, 3218, 0])
                    self.assertTrue(res_tile["deltas"]["moved"])

                    # SSE-backed wait_until: chat substring
                    def _push_chat() -> None:
                        state["tick"] = 103
                        state["chat"] = [{"ts_ms": 1, "tick": 103, "type": "GAMEMESSAGE", "text": "I can't reach that."}]

                    state["sse_events"] = [("chat", {"tick": 103, "text": "I can't reach that."}, _push_chat)]
                    res_chat = backend.wait_until(["chat=can't reach"], timeout_s=2.0)
                    self.assertTrue(res_chat["matched"])
                    self.assertIn("I can't reach that.", res_chat["deltas"]["new_chat"])

                    # SSE-backed wait_until: selection + dialogue
                    def _push_selection() -> None:
                        state["tick"] = 104
                        state["last_selection"] = {"ts_ms": 2, "tick": 104, "option": "Talk-to", "target": "Archmage Sedridor", "type": "NPC_FIRST_OPTION", "is_walk_only": False}

                    state["sse_events"] = [("menu", {"tick": 104}, _push_selection)]
                    res_sel = backend.wait_until(["selection"], timeout_s=2.0)
                    self.assertTrue(res_sel["matched"])
                    self.assertEqual(res_sel["deltas"]["last_selection"]["option"], "Talk-to")

            # Poll fallback wait_until on mock mode (tick=+2)
            with LiveBackend(mode="mock") as mock_backend:
                res_tick = mock_backend.wait_until(["tick=+2"], timeout_s=2.0, poll_interval_ms=20)
                self.assertTrue(res_tick["matched"])
                self.assertGreaterEqual(res_tick["deltas"]["ticks"], 2)
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)

    def test_scorecard_tracker_all_anomalies_and_replay_capture(self) -> None:
        tracker = ScorecardTracker(stale_threshold_ms=2000)

        def _snap(
            *,
            tick: int,
            x: int = 3222,
            y: int = 3218,
            hp: int = 11,
            focus: bool = True,
            stale_ms: int = 50,
            last_selection: dict[str, Any] | None = None,
            dismissible: list[dict[str, Any]] | None = None,
            hitsplats: list[dict[str, Any]] | None = None,
        ) -> WorldSnapshot:
            return WorldSnapshot(
                source="rpc",
                connected=True,
                logged_in=True,
                stale_ms=stale_ms,
                tick=tick,
                player={"x": x, "y": y, "plane": 0, "hp": hp, "max_hp": 11, "prayer": 1, "max_prayer": 1, "run_energy": 100, "interacting": None},
                window={"focus_owner": focus},
                last_selection=last_selection,
                dismissible_npcs=dismissible or [],
                combat={"in_combat": bool(hitsplats), "attackers": [{"id": 3010, "name": "Jail guard"}] if hitsplats else [], "recent_hitsplats": hitsplats or []},
            )

        # Sample 1: normal baseline at t=0.0
        self.assertEqual(tracker.record(_snap(tick=10), latency_ms=12.0, now_s=0.0), [])
        # Sample 2: walk-only selection #1 + focus lost at t=6.0 (counts stop >5s)
        a2 = tracker.record(
            _snap(tick=11, focus=False, last_selection={"ts_ms": 1, "tick": 11, "option": "Walk here", "type": "WALK", "is_walk_only": True}),
            latency_ms=15.0,
            now_s=6.0,
        )
        self.assertIn("focus_lost", [a["kind"] for a in a2])
        # Sample 3: stationary >10s + 2nd consecutive walk-only + stale + damage + dismissible at t=11.0
        a3 = tracker.record(
            _snap(
                tick=12,
                hp=8,
                focus=True,
                stale_ms=3500,
                last_selection={"ts_ms": 2, "tick": 12, "option": "Walk here", "type": "WALK", "is_walk_only": True},
                dismissible=[{"id": 6747, "index": 99, "name": "Frog", "tile": [3222, 3219, 0]}],
                hitsplats=[{"ts_ms": 2, "tick": 12, "amount": 3, "type": "DAMAGE_ME"}],
            ),
            latency_ms=18.0,
            now_s=11.0,
        )
        kinds_3 = {a["kind"] for a in a3}
        self.assertTrue(
            {"stationary_gt_10s", "repeated_selection_miss", "stale_telemetry", "unexpected_damage", "random_event_dismissible"}.issubset(kinds_3),
            f"Missing expected anomalies in {kinds_3}",
        )

        summary = tracker.summary()
        self.assertEqual(summary["samples"], 3)
        self.assertEqual(summary["ticks_observed"], 3)
        self.assertEqual(summary["stops_gt5s"], 1)
        self.assertEqual(summary["walk_instead_of_talk_count"], 2)
        self.assertEqual(summary["focus_loss_count"], 1)
        self.assertEqual(summary["stale_sample_count"], 1)
        self.assertEqual(summary["combat_hits_taken"], 1)
        self.assertEqual(summary["dismissible_events_seen"], 1)
        self.assertEqual(summary["rpc_p50_ms"], 15.0)

        # End-to-end run_scorecard writes JSONL + replay file on anomaly
        class _AnomalyBackend:
            def __init__(self) -> None:
                self.n = 0

            def snapshot(self, *, compact: bool = True) -> WorldSnapshot:
                self.n += 1
                return _snap(tick=100 + self.n, focus=(self.n == 1), stale_ms=2500 if self.n > 1 else 10)

        with tempfile.TemporaryDirectory() as tmp:
            out_jsonl = Path(tmp) / "telemetry.jsonl"
            replay_dir = Path(tmp) / "replays"
            res = run_scorecard(
                _AnomalyBackend(),
                duration_s=0.15,
                poll_interval_ms=50,
                out_jsonl=str(out_jsonl),
                replay_dir=str(replay_dir),
            )
            self.assertGreaterEqual(res["samples"], 2)
            self.assertTrue(out_jsonl.is_file())
            self.assertGreaterEqual(len(out_jsonl.read_text(encoding="utf-8").splitlines()), 2)
            replays = list(replay_dir.glob("anomaly-*.json"))
            self.assertGreaterEqual(len(replays), 1)
            payload = json.loads(replays[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "osrs-terminal.replay.v1")
            self.assertTrue(payload["frames"])


class TestV021HullMotionAndNpcReplay(unittest.TestCase):
    def test_rpc_and_live_trace_hull_points_viewport_and_moving_detection(self) -> None:
        # 1. RPC passthrough preserves hull_points, in_viewport, is_moving, orientation, distance
        from osrs_terminal.rpc_client import rpc_snapshot_to_world

        snap_rpc = rpc_snapshot_to_world(
            {
                "ts_ms": int(time.time() * 1000),
                "tick": 500,
                "logged_in": True,
                "player": {"tile": [3102, 9572, 0], "hp": 11, "max_hp": 11},
            },
            raw_entities={
                "npcs": [
                    {
                        "id": 11432,
                        "index": 24640,
                        "name": "Archmage Sedridor",
                        "tile": [3105, 9573, 0],
                        "actions": ["Talk-to"],
                        "canvas_point": [260, 180],
                        "hull_points": [[260, 180], [260, 172], [255, 180], [265, 180]],
                        "in_viewport": True,
                        "is_moving": True,
                        "orientation": 1024,
                        "distance": 3,
                    }
                ],
                "objects": [],
                "ground_items": [],
            },
        )
        npc_rpc = snap_rpc.npcs[0]
        self.assertEqual(npc_rpc["hull_points"], [[260, 180], [260, 172], [255, 180], [265, 180]])
        self.assertTrue(npc_rpc["in_viewport"])
        self.assertTrue(npc_rpc["is_moving"])
        self.assertEqual(npc_rpc["orientation"], 1024)
        self.assertEqual(npc_rpc["distance"], 3)

        # 2. Live-trace synthesizes hull_points, in_viewport, distance, and detects tile motion
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            tfile = tdir / "npc-target-1795790000000-motion.jsonl"
            now_ms = int(time.time() * 1000)
            frames = [
                {
                    "schema": "freerunescape.npc-target.v1",
                    "ts_ms": now_ms - 600,
                    "tick": 100,
                    "event": "sample",
                    "target_name": "Archmage Sedridor",
                    "logged_in": True,
                    "player_tile": [3102, 9572, 0],
                    "viewport": [4, 4, 512, 334],
                    "npcs": [
                        {
                            "id": 11432,
                            "index": 24640,
                            "world_tile": [3104, 9573, 0],
                            "canvas_hull_bounds": [240, 160, 20, 40],
                            "canvas_geometry_hint": [250, 180],
                        }
                    ],
                },
                {
                    "schema": "freerunescape.npc-target.v1",
                    "ts_ms": now_ms - 100,
                    "tick": 101,
                    "event": "sample",
                    "target_name": "Archmage Sedridor",
                    "logged_in": True,
                    "player_tile": [3102, 9572, 0],
                    "viewport": [4, 4, 512, 334],
                    "npcs": [
                        {
                            "id": 11432,
                            "index": 24640,
                            "world_tile": [3105, 9573, 0],  # moved east 1 tile!
                            "canvas_hull_bounds": [260, 160, 20, 40],
                            "canvas_geometry_hint": [270, 180],
                        }
                    ],
                },
            ]
            tfile.write_text("\n".join(json.dumps(r) for r in frames) + "\n", encoding="utf-8")

            tailer = TraceTailer(trace_dir=tdir)
            snap = tailer.read_snapshot()
            self.assertIsNotNone(snap)
            assert snap is not None
            npc = snap.npcs[0]
            self.assertTrue(npc["is_moving"])
            self.assertTrue(npc["in_viewport"])
            self.assertEqual(npc["distance"], 3)
            self.assertGreaterEqual(len(npc["hull_points"]), 3)
            self.assertEqual(npc["hull_points"][0], [270, 180])

    def test_replay_npc_targeting_both_schemas_and_redaction(self) -> None:
        # A. freerunescape.npc-target.v1 trace with CANCEL + WALK misses + verified Talk-to + WIDGET_CONTINUE
        base_ts = 1_795_800_000_000
        probe_lines = [
            # Room entry (stationary on-screen)
            {
                "schema": "freerunescape.npc-target.v1",
                "ts_ms": base_ts,
                "tick": 2000,
                "event": "sample",
                "target_name": "Archmage Sedridor",
                "username": "DoNotLeakRSN",
                "auth_token": "secret-token-xyz",
                "logged_in": True,
                "player_tile": [3104, 9573, 0],
                "viewport": [4, 4, 512, 334],
                "npcs": [
                    {
                        "id": 11432,
                        "index": 24640,
                        "world_tile": [3102, 9573, 0],
                        "canvas_geometry_hint": [250, 180],
                    }
                ],
            },
            # Failed ground-menu CANCEL
            {
                "schema": "freerunescape.npc-target.v1",
                "ts_ms": base_ts + 1200,
                "tick": 2002,
                "event": "menu_selected",
                "target_name": "Archmage Sedridor",
                "action_type": "CANCEL",
                "named_target": False,
            },
            # Failed WALK_HERE while stationary -> ground_menu_walk_only
            {
                "schema": "freerunescape.npc-target.v1",
                "ts_ms": base_ts + 2400,
                "tick": 2004,
                "event": "menu_selected",
                "target_name": "Archmage Sedridor",
                "action_type": "WALK",
                "option": "Walk here",
                "named_target": False,
            },
            # NPC moves -> moving_samples += 1, then walk miss tagged npc_moving
            {
                "schema": "freerunescape.npc-target.v1",
                "ts_ms": base_ts + 3600,
                "tick": 2006,
                "event": "sample",
                "target_name": "Archmage Sedridor",
                "logged_in": True,
                "player_tile": [3104, 9573, 0],
                "viewport": [4, 4, 512, 334],
                "npcs": [
                    {
                        "id": 11432,
                        "index": 24640,
                        "world_tile": [3101, 9573, 0],
                        "canvas_geometry_hint": [230, 180],
                    }
                ],
            },
            {
                "schema": "freerunescape.npc-target.v1",
                "ts_ms": base_ts + 4200,
                "tick": 2007,
                "event": "menu_selected",
                "target_name": "Archmage Sedridor",
                "action_type": "WALK",
                "option": "Walk here",
                "named_target": False,
            },
            # Verified named Talk-to selection
            {
                "schema": "freerunescape.npc-target.v1",
                "ts_ms": base_ts + 6000,
                "tick": 2010,
                "event": "menu_selected",
                "target_name": "Archmage Sedridor",
                "action_type": "NPC_FIRST_OPTION",
                "option": "Talk-to",
                "named_target": True,
                "npc": {"id": 11432, "index": 24640},
            },
            # Dialogue advance completes encounter at +7.5s
            {
                "schema": "freerunescape.npc-target.v1",
                "ts_ms": base_ts + 7500,
                "tick": 2012,
                "event": "menu_selected",
                "target_name": "Archmage Sedridor",
                "action_type": "WIDGET_CONTINUE",
                "named_target": False,
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            trace_path = Path(tmp) / "sedridor.jsonl"
            trace_path.write_text("\n".join(json.dumps(r) for r in probe_lines) + "\n", encoding="utf-8")
            loaded = load_trace_frames(trace_path)
            raw_dump = json.dumps(loaded)
            self.assertNotIn("DoNotLeakRSN", raw_dump)
            self.assertNotIn("secret-token-xyz", raw_dump)

            report = replay_npc_targeting(loaded, "Archmage Sedridor", radius=12)
            self.assertTrue(report["entered_room"])
            self.assertTrue(report["reached_dialogue"])
            self.assertEqual(report["room_to_dialogue_s"], 7.5)
            self.assertEqual(report["cancel_count"], 1)
            self.assertEqual(report["walk_instead_of_talk_count"], 2)
            self.assertEqual(report["moving_samples"], 1)
            self.assertEqual(report["failure_causes"]["cancelled_menu"], 1)
            self.assertEqual(report["failure_causes"]["ground_menu_walk_only"], 1)
            self.assertEqual(report["failure_causes"]["npc_moving"], 1)
            self.assertIsNotNone(report["verified_named_row_selection"])
            self.assertEqual(report["verified_named_row_selection"]["option"], "Talk-to")
            self.assertIn("Archmage Sedridor", report["summary"])

        # B. osrs-terminal RPC/scorecard JSONL schema
        rpc_frames = [
            {
                "ts_ms": base_ts,
                "frame": {
                    "tick": 300,
                    "player": {"x": 3104, "y": 9573, "plane": 0},
                    "npcs": [{"id": 11432, "index": 24640, "name": "Archmage Sedridor", "tile": [3102, 9573, 0], "in_viewport": False, "is_moving": False}],
                    "dialogue": {"open": False},
                    "last_selection": None,
                },
            },
            {
                "ts_ms": base_ts + 2000,
                "frame": {
                    "tick": 303,
                    "player": {"x": 3104, "y": 9573, "plane": 0},
                    "npcs": [{"id": 11432, "index": 24640, "name": "Archmage Sedridor", "tile": [3102, 9573, 0], "in_viewport": True, "is_moving": False}],
                    "dialogue": {"open": False},
                    "last_selection": {"ts_ms": base_ts + 1900, "tick": 303, "option": "Open", "target": "Door", "type": "GAME_OBJECT_FIRST_OPTION", "is_walk_only": False},
                },
            },
            {
                "ts_ms": base_ts + 5000,
                "frame": {
                    "tick": 308,
                    "player": {"x": 3103, "y": 9573, "plane": 0},
                    "npcs": [{"id": 11432, "index": 24640, "name": "Archmage Sedridor", "tile": [3102, 9573, 0], "in_viewport": True, "is_moving": False}],
                    "dialogue": {"open": True, "speaker": "Archmage Sedridor", "text": "Welcome!"},
                    "last_selection": {"ts_ms": base_ts + 4500, "tick": 307, "option": "Talk-to", "target": "Archmage Sedridor", "type": "NPC_FIRST_OPTION", "is_walk_only": False},
                },
            },
        ]
        rep_rpc = replay_npc_targeting(rpc_frames, "Sedridor", radius=12)
        self.assertTrue(rep_rpc["entered_room"])
        self.assertTrue(rep_rpc["reached_dialogue"])
        self.assertEqual(rep_rpc["room_to_dialogue_s"], 5.0)
        self.assertEqual(rep_rpc["off_screen_samples"], 1)
        self.assertEqual(rep_rpc["wrong_target_count"], 1)
        self.assertEqual(rep_rpc["failure_causes"]["wrong_target"], 1)
        self.assertEqual(rep_rpc["verified_named_row_selection"]["target"], "Archmage Sedridor")

    def test_scorecard_tracker_with_target_npc_triggers_stall_anomaly(self) -> None:
        tracker = ScorecardTracker(target_npc="Archmage Sedridor")

        def _make_snap(tick: int, sel: dict[str, Any] | None = None) -> WorldSnapshot:
            return WorldSnapshot(
                source="rpc",
                connected=True,
                logged_in=True,
                stale_ms=20,
                tick=tick,
                player={"x": 3104, "y": 9573, "plane": 0, "hp": 11, "max_hp": 11, "prayer": 1, "max_prayer": 1, "run_energy": 100, "interacting": None},
                npcs=[{"id": 11432, "index": 24640, "name": "Archmage Sedridor", "tile": [3102, 9573, 0], "in_viewport": True, "is_moving": False}],
                window={"focus_owner": True},
                last_selection=sel,
            )

        tracker.record(_make_snap(10), now_s=0.0)
        tracker.record(_make_snap(11, {"ts_ms": 1000, "tick": 11, "option": "Cancel", "type": "CANCEL"}), now_s=1.0)
        tracker.record(_make_snap(12, {"ts_ms": 2000, "tick": 12, "option": "Cancel", "type": "CANCEL"}), now_s=2.0)
        anomalies = tracker.record(_make_snap(13, {"ts_ms": 3000, "tick": 13, "option": "Cancel", "type": "CANCEL"}), now_s=3.0)
        self.assertIn("npc_targeting_stall", [a["kind"] for a in anomalies])

        summary = tracker.summary()
        self.assertIn("npc_encounter", summary)
        self.assertEqual(summary["npc_encounter"]["cancel_count"], 3)
        self.assertTrue(summary["npc_encounter"]["entered_room"])
        self.assertFalse(summary["npc_encounter"]["reached_dialogue"])


class TestV022ContinuousMovementAndProject(unittest.TestCase):
    def test_project_tiles_wait_predicates_and_next_hop_all_statuses(self) -> None:
        token = "v022secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"
        state: dict[str, Any] = {
            "tick": 200,
            "tile": [3222, 3218, 0],
            "destination": [3222, 3228, 0],
            "dest_remaining": 10,
            "is_running": True,
            "in_combat": False,
            "dismissible": [],
            "objects": [],
            "sse_events": [],
        }

        class _V022Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "logged_in": True, "world": 302})
                elif self.path.startswith("/v1/player"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {
                                "tile": state["tile"],
                                "hp": 11,
                                "max_hp": 11,
                                "prayer": 1,
                                "max_prayer": 1,
                                "run_energy": 90,
                                "destination": state["destination"],
                                "dest_remaining": state["dest_remaining"],
                                "is_running": state["is_running"],
                            },
                        }
                    )
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {
                                "tile": state["tile"],
                                "hp": 11,
                                "max_hp": 11,
                                "prayer": 1,
                                "max_prayer": 1,
                                "run_energy": 90,
                                "destination": state["destination"],
                                "dest_remaining": state["dest_remaining"],
                                "is_running": state["is_running"],
                            },
                            "skills": {},
                            "inventory": [],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {"open": False, "speaker": None, "text": None, "options": []},
                            "window": {"canvas_size": [765, 503], "viewport": [4, 4, 512, 334], "focus_owner": True, "camera_yaw_pitch": [0, 256]},
                            "recent_chat": [],
                            "dismissible_npcs": state["dismissible"],
                            "combat": {"in_combat": state["in_combat"], "attackers": [], "recent_hitsplats": []},
                        }
                    )
                elif self.path.startswith("/v1/entities"):
                    self._json({"npcs": [], "objects": state["objects"], "ground_items": []})
                elif self.path.startswith("/v1/collision"):
                    self._json({"origin": [3210, 3206], "plane": 0, "width": 25, "height": 25, "flags": [[0] * 25 for _ in range(25)]})
                elif self.path.startswith("/v1/project"):
                    # Parse tiles=x,y[,p];...
                    qs = self.path.split("tiles=", 1)[1] if "tiles=" in self.path else ""
                    px, py, pp = state["tile"]
                    projs = []
                    for part in qs.replace("%3B", ";").replace("%2C", ",").split(";"):
                        nums = [int(n) for n in part.split(",") if n]
                        if len(nums) >= 2:
                            tx, ty = nums[0], nums[1]
                            tp = nums[2] if len(nums) >= 3 else pp
                            d = max(abs(tx - px), abs(ty - py))
                            projs.append(
                                {
                                    "tile": [tx, ty, tp],
                                    "in_scene": d <= 52,
                                    "distance": d,
                                    "minimap_point": [640 + (tx - px) * 4, 85 - (ty - py) * 4] if d <= 16 else None,
                                    "on_minimap": d <= 16,
                                    "canvas_point": [260 + (tx - px) * 12, 170 - (ty - py) * 12] if d <= 12 else None,
                                    "in_viewport": d <= 12,
                                }
                            )
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "exact": True,
                            "player_tile": state["tile"],
                            "camera_yaw_pitch": [0, 256],
                            "projections": projs,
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V022Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                # 1. player_state exposes dest_remaining & is_running
                ps = backend.player_state()
                self.assertEqual(ps["player"]["dest_remaining"], 10)
                self.assertTrue(ps["player"]["is_running"])

                # 2. project_tiles via RPC /v1/project
                proj = backend.project_tiles([(3225, 3222, 0), (3222, 3230)])
                self.assertTrue(proj["exact"])
                self.assertEqual(len(proj["projections"]), 2)
                self.assertTrue(proj["projections"][0]["on_minimap"])
                self.assertIsNotNone(proj["projections"][0]["minimap_point"])

                # 3. next_hop -> keep_moving (dest_remaining=10 > lead=5, moving north toward Varrock)
                nh_keep = backend.next_hop("varrock", lead_tiles=5, hop_tiles=12)
                self.assertEqual(nh_keep["status"], "keep_moving")
                self.assertEqual(nh_keep["dest_remaining"], 10)
                self.assertIn("dest_remaining<=5", nh_keep["recommended_wait"])

                # 4. wait_until dest_remaining<=5 over SSE
                def _advance_close() -> None:
                    state["tick"] = 203
                    state["tile"] = [3222, 3224, 0]
                    state["dest_remaining"] = 4

                state["sse_events"] = [("tick", {"tick": 203}, _advance_close)]
                w_rem = backend.wait_until(["dest_remaining<=5", "combat", "dismissible"], timeout_s=2.0)
                self.assertTrue(w_rem["matched"])
                self.assertEqual(w_rem["predicate"], "dest_remaining<=5")
                self.assertEqual(w_rem["deltas"]["dest_remaining"], 4)

                # 5. next_hop -> queue_next_hop (now dest_remaining=4 <= lead=5)
                nh_queue = backend.next_hop("varrock", lead_tiles=5, hop_tiles=12)
                self.assertEqual(nh_queue["status"], "queue_next_hop")
                self.assertEqual(len(nh_queue["waypoint"]), 3)
                self.assertTrue(nh_queue["projection"]["exact"])
                self.assertTrue(nh_queue["projection"]["on_minimap"])
                self.assertLessEqual(
                    max(abs(nh_queue["waypoint"][0] - 3222), abs(nh_queue["waypoint"][1] - 3224)),
                    14,
                )

                # 6. next_hop -> obstacle (closed Open door ahead)
                state["objects"] = [
                    {
                        "id": 1535,
                        "name": "Door",
                        "tile": [3222, 3226, 0],
                        "actions": ["Open"],
                        "canvas_point": [260, 146],
                        "hull_points": [[260, 146]],
                    }
                ]
                nh_obs = backend.next_hop("varrock", lead_tiles=5, hop_tiles=12)
                self.assertEqual(nh_obs["status"], "obstacle")
                self.assertEqual(nh_obs["obstacle"]["id"], 1535)
                self.assertEqual(nh_obs["obstacle"]["action"], "Open")
                self.assertEqual(nh_obs["obstacle"]["canvas_point"], [260, 146])

                # wait_until obstacle when stationary next to Open door
                state["destination"] = None
                state["dest_remaining"] = None
                w_obs = backend.wait_until(["obstacle"], timeout_s=1.0)
                self.assertTrue(w_obs["matched"])
                self.assertEqual(w_obs["predicate"], "obstacle")
                state["objects"] = []

                # 7. next_hop -> arrived (within arrive_radius=2)
                nh_arr = backend.next_hop((3222, 3225, 0), arrive_radius=2)
                self.assertEqual(nh_arr["status"], "arrived")

                # 8. next_hop -> interrupt (combat & dismissible) + wait_until combat & dismissible
                state["in_combat"] = True
                nh_cbt = backend.next_hop("varrock")
                self.assertEqual(nh_cbt["status"], "interrupt")
                self.assertEqual(nh_cbt["reason"], "combat")
                w_cbt = backend.wait_until(["combat"], timeout_s=1.0)
                self.assertTrue(w_cbt["matched"])

                state["in_combat"] = False
                state["dismissible"] = [{"id": 6747, "index": 5, "name": "Frog", "tile": [3222, 3225, 0]}]
                nh_dis = backend.next_hop("varrock")
                self.assertEqual(nh_dis["status"], "interrupt")
                self.assertEqual(nh_dis["reason"], "dismissible")
                w_dis = backend.wait_until(["dismissible"], timeout_s=1.0)
                self.assertTrue(w_dis["matched"])

            # 9. Fallback project_tiles on mock mode (exact=False, never crashes)
            with LiveBackend(mode="mock") as mock_backend:
                p_mock = mock_backend.project_tiles([(3225, 3222, 0), (3500, 3500, 0)])
                self.assertFalse(p_mock["exact"])
                self.assertTrue(p_mock["projections"][0]["in_scene"])
                self.assertFalse(p_mock["projections"][1]["in_scene"])
                self.assertIsNone(p_mock["projections"][0]["minimap_point"])
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

    def test_scorecard_moving_ratio_and_stop_and_go_gap_anomaly(self) -> None:
        tracker = ScorecardTracker()

        def _s(tick: int, x: int) -> WorldSnapshot:
            return WorldSnapshot(
                source="rpc",
                connected=True,
                logged_in=True,
                stale_ms=20,
                tick=tick,
                player={"x": x, "y": 3218, "plane": 0, "hp": 11, "max_hp": 11, "prayer": 1, "max_prayer": 1, "run_energy": 100, "interacting": None},
                window={"focus_owner": True},
            )

        # Start at x=3220 (t=0.0), move to x=3222 (t=0.6), pause for 2.6s (t=1.2, t=2.4), then resume moving to x=3224 (t=3.2)
        self.assertEqual(tracker.record(_s(10, 3220), now_s=0.0), [])
        self.assertEqual(tracker.record(_s(11, 3222), now_s=0.6), [])
        self.assertEqual(tracker.record(_s(12, 3222), now_s=1.2), [])
        self.assertEqual(tracker.record(_s(13, 3222), now_s=2.4), [])
        anomalies = tracker.record(_s(14, 3224), now_s=3.2)
        self.assertIn("stop_and_go_gap", [a["kind"] for a in anomalies])

        summary = tracker.summary()
        self.assertEqual(summary["ticks_observed"], 5)
        self.assertEqual(summary["moving_ticks"], 2)
        self.assertEqual(summary["moving_ratio"], 0.4)
        self.assertEqual(summary["inter_hop_gaps_s"], [2.6])
        self.assertEqual(summary["inter_hop_gap_p50_s"], 2.6)
        self.assertEqual(summary["inter_hop_gap_max_s"], 2.6)


class TestV023DialogueFastSkipAndCache(unittest.TestCase):
    def test_presets_normalize_all_five_plan_statuses_and_cache(self) -> None:
        required_presets = {
            "rune_mysteries",
            "restless_ghost",
            "goblin_diplomacy",
            "dorics_quest",
            "cooks_assistant",
            "witchs_potion",
            "demon_slayer",
            "pirates_treasure",
        }
        self.assertTrue(required_presets.issubset(set(QUEST_DIALOGUE_PRESETS.keys())))

        # Legacy pre-v0.2.3 dialogue normalization infers kind, option_items, and 12-char hash
        legacy_opts = normalize_dialogue(
            {"open": True, "speaker": "Duke Horacio", "text": None, "options": ["Have you any quests for me?", "Nothing."]}
        )
        self.assertEqual(legacy_opts["kind"], "options")
        self.assertEqual(len(legacy_opts["option_items"]), 2)
        self.assertEqual(legacy_opts["option_items"][0]["key"], "1")
        self.assertEqual(len(legacy_opts["dialogue_hash"] or ""), 12)

        # 1. closed -> done
        r_done = plan_dialogue_step({"open": False})
        self.assertEqual(r_done["status"], "done")
        self.assertEqual(r_done["action"], "none")
        self.assertIsNone(r_done["dialogue"]["dialogue_hash"])

        # 2. please_wait -> wait
        r_wait = plan_dialogue_step({"open": True, "kind": "please_wait", "is_please_wait": True, "speaker": "Sedridor", "text": "Wait..."})
        self.assertEqual(r_wait["status"], "wait")
        self.assertEqual(r_wait["action"], "wait_tick")
        self.assertEqual(r_wait["recommended_wait"], ["dialogue_advance"])

        # 3. continue -> advance
        pred = {"known": True, "expected_continues": 4, "runs": 2, "options_seen": ["Yes."]}
        r_adv = plan_dialogue_step(
            {"open": True, "kind": "continue", "widget_group": 231, "speaker": "Duke Horacio", "text": "Hello!", "continue_box": [120, 440, 200, 18]},
            prediction=pred,
        )
        self.assertEqual(r_adv["status"], "advance")
        self.assertEqual(r_adv["action"], "press_space")
        self.assertEqual(r_adv["key"], "Space")
        self.assertEqual(r_adv["click_box"], [120, 440, 200, 18])
        self.assertEqual(r_adv["prediction"], pred)

        # 4. options -> choose via preset, explicit substring, and exact key priority
        opt_dlg = {
            "open": True,
            "kind": "options",
            "widget_group": 219,
            "options": ["Have you any quests for me?", "Never mind."],
            "option_items": [
                {"key": "1", "index": 1, "text": "Have you any quests for me?", "box": [100, 390, 220, 18]},
                {"key": "2", "index": 2, "text": "Never mind.", "box": [100, 412, 220, 18]},
            ],
        }
        r_preset = plan_dialogue_step(opt_dlg, preset="rune_mysteries")
        self.assertEqual(r_preset["status"], "choose")
        self.assertEqual(r_preset["action"], "press_key")
        self.assertEqual(r_preset["key"], "1")
        self.assertEqual(r_preset["click_box"], [100, 390, 220, 18])

        # Explicit choice overrides preset
        r_explicit = plan_dialogue_step(opt_dlg, choices=["2"], preset="rune_mysteries")
        self.assertEqual(r_explicit["status"], "choose")
        self.assertEqual(r_explicit["key"], "2")

        # 5. options -> need_choice when nothing matches
        r_need = plan_dialogue_step(opt_dlg, choices=["nonexistent"], preset="cooks_assistant")
        self.assertEqual(r_need["status"], "need_choice")
        self.assertEqual(r_need["action"], "ask_llm")
        self.assertEqual(len(r_need["options"]), 2)

        # DialogueCache record/predict + 0600 permissions
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "dialogue-cache.json"
            cache = DialogueCache(cache_file)
            self.assertFalse(cache.predict("Duke Horacio", "rune_mysteries")["known"])
            cache.record("Duke Horacio", "rune_mysteries", continue_count=5, options_seen=["Yes."], duration_s=4.2)
            cache.record("Duke Horacio", "rune_mysteries", continue_count=3, options_seen=["Yes.", "Ok, here you are."], duration_s=3.8)
            mode = cache_file.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)
            p = cache.predict("Duke Horacio", "rune_mysteries")
            self.assertTrue(p["known"])
            self.assertEqual(p["expected_continues"], 4)
            self.assertEqual(p["runs"], 2)
            self.assertEqual(p["options_seen"], ["Yes.", "Ok, here you are."])

    def test_dialogue_next_and_dialogue_advance_sse_five_panel_sequence(self) -> None:
        token = "v023secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"

        panels: list[dict[str, Any]] = [
            {"open": True, "kind": "continue", "widget_group": 231, "is_please_wait": False, "speaker": "Archmage Sedridor", "text": "Welcome, adventurer!", "options": [], "continue_box": [120, 440, 220, 18], "option_items": [], "dialogue_hash": "aaaa11110001"},
            {"open": True, "kind": "please_wait", "widget_group": 231, "is_please_wait": True, "speaker": "Archmage Sedridor", "text": "Welcome, adventurer!", "options": [], "continue_box": [120, 440, 220, 18], "option_items": [], "dialogue_hash": "bbbb22220002"},
            {
                "open": True,
                "kind": "options",
                "widget_group": 219,
                "is_please_wait": False,
                "speaker": None,
                "text": "Select an Option",
                "options": ["I'm looking for the head wizard.", "Nothing."],
                "continue_box": None,
                "option_items": [
                    {"key": "1", "index": 1, "text": "I'm looking for the head wizard.", "box": [110, 392, 240, 18]},
                    {"key": "2", "index": 2, "text": "Nothing.", "box": [110, 414, 240, 18]},
                ],
                "dialogue_hash": "cccc33330003",
            },
            {"open": True, "kind": "continue", "widget_group": 229, "is_please_wait": False, "speaker": None, "text": "Sedridor hands you a research package.", "options": [], "continue_box": [120, 440, 220, 18], "option_items": [], "dialogue_hash": "dddd44440004"},
            {"open": False, "kind": "closed", "widget_group": None, "is_please_wait": False, "speaker": None, "text": None, "options": [], "continue_box": None, "option_items": [], "dialogue_hash": None},
        ]
        state: dict[str, Any] = {"idx": 0, "tick": 500}

        class _V023Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                dlg = panels[state["idx"]]
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "logged_in": True, "world": 302})
                elif self.path.startswith("/v1/dialogue"):
                    self._json({"schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "dialogue": dlg, "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""}})
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {"tile": [3102, 9573, 0], "hp": 11, "max_hp": 11, "prayer": 1, "max_prayer": 1, "run_energy": 100},
                            "skills": {},
                            "inventory": [],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": dlg,
                            "window": {"canvas_size": [765, 503], "viewport": [4, 4, 512, 334], "focus_owner": True},
                        }
                    )
                elif self.path.startswith("/v1/entities"):
                    self._json({"npcs": [], "objects": [], "ground_items": []})
                elif self.path.startswith("/v1/events"):
                    # Advance panel index on SSE subscribe and emit dialogue change event
                    if state["idx"] + 1 < len(panels):
                        state["idx"] += 1
                        state["tick"] += 1
                    nxt = panels[state["idx"]]
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    ev_payload = {"tick": state["tick"], "kind": nxt["kind"], "open": nxt["open"], "dialogue_hash": nxt["dialogue_hash"]}
                    self.wfile.write(f"event: dialogue\ndata: {json.dumps(ev_payload)}\n\n".encode("utf-8"))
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V023Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cache_path = Path(tmp) / "cache.json"
                DialogueCache(cache_path).record("Archmage Sedridor", "rune_mysteries", continue_count=3, options_seen=["I'm looking for the head wizard."])

                with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                    backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                    # Panel 0: continue -> advance (with cache prediction)
                    step0 = backend.dialogue_next(preset="rune_mysteries", cache_path=str(cache_path))
                    self.assertEqual(step0["status"], "advance")
                    self.assertEqual(step0["key"], "Space")
                    self.assertEqual(step0["prediction"]["expected_continues"], 3)

                    # Wait SSE dialogue_advance -> Panel 1 (please_wait)
                    w1 = backend.wait_until(["dialogue_advance"], timeout_s=2.0)
                    self.assertTrue(w1["matched"])
                    self.assertEqual(w1["deltas"]["dialogue_kind"], "please_wait")
                    step1 = backend.dialogue_next(preset="rune_mysteries")
                    self.assertEqual(step1["status"], "wait")

                    # Wait SSE dialogue_advance -> Panel 2 (options -> preset match key "1")
                    w2 = backend.wait_until(["dialogue_advance"], timeout_s=2.0)
                    self.assertTrue(w2["matched"])
                    self.assertEqual(w2["deltas"]["dialogue_kind"], "options")
                    step2 = backend.dialogue_next(preset="rune_mysteries")
                    self.assertEqual(step2["status"], "choose")
                    self.assertEqual(step2["key"], "1")
                    self.assertIn("head wizard", step2["matched_option"])

                    # Wait SSE dialogue_advance -> Panel 3 (MESSAGEBOX 229 continue)
                    w3 = backend.wait_until(["dialogue_advance"], timeout_s=2.0)
                    self.assertTrue(w3["matched"])
                    step3 = backend.dialogue_next(preset="rune_mysteries")
                    self.assertEqual(step3["status"], "advance")
                    self.assertEqual(step3["dialogue"]["widget_group"], 229)

                    # Wait SSE dialogue_advance -> Panel 4 (closed -> done)
                    w4 = backend.wait_until(["dialogue_advance"], timeout_s=2.0)
                    self.assertTrue(w4["matched"])
                    self.assertFalse(w4["deltas"]["dialogue_open"])
                    step4 = backend.dialogue_next(preset="rune_mysteries")
                    self.assertEqual(step4["status"], "done")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


class TestV030InventoryAndObjectSkilling(unittest.TestCase):
    def test_plan_inventory_op_all_ops_switch_tab_and_drop_all_keep(self) -> None:
        base_inv = [
            {"slot": 0, "id": 1265, "name": "Bronze pickaxe", "qty": 1, "actions": ["Wield", "Drop"], "slot_box": [563, 213, 36, 32]},
            {"slot": 1, "id": 436, "name": "Copper ore", "qty": 1, "actions": ["Drop"], "slot_box": [605, 213, 36, 32]},
            {"slot": 2, "id": 333, "name": "Trout", "qty": 1, "actions": ["Eat", "Drop"], "slot_box": [647, 213, 36, 32]},
            {"slot": 3, "id": 2434, "name": "Prayer potion(4)", "qty": 1, "actions": ["Drink", "Drop"], "slot_box": [689, 213, 36, 32]},
            {"slot": 4, "id": 526, "name": "Bones", "qty": 1, "actions": ["Bury", "Drop"], "slot_box": [563, 249, 36, 32]},
            {"slot": 5, "id": 436, "name": "Copper ore", "qty": 1, "actions": ["Drop"], "slot_box": [605, 249, 36, 32]},
            {"slot": 6, "id": 946, "name": "Knife", "qty": 1, "actions": ["Drop"], "slot_box": [647, 249, 36, 32]},
            {"slot": 7, "id": 1511, "name": "Logs", "qty": 1, "actions": ["Drop"], "slot_box": [689, 249, 36, 32]},
            {"slot": 8, "id": 22711, "name": "Coin pouch", "qty": 5, "actions": ["Open-all", "Drop"], "slot_box": [563, 285, 36, 32]},
        ]
        state = {"inventory": base_inv, "active_tab": 3, "tabs": {"inventory": [626, 168, 33, 36]}}

        # switch_tab when active_tab != 3 (except find)
        wrong_tab = dict(state, active_tab=0)
        sw = plan_inventory_op(wrong_tab, op="eat")
        self.assertEqual(sw["status"], "switch_tab")
        self.assertEqual(sw["key"], "Escape")
        self.assertEqual(sw["tab_box"], [626, 168, 33, 36])
        self.assertEqual(plan_inventory_op(wrong_tab, op="find", item="trout")["status"], "ready")

        # eat / drink / equip / bury / open / drop / use / find
        self.assertEqual(plan_inventory_op(state, op="eat")["item_name"], "Trout")
        self.assertEqual(plan_inventory_op(state, op="drink")["item_name"], "Prayer potion(4)")
        eq = plan_inventory_op(state, op="equip", item="pickaxe")
        self.assertEqual(eq["action_verb"], "Wield")
        self.assertEqual(plan_inventory_op(state, op="bury")["item_name"], "Bones")
        self.assertEqual(plan_inventory_op(state, op="open")["item_name"], "Coin pouch")
        dr = plan_inventory_op(state, op="drop", item="copper")
        self.assertTrue(dr["shift_click"])
        self.assertEqual(dr["slot"], 1)
        self.assertEqual(plan_inventory_op(state, op="use", item="knife")["slot"], 6)
        self.assertEqual(plan_inventory_op(state, op="find", item="logs")["slot"], 7)

        # use_on matches both source and target boxes
        uo = plan_inventory_op(state, op="use_on", item="knife", target_item="logs")
        self.assertEqual(uo["status"], "ready")
        self.assertEqual(uo["slot"], 6)
        self.assertEqual(uo["target_slot"], 7)
        self.assertEqual(uo["target_slot_box"], [689, 249, 36, 32])

        # drop_all with keep filter excludes pickaxe & trout
        da = plan_inventory_op(state, op="drop_all", item="copper", keep=["pickaxe"])
        self.assertEqual(da["status"], "ready")
        self.assertTrue(da["shift_click"])
        self.assertEqual([b["slot"] for b in da["batch_slots"]], [1, 5])

        da_all = plan_inventory_op(state, op="drop_all", keep=["pickaxe", "trout", "prayer", "knife", "logs", "pouch"])
        self.assertEqual({b["item_name"] for b in da_all["batch_slots"]}, {"Copper ore", "Bones"})

        # not_found & invalid op
        self.assertEqual(plan_inventory_op(state, op="eat", item="shark")["status"], "not_found")
        with self.assertRaises(ValueError):
            plan_inventory_op(state, op="alch_invalid")

    def test_plan_object_interact_all_statuses(self) -> None:
        base_snap = {
            "player": {"x": 3222, "y": 3218, "plane": 0, "animation": -1, "is_idle": True, "idle_ticks": 3},
            "inventory": [{"slot": 0, "id": 1265, "qty": 1}],
            "inventory_meta": {"used_slots": 1, "free_slots": 27, "is_full": False, "is_empty": False},
            "combat": {"in_combat": False, "attackers": [], "recent_hitsplats": []},
            "dismissible_npcs": [],
        }
        ents = {
            "objects": [
                {"id": 10943, "name": "Copper rocks", "tile": [3226, 3218, 0], "actions": ["Mine"], "distance": 4, "in_viewport": False, "canvas_point": None},
                {"id": 10943, "name": "Copper rocks", "tile": [3224, 3218, 0], "actions": ["Mine"], "distance": 2, "in_viewport": True, "hull_points": [[280, 175], [282, 170]], "clickbox": [270, 165, 20, 20]},
            ]
        }

        # 1. interact (prefers in_viewport=True & nearest)
        r_int = plan_object_interact(base_snap, ents, name="copper", action="Mine")
        self.assertEqual(r_int["status"], "interact")
        self.assertEqual(r_int["action_verb"], "Mine")
        self.assertEqual(r_int["distance"], 2)
        self.assertEqual(r_int["aim_points"], [[280, 175], [282, 170]])
        self.assertIn("xp_drop", r_int["recommended_wait"])

        # 2. approach_or_rotate (only offscreen object available)
        r_off = plan_object_interact(base_snap, {"objects": [ents["objects"][0]]}, name="copper")
        self.assertEqual(r_off["status"], "approach_or_rotate")
        self.assertEqual(r_off["distance"], 4)

        # 3. depleted_or_missing
        r_dep = plan_object_interact(base_snap, {"objects": []}, name="iron rocks")
        self.assertEqual(r_dep["status"], "depleted_or_missing")

        # 4. busy (animating or is_idle=False)
        busy_snap = dict(base_snap, player=dict(base_snap["player"], animation=625, is_idle=False, idle_ticks=0))
        r_busy = plan_object_interact(busy_snap, ents, name="copper")
        self.assertEqual(r_busy["status"], "busy")
        self.assertIn("idle_ticks=2", r_busy["recommended_wait"])

        # 5. inventory_full (unless stop_when_full=False)
        full_snap = dict(base_snap, inventory_meta={"used_slots": 28, "free_slots": 0, "is_full": True, "is_empty": False})
        self.assertEqual(plan_object_interact(full_snap, ents, name="copper", stop_when_full=True)["status"], "inventory_full")
        self.assertEqual(plan_object_interact(full_snap, ents, name="copper", stop_when_full=False)["status"], "interact")

        # 6. interrupt (combat & dismissible)
        cbt_snap = dict(base_snap, combat={"in_combat": True, "attackers": [{"name": "Mugger"}], "recent_hitsplats": []})
        self.assertEqual(plan_object_interact(cbt_snap, ents, name="copper")["status"], "interrupt")

    def test_v1_inventory_client_live_backend_and_skilling_sse_waits(self) -> None:
        token = "v030secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"
        state: dict[str, Any] = {
            "tick": 700,
            "animation": 625,
            "is_idle": False,
            "idle_ticks": 0,
            "inventory": [
                {"slot": 0, "id": 1265, "name": "Bronze pickaxe", "qty": 1, "actions": ["Wield", "Drop"], "slot_box": [563, 213, 36, 32]},
                {"slot": 1, "id": 436, "name": "Copper ore", "qty": 1, "actions": ["Drop"], "slot_box": [605, 213, 36, 32]},
            ],
            "active_tab": 3,
            "tabs": {"inventory": [626, 168, 33, 36]},
            "xp_drops": [],
            "sse_events": [],
        }

        class _V030Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                used = len(state["inventory"])
                meta = {"used_slots": used, "free_slots": max(0, 28 - used), "is_full": used >= 28, "is_empty": used == 0}
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "logged_in": True, "world": 302})
                elif self.path.startswith("/v1/inventory"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "inventory": state["inventory"],
                            "inventory_meta": meta,
                            "active_tab": state["active_tab"],
                            "tabs": state["tabs"],
                        }
                    )
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {
                                "tile": [3228, 3147, 0],
                                "hp": 11,
                                "max_hp": 11,
                                "prayer": 1,
                                "max_prayer": 1,
                                "run_energy": 100,
                                "animation": state["animation"],
                                "is_idle": state["is_idle"],
                                "idle_ticks": state["idle_ticks"],
                            },
                            "skills": {},
                            "inventory": state["inventory"],
                            "inventory_meta": meta,
                            "active_tab": state["active_tab"],
                            "tabs": state["tabs"],
                            "recent_xp_drops": state["xp_drops"],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {"open": False},
                            "window": {"canvas_size": [765, 503], "viewport": [4, 4, 512, 334], "focus_owner": True},
                        }
                    )
                elif self.path.startswith("/v1/entities"):
                    self._json(
                        {
                            "npcs": [],
                            "objects": [
                                {"id": 10943, "name": "Copper rocks", "tile": [3229, 3147, 0], "actions": ["Mine"], "distance": 1, "in_viewport": True, "hull_points": [[275, 175]], "clickbox": [265, 165, 20, 20]}
                            ],
                            "ground_items": [],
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V030Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                # 1. inventory_state + inv_next
                inv_s = backend.inventory_state()
                self.assertEqual(inv_s["source"], "rpc")
                self.assertEqual(inv_s["inventory_meta"]["used_slots"], 2)
                self.assertEqual(inv_s["active_tab"], 3)

                nxt_drop = backend.inv_next(op="drop_all", item="copper", keep=["pickaxe"])
                self.assertEqual(nxt_drop["status"], "ready")
                self.assertEqual(len(nxt_drop["batch_slots"]), 1)

                # 2. object_next while animating -> busy
                self.assertEqual(backend.object_next(name="copper", action="Mine")["status"], "busy")

                # 3. SSE wait_until xp_drop=Mining
                def _xp_mined() -> None:
                    state["tick"] = 702
                    state["xp_drops"] = [{"ts_ms": 1, "tick": 702, "skill": "Mining", "xp_delta": 18, "xp_total": 850, "level": 8}]

                state["sse_events"] = [("xp_drop", {"tick": 702, "skill": "Mining", "xp_delta": 18}, _xp_mined)]
                w_xp = backend.wait_until(["xp_drop=Mining"], timeout_s=2.0)
                self.assertTrue(w_xp["matched"])
                self.assertEqual(w_xp["deltas"]["new_xp_drops"][0]["skill"], "Mining")

                # 4. SSE wait_until idle_ticks=2 -> then object_next -> interact
                def _go_idle() -> None:
                    state["tick"] = 704
                    state["animation"] = -1
                    state["is_idle"] = True
                    state["idle_ticks"] = 2

                state["sse_events"] = [("tick", {"tick": 704}, _go_idle)]
                w_idle = backend.wait_until(["idle_ticks=2"], timeout_s=2.0)
                self.assertTrue(w_idle["matched"])
                self.assertEqual(w_idle["deltas"]["idle_ticks"], 2)
                self.assertEqual(backend.object_next(name="copper", action="Mine")["status"], "interact")

                # 5. SSE wait_until inv_full
                def _fill_inv() -> None:
                    state["tick"] = 710
                    state["inventory"] = [{"slot": i, "id": 436, "name": "Copper ore", "qty": 1} for i in range(28)]

                state["sse_events"] = [("inventory", {"tick": 710}, _fill_inv)]
                w_full = backend.wait_until(["inv_full"], timeout_s=2.0)
                self.assertTrue(w_full["matched"])

                # 6. SSE wait_until inv_empty
                def _empty_inv() -> None:
                    state["tick"] = 712
                    state["inventory"] = []

                state["sse_events"] = [("inventory", {"tick": 712}, _empty_inv)]
                w_empty = backend.wait_until(["inv_empty"], timeout_s=2.0)
                self.assertTrue(w_empty["matched"])
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


class TestV031GeBankMakexPlannersAndWaits(unittest.TestCase):
    def test_plan_ge_step_all_branches(self) -> None:
        # closed -> open_ge; status still works when closed
        closed = {"open": False, "mode": "closed", "slots": [], "inventory_coins": 500_000}
        self.assertEqual(plan_ge_step(closed, action="buy", item="Shark")["status"], "open_ge")
        st_closed = plan_ge_step(closed, action="status")
        self.assertEqual(st_closed["status"], "status")
        self.assertEqual(st_closed["inventory_coins"], 500_000)

        # overview -> open_slot (buy/sell), collect, abort
        overview = {
            "open": True,
            "mode": "overview",
            "collect_box": [400, 50, 70, 22],
            "inventory_coins": 15_000_000,
            "slots": [
                {"slot": 0, "state": "BUYING", "item_id": 385, "item_name": "Shark", "total_qty": 100, "qty_sold": 20, "price": 800, "slot_box": [40, 80, 110, 90]},
                {"slot": 1, "state": "BOUGHT", "item_id": 561, "item_name": "Nature rune", "total_qty": 500, "qty_sold": 500, "price": 165, "slot_box": [160, 80, 110, 90]},
                {"slot": 2, "state": "EMPTY", "item_id": 0, "item_name": "", "slot_box": [280, 80, 110, 90], "buy_box": [290, 110, 40, 40], "sell_box": [340, 110, 40, 40]},
            ],
        }
        r_buy = plan_ge_step(overview, action="buy", item="Abyssal whip")
        self.assertEqual(r_buy["status"], "open_slot")
        self.assertEqual(r_buy["slot"], 2)
        self.assertEqual(r_buy["click_box"], [290, 110, 40, 40])

        r_sell = plan_ge_step(overview, action="sell", item="Lobster")
        self.assertEqual(r_sell["click_box"], [340, 110, 40, 40])

        r_col = plan_ge_step(overview, action="collect")
        self.assertEqual(r_col["status"], "collect")
        self.assertEqual(r_col["ready_slots"], [1])
        self.assertEqual(r_col["click_box"], [400, 50, 70, 22])

        r_abt = plan_ge_step(overview, action="abort", item="shark")
        self.assertEqual(r_abt["status"], "abort_slot")
        self.assertEqual(r_abt["slot"], 0)

        # search -> select_search_result vs type_search
        search_st = {
            "open": True,
            "mode": "search",
            "search_results": [{"index": 0, "item_id": 4151, "name": "Abyssal whip", "box": [30, 380, 140, 32]}],
        }
        self.assertEqual(plan_ge_step(search_st, action="buy", item="abyssal whip")["status"], "select_search_result")
        self.assertEqual(plan_ge_step(search_st, action="buy", item="dragon bones")["status"], "type_search")

        # offer_setup -> set_quantity, set_price, confirm
        controls = [
            {"label": "...", "action": "Enter quantity", "box": [190, 200, 30, 20]},
            {"label": "+5%", "action": "+5%", "box": [390, 200, 30, 20]},
            {"label": "Enter price", "action": "Enter price", "box": [340, 200, 30, 20]},
            {"label": "Confirm", "action": "Confirm", "box": [220, 280, 100, 30]},
        ]
        setup_qty = {"open": True, "mode": "offer_setup", "setup": {"active": True, "confirm_box": [220, 280, 100, 30], "controls": controls}}
        self.assertEqual(plan_ge_step(setup_qty, action="buy", qty=100, price=800)["status"], "set_quantity")
        self.assertEqual(plan_ge_step(setup_qty, action="buy", qty=1, price=1500000)["status"], "set_price")
        self.assertEqual(plan_ge_step(setup_qty, action="buy", qty=1, price=None, bump_pct=5)["status"], "set_price")
        self.assertEqual(plan_ge_step(setup_qty, action="buy", qty=1, price=None, bump_pct=0)["status"], "confirm")

        with self.assertRaises(ValueError):
            plan_ge_step(overview, action="invalid")

    def test_plan_bank_step_and_plan_makex_step_all_branches(self) -> None:
        controls = {
            "deposit_inventory_box": [430, 300, 32, 32],
            "deposit_equipment_box": [468, 300, 32, 32],
            "search_box": [390, 300, 32, 32],
            "close_box": [482, 16, 22, 22],
            "note_toggle_box": [180, 300, 50, 22],
            "qty_1_box": [240, 300, 25, 22],
            "qty_all_box": [340, 300, 25, 22],
        }
        closed_bank = {"open": False}
        self.assertEqual(plan_bank_step(closed_bank, {}, action="deposit_all")["status"], "open_bank")

        open_bank = {
            "open": True,
            "withdraw_mode": "1",
            "withdraw_as_note": False,
            "controls": controls,
            "visible_items": [{"slot": 4, "id": 1521, "name": "Oak logs", "qty": 500, "box": [90, 110, 36, 32]}],
        }
        self.assertEqual(plan_bank_step(open_bank, {}, action="deposit_all")["status"], "deposit_all")
        self.assertEqual(plan_bank_step(open_bank, {}, action="deposit_gear")["status"], "deposit_gear")
        self.assertEqual(plan_bank_step(open_bank, {}, action="close")["key"], "Escape")

        # withdraw: note toggle -> quantity mode -> withdraw_item -> search_bank
        self.assertEqual(plan_bank_step(open_bank, {}, action="withdraw", item="oak logs", qty="all", noted=True)["status"], "toggle_note")
        self.assertEqual(plan_bank_step(open_bank, {}, action="withdraw", item="oak logs", qty="all", noted=False)["status"], "set_quantity_mode")
        ready_bank = dict(open_bank, withdraw_mode="all")
        w_hit = plan_bank_step(ready_bank, {}, action="withdraw", item="oak logs", qty="all", noted=False)
        self.assertEqual(w_hit["status"], "withdraw_item")
        self.assertEqual(w_hit["click_box"], [90, 110, 36, 32])
        w_miss = plan_bank_step(ready_bank, {}, action="withdraw", item="shark", qty="all", noted=False)
        self.assertEqual(w_miss["status"], "search_bank")
        self.assertEqual(w_miss["click_box"], [390, 300, 32, 32])

        # Make-X planner
        self.assertEqual(plan_makex_step({"open": False, "items": []})["status"], "not_open")
        mx_open = {
            "open": True,
            "title": "What would you like to make?",
            "items": [
                {"key": "1", "index": 1, "item_id": 50, "name": "Shortbow (u)", "box": [60, 390, 60, 50], "is_default_space": True},
                {"key": "2", "index": 2, "item_id": 48, "name": "Longbow (u)", "box": [140, 390, 60, 50], "is_default_space": False},
            ],
        }
        m_def = plan_makex_step(mx_open)
        self.assertEqual(m_def["status"], "start_makex")
        self.assertEqual(m_def["key"], "Space")
        self.assertEqual(m_def["matched_item"], "Shortbow (u)")
        m_two = plan_makex_step(mx_open, item="longbow")
        self.assertEqual(m_two["key"], "2")
        self.assertEqual(plan_makex_step(mx_open, item="shield")["status"], "item_not_found")

    def test_v1_ge_bank_makex_endpoints_and_sse_waits(self) -> None:
        token = "v031secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"
        state: dict[str, Any] = {
            "tick": 900,
            "ge_open": False,
            "ge_offers": [{"slot": 0, "state": "BUYING", "item_id": 385, "total_qty": 10, "qty_sold": 0, "price": 800, "spent": 0}],
            "bank_open": False,
            "makex_open": False,
            "sse_events": [],
        }

        class _V031Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "logged_in": True, "world": 302})
                elif self.path.startswith("/v1/ge"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "logged_in": True,
                            "open": state["ge_open"],
                            "mode": "overview" if state["ge_open"] else "closed",
                            "collect_box": [400, 50, 70, 22] if state["ge_open"] else None,
                            "slots": [
                                {"slot": 0, "state": "EMPTY", "item_id": 0, "item_name": "", "total_qty": 0, "qty_sold": 0, "price": 0, "spent": 0, "slot_box": [40, 80, 110, 90], "buy_box": [50, 110, 40, 40], "sell_box": [100, 110, 40, 40]}
                            ],
                            "setup": {"active": False, "confirm_box": None, "back_box": None, "controls": []},
                            "search_results": [],
                            "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
                            "inventory_coins": 15_000_000,
                        }
                    )
                elif self.path.startswith("/v1/bank"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "logged_in": True,
                            "open": state["bank_open"],
                            "withdraw_mode": "all",
                            "withdraw_as_note": False,
                            "controls": {"deposit_inventory_box": [430, 300, 32, 32], "close_box": [482, 16, 22, 22]},
                            "visible_items": [{"slot": 0, "id": 1521, "name": "Oak logs", "qty": 200, "box": [90, 110, 36, 32]}],
                            "total_items": 1,
                            "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
                        }
                    )
                elif self.path.startswith("/v1/makex"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "open": state["makex_open"],
                            "title": "What would you like to make?",
                            "items": [{"key": "1", "index": 1, "item_id": 50, "name": "Shortbow (u)", "box": [60, 390, 60, 50], "is_default_space": True}] if state["makex_open"] else [],
                        }
                    )
                elif self.path.startswith("/v1/inventory"):
                    self._json({"schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "inventory": [], "inventory_meta": {"used_slots": 0, "free_slots": 28, "is_full": False, "is_empty": True}, "active_tab": 3, "tabs": {}})
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {"tile": [3165, 3487, 0], "hp": 11, "max_hp": 11, "prayer": 1, "max_prayer": 1, "run_energy": 100},
                            "skills": {},
                            "inventory": [],
                            "equipment": [],
                            "ge_offers": state["ge_offers"],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {"open": False},
                            "makex": {"open": state["makex_open"], "title": "", "items": []},
                            "window": {"canvas_size": [765, 503], "viewport": [4, 4, 512, 334], "focus_owner": True},
                        }
                    )
                elif self.path.startswith("/v1/entities"):
                    self._json({"npcs": [], "objects": [], "ground_items": []})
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V031Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                # SSE wait: ge_open -> then ge_next buy
                def _open_ge() -> None:
                    state["tick"] += 1
                    state["ge_open"] = True

                state["sse_events"] = [("tick", {"tick": 901}, _open_ge)]
                self.assertTrue(backend.wait_until(["ge_open"], timeout_s=2.0)["matched"])
                self.assertEqual(backend.ge_next(action="buy", item="Shark")["status"], "open_slot")

                # SSE wait: ge_filled
                def _fill_ge() -> None:
                    state["tick"] += 1
                    state["ge_offers"] = [{"slot": 0, "state": "BOUGHT", "item_id": 385, "total_qty": 10, "qty_sold": 10, "price": 800, "spent": 8000}]

                state["sse_events"] = [("ge", {"tick": 902}, _fill_ge)]
                self.assertTrue(backend.wait_until(["ge_filled"], timeout_s=2.0)["matched"])

                # SSE wait: bank_open -> bank_next withdraw -> bank_closed
                def _open_bank() -> None:
                    state["tick"] += 1
                    state["bank_open"] = True

                state["sse_events"] = [("tick", {"tick": 903}, _open_bank)]
                self.assertTrue(backend.wait_until(["bank_open"], timeout_s=2.0)["matched"])
                self.assertEqual(backend.bank_next(action="withdraw", item="oak logs", qty="all")["status"], "withdraw_item")

                def _close_bank() -> None:
                    state["tick"] += 1
                    state["bank_open"] = False

                state["sse_events"] = [("tick", {"tick": 904}, _close_bank)]
                self.assertTrue(backend.wait_until(["bank_closed"], timeout_s=2.0)["matched"])

                # SSE wait: makex_open -> makex_next -> makex_closed
                def _open_mx() -> None:
                    state["tick"] += 1
                    state["makex_open"] = True

                state["sse_events"] = [("makex", {"tick": 905, "open": True}, _open_mx)]
                self.assertTrue(backend.wait_until(["makex_open"], timeout_s=2.0)["matched"])
                self.assertEqual(backend.makex_next()["key"], "Space")

                def _close_mx() -> None:
                    state["tick"] += 1
                    state["makex_open"] = False

                state["sse_events"] = [("makex", {"tick": 906, "open": False}, _close_mx)]
                self.assertTrue(backend.wait_until(["makex_closed"], timeout_s=2.0)["matched"])
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


class TestV032EngineUpgradesAndTranscript(unittest.TestCase):
    def test_version_and_diff_transcript_recorder_zero_bytes_idle_and_multi_delta(self) -> None:
        self.assertEqual(__version__, "0.3.12")
        self.assertEqual(
            format_diff_line(4120, 0.6, ["MOVE (3222,3218,0)->(3224,3218,0)", "VARBIT 62: 0->1", "INV +1 Bones"]),
            "[t4120 +0.6s] MOVE (3222,3218,0)->(3224,3218,0) | VARBIT 62: 0->1 | INV +1 Bones",
        )
        self.assertEqual(format_diff_line(4120, 0.6, []), "")

        # 1. Idle ticks MUST emit 0 lines and 0 bytes
        idle_rec = DiffTranscriptRecorder()
        base = WorldSnapshot(
            source="rpc",
            connected=True,
            logged_in=True,
            tick=100,
            player={"x": 3222, "y": 3218, "plane": 0, "hp": 11, "max_hp": 11, "prayer": 1, "max_prayer": 1, "run_energy": 100, "animation": -1},
            skills={"Woodcutting": {"level": 15, "boosted": 15, "xp": 2500}},
            inventory=[{"id": 1351, "name": "Bronze axe", "qty": 1}],
        )
        for i in range(50):
            s = WorldSnapshot(**base.to_dict())
            s.tick = 100 + i
            self.assertIsNone(idle_rec.ingest(s, now_s=i * 0.6))
        idle_sum = idle_rec.summary()
        self.assertEqual(idle_sum["schema"], "osrs-terminal.transcript.v1")
        self.assertEqual(idle_sum["ticks_observed"], 50)
        self.assertEqual(idle_sum["changed_ticks"], 0)
        self.assertEqual(idle_sum["unchanged_ticks"], 50)
        self.assertEqual(idle_sum["lines_written"], 0)
        self.assertEqual(idle_sum["bytes_written"], 0)
        self.assertEqual(idle_sum["estimated_kb_per_hr"], 0.0)

        # 2. Multi-delta exact formatting across all atomic event categories
        rec = DiffTranscriptRecorder()
        self.assertIsNone(rec.ingest(base, now_s=0.0))

        s1 = WorldSnapshot(**base.to_dict())
        s1.tick = 101
        s1.player["x"] = 3224
        s1.player["hp"] = 10
        s1.player["prayer"] = 0
        s1.player["run_energy"] = 98
        s1.player["animation"] = 879
        s1.skills["Woodcutting"] = {"level": 15, "boosted": 15, "xp": 2525}
        s1.inventory = [{"id": 1351, "name": "Bronze axe", "qty": 1}, {"id": 526, "name": "Bones", "qty": 1}]
        s1.dialogue = {"open": True, "kind": "npc", "speaker": "Duke Horacio", "text": "Greetings <col=ff0000>adventurer</col>!"}
        s1.last_selection = {"ts_ms": 1001, "tick": 101, "option": "Talk-to", "target": "<col=ffff00>Duke Horacio</col>", "type": "NPC_FIRST_OPTION"}
        s1.recent_chat = [{"ts_ms": 1002, "tick": 101, "type": "GAMEMESSAGE", "text": "You chop some logs."}]
        s1.ge_offers = [{"slot": 0, "state": "BOUGHT", "item_id": 385, "item_name": "Shark", "total_qty": 10, "qty_sold": 10, "price": 800}]
        s1.makex = {"open": True, "title": "How many?", "items": []}
        ev1 = rec.ingest(
            s1,
            varbit_diffs=[
                {"ts_ms": 1003, "tick": 101, "varbit_id": 62, "varp_id": 29, "old_val": 0, "new_val": 1},
                {"ts_ms": 1004, "tick": 101, "varbit_id": -1, "varp_id": 101, "old_val": 3, "new_val": 4},
            ],
            now_s=0.6,
        )
        self.assertIsNotNone(ev1)
        assert ev1 is not None
        diffs = ev1["d"]
        self.assertIn("MOVE (3222,3218,0)->(3224,3218,0)", diffs)
        self.assertIn("HP 11->10", diffs)
        self.assertIn("PRAY 1->0", diffs)
        self.assertIn("RUN 100->98", diffs)
        self.assertIn("ANIM 879", diffs)
        self.assertIn("XP +25 Woodcutting(15)", diffs)
        self.assertIn("INV +1 Bones", diffs)
        self.assertIn("VARBIT 62: 0->1", diffs)
        self.assertIn("VARP 101: 3->4", diffs)
        self.assertIn('DIALOGUE continue Duke Horacio "Greetings adventurer!"', diffs)
        self.assertIn("SELECT Talk-to Duke Horacio", diffs)
        self.assertIn('CHAT "You chop some logs."', diffs)
        self.assertIn("GE 0 BOUGHT Shark 10@800", diffs)
        self.assertIn("MAKEX open", diffs)
        self.assertTrue(ev1["line"].startswith("[t101 +0.6s] "))

        # Transition back to IDLE, closed dialogue, closed makex, dropped Bones
        s2 = WorldSnapshot(**s1.to_dict())
        s2.tick = 102
        s2.player["animation"] = -1
        s2.inventory = [{"id": 1351, "name": "Bronze axe", "qty": 1}]
        s2.dialogue = {"open": False}
        s2.makex = {"open": False, "title": "", "items": []}
        ev2 = rec.ingest(s2, now_s=1.2)
        self.assertIsNotNone(ev2)
        assert ev2 is not None
        self.assertIn("IDLE", ev2["d"])
        self.assertIn("INV -1 Bones", ev2["d"])
        self.assertIn("DIALOGUE closed", ev2["d"])
        self.assertIn("MAKEX closed", ev2["d"])

        # 3. 100-tick realistic session stays compact (<5 KB over 100 ticks -> ~50 KB/hr)
        compact_rec = DiffTranscriptRecorder()
        for t_idx in range(100):
            s = WorldSnapshot(**base.to_dict())
            s.tick = 500 + t_idx
            # Realistic cadence: move or gain XP every ~10 ticks, mostly idle ticks
            s.player["x"] = 3222 + (t_idx // 10)
            s.skills["Woodcutting"] = {"level": 15, "boosted": 15, "xp": 2500 + (t_idx // 10) * 25}
            compact_rec.ingest(s, now_s=t_idx * 0.6)
        csum = compact_rec.summary(duration_s=60.0)
        self.assertEqual(csum["ticks_observed"], 100)
        self.assertEqual(csum["changed_ticks"], 9)
        self.assertEqual(csum["unchanged_ticks"], 91)
        self.assertLess(csum["bytes_written"], 5120)
        self.assertLess(csum["estimated_kb_per_hr"], 120.0)

    def test_rpc_varbit_diffs_entities_cache_sse_wait_and_record_transcript_files(self) -> None:
        token = "v032secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"
        state: dict[str, Any] = {
            "tick": 1200,
            "x": 3222,
            "varbit_diffs": [
                {"ts_ms": 1000, "tick": 1199, "varbit_id": 10, "varp_id": 5, "old_val": 0, "new_val": 1},
            ],
            "sse_events": [],
        }

        class _V032Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "logged_in": True, "world": 302})
                elif self.path.startswith("/v1/varbit-diffs"):
                    since_tick = 0
                    if "since_tick=" in self.path:
                        raw_st = self.path.split("since_tick=", 1)[1].split("&", 1)[0]
                        since_tick = int(raw_st or 0)
                    filtered = [d for d in state["varbit_diffs"] if int(d.get("tick", 0)) >= since_tick]
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "diffs": filtered,
                        }
                    )
                elif self.path.startswith("/v1/entities"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "cache_hit": True,
                            "build_us": 412,
                            "npcs": [],
                            "objects": [
                                {"id": 1276, "name": "Tree", "tile": [3223, 3218, 0], "actions": ["Chop down"]}
                            ],
                            "ground_items": [],
                        }
                    )
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 302,
                            "player": {"tile": [state["x"], 3218, 0], "hp": 11, "max_hp": 11, "prayer": 1, "max_prayer": 1, "run_energy": 100},
                            "skills": {},
                            "inventory": [],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {"open": False},
                            "window": {"canvas_size": [765, 503], "viewport": [4, 4, 512, 334], "focus_owner": True},
                            "recent_varbit_diffs": state["varbit_diffs"][-10:],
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V032Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                # 1. entities() preserves cache_hit and build_us
                ents = backend.entities(radius=16)
                self.assertTrue(ents["cache_hit"])
                self.assertEqual(ents["build_us"], 412)
                self.assertEqual(len(ents["objects"]), 1)

                # 2. varbit_diffs() + WorldSnapshot.recent_varbit_diffs
                vd = backend.varbit_diffs(since_tick=1199, limit=50)
                self.assertEqual(vd["source"], "rpc")
                self.assertEqual(len(vd["diffs"]), 1)
                self.assertEqual(vd["diffs"][0]["varbit_id"], 10)
                snap = backend.snapshot()
                self.assertEqual(len(snap.recent_varbit_diffs), 1)

                # 3. wait_until(["varbit_change=62"]) ignores pre-existing varbit 10 and wakes on SSE varbit_diff 62
                diff_62 = {"ts_ms": 2000, "tick": 1201, "varbit_id": 62, "varp_id": 29, "old_val": 0, "new_val": 1}

                def _emit_62() -> None:
                    state["tick"] = 1201
                    state["varbit_diffs"].append(diff_62)

                state["sse_events"] = [("varbit_diff", diff_62, _emit_62)]
                w = backend.wait_until(["varbit_change=62"], timeout_s=2.0)
                self.assertTrue(w["matched"])
                self.assertEqual(w["predicate"], "varbit_change=62")
                self.assertEqual(w["deltas"]["new_varbit_diffs"][-1]["varbit_id"], 62)

                # 4. record_transcript writes both .log and .jsonl cleanly on changes
                def _mutate_during_record() -> None:
                    time.sleep(0.06)
                    state["tick"] = 1202
                    state["x"] = 3224
                    state["varbit_diffs"].append({"ts_ms": 3000, "tick": 1202, "varbit_id": 63, "varp_id": 29, "old_val": 1, "new_val": 2})

                with tempfile.TemporaryDirectory() as tmp:
                    out_log = str(Path(tmp) / "run.log")
                    out_jsonl = str(Path(tmp) / "run.jsonl")
                    mt = threading.Thread(target=_mutate_during_record, daemon=True)
                    mt.start()
                    summary = record_transcript(
                        backend,
                        duration_s=0.22,
                        poll_interval_ms=30,
                        out_log=out_log,
                        out_jsonl=out_jsonl,
                    )
                    mt.join(timeout=1)

                    self.assertEqual(summary["schema"], "osrs-terminal.transcript.v1")
                    self.assertGreaterEqual(summary["changed_ticks"], 1)
                    self.assertGreaterEqual(summary["lines_written"], 1)
                    self.assertGreater(summary["bytes_written"], 0)
                    log_text = Path(out_log).read_text(encoding="utf-8")
                    self.assertIn("MOVE (3222,3218,0)->(3224,3218,0)", log_text)
                    self.assertIn("VARBIT 63: 1->2", log_text)
                    jsonl_lines = [json.loads(ln) for ln in Path(out_jsonl).read_text(encoding="utf-8").splitlines() if ln.strip()]
                    self.assertGreaterEqual(len(jsonl_lines), 1)
                    self.assertEqual(jsonl_lines[0]["t"], 1202)
                    self.assertIsInstance(jsonl_lines[0]["d"], list)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


class TestV033SpellsPrayerLootAndCombat(unittest.TestCase):
    def test_plan_spell_step_alch_questing_slot11_cooldown_switch_tab_and_teleports(self) -> None:
        spells_base = {
            "spellbook": "standard",
            "magic_level": 60,
            "magic_boosted": 60,
            "magic_tab_open": True,
            "magic_tab_box": [730, 170, 30, 35],
            "alch_cooldown_ticks": 0,
            "spells": [
                {"name": "High Level Alchemy", "widget_id": 14286887, "box": [705, 320, 24, 24]},
                {"name": "Varrock Teleport", "widget_id": 14286870, "box": [610, 260, 24, 24]},
            ],
        }
        inv_base = {
            "inventory": [
                {"slot": 0, "id": 561, "name": "Nature rune", "qty": 500, "slot_box": [560, 210, 36, 32]},
                {"slot": 11, "id": 1333, "name": "Rune scimitar", "qty": 25, "slot_box": [700, 315, 36, 32]},
            ],
            "inventory_meta": {"used_slots": 2, "free_slots": 26, "is_full": False, "is_empty": False},
        }

        # 1. Cooldown active
        s_cd = dict(spells_base, alch_cooldown_ticks=3)
        r_cd = plan_spell_step(s_cd, inv_base, spell="high_alch")
        self.assertEqual(r_cd["status"], "cooldown")
        self.assertEqual(r_cd["wait_ticks"], 3)

        # 2. Level required
        s_low = dict(spells_base, magic_level=40, magic_boosted=40)
        self.assertEqual(plan_spell_step(s_low, inv_base, spell="high_alch")["status"], "level_required")

        # 3. Missing Nature rune
        inv_no_nat = {"inventory": [{"slot": 11, "id": 1333, "name": "Rune scimitar", "qty": 10}]}
        self.assertEqual(plan_spell_step(spells_base, inv_no_nat, spell="high_alch")["status"], "missing_runes")

        # 4. No target item in slot 11
        inv_no_tgt = {"inventory": [{"slot": 0, "id": 561, "name": "Nature rune", "qty": 100}]}
        self.assertEqual(plan_spell_step(spells_base, inv_no_tgt, spell="high_alch")["status"], "no_target_item")

        # 5. Switch tab when magic tab closed
        s_closed = dict(spells_base, magic_tab_open=False)
        r_tab = plan_spell_step(s_closed, inv_base, spell="high_alch")
        self.assertEqual(r_tab["status"], "switch_tab")
        self.assertEqual(r_tab["key"], "F6")
        self.assertEqual(r_tab["tab_box"], [730, 170, 30, 35])

        # 6. Ready slot-11 aligned Alch-Questing cast
        r_ready = plan_spell_step(spells_base, inv_base, spell="high_alch")
        self.assertEqual(r_ready["status"], "cast_on_item")
        self.assertEqual(r_ready["spell"], "High Level Alchemy")
        self.assertEqual(r_ready["target_slot"], 11)
        self.assertTrue(r_ready["slot_aligned"])
        self.assertEqual(r_ready["target_item_name"], "Rune scimitar")
        self.assertEqual(r_ready["recommended_wait"], ["xp_drop=Magic"])

        # 7. Direct-cast teleport (shorthand varrock -> Varrock Teleport)
        r_tele = plan_spell_step(spells_base, inv_base, spell="varrock")
        self.assertEqual(r_tele["status"], "cast")
        self.assertEqual(r_tele["spell"], "Varrock Teleport")
        self.assertEqual(r_tele["spell_box"], [610, 260, 24, 24])
        self.assertIn("plane_changed", r_tele["recommended_wait"])

    def test_plan_prayer_step_quick_and_named_toggles(self) -> None:
        base = {
            "prayer_points": 45,
            "prayer_max": 70,
            "prayer_tab_open": False,
            "prayer_tab_box": [700, 170, 30, 35],
            "quick_prayer_active": False,
            "quick_prayer_orb_box": [540, 86, 26, 26],
            "active_prayers": [],
            "prayers": [
                {"name": "Protect from Melee", "active": False, "box": [620, 300, 32, 32]},
                {"name": "Piety", "active": False, "box": [660, 360, 32, 32]},
            ],
        }
        self.assertEqual(plan_prayer_step(dict(base, prayer_points=0), quick=True)["status"], "no_prayer_points")

        # Quick prayer toggle + already_set
        r_qp = plan_prayer_step(base, quick=True, enable=True)
        self.assertEqual(r_qp["status"], "toggle_quick_prayer")
        self.assertEqual(r_qp["click_box"], [540, 86, 26, 26])
        self.assertEqual(plan_prayer_step(dict(base, quick_prayer_active=True), quick=True, enable=True)["status"], "already_set")

        # Named prayer switch_tab -> toggle_prayer -> already_set
        r_sw = plan_prayer_step(base, pray="melee", enable=True)
        self.assertEqual(r_sw["status"], "switch_tab")
        self.assertEqual(r_sw["key"], "F5")

        r_tog = plan_prayer_step(dict(base, prayer_tab_open=True), pray="melee", enable=True)
        self.assertEqual(r_tog["status"], "toggle_prayer")
        self.assertEqual(r_tog["prayer"], "Protect from Melee")
        self.assertEqual(r_tog["click_box"], [620, 300, 32, 32])

        r_set = plan_prayer_step(dict(base, active_prayers=["PROTECT_FROM_MELEE"]), pray="melee", enable=True)
        self.assertEqual(r_set["status"], "already_set")

    def test_plan_loot_step_mark_of_grace_priority_ge_ranking_and_full_inv(self) -> None:
        snap = {"player": {"x": 3222, "y": 3218, "plane": 0}}
        inv_room = {"inventory": [{"id": 561, "name": "Nature rune", "qty": 50}], "inventory_meta": {"used_slots": 1, "free_slots": 27}}
        ents = {
            "ground_items": [
                {"id": 526, "name": "Bones", "qty": 1, "tile": [3223, 3218, 0], "ha_price": 0, "canvas_point": [260, 170]},
                {"id": 1333, "name": "Rune scimitar", "qty": 1, "tile": [3224, 3218, 0], "ha_price": 15360, "canvas_point": [280, 170]},
                {"id": 11849, "name": "Mark of grace", "qty": 1, "tile": [3225, 3218, 0], "ha_price": 0, "canvas_point": [300, 170]},
            ]
        }

        # Mark of grace always beats higher GP item
        r_mog = plan_loot_step(snap, ents, inv_room, min_value_gp=500, price_lookup={1333: 15200})
        self.assertEqual(r_mog["status"], "loot")
        self.assertEqual(r_mog["item_name"], "Mark of grace")
        self.assertTrue(r_mog["always_priority"])
        self.assertEqual(r_mog["click_point"], [300, 170])

        # Without Mark of grace, Rune scimitar beats Bones (which is below min_value_gp)
        ents_no_mog = {"ground_items": ents["ground_items"][:2]}
        r_scim = plan_loot_step(snap, ents_no_mog, inv_room, min_value_gp=500, price_lookup={1333: 15200})
        self.assertEqual(r_scim["status"], "loot")
        self.assertEqual(r_scim["item_name"], "Rune scimitar")
        self.assertEqual(r_scim["est_value_gp"], 15200)
        self.assertFalse(r_scim["always_priority"])

        # Inventory full rejects unstackable scimitar, allows stackable Mark of grace already in inv
        inv_full = {
            "inventory": [{"id": 11849, "name": "Mark of grace", "qty": 5}] + [{"id": 385, "name": "Shark", "qty": 1}] * 27,
            "inventory_meta": {"used_slots": 28, "free_slots": 0, "is_full": True},
        }
        self.assertEqual(plan_loot_step(snap, ents_no_mog, inv_full, min_value_gp=500)["status"], "inventory_full")
        self.assertEqual(plan_loot_step(snap, ents, inv_full, min_value_gp=500)["status"], "loot")

    def test_plan_combat_step_survival_first_priority_order(self) -> None:
        base_snap = {
            "player": {"x": 3222, "y": 3218, "plane": 0, "hp": 30, "max_hp": 70, "prayer": 10, "interacting": None},
            "combat": {
                "in_combat": False,
                "special_attack_pct": 100,
                "special_attack_enabled": False,
                "spec_orb_box": [550, 145, 26, 26],
                "auto_retaliate": True,
            },
        }
        inv_stocked = {
            "active_tab": 3,
            "tabs": {"inventory": [640, 170, 30, 35]},
            "inventory": [
                {"slot": 0, "id": 385, "name": "Shark", "qty": 1, "actions": ["Eat"], "slot_box": [560, 210, 36, 32]},
                {"slot": 1, "id": 2434, "name": "Prayer potion(4)", "qty": 1, "actions": ["Drink"], "slot_box": [602, 210, 36, 32]},
            ],
        }
        pray_off = {
            "prayer_points": 10,
            "prayer_max": 70,
            "prayer_tab_open": True,
            "active_prayers": [],
            "prayers": [{"name": "Protect from Melee", "active": False, "box": [620, 300, 32, 32]}],
        }
        ents = {
            "npcs": [
                {
                    "id": 3029,
                    "index": 42,
                    "name": "Goblin",
                    "tile": [3225, 3218, 0],
                    "actions": ["Attack"],
                    "in_viewport": True,
                    "canvas_point": [310, 180],
                    "hull_points": [[310, 180], [312, 182]],
                }
            ]
        }

        # Priority 1: HP low -> eat (or retreat_no_food when out of food)
        r_eat = plan_combat_step(base_snap, inv_stocked, pray_off, ents, target="Goblin", eat_pct=0.55, pray_below=15, protect="melee", spec_at=50)
        self.assertEqual(r_eat["status"], "eat")
        self.assertEqual(r_eat["item_name"], "Shark")

        r_retreat = plan_combat_step(base_snap, {"active_tab": 3, "inventory": []}, pray_off, ents, target="Goblin", eat_pct=0.55)
        self.assertEqual(r_retreat["status"], "retreat_no_food")

        # Priority 2: HP healthy, prayer low -> drink_prayer
        snap_ok_hp = json.loads(json.dumps(base_snap))
        snap_ok_hp["player"]["hp"] = 65
        r_drink = plan_combat_step(snap_ok_hp, inv_stocked, pray_off, ents, target="Goblin", pray_below=15, protect="melee", spec_at=50)
        self.assertEqual(r_drink["status"], "drink_prayer")
        self.assertIn("Prayer potion", r_drink["item_name"])

        # Priority 3: Prayer healthy, overhead off -> enable_prayer
        pray_high_off = dict(pray_off, prayer_points=50)
        r_pray = plan_combat_step(snap_ok_hp, inv_stocked, pray_high_off, ents, target="Goblin", pray_below=15, protect="melee", spec_at=50)
        self.assertEqual(r_pray["status"], "enable_prayer")
        self.assertEqual(r_pray["click_box"], [620, 300, 32, 32])

        # Priority 4: Overhead on, spec >= spec_at -> enable_spec
        pray_on = dict(pray_high_off, active_prayers=["PROTECT_FROM_MELEE"])
        r_spec = plan_combat_step(snap_ok_hp, inv_stocked, pray_on, ents, target="Goblin", pray_below=15, protect="melee", spec_at=50)
        self.assertEqual(r_spec["status"], "enable_spec")
        self.assertEqual(r_spec["click_box"], [550, 145, 26, 26])

        # Priority 5: Spec enabled, already interacting -> fighting
        snap_fight = json.loads(json.dumps(snap_ok_hp))
        snap_fight["combat"]["special_attack_enabled"] = True
        snap_fight["player"]["interacting"] = "Goblin"
        r_fight = plan_combat_step(snap_fight, inv_stocked, pray_on, ents, target="Goblin", protect="melee", spec_at=50)
        self.assertEqual(r_fight["status"], "fighting")

        # Priority 6: Not interacting -> attack nearest in-viewport NPC
        snap_ready = json.loads(json.dumps(snap_fight))
        snap_ready["player"]["interacting"] = None
        r_atk = plan_combat_step(snap_ready, inv_stocked, pray_on, ents, target="Goblin", protect="melee", spec_at=50)
        self.assertEqual(r_atk["status"], "attack")
        self.assertEqual(r_atk["npc_name"], "Goblin")
        self.assertEqual(r_atk["click_point"], [310, 180])
        self.assertEqual(len(r_atk["aim_points"]), 2)

        # No target available -> no_target
        self.assertEqual(plan_combat_step(snap_ready, inv_stocked, pray_on, {"npcs": []}, target="Dragon")["status"], "no_target")

    def test_v1_spells_and_prayer_rpc_and_backend_wiring(self) -> None:
        token = "v033secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"

        class _V033Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": 1500, "logged_in": True, "world": 302})
                elif self.path.startswith("/v1/spells"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": 1500,
                            "spellbook": "standard",
                            "magic_level": 75,
                            "magic_boosted": 75,
                            "magic_tab_open": True,
                            "magic_tab_box": [730, 170, 30, 35],
                            "alch_cooldown_ticks": 0,
                            "spells": [{"name": "High Level Alchemy", "widget_id": 14286887, "box": [705, 320, 24, 24]}],
                        }
                    )
                elif self.path.startswith("/v1/prayer"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": 1500,
                            "prayer_points": 55,
                            "prayer_max": 70,
                            "prayer_tab_open": True,
                            "prayer_tab_box": [700, 170, 30, 35],
                            "quick_prayer_active": False,
                            "quick_prayer_orb_box": [540, 86, 26, 26],
                            "active_prayers": [],
                            "prayers": [{"name": "Protect from Melee", "active": False, "box": [620, 300, 32, 32]}],
                        }
                    )
                elif self.path.startswith("/v1/inventory"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": 1500,
                            "active_tab": 3,
                            "tabs": {"inventory": [640, 170, 30, 35]},
                            "inventory": [
                                {"slot": 0, "id": 561, "name": "Nature rune", "qty": 200, "slot_box": [560, 210, 36, 32]},
                                {"slot": 11, "id": 1333, "name": "Rune scimitar", "qty": 10, "slot_box": [700, 315, 36, 32]},
                            ],
                            "inventory_meta": {"used_slots": 2, "free_slots": 26, "is_full": False, "is_empty": False},
                        }
                    )
                elif self.path.startswith("/v1/entities"):
                    self._json(
                        {
                            "npcs": [{"id": 3029, "index": 7, "name": "Goblin", "tile": [3223, 3218, 0], "actions": ["Attack"], "in_viewport": True, "canvas_point": [290, 170], "hull_points": [[290, 170]]}],
                            "objects": [],
                            "ground_items": [{"id": 1333, "name": "Rune scimitar", "qty": 1, "tile": [3223, 3218, 0], "ha_price": 15360, "canvas_point": [285, 175]}],
                        }
                    )
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": 1500,
                            "logged_in": True,
                            "world": 302,
                            "player": {"tile": [3222, 3218, 0], "hp": 70, "max_hp": 70, "prayer": 55, "max_prayer": 70, "run_energy": 100, "interacting": None},
                            "skills": {"Magic": {"level": 75, "boosted": 75, "xp": 1210421}},
                            "inventory": [],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {"open": False},
                            "combat": {"in_combat": False, "attackers": [], "recent_hitsplats": [], "special_attack_pct": 100, "special_attack_enabled": False, "spec_orb_box": [550, 145, 26, 26], "auto_retaliate": True},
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V033Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                snap = backend.snapshot()
                self.assertEqual(snap.combat["special_attack_pct"], 100)
                self.assertFalse(snap.combat["special_attack_enabled"])
                self.assertEqual(snap.combat["spec_orb_box"], [550, 145, 26, 26])
                self.assertTrue(snap.combat["auto_retaliate"])

                sp = backend.spell_next(spell="high_alch")
                self.assertEqual(sp["status"], "cast_on_item")
                self.assertTrue(sp["slot_aligned"])

                pr = backend.prayer_next(pray="melee", enable=True)
                self.assertEqual(pr["status"], "toggle_prayer")

                lt = backend.loot_next(min_value_gp=500, live_prices=False)
                self.assertEqual(lt["status"], "loot")
                self.assertEqual(lt["item_name"], "Rune scimitar")
                self.assertGreaterEqual(lt["est_value_gp"], 15000)

                cb = backend.combat_next(target="Goblin", protect="melee", spec_at=50)
                self.assertEqual(cb["status"], "enable_prayer")
                cb_spec = backend.combat_next(target="Goblin", spec_at=50)
                self.assertEqual(cb_spec["status"], "enable_spec")
                cb_atk = backend.combat_next(target="Goblin")
                self.assertEqual(cb_atk["status"], "attack")
                self.assertEqual(cb_atk["npc_name"], "Goblin")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


class TestV034TeleportDijkstraEquipmentAndGeReprice(unittest.TestCase):
    def test_plan_teleport_route_all_modes_and_sub_5ms_dijkstra(self) -> None:
        self.assertGreaterEqual(len(TRAVEL_HUBS), 25)
        lumby_snap = {
            "player": {"x": 3222, "y": 3218, "plane": 0, "run_energy": 90},
            "skills": {"Woodcutting": {"level": 1}},
        }
        empty_inv: dict[str, Any] = {"inventory": []}
        empty_eq: dict[str, Any] = {"equipment": []}
        low_spells: dict[str, Any] = {"spellbook": "standard", "magic_level": 1, "magic_boosted": 1, "spells": []}

        # 1. W330 Teleport to house tab (id=8013) -> Ardougne in ~14s (saving >100s) & <5ms query
        inv_poh = {"inventory": [{"slot": 2, "id": 8013, "name": "Teleport to house", "qty": 10, "slot_box": [644, 210, 36, 32]}]}
        r_poh = plan_teleport_route(lumby_snap, inv_poh, empty_eq, low_spells, dest="ardougne")
        self.assertEqual(r_poh["status"], "teleport")
        self.assertEqual(r_poh["next_action"]["mode"], "poh_tab")
        self.assertEqual(r_poh["next_action"]["item_source"], "inventory")
        self.assertGreater(r_poh["time_saved_s"], 100.0)
        self.assertLess(r_poh["query_ms"], 5.0)

        # 2. Worn Amulet of glory(6) -> Draynor Village (equipment slot_box + option)
        eq_glory = {
            "equipment": [
                {
                    "slot": 2,
                    "slot_name": "amulet",
                    "id": 11978,
                    "name": "Amulet of glory(6)",
                    "qty": 1,
                    "actions": ["Edgeville", "Karamja", "Draynor Village", "Al Kharid"],
                    "slot_box": [640, 260, 32, 32],
                }
            ]
        }
        r_glory = plan_teleport_route(lumby_snap, empty_inv, eq_glory, low_spells, dest="draynor")
        self.assertEqual(r_glory["status"], "teleport")
        self.assertEqual(r_glory["next_action"]["mode"], "jewellery")
        self.assertEqual(r_glory["next_action"]["item_source"], "equipment")
        self.assertEqual(r_glory["next_action"]["option"], "Draynor Village")
        self.assertEqual(r_glory["next_action"]["slot_box"], [640, 260, 32, 32])

        # 3. Inventory Ring of dueling(8) -> Ferox Enclave
        inv_duel = {"inventory": [{"slot": 5, "id": 2552, "name": "Ring of dueling(8)", "qty": 1, "slot_box": [602, 246, 36, 32]}]}
        r_duel = plan_teleport_route(lumby_snap, inv_duel, empty_eq, low_spells, dest="ferox_enclave")
        self.assertEqual(r_duel["status"], "teleport")
        self.assertEqual(r_duel["next_action"]["mode"], "jewellery")
        self.assertEqual(r_duel["next_action"]["item_source"], "inventory")
        self.assertEqual(r_duel["next_action"]["option"], "Ferox Enclave")

        # 4. Standard Spellbook Varrock Teleport with worn Staff of air + Law + Fire runes
        eq_staff = {"equipment": [{"slot": 3, "slot_name": "weapon", "id": 1381, "name": "Staff of air", "qty": 1}]}
        inv_runes = {
            "inventory": [
                {"slot": 0, "id": 563, "name": "Law rune", "qty": 5},
                {"slot": 1, "id": 554, "name": "Fire rune", "qty": 20},
            ]
        }
        spells_v = {
            "spellbook": "standard",
            "magic_level": 35,
            "magic_boosted": 35,
            "spells": [{"name": "Varrock Teleport", "box": [610, 260, 24, 24]}],
        }
        r_spell = plan_teleport_route(lumby_snap, inv_runes, eq_staff, spells_v, dest="varrock")
        self.assertEqual(r_spell["status"], "teleport")
        self.assertEqual(r_spell["next_action"]["mode"], "spell")
        self.assertEqual(r_spell["next_action"]["spell"], "Varrock Teleport")
        self.assertEqual(r_spell["next_action"]["spell_box"], [610, 260, 24, 24])

        # 5. Chronicle -> Champions' Guild
        inv_chron = {"inventory": [{"slot": 0, "id": 13660, "name": "Chronicle", "qty": 1, "slot_box": [560, 210, 36, 32]}]}
        r_chron = plan_teleport_route(lumby_snap, inv_chron, empty_eq, low_spells, dest="champions_guild")
        self.assertEqual(r_chron["status"], "teleport")
        self.assertEqual(r_chron["next_action"]["item_name"], "Chronicle")

        # 6. Walk fallback when no teleports & allow_home_tele=False + missing high-ROI unlocks
        r_walk = plan_teleport_route(lumby_snap, empty_inv, empty_eq, low_spells, dest="falador", allow_home_tele=False)
        self.assertEqual(r_walk["status"], "walk")
        self.assertEqual(r_walk["time_saved_s"], 0.0)
        self.assertTrue(r_walk["missing_high_roi_unlocks"])

        # 7. Arrived & unknown_dest
        self.assertEqual(plan_teleport_route(lumby_snap, empty_inv, empty_eq, low_spells, dest="lumbridge")["status"], "arrived")
        self.assertEqual(plan_teleport_route(lumby_snap, empty_inv, empty_eq, low_spells, dest="nowhere_land_xyz")["status"], "unknown_dest")

    def test_plan_ge_reprice_flags_stale_buy_and_sell_offers(self) -> None:
        ge_state = {
            "open": True,
            "slots": [
                {"slot": 0, "state": "BUYING", "item_id": 385, "item_name": "Shark", "total_qty": 100, "qty_sold": 20, "price": 700, "slot_box": [40, 80, 110, 100]},
                {"slot": 1, "state": "SELLING", "item_id": 4151, "item_name": "Abyssal whip", "total_qty": 1, "qty_sold": 0, "price": 1_700_000, "slot_box": [160, 80, 110, 100]},
                {"slot": 2, "state": "BUYING", "item_id": 561, "item_name": "Nature rune", "total_qty": 1000, "qty_sold": 0, "price": 130, "slot_box": [280, 80, 110, 100]},
                {"slot": 3, "state": "EMPTY", "item_id": 0, "item_name": "", "total_qty": 0, "qty_sold": 0, "price": 0, "slot_box": None},
            ],
        }
        market = {
            "latest": {
                385: {"high": 820, "low": 795},
                4151: {"high": 1_520_000, "low": 1_495_000},
                561: {"high": 118, "low": 112},
            },
            "h1": {},
        }
        res = plan_ge_reprice(ge_state, market, bump_pct=5)
        self.assertEqual(res["schema"], "osrs-terminal.ge_reprice.v1")
        self.assertEqual(res["status"], "reprice_needed")
        self.assertEqual(res["active_offers"], 3)
        self.assertEqual(res["stale_count"], 2)
        buy_stale = next(o for o in res["stale_offers"] if o["slot"] == 0)
        self.assertEqual(buy_stale["suggested_price"], 861)
        self.assertEqual(buy_stale["delta_gp"], 161)
        self.assertEqual(buy_stale["abort_box"], [40, 80, 110, 100])
        sell_stale = next(o for o in res["stale_offers"] if o["slot"] == 1)
        self.assertLess(sell_stale["suggested_price"], 1_495_000)
        self.assertLess(sell_stale["delta_gp"], 0)

    def test_v1_equipment_rpc_teleport_next_and_ge_reprice_backend(self) -> None:
        token = "v034secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"

        class _V034Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": 1800, "logged_in": True, "world": 330})
                elif self.path.startswith("/v1/equipment"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": 1800,
                            "logged_in": True,
                            "equipment_tab_open": True,
                            "equipment_tab_box": [670, 170, 30, 35],
                            "equipment": [
                                {
                                    "slot": 2,
                                    "slot_name": "amulet",
                                    "id": 11978,
                                    "name": "Amulet of glory(6)",
                                    "qty": 1,
                                    "actions": ["Edgeville", "Draynor Village", "Al Kharid", "Karamja"],
                                    "slot_box": [640, 260, 32, 32],
                                }
                            ],
                        }
                    )
                elif self.path.startswith("/v1/inventory"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": 1800,
                            "active_tab": 4,
                            "tabs": {},
                            "inventory": [{"slot": 0, "id": 8013, "name": "Teleport to house", "qty": 5, "slot_box": [560, 210, 36, 32]}],
                            "inventory_meta": {"used_slots": 1, "free_slots": 27, "is_full": False, "is_empty": False},
                        }
                    )
                elif self.path.startswith("/v1/spells"):
                    self._json({"schema": "osrs-terminal.rpc.v1", "tick": 1800, "spellbook": "standard", "magic_level": 60, "magic_boosted": 60, "spells": []})
                elif self.path.startswith("/v1/ge"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": 1800,
                            "open": True,
                            "mode": "overview",
                            "slots": [
                                {"slot": 0, "state": "BUYING", "item_id": 385, "item_name": "Shark", "total_qty": 50, "qty_sold": 0, "price": 500, "slot_box": [40, 80, 110, 100]}
                            ],
                        }
                    )
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": 1800,
                            "logged_in": True,
                            "world": 330,
                            "player": {"tile": [3222, 3218, 0], "hp": 70, "max_hp": 70, "prayer": 50, "max_prayer": 70, "run_energy": 100},
                            "skills": {},
                            "inventory": [],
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V034Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                eq = backend.equipment_state()
                self.assertEqual(eq["source"], "rpc")
                self.assertTrue(eq["equipment_tab_open"])
                self.assertEqual(eq["equipment"][0]["name"], "Amulet of glory(6)")

                # Worn Glory beats W330 PoH tab for Draynor (3.5s vs 14s)
                t_dray = backend.teleport_next("draynor")
                self.assertEqual(t_dray["status"], "teleport")
                self.assertEqual(t_dray["next_action"]["item_source"], "equipment")
                self.assertEqual(t_dray["next_action"]["option"], "Draynor Village")

                # W330 PoH tab handles Ardougne cleanly
                t_ardy = backend.teleport_next("ardougne")
                self.assertEqual(t_ardy["status"], "teleport")
                self.assertEqual(t_ardy["next_action"]["mode"], "poh_tab")

                # Offline GE reprice flags under-bid Shark (500gp vs offline market)
                rp = backend.ge_reprice(offline=True, bump_pct=5)
                self.assertEqual(rp["schema"], "osrs-terminal.ge_reprice.v1")
                self.assertEqual(rp["status"], "reprice_needed")
                self.assertEqual(rp["stale_count"], 1)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


class TestV035GeDraftVerificationAndBatch(unittest.TestCase):
    def test_draft_verified_ge_step_choose_qty_bump_confirm_collect_back_and_stale_search(self) -> None:
        # 1. Stale search text guard (needs_clear=True when current_query doesn't prefix target item)
        search_stale = {
            "open": True,
            "mode": "search",
            "search_results": [],
            "input_prompt": {"open": True, "input_type": 14, "title": "What would you like to buy?", "value": "rune scim"},
        }
        r_stale = plan_ge_step(search_stale, action="buy", item="Dragon bones")
        self.assertEqual(r_stale["status"], "type_search")
        self.assertEqual(r_stale["current_query"], "rune scim")
        self.assertTrue(r_stale["needs_clear"])

        search_prefix = dict(search_stale, input_prompt={"open": True, "value": "drag"})
        r_pref = plan_ge_step(search_prefix, action="buy", item="Dragon bones")
        self.assertEqual(r_pref["status"], "type_search")
        self.assertFalse(r_pref["needs_clear"])

        # 2. Collect from offer_setup (no collect box visible) -> click_back -> collect_to_bank in overview
        ge_in_setup = {
            "open": True,
            "mode": "offer_setup",
            "collect_box": None,
            "collect_to_bank_box": None,
            "slots": [{"slot": 0, "state": "BOUGHT", "item_id": 954, "item_name": "Rope", "total_qty": 6, "qty_sold": 6}],
            "setup": {"active": True, "back_box": [35, 276, 30, 23]},
        }
        r_back = plan_ge_step(ge_in_setup, action="collect", to_bank=True)
        self.assertEqual(r_back["status"], "click_back")
        self.assertEqual(r_back["click_box"], [35, 276, 30, 23])

        ge_overview = {
            "open": True,
            "mode": "overview",
            "collect_to_bank_box": [430, 50, 45, 22],
            "collect_to_inv_box": [380, 50, 45, 22],
            "collect_box": [380, 50, 45, 22],
            "slots": [{"slot": 0, "state": "BOUGHT", "item_id": 954, "item_name": "Rope", "total_qty": 6, "qty_sold": 6}],
        }
        r_cbank = plan_ge_step(ge_overview, action="collect", to_bank=True)
        self.assertEqual(r_cbank["status"], "collect")
        self.assertEqual(r_cbank["collect_target"], "bank")
        self.assertEqual(r_cbank["click_box"], [430, 50, 45, 22])
        r_cinv = plan_ge_step(ge_overview, action="collect", to_bank=False)
        self.assertEqual(r_cinv["collect_target"], "inventory")
        self.assertEqual(r_cinv["click_box"], [380, 50, 45, 22])

        # 3. Full programmatic draft verification cycle in offer_setup (zero screenshots!)
        base_setup = {
            "active": True,
            "selected_item_id": 0,
            "selected_item_name": None,
            "offer_qty": 1,
            "offer_price": 0,
            "guide_price": 1000,
            "total_cost": 0,
            "choose_item_box": [82, 90, 40, 36],
            "qty_input_box": [198, 195, 35, 35],
            "price_input_box": [369, 195, 35, 35],
            "price_plus_5_box": [410, 195, 35, 35],
            "price_minus_5_box": [287, 195, 35, 35],
            "confirm_box": [184, 268, 152, 40],
            "back_box": [35, 276, 30, 23],
            "controls": [],
        }

        # Step 3a: No item selected -> choose_item
        s0 = {"open": True, "mode": "offer_setup", "setup": dict(base_setup), "input_prompt": {"open": False}}
        r_choose = plan_ge_step(s0, action="buy", item="Shark", qty=50, bump_pct=5)
        self.assertEqual(r_choose["status"], "choose_item")
        self.assertEqual(r_choose["click_box"], [82, 90, 40, 36])

        # Wrong item selected ("Raw shark" != "Shark") -> choose_item
        s_wrong = {"open": True, "mode": "offer_setup", "setup": dict(base_setup, selected_item_id=383, selected_item_name="Raw shark", offer_price=700), "input_prompt": {"open": False}}
        self.assertEqual(plan_ge_step(s_wrong, action="buy", item="Shark", qty=50)["status"], "choose_item")

        # Step 3b: Correct item selected, qty=1 != 50 -> set_quantity -> type_quantity
        s1 = {"open": True, "mode": "offer_setup", "setup": dict(base_setup, selected_item_id=385, selected_item_name="Shark", offer_qty=1, offer_price=1000, guide_price=1000), "input_prompt": {"open": False}}
        r_qty = plan_ge_step(s1, action="buy", item="Shark", qty=50, bump_pct=5)
        self.assertEqual(r_qty["status"], "set_quantity")
        self.assertEqual(r_qty["target_qty"], 50)
        self.assertEqual(r_qty["click_box"], [198, 195, 35, 35])

        s1_prompt = dict(s1, input_prompt={"open": True, "title": "How many do you wish to buy?", "value": ""})
        r_tqty = plan_ge_step(s1_prompt, action="buy", item="Shark", qty=50, bump_pct=5)
        self.assertEqual(r_tqty["status"], "type_quantity")
        self.assertEqual(r_tqty["text"], "50")

        # Step 3c: Qty matches 50, price 1000 < guide*1.05 (1050) -> bump_price (+5%)
        s2 = {"open": True, "mode": "offer_setup", "setup": dict(base_setup, selected_item_id=385, selected_item_name="Shark", offer_qty=50, offer_price=1000, guide_price=1000), "input_prompt": {"open": False}}
        r_bump = plan_ge_step(s2, action="buy", item="Shark", qty=50, bump_pct=5)
        self.assertEqual(r_bump["status"], "bump_price")
        self.assertEqual(r_bump["click_box"], [410, 195, 35, 35])

        # Step 3d: Qty=50, price=1050 >= 1050 -> confirm with verified_draft=True!
        s3 = {"open": True, "mode": "offer_setup", "setup": dict(base_setup, selected_item_id=385, selected_item_name="Shark", offer_qty=50, offer_price=1050, guide_price=1000, total_cost=52500), "input_prompt": {"open": False}}
        r_conf = plan_ge_step(s3, action="buy", item="Shark", qty=50, bump_pct=5)
        self.assertEqual(r_conf["status"], "confirm")
        self.assertTrue(r_conf["verified_draft"])
        self.assertFalse(r_conf["draft_unverified"])
        self.assertEqual(r_conf["click_box"], [184, 268, 152, 40])
        self.assertEqual(r_conf["draft"]["item_id"], 385)
        self.assertEqual(r_conf["draft"]["qty"], 50)
        self.assertEqual(r_conf["draft"]["price"], 1050)
        self.assertEqual(r_conf["draft"]["total_cost"], 52500)

    def test_plan_ge_batch_full_8_slot_cycle_and_backend(self) -> None:
        shopping = [
            {"item": f"Item {i}", "qty": 10, "price": None, "action": "buy"}
            for i in range(9)
        ]

        # 1. Closed GE -> open_ge
        b_closed = plan_ge_batch({"open": False, "mode": "closed", "slots": []}, shopping)
        self.assertEqual(b_closed["schema"], "osrs-terminal.ge_batch.v1")
        self.assertEqual(b_closed["batch_status"], "open_ge")
        self.assertEqual(b_closed["progress"]["remaining"], 9)

        # 2. Overview with empty slots -> place_next (Item 0)
        slots_open = [{"slot": i, "state": "EMPTY", "buy_box": [40 + i * 10, 100, 30, 30]} for i in range(8)]
        b_place = plan_ge_batch({"open": True, "mode": "overview", "slots": slots_open}, shopping)
        self.assertEqual(b_place["batch_status"], "place_next")
        self.assertEqual(b_place["current_item"]["item"], "Item 0")
        self.assertEqual(b_place["step"]["status"], "open_slot")

        # 3. All 8 slots filled (BOUGHT), 1 item remaining -> collect (to_bank=True)
        slots_full_ready = [
            {"slot": i, "state": "BOUGHT", "item_id": 100 + i, "item_name": f"Item {i}", "total_qty": 10, "qty_sold": 10}
            for i in range(8)
        ]
        b_col = plan_ge_batch(
            {"open": True, "mode": "overview", "collect_to_bank_box": [430, 50, 45, 22], "slots": slots_full_ready},
            shopping,
            to_bank=True,
        )
        self.assertEqual(b_col["batch_status"], "collect")
        self.assertEqual(b_col["progress"]["ready_to_collect"], 8)
        self.assertEqual(b_col["progress"]["remaining"], 1)
        self.assertEqual(b_col["step"]["status"], "collect")
        self.assertEqual(b_col["step"]["click_box"], [430, 50, 45, 22])

        # 4. Remaining empty, 1 in-flight BUYING -> wait_fills
        slots_wait = [{"slot": 0, "state": "BUYING", "item_id": 108, "item_name": "Item 8", "total_qty": 10, "qty_sold": 0}] + [
            {"slot": i, "state": "EMPTY"} for i in range(1, 8)
        ]
        b_wait = plan_ge_batch({"open": True, "mode": "overview", "slots": slots_wait}, [{"item": "Item 8", "qty": 10}])
        self.assertEqual(b_wait["batch_status"], "wait_fills")
        self.assertEqual(b_wait["progress"]["in_flight"], 1)
        self.assertIn("ge_filled", b_wait["recommended_wait"])

        # 5. All collected, empty shopping list -> complete
        b_done = plan_ge_batch({"open": True, "mode": "overview", "slots": slots_open}, [])
        self.assertEqual(b_done["batch_status"], "complete")

        # 6. LiveBackend.ge_batch() mock wiring
        with LiveBackend(mode="mock", atlas_db="", wikisync=False) as backend:
            res = backend.ge_batch([{"item": "Shark", "qty": 10}], to_bank=True, default_bump_pct=10)
            self.assertEqual(res["schema"], "osrs-terminal.ge_batch.v1")
            self.assertEqual(res["batch_status"], "open_ge")


class TestV036PohModalsBankBatchAndSkillingUpgrades(unittest.TestCase):
    def test_plan_poh_step_all_modes(self) -> None:
        # 1. Closed
        self.assertEqual(plan_poh_step({"mode": "closed"})["status"], "closed")

        # 2. House board: prefer_visit_last vs require_altar host selection
        hb_state = {
            "mode": "house_board",
            "house_board": {
                "open": True,
                "visit_last_box": [350, 280, 90, 24],
                "hosts": [
                    {"index": 0, "host_name": "HostNoAltar", "gilded_altar": False, "nexus": True, "jewellery_box": True, "pool": True, "enter_box": [410, 110, 48, 18]},
                    {"index": 1, "host_name": "AltarHost", "gilded_altar": True, "nexus": True, "jewellery_box": True, "pool": True, "enter_box": [410, 132, 48, 18]},
                ],
            },
        }
        r_last = plan_poh_step(hb_state, prefer_visit_last=True, require_altar=False)
        self.assertEqual(r_last["status"], "visit_last")
        self.assertEqual(r_last["click_box"], [350, 280, 90, 24])

        r_altar = plan_poh_step(hb_state, prefer_visit_last=True, require_altar=True)
        self.assertEqual(r_altar["status"], "enter_host")
        self.assertEqual(r_altar["host_name"], "AltarHost")
        self.assertEqual(r_altar["click_box"], [410, 132, 48, 18])

        # 3. Portal Nexus
        pn_state = {
            "mode": "portal_nexus",
            "portal_nexus": {
                "open": True,
                "entries": [
                    {"key": "1", "label": "Varrock", "box": [60, 110, 150, 18]},
                    {"key": "2", "label": "Kourend Castle", "box": [60, 130, 150, 18]},
                ],
            },
        }
        r_nx = plan_poh_step(pn_state, target="kourend")
        self.assertEqual(r_nx["status"], "select_nexus")
        self.assertEqual(r_nx["key"], "2")
        self.assertEqual(r_nx["click_box"], [60, 130, 150, 18])
        self.assertEqual(plan_poh_step(pn_state, target="nowhere")["status"], "not_found")

        # 4. Jewellery Box
        jb_state = {
            "mode": "jewellery_box",
            "jewellery_box": {
                "open": True,
                "entries": [
                    {"key": "k", "label": "Edgeville", "category": "Amulet of Glory", "box": [220, 140, 120, 18]},
                    {"key": "o", "label": "Grand Exchange", "category": "Ring of Wealth", "box": [220, 210, 120, 18]},
                ],
            },
        }
        r_jb = plan_poh_step(jb_state, target="grand exchange")
        self.assertEqual(r_jb["status"], "select_jewellery")
        self.assertEqual(r_jb["key"], "o")
        self.assertEqual(r_jb["click_box"], [220, 210, 120, 18])

    def test_plan_ui_modal_step_priority_order(self) -> None:
        # 1. Cutscene highest priority
        m_cs = {
            "in_cutscene": True,
            "quest_scroll": {"open": True, "title": "Cook's Assistant", "close_box": [480, 30, 20, 20]},
            "welcome_screen": {"open": True, "play_box": [260, 300, 180, 50]},
        }
        self.assertEqual(plan_ui_modal_step(m_cs)["status"], "wait_cutscene")

        # 2. Quest scroll
        m_qs = dict(m_cs, in_cutscene=False)
        r_qs = plan_ui_modal_step(m_qs)
        self.assertEqual(r_qs["status"], "close_quest_scroll")
        self.assertEqual(r_qs["click_box"], [480, 30, 20, 20])
        self.assertEqual(r_qs["key"], "Escape")

        # 3. Welcome screen
        m_wel = {"in_cutscene": False, "quest_scroll": {"open": False}, "welcome_screen": {"open": True, "play_box": [260, 300, 180, 50]}}
        r_wel = plan_ui_modal_step(m_wel)
        self.assertEqual(r_wel["status"], "click_play")
        self.assertEqual(r_wel["click_box"], [260, 300, 180, 50])

        # 4. World switcher (visible -> select_world; missing -> scroll_world_switcher)
        m_ws = {
            "in_cutscene": False,
            "quest_scroll": {"open": False},
            "welcome_screen": {"open": False},
            "world_switcher": {
                "open": True,
                "current_world": 302,
                "worlds": [
                    {
                        "world": 330,
                        "members": True,
                        "players": 1800,
                        "activity": "House Party",
                        "world_types": ["MEMBERS"],
                        "metadata_source": "world_list",
                        "box": [560, 240, 160, 18],
                    }
                ],
            },
        }
        r_w330 = plan_ui_modal_step(m_ws, target_world=330)
        self.assertEqual(r_w330["status"], "select_world")
        self.assertEqual(r_w330["click_box"], [560, 240, 160, 18])
        self.assertEqual(plan_ui_modal_step(m_ws, target_world=420)["status"], "scroll_world_switcher")
        self.assertEqual(plan_ui_modal_step(m_ws, target_world=302)["status"], "already_on_world")
        self.assertEqual(plan_ui_modal_step(m_ws)["status"], "clear")

    def test_plan_bank_batch_withdraw_x_reuse_and_skilling_v036_upgrades(self) -> None:
        # 1. plan_bank_batch: open_bank -> deposit_all -> withdraw_next (reusing varbit 3960=14!) -> complete
        controls = {
            "deposit_inventory_box": [430, 300, 32, 32],
            "close_box": [482, 16, 22, 22],
            "note_toggle_box": [180, 300, 50, 22],
            "qty_x_box": [300, 300, 25, 22],
            "qty_all_box": [340, 300, 25, 22],
        }
        preset = [
            {"item": "Ranarr weed", "qty": 14, "noted": False},
            {"item": "Vial of water", "qty": 14, "noted": False},
        ]
        self.assertEqual(plan_bank_batch({"open": False}, {"inventory": []}, preset)["batch_status"], "open_bank")

        bank_open = {
            "open": True,
            "withdraw_mode": "x",
            "withdraw_as_note": False,
            "withdraw_x_value": 14,
            "controls": controls,
            "visible_items": [
                {"slot": 0, "id": 257, "name": "Ranarr weed", "qty": 500, "box": [80, 110, 36, 32]},
                {"slot": 1, "id": 227, "name": "Vial of water", "qty": 500, "box": [122, 110, 36, 32]},
            ],
        }
        # Unwanted junk in inv -> deposit_all
        inv_junk = {"inventory": [{"slot": 0, "id": 526, "name": "Bones", "qty": 1}]}
        self.assertEqual(plan_bank_batch(bank_open, inv_junk, preset, deposit_first=True)["batch_status"], "deposit_all")

        # Empty inv -> withdraw_next Ranarr weed x14 with already_set_x=True (varbit 3960 == 14!)
        r_w1 = plan_bank_batch(bank_open, {"inventory": []}, preset)
        self.assertEqual(r_w1["batch_status"], "withdraw_next")
        self.assertTrue(r_w1["already_set_x"])
        self.assertEqual(r_w1["withdraw_x_value"], 14)
        self.assertEqual(r_w1["step"]["status"], "withdraw_item")
        self.assertEqual(r_w1["step"]["item_name"], "Ranarr weed")

        # Both satisfied -> complete (close_bank)
        inv_done = {
            "inventory": [{"slot": i, "id": 257, "name": "Ranarr weed", "qty": 1} for i in range(14)]
            + [{"slot": 14 + i, "id": 227, "name": "Vial of water", "qty": 1} for i in range(14)]
        }
        r_done = plan_bank_batch(bank_open, inv_done, preset)
        self.assertEqual(r_done["batch_status"], "complete")
        self.assertEqual(r_done["step"]["status"], "close_bank")

        # 2. skilling.py: shift_drop_enabled=False warning
        inv_no_shift = {
            "active_tab": 3,
            "shift_drop_enabled": False,
            "inventory": [{"slot": 0, "id": 436, "name": "Copper ore", "qty": 1, "actions": ["Drop"], "slot_box": [560, 210, 36, 32]}],
        }
        r_drop = plan_inventory_op(inv_no_shift, op="drop_all", item="copper")
        self.assertFalse(r_drop["shift_click"])
        self.assertEqual(r_drop["warning"], "shift_drop_disabled_in_settings")
        self.assertFalse(r_drop["batch_slots"][0]["shift_click"])

        # 3. skilling.py: selected_widget shortcut on use_on + use_on_batch 14+14 pairing
        inv_herb = {
            "active_tab": 3,
            "selected_widget": {"selected": True, "item_id": 257, "slot": 0, "name": "Ranarr weed"},
            "inventory": [
                {"slot": 0, "id": 257, "name": "Ranarr weed", "qty": 1, "slot_box": [560, 210, 36, 32]},
                {"slot": 1, "id": 257, "name": "Ranarr weed", "qty": 1, "slot_box": [602, 210, 36, 32]},
                {"slot": 14, "id": 227, "name": "Vial of water", "qty": 1, "slot_box": [644, 310, 36, 32]},
                {"slot": 15, "id": 227, "name": "Vial of water", "qty": 1, "slot_box": [686, 310, 36, 32]},
            ],
        }
        r_use = plan_inventory_op(inv_herb, op="use_on", item="ranarr", target_item="vial")
        self.assertTrue(r_use["source_already_selected"])
        r_batch = plan_inventory_op(inv_herb, op="use_on_batch", item="ranarr", target_item="vial")
        self.assertEqual(r_batch["status"], "ready")
        self.assertEqual(r_batch["pair_count"], 2)
        self.assertEqual(r_batch["batch_pairs"][0]["source_slot"], 0)
        self.assertEqual(r_batch["batch_pairs"][0]["target_slot"], 14)
        self.assertEqual(r_batch["batch_pairs"][1]["source_slot"], 1)
        self.assertEqual(r_batch["batch_pairs"][1]["target_slot"], 15)

    def test_v1_poh_ui_modals_and_cutscene_end_sse_wait(self) -> None:
        token = "v036secret0123456789abcdef0123456"
        expected_auth = f"Bearer {token}"
        state: dict[str, Any] = {
            "tick": 2100,
            "in_cutscene": True,
            "poh_mode": "portal_nexus",
            "sse_events": [],
        }

        class _V036Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/health"):
                    self._json({"ok": True, "schema": "osrs-terminal.rpc.v1", "tick": state["tick"], "logged_in": True, "world": 330})
                elif self.path.startswith("/v1/poh"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "mode": state["poh_mode"],
                            "house_board": {"open": False, "visit_last_box": None, "hosts": []},
                            "portal_nexus": {"open": True, "entries": [{"key": "1", "label": "Varrock", "box": [60, 110, 150, 18]}]},
                            "jewellery_box": {"open": False, "entries": []},
                        }
                    )
                elif self.path.startswith("/v1/ui-modals"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "tick": state["tick"],
                            "in_cutscene": state["in_cutscene"],
                            "quest_scroll": {"open": False, "title": "", "close_box": None},
                            "welcome_screen": {"open": False, "play_box": None},
                            "world_switcher": {"open": False, "current_world": 330, "worlds": []},
                        }
                    )
                elif self.path.startswith("/v1/snapshot"):
                    self._json(
                        {
                            "schema": "osrs-terminal.rpc.v1",
                            "ts_ms": int(time.time() * 1000),
                            "tick": state["tick"],
                            "logged_in": True,
                            "world": 330,
                            "player": {"tile": [3222, 3218, 0], "hp": 70, "max_hp": 70, "prayer": 50, "max_prayer": 70, "run_energy": 100},
                            "skills": {},
                            "inventory": [],
                            "equipment": [],
                            "ge_offers": [],
                            "menu": {"open": False, "box": None, "entries": []},
                            "dialogue": {"open": False},
                            "ui_modals": {
                                "in_cutscene": state["in_cutscene"],
                                "quest_scroll_open": False,
                                "welcome_open": False,
                                "world_switcher_open": False,
                                "poh_mode": state["poh_mode"],
                            },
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

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _V036Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)

                self.assertEqual(backend.poh_next(target="varrock")["status"], "select_nexus")
                self.assertEqual(backend.ui_modal_next()["status"], "wait_cutscene")
                self.assertTrue(backend.wait_until(["poh_open"], timeout_s=1.0)["matched"])

                def _end_cutscene() -> None:
                    state["tick"] = 2105
                    state["in_cutscene"] = False

                state["sse_events"] = [("cutscene", {"tick": 2105, "in_cutscene": False}, _end_cutscene)]
                w_cs = backend.wait_until(["cutscene_end"], timeout_s=2.0)
                self.assertTrue(w_cs["matched"])
                self.assertEqual(w_cs["predicate"], "cutscene_end")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

    def test_entities_rpc_never_drops_npcs_against_stale_last_snapshot_tile(self) -> None:
        token = "stale-tile-token"

        class _AlmeraHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != f"Bearer {token}":
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path.startswith("/v1/entities"):
                    payload = {
                        "schema": "osrs-terminal.rpc.v1",
                        "tick": 1000,
                        "logged_in": True,
                        "cache_hit": True,
                        "build_us": 45,
                        "npcs": [
                            {
                                "id": 4181,
                                "index": 10,
                                "name": "Almera",
                                "combat_level": 0,
                                "tile": [2521, 3495, 0],
                                "distance": 1,
                                "actions": ["Talk-to"],
                                "canvas_point": [254, 181],
                                "clickbox": [240, 160, 28, 42],
                                "in_viewport": True,
                            },
                            {
                                "id": 4182,
                                "index": 11,
                                "name": "Hudon",
                                "combat_level": 0,
                                "tile": [2512, 3481, 0],
                                "distance": 15,
                                "actions": ["Talk-to"],
                                "canvas_point": [133, 220],
                                "clickbox": [120, 200, 26, 40],
                                "in_viewport": True,
                            },
                        ],
                        "objects": [],
                        "ground_items": [],
                    }
                    raw = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _AlmeraHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with LiveBackend(mode="rpc", rpc_url=f"http://127.0.0.1:{port}", atlas_db="", wikisync=False) as backend:
                backend._rpc = RuneLiteRpcClient(rpc_url=f"http://127.0.0.1:{port}", token=token)
                # Seed a stale _last_snapshot 76 tiles away (Barbarian Outpost before walking to Almera's house)
                backend._last_snapshot = WorldSnapshot(
                    tick=330,
                    world=330,
                    source="rpc",
                    player={"x": 2519, "y": 3571, "plane": 0},
                )
                almera = backend.entities(radius=20, name="Almera")
                self.assertEqual(len(almera["npcs"]), 1)
                self.assertEqual(almera["npcs"][0]["name"], "Almera")
                self.assertEqual(almera["npcs"][0]["distance"], 1)
                self.assertTrue(almera["cache_hit"])

                all_npcs = backend.entities(radius=20)
                self.assertEqual([n["name"] for n in all_npcs["npcs"]], ["Almera", "Hudon"])
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
