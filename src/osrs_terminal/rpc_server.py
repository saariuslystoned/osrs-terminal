"""Loopback-only HTTP JSON-RPC 2.0 server (`osrs_terminal.rpc_server`).

Endpoints:
- `GET  /health` -> JSON backend health
- `GET  /state`  -> JSON WorldSnapshot (compact by default; optional `?compact=false&fields=a,b`)
- `POST /rpc`    -> JSON-RPC 2.0 endpoint supporting:
    health, state.get, state.wait, player.get, dialogue.get, menu.get,
    varbits.get, scorecard.run, entities.list, collision.grid, poi.nearest,
    atlas.search, tile.inspect, route.plan, ge.price

Security invariants:
- Strictly refuses non-loopback bind hosts (only 127.0.0.1 / ::1 / localhost).
- Strictly rejects requests bearing a non-localhost `Origin` header with HTTP 403.
- Strictly read-only: exposes observation/Atlas/price/scorecard queries only.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .tui import (
    _extract_xy_plane,
    invoke_alpha_scan,
    invoke_clue_next,
    invoke_clue_state,
    invoke_farm_next,
    invoke_farming_state,
    invoke_npc_replay,
    invoke_record_transcript,
    invoke_scorecard,
    invoke_shop_next,
    invoke_shop_state,
    invoke_travel_ui,
    invoke_travel_ui_next,
    normalize_bank_batch_items,
    normalize_ge_batch_items,
    parse_tile_arg,
    parse_tiles_list,
    snapshot_to_dict,
)

ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_BODY_BYTES = 1024 * 1024  # 1 MiB


def is_loopback_host(host: str) -> bool:
    return host.strip().lower() in ALLOWED_LOOPBACK_HOSTS


def is_allowed_origin(origin: str | None) -> bool:
    """Allow absent Origin (CLI/local clients) or strict localhost/127.0.0.1/::1 origins.

    Explicit blank `Origin: ` headers are rejected (matching RpcHttpServer.java).
    """
    if origin is None:
        return True
    if origin == "":
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        return False
    hostname = (parsed.hostname or "").lower()
    return hostname in ALLOWED_LOOPBACK_HOSTS


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _require_param(params: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in params and params[name] is not None:
            val = params[name]
            if isinstance(val, str) and val.strip() == "":
                continue
            if isinstance(val, (list, tuple)) and len(val) == 0:
                continue
            return val
    raise RpcError(-32602, f"Missing required parameter: {' or '.join(names)}")


def _normalize_fields(raw_fields: Any) -> list[str] | None:
    if raw_fields is None:
        return None
    if isinstance(raw_fields, str):
        items = [f.strip() for f in raw_fields.split(",") if f.strip()]
        return items or None
    if isinstance(raw_fields, (list, tuple)):
        items = [str(f).strip() for f in raw_fields if str(f).strip()]
        return items or None
    raise RpcError(-32602, "fields must be a list of field names or comma-separated string")


def _get_state_payload(backend: Any, *, compact: bool, fields: list[str] | None) -> dict[str, Any]:
    if fields:
        fn = getattr(backend, "snapshot_fields", None)
        if callable(fn):
            return dict(fn(fields=fields, compact=compact))
        full = snapshot_to_dict(backend.snapshot(compact=compact))
        return {k: full[k] for k in fields if k in full}
    try:
        return snapshot_to_dict(backend.snapshot(compact=compact))
    except TypeError:
        return snapshot_to_dict(backend.snapshot())


def dispatch_rpc_method(backend: Any, method: str, params: dict[str, Any]) -> Any:
    """Execute one JSON-RPC 2.0 method against `LiveBackend`."""
    if not isinstance(params, dict):
        raise RpcError(-32602, "Params must be a JSON object")

    if method == "health":
        return backend.health()

    if method == "state.get":
        compact = bool(params.get("compact", True))
        fields = _normalize_fields(params.get("fields"))
        return _get_state_payload(backend, compact=compact, fields=fields)

    if method == "state.wait":
        raw_preds = _require_param(params, "predicates", "until")
        if isinstance(raw_preds, str):
            predicates = [raw_preds]
        elif isinstance(raw_preds, (list, tuple)):
            predicates = [str(p) for p in raw_preds if str(p).strip()]
        else:
            raise RpcError(-32602, "predicates must be a list of strings")
        if not predicates:
            raise RpcError(-32602, "predicates must not be empty")
        timeout_s = float(params.get("timeout_s", params.get("timeout", 15.0)))
        poll_ms = int(params.get("poll_interval_ms", params.get("poll_ms", 200)))
        return backend.wait_until(predicates, timeout_s=timeout_s, poll_interval_ms=poll_ms)

    if method == "player.get":
        return backend.player_state()

    if method == "dialogue.get":
        return backend.dialogue_state()

    if method == "dialogue.next":
        raw_choices = params.get("choices")
        choices: list[str] | None = None
        if isinstance(raw_choices, str):
            choices = [raw_choices] if raw_choices.strip() else None
        elif isinstance(raw_choices, (list, tuple)):
            choices = [str(c) for c in raw_choices if str(c).strip()] or None
        elif raw_choices is not None:
            raise RpcError(-32602, "choices must be a list of strings")
        raw_preset = params.get("preset")
        preset = str(raw_preset) if (raw_preset is not None and str(raw_preset).strip() != "") else None
        raw_cache = params.get("cache_path")
        cache_path = str(raw_cache) if (raw_cache is not None and str(raw_cache).strip() != "") else None
        return backend.dialogue_next(choices=choices, preset=preset, cache_path=cache_path)

    if method == "menu.get":
        return backend.menu_state()

    if method == "inventory.get":
        return backend.inventory_state()

    if method == "equipment.get":
        return backend.equipment_state()

    if method == "inventory.next":
        op = str(_require_param(params, "op"))
        raw_item = params.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        raw_target = params.get("target_item", params.get("target"))
        target_item = str(raw_target) if (raw_target is not None and str(raw_target).strip() != "") else None
        raw_keep = params.get("keep")
        keep: list[str] | None = None
        if isinstance(raw_keep, str):
            keep = [raw_keep] if raw_keep.strip() else None
        elif isinstance(raw_keep, (list, tuple)):
            keep = [str(k) for k in raw_keep if str(k).strip()] or None
        elif raw_keep is not None:
            raise RpcError(-32602, "keep must be a list of strings")
        return backend.inv_next(op=op, item=item, target_item=target_item, keep=keep)

    if method == "object.next":
        name = str(_require_param(params, "name"))
        raw_action = params.get("action")
        action = str(raw_action) if (raw_action is not None and str(raw_action).strip() != "") else None
        stop_when_full = bool(params.get("stop_when_full", True))
        max_distance = int(params.get("max_distance", params.get("max_dist", 16)))
        return backend.object_next(
            name=name,
            action=action,
            stop_when_full=stop_when_full,
            max_distance=max_distance,
        )

    if method == "varbits.get":
        raw_ids = _require_param(params, "ids")
        if isinstance(raw_ids, int):
            ids = [raw_ids]
        elif isinstance(raw_ids, str):
            ids = [int(x.strip()) for x in raw_ids.split(",") if x.strip()]
        elif isinstance(raw_ids, (list, tuple)):
            ids = [int(x) for x in raw_ids]
        else:
            raise RpcError(-32602, "ids must be a list of integers")
        if not ids:
            raise RpcError(-32602, "ids must not be empty")
        return backend.varbits(ids)

    if method == "varbits.diffs":
        since_tick = int(params.get("since_tick", 0))
        limit = int(params.get("limit", 50))
        return backend.varbit_diffs(since_tick=since_tick, limit=limit)

    if method == "transcript.record":
        duration_s = float(params.get("duration_s", params.get("duration", 30.0)))
        poll_ms = int(params.get("poll_interval_ms", params.get("poll_ms", 600)))
        out_log = params.get("out_log", params.get("out"))
        out_jsonl = params.get("out_jsonl", params.get("jsonl"))
        return invoke_record_transcript(
            backend,
            duration_s=duration_s,
            poll_interval_ms=poll_ms,
            out_log=str(out_log) if out_log is not None else None,
            out_jsonl=str(out_jsonl) if out_jsonl is not None else None,
        )

    if method == "scorecard.run":
        duration_s = float(params.get("duration_s", params.get("duration", 10.0)))
        poll_ms = int(params.get("poll_interval_ms", params.get("poll_ms", 500)))
        out_jsonl = params.get("out_jsonl", params.get("out"))
        replay_dir = params.get("replay_dir")
        target_npc = params.get("target_npc")
        return invoke_scorecard(
            backend,
            duration_s=duration_s,
            poll_interval_ms=poll_ms,
            out_jsonl=str(out_jsonl) if out_jsonl is not None else None,
            replay_dir=str(replay_dir) if replay_dir is not None else None,
            target_npc=str(target_npc) if (target_npc is not None and str(target_npc).strip() != "") else None,
        )

    if method == "npc.replay":
        trace_path = str(_require_param(params, "trace_path"))
        target = str(_require_param(params, "target", "target_name"))
        radius = int(params.get("radius", 12))
        max_lines = int(params.get("max_lines", 200000))
        return invoke_npc_replay(trace_path, target, radius=radius, max_lines=max_lines, backend=backend)

    if method == "entities.list":
        radius = int(params.get("radius", 20))
        raw_name = params.get("name")
        name = str(raw_name) if (raw_name is not None and str(raw_name).strip() != "") else None
        actionable = bool(params.get("actionable", True))
        tile = parse_tile_arg(params.get("tile"))
        limit = int(params.get("limit", 64))
        return backend.entities(radius=radius, name=name, actionable=actionable, tile=tile, limit=limit)

    if method == "collision.grid":
        rx = int(params.get("radius_x", 14))
        ry = int(params.get("radius_y", 7))
        ox, oy, rows = backend.collision_grid(radius_x=rx, radius_y=ry)
        return {"origin_x": ox, "origin_y": oy, "rows": rows}

    if method == "poi.nearest":
        query = str(_require_param(params, "query"))
        limit = int(params.get("limit", 5))
        return backend.nearest_poi(query, limit=limit)

    if method == "atlas.search":
        query = str(_require_param(params, "query"))
        kind = params.get("kind")
        limit = int(params.get("limit", 10))
        return backend.search_atlas(query, kind=str(kind) if kind is not None else None, limit=limit)

    if method == "tile.inspect":
        if "x" in params and "y" in params and params["x"] is not None and params["y"] is not None:
            x = int(params["x"])
            y = int(params["y"])
            plane = int(params["plane"]) if params.get("plane") is not None else None
        else:
            snap = snapshot_to_dict(backend.snapshot())
            x, y, plane = _extract_xy_plane(snap.get("player") or {})
        return backend.inspect_tile(x, y, plane=plane)

    if method == "route.plan":
        raw_dest = _require_param(params, "dest", "destination")
        dest: str | tuple[int, int, int]
        if isinstance(raw_dest, (list, tuple)) and len(raw_dest) >= 2:
            plane = int(raw_dest[2]) if len(raw_dest) >= 3 else 0
            dest = (int(raw_dest[0]), int(raw_dest[1]), plane)
        else:
            dest = str(raw_dest)
        return backend.plan_route(dest)

    if method == "route.next_hop":
        raw_dest = _require_param(params, "dest", "destination")
        dest_nh: str | tuple[int, int, int]
        if isinstance(raw_dest, (list, tuple)) and len(raw_dest) >= 2:
            plane = int(raw_dest[2]) if len(raw_dest) >= 3 else 0
            dest_nh = (int(raw_dest[0]), int(raw_dest[1]), plane)
        else:
            dest_nh = str(raw_dest)
        lead_tiles = int(params.get("lead_tiles", params.get("lead", 5)))
        hop_tiles = int(params.get("hop_tiles", params.get("hop", 12)))
        arrive_radius = int(params.get("arrive_radius", params.get("arrive", 2)))
        return backend.next_hop(dest_nh, lead_tiles=lead_tiles, hop_tiles=hop_tiles, arrive_radius=arrive_radius)

    if method == "teleport.next":
        raw_dest = _require_param(params, "dest", "destination")
        dest_tp: str | tuple[int, int, int]
        if isinstance(raw_dest, (list, tuple)) and len(raw_dest) >= 2:
            plane = int(raw_dest[2]) if len(raw_dest) >= 3 else 0
            dest_tp = (int(raw_dest[0]), int(raw_dest[1]), plane)
        else:
            dest_tp = str(raw_dest)
        raw_unlocks = params.get("unlocked_networks", params.get("unlock"))
        unlocks: list[str] | None = None
        if isinstance(raw_unlocks, str):
            unlocks = [u.strip() for u in raw_unlocks.split(",") if u.strip()] or None
        elif isinstance(raw_unlocks, (list, tuple)):
            parsed_u: list[str] = []
            for entry in raw_unlocks:
                parsed_u.extend(u.strip() for u in str(entry).split(",") if u.strip())
            unlocks = parsed_u or None
        elif raw_unlocks is not None:
            raise RpcError(-32602, "unlocked_networks must be a list of strings or comma-separated string")
        allow_home = bool(params.get("allow_home_tele", not bool(params.get("no_home_tele", False))))
        return backend.teleport_next(dest_tp, unlocked_networks=unlocks, allow_home_tele=allow_home)

    if method == "tiles.project":
        raw_tiles = _require_param(params, "tiles")
        tiles = parse_tiles_list(raw_tiles)
        return backend.project_tiles(tiles)

    if method == "ge.price":
        item_query = str(_require_param(params, "item_query", "item", "query"))
        offline = bool(params.get("offline", False))
        return backend.ge_price(item_query, offline=offline)

    if method == "ge.get":
        return backend.ge_state()

    if method == "ge.next":
        action = str(_require_param(params, "action"))
        raw_item = params.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        qty = int(params.get("qty", 1))
        price = int(params["price"]) if params.get("price") is not None else None
        slot = int(params["slot"]) if params.get("slot") is not None else None
        bump_pct = int(params.get("bump_pct", params.get("bump", 5)))
        to_bank = bool(params.get("to_bank", not bool(params.get("to_inv", False))))
        return backend.ge_next(action=action, item=item, qty=qty, price=price, slot=slot, bump_pct=bump_pct, to_bank=to_bank)

    if method == "ge.batch":
        raw_items = _require_param(params, "items")
        items = normalize_ge_batch_items(raw_items)
        to_bank = bool(params.get("to_bank", not bool(params.get("to_inv", False))))
        default_bump_pct = int(params.get("default_bump_pct", params.get("bump_pct", params.get("bump", 10))))
        return backend.ge_batch(items, to_bank=to_bank, default_bump_pct=default_bump_pct)

    if method == "ge.reprice":
        offline = bool(params.get("offline", False))
        bump_pct = int(params.get("bump_pct", params.get("bump", 5)))
        return backend.ge_reprice(offline=offline, bump_pct=bump_pct)

    if method == "bank.get":
        raw_name = params.get("name")
        name = str(raw_name) if (raw_name is not None and str(raw_name).strip() != "") else None
        return backend.bank_state(name=name)

    if method == "bank.next":
        action = str(_require_param(params, "action"))
        raw_item = params.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        qty = str(params.get("qty", "all"))
        noted = bool(params.get("noted", False))
        return backend.bank_next(action=action, item=item, qty=qty, noted=noted)

    if method == "bank.batch":
        raw_items = _require_param(params, "items")
        items = normalize_bank_batch_items(raw_items)
        deposit_first = bool(params.get("deposit_first", not bool(params.get("no_deposit", False))))
        return backend.bank_batch(items, deposit_first=deposit_first)

    if method == "poh.get":
        return backend.poh_state()

    if method == "poh.next":
        raw_target = params.get("target")
        target = str(raw_target) if (raw_target is not None and str(raw_target).strip() != "") else None
        prefer_visit_last = bool(params.get("prefer_visit_last", not bool(params.get("no_visit_last", False))))
        require_altar = bool(params.get("require_altar", params.get("altar", False)))
        return backend.poh_next(target=target, prefer_visit_last=prefer_visit_last, require_altar=require_altar)

    if method == "travel_ui.get":
        return invoke_travel_ui(backend)

    if method == "travel_ui.next":
        target = str(_require_param(params, "target", "dest", "destination"))
        return invoke_travel_ui_next(backend, target)

    if method == "farming.get":
        return invoke_farming_state(backend)

    if method == "farming.next":
        birdhouses = bool(params.get("birdhouses", False))
        raw_seed = params.get("seed")
        seed = str(raw_seed) if (raw_seed is not None and str(raw_seed).strip() != "") else None
        return invoke_farm_next(backend, birdhouses=birdhouses, seed=seed)

    if method == "shop.get":
        return invoke_shop_state(backend)

    if method == "shop.next":
        action = str(params.get("action", "buy"))
        raw_item = params.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        qty = int(params.get("qty", 1))
        return invoke_shop_next(backend, action=action, item=item, qty=qty)

    if method == "clue.get":
        return invoke_clue_state(backend)

    if method == "clue.next":
        return invoke_clue_next(backend)

    if method == "modals.get":
        world = int(params["world"]) if params.get("world") is not None else None
        return backend.ui_modals_state(world=world)

    if method == "modals.next":
        raw_w = params.get("target_world", params.get("world"))
        target_world = int(raw_w) if raw_w is not None else None
        return backend.ui_modal_next(target_world=target_world)

    if method == "makex.get":
        return backend.makex_state()

    if method == "makex.next":
        raw_item = params.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        return backend.makex_next(item=item)

    if method == "spells.get":
        return backend.spells_state()

    if method == "spells.next":
        spell = str(_require_param(params, "spell"))
        raw_item = params.get("target_item", params.get("item"))
        target_item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        alch_slot = int(params.get("alch_slot", 11))
        return backend.spell_next(spell=spell, target_item=target_item, alch_slot=alch_slot)

    if method == "prayer.get":
        return backend.prayer_state()

    if method == "prayer.next":
        raw_pray = params.get("pray", params.get("prayer"))
        pray = str(raw_pray) if (raw_pray is not None and str(raw_pray).strip() != "") else None
        quick = bool(params.get("quick", False))
        enable = bool(params.get("enable", True))
        return backend.prayer_next(pray=pray, quick=quick, enable=enable)

    if method == "loot.next":
        min_value_gp = int(params.get("min_value_gp", params.get("min_gp", 500)))
        raw_always = params.get("always_loot", params.get("always"))
        always_loot: list[str] | None = None
        if isinstance(raw_always, str):
            always_loot = [raw_always] if raw_always.strip() else None
        elif isinstance(raw_always, (list, tuple)):
            always_loot = [str(a) for a in raw_always if str(a).strip()] or None
        elif raw_always is not None:
            raise RpcError(-32602, "always_loot must be a list of strings")
        max_distance = int(params.get("max_distance", params.get("max_dist", 12)))
        live_prices = bool(params.get("live_prices", False))
        return backend.loot_next(
            min_value_gp=min_value_gp,
            always_loot=always_loot,
            max_distance=max_distance,
            live_prices=live_prices,
        )

    if method == "combat.next":
        raw_target = params.get("target")
        target = str(raw_target) if (raw_target is not None and str(raw_target).strip() != "") else None
        eat_hp = int(params["eat_hp"]) if params.get("eat_hp") is not None else None
        eat_pct = float(params.get("eat_pct", 0.55))
        pray_below = int(params.get("pray_below", 15))
        raw_protect = params.get("protect")
        protect = str(raw_protect) if (raw_protect is not None and str(raw_protect).strip() != "") else None
        spec_at = int(params["spec_at"]) if params.get("spec_at") is not None else None
        max_distance = int(params.get("max_distance", params.get("max_dist", 12)))
        return backend.combat_next(
            target=target,
            eat_hp=eat_hp,
            eat_pct=eat_pct,
            pray_below=pray_below,
            protect=protect,
            spec_at=spec_at,
            max_distance=max_distance,
        )

    if method == "market.alpha":
        category = str(params.get("category", "all"))
        budget_gp = int(params.get("budget_gp", params.get("budget", 15_000_000)))
        limit = int(params.get("limit", 10))
        offline = bool(params.get("offline", False))
        return invoke_alpha_scan(
            budget_gp=budget_gp,
            category=category,
            offline=offline,
            limit=limit,
            backend=backend,
        )

    raise RpcError(-32601, f"Method not found: {method}")


def handle_jsonrpc_payload(backend: Any, req: Any) -> dict[str, Any]:
    if not isinstance(req, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }
    req_id = req.get("id")
    if req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request"},
        }
    method = req["method"]
    params = req.get("params")
    if params is None:
        params = {}
    try:
        result = dispatch_rpc_method(backend, method, params)
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    except RpcError as exc:
        err: dict[str, Any] = {"code": exc.code, "message": exc.message}
        if exc.data is not None:
            err["data"] = exc.data
        return {"jsonrpc": "2.0", "id": req_id, "error": err}
    except (TypeError, ValueError) as exc:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": f"Invalid params: {exc}"},
        }
    except Exception as exc:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": f"Internal error: {exc}"},
        }


class RpcHttpServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], backend: Any) -> None:
        self.backend = backend
        super().__init__(server_address, _RpcRequestHandler)


class _RpcRequestHandler(BaseHTTPRequestHandler):
    server: RpcHttpServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: int, payload: Any, *, origin: str | None = None) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if origin and is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def _check_origin(self) -> tuple[bool, str | None]:
        origin = self.headers.get("Origin")
        if not is_allowed_origin(origin):
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Forbidden origin: only localhost origins are permitted"},
            )
            return False, origin
        return True, origin

    def do_OPTIONS(self) -> None:  # noqa: N802
        ok, origin = self._check_origin()
        if not ok:
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Vary", "Origin")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        ok, origin = self._check_origin()
        if not ok:
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/health":
                self._send_json(HTTPStatus.OK, self.server.backend.health(), origin=origin)
                return
            if path == "/state":
                qs = parse_qs(parsed.query)
                compact = (qs.get("compact", ["true"])[0]).lower() not in ("0", "false", "no")
                fields = _normalize_fields(qs.get("fields", [None])[0])
                payload = _get_state_payload(self.server.backend, compact=compact, fields=fields)
                self._send_json(HTTPStatus.OK, payload, origin=origin)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {path}"}, origin=origin)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)}, origin=origin)

    def do_POST(self) -> None:  # noqa: N802
        ok, origin = self._check_origin()
        if not ok:
            return
        path = urlparse(self.path).path
        if path != "/rpc":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {path}"}, origin=origin)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid Content-Length"}},
                origin=origin,
            )
            return

        if length < 0 or length > MAX_BODY_BYTES:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request body too large"}},
                origin=origin,
            )
            return

        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(
                HTTPStatus.OK,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                origin=origin,
            )
            return

        if isinstance(payload, list):
            if not payload:
                self._send_json(
                    HTTPStatus.OK,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Empty batch"}},
                    origin=origin,
                )
                return
            responses = [handle_jsonrpc_payload(self.server.backend, item) for item in payload]
            self._send_json(HTTPStatus.OK, responses, origin=origin)
            return

        resp = handle_jsonrpc_payload(self.server.backend, payload)
        self._send_json(HTTPStatus.OK, resp, origin=origin)


def create_rpc_server(
    backend: Any,
    *,
    host: str = "127.0.0.1",
    port: int = 37810,
) -> RpcHttpServer:
    """Create a loopback-only JSON-RPC 2.0 `ThreadingHTTPServer`."""
    if not is_loopback_host(host):
        raise ValueError(f"Refusing to bind RPC server to non-loopback host: {host!r}")
    return RpcHttpServer((host, int(port)), backend)


def serve_rpc(
    backend: Any,
    *,
    host: str = "127.0.0.1",
    port: int = 37810,
) -> int:
    """Run the loopback JSON-RPC 2.0 server until interrupted."""
    server = create_rpc_server(backend, host=host, port=port)
    bind_host, bind_port = server.server_address[:2]
    print(f"osrs-terminal RPC server listening on http://{bind_host}:{bind_port} (POST /rpc, GET /health, GET /state)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0
