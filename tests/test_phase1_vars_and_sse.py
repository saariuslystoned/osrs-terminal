"""Tests for Phase 1 Layer 1 Telemetry: GET /v1/vars batch getter and GameTick SSE contract."""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import threading
import time
import unittest
import urllib.parse
import uuid
from typing import Any

from osrs_terminal import LiveBackend, RpcClient, RuneLiteRpcClient, cli


class _FakePhase1RpcHandler(http.server.BaseHTTPRequestHandler):
    token: str = "phase1-test-token"
    session_id: str = str(uuid.uuid4())
    logged_in: bool = True
    tick: int = 500
    varbit_values: dict[int, int] = {276: 19, 4102: 16}
    varp_values: dict[int, int] = {172: 0, 365: 7}
    last_paths: list[str] = []

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return None

    def _check_auth(self) -> bool:
        auth = self.headers.get("Authorization")
        if auth != f"Bearer {self.token}":
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in ("http://localhost", "http://127.0.0.1"):
            self._send_json(403, {"ok": False, "error": "forbidden_origin"})
            return False
        return True

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_auth():
            return
        self.last_paths.append(self.path)
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/v1/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "schema": "osrs-terminal.rpc.v1",
                    "tick": self.tick,
                    "logged_in": self.logged_in,
                    "world": 301,
                },
            )
            return

        if parsed.path == "/v1/vars":
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            vb_raw = qs.get("varbits", [""])[0]
            vp_raw = qs.get("varps", [""])[0]
            vb_ids = [int(x) for x in vb_raw.split(",") if x != ""] if vb_raw else []
            vp_ids = [int(x) for x in vp_raw.split(",") if x != ""] if vp_raw else []
            if len(vb_ids) + len(vp_ids) == 0 or len(vb_ids) + len(vp_ids) > 256:
                self._send_json(400, {"ok": False, "error": "invalid_vars_query"})
                return

            vb_out: dict[str, int] = {}
            vp_out: dict[str, int] = {}
            if self.logged_in:
                for vid in vb_ids:
                    vb_out[str(vid)] = self.varbit_values.get(vid, vid % 11)
                for vid in vp_ids:
                    vp_out[str(vid)] = self.varp_values.get(vid, vid % 13)

            self._send_json(
                200,
                {
                    "schema": "osrs-terminal.rpc.v1",
                    "ts_ms": int(time.time() * 1000),
                    "tick": self.tick,
                    "logged_in": self.logged_in,
                    "session_id": self.session_id,
                    "varbits": vb_out,
                    "varps": vp_out,
                },
            )
            return

        if parsed.path == "/v1/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.end_headers()
            now_ms = int(time.time() * 1000)
            frames = [
                (
                    "event: connected\n"
                    f"data: {json.dumps({'schema': 'osrs-terminal.rpc.v1', 'session_id': self.session_id, 'ts_ms': now_ms})}\n\n"
                ),
                (
                    "id: 1\nevent: tick\n"
                    f"data: {json.dumps({'schema': 'osrs-terminal.rpc.v1', 'type': 'tick', 'session_id': self.session_id, 'tick': 500, 'ts_ms': now_ms + 600, 'logged_in': True})}\n\n"
                ),
                (
                    "id: 2\nevent: tick\n"
                    f"data: {json.dumps({'schema': 'osrs-terminal.rpc.v1', 'type': 'tick', 'session_id': self.session_id, 'tick': 501, 'ts_ms': now_ms + 1200, 'logged_in': True})}\n\n"
                ),
                (
                    "id: 3\nevent: tick\n"
                    f"data: {json.dumps({'schema': 'osrs-terminal.rpc.v1', 'type': 'tick', 'session_id': self.session_id, 'tick': 502, 'ts_ms': now_ms + 1800, 'logged_in': True})}\n\n"
                ),
            ]
            for frame in frames:
                self.wfile.write(frame.encode("utf-8"))
                self.wfile.flush()
            return

        self._send_json(404, {"ok": False, "error": "not_found"})


class Phase1VarsAndSseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._handler_cls = type("BoundPhase1RpcHandler", (_FakePhase1RpcHandler,), {})
        self._handler_cls.session_id = str(uuid.uuid4())
        self._handler_cls.logged_in = True
        self._handler_cls.tick = 500
        self._handler_cls.last_paths = []
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler_cls)
        self._port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        self._rpc_url = f"http://127.0.0.1:{self._port}"

    def tearDown(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2.0)

    def test_rpc_client_vars_alias_batch_dedup_and_validation(self) -> None:
        self.assertIs(RpcClient, RuneLiteRpcClient)
        client = RpcClient(rpc_url=self._rpc_url, token=self._handler_cls.token)

        res = client.vars(varbits=[276, 4102, 276], varps=[172, 365, 172])
        self.assertEqual(res["schema"], "osrs-terminal.rpc.v1")
        self.assertEqual(res["tick"], 500)
        self.assertTrue(res["logged_in"])
        self.assertEqual(res["session_id"], self._handler_cls.session_id)
        self.assertGreater(res["ts_ms"], 0)
        self.assertEqual(res["varbits"], {"276": 19, "4102": 16})
        self.assertEqual(res["varps"], {"172": 0, "365": 7})
        self.assertEqual(self._handler_cls.last_paths[-1], "/v1/vars?varbits=276,4102&varps=172,365")

        vb_only = client.vars(varbits=[276])
        self.assertEqual(vb_only["varbits"], {"276": 19})
        self.assertEqual(vb_only["varps"], {})
        self.assertEqual(self._handler_cls.last_paths[-1], "/v1/vars?varbits=276")

        vp_only = client.vars(varps=[365])
        self.assertEqual(vp_only["varbits"], {})
        self.assertEqual(vp_only["varps"], {"365": 7})
        self.assertEqual(self._handler_cls.last_paths[-1], "/v1/vars?varps=365")

        empty = client.vars()
        self.assertEqual(empty["varbits"], {})
        self.assertEqual(empty["varps"], {})

        # Boundary: 256 combined IDs succeeds; 257 raises ValueError
        ok_256 = client.vars(varbits=range(200), varps=range(56))
        self.assertEqual(len(ok_256["varbits"]), 200)
        self.assertEqual(len(ok_256["varps"]), 56)

        with self.assertRaises(ValueError):
            client.vars(varbits=range(200), varps=range(57))
        with self.assertRaises(ValueError):
            client.vars(varbits=[-1])
        with self.assertRaises(ValueError):
            client.vars(varps=[True])

    def test_rpc_client_sse_tick_events_have_session_id_monotonic_tick_ts_ms_logged_in(self) -> None:
        client = RpcClient(rpc_url=self._rpc_url, token=self._handler_cls.token)
        events = list(client.iter_events(max_events=4, timeout=3.0))
        self.assertEqual(len(events), 4)

        self.assertEqual(events[0]["event"], "connected")
        self.assertEqual(events[0]["data"]["session_id"], self._handler_cls.session_id)

        tick_events = events[1:]
        prev_tick = -1
        for ev in tick_events:
            self.assertEqual(ev["event"], "tick")
            data = ev["data"]
            self.assertEqual(data["session_id"], self._handler_cls.session_id)
            self.assertTrue(data["logged_in"])
            self.assertGreater(data["ts_ms"], 0)
            self.assertGreater(data["tick"], prev_tick)
            prev_tick = data["tick"]
        self.assertEqual([ev["data"]["tick"] for ev in tick_events], [500, 501, 502])

    def test_live_backend_vars_state_rpc_and_mock_fallback(self) -> None:
        backend = LiveBackend(mode="rpc", rpc_url=self._rpc_url, wikisync=False)
        assert backend._rpc is not None
        backend._rpc._token = self._handler_cls.token

        res = backend.vars_state(varbits=[276, 4102], varps=[172, 365])
        self.assertEqual(res["source"], "rpc")
        self.assertEqual(res["schema"], "osrs-terminal.rpc.v1")
        self.assertEqual(res["tick"], 500)
        self.assertTrue(res["logged_in"])
        self.assertEqual(res["session_id"], self._handler_cls.session_id)
        self.assertEqual(res["varbits"], {"276": 19, "4102": 16})
        self.assertEqual(res["varps"], {"172": 0, "365": 7})

        # Logged-out RPC stays safe and returns empty maps
        self._handler_cls.logged_in = False
        logged_out = backend.vars_state(varbits=[276], varps=[365])
        self.assertEqual(logged_out["source"], "rpc")
        self.assertFalse(logged_out["logged_in"])
        self.assertEqual(logged_out["varbits"], {})
        self.assertEqual(logged_out["varps"], {})

        # Mock fallback works offline without RPC
        mock_backend = LiveBackend(mode="mock", wikisync=False)
        mock_res = mock_backend.vars_state(varbits=[276], varps=[365])
        self.assertEqual(mock_res["source"], "mock")
        self.assertEqual(mock_res["varbits"], {})
        self.assertEqual(mock_res["varps"], {})
        self.assertIsNone(mock_res["session_id"])

        with self.assertRaises(ValueError):
            mock_backend.vars_state(varbits=range(257))
        with self.assertRaises(ValueError):
            mock_backend.vars_state(varps=[-3])

    def test_cli_vars_subcommand_json_text_and_validation(self) -> None:
        backend = LiveBackend(mode="rpc", rpc_url=self._rpc_url, wikisync=False)
        assert backend._rpc is not None
        backend._rpc._token = self._handler_cls.token

        # JSON output with comma-separated --varbits & --varps
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(
                ["vars", "--varbits", "276,4102", "--varps", "172,365", "--json"],
                backend=backend,
            )
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["source"], "rpc")
        self.assertEqual(parsed["session_id"], self._handler_cls.session_id)
        self.assertEqual(parsed["varbits"], {"276": 19, "4102": 16})
        self.assertEqual(parsed["varps"], {"172": 0, "365": 7})

        # Text output with space-separated IDs
        buf_txt = io.StringIO()
        with contextlib.redirect_stdout(buf_txt):
            rc_txt = cli.main(
                ["vars", "--varbits", "276", "4102", "--varps", "365"],
                backend=backend,
            )
        self.assertEqual(rc_txt, 0)
        text = buf_txt.getvalue()
        self.assertIn("276: 19", text)
        self.assertIn("4102: 16", text)
        self.assertIn("365: 7", text)
        self.assertIn(self._handler_cls.session_id, text)

        # Validation errors -> exit code 2
        for bad_argv in (
            ["vars"],
            ["vars", "--varbits", "-1"],
            ["vars", "--varps", "abc"],
            ["vars", "--varbits", "276,,4102"],
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc_bad = cli.main(bad_argv, backend=backend)
            self.assertEqual(rc_bad, 2, f"Expected exit code 2 for {bad_argv}")
            self.assertIn("error:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
