"""Unit tests for osrs-terminal v0.2 TUI, CLI, loopback JSON-RPC server, and MCP server.

Uses a self-contained FakeLiveBackend matching the shared v0.2 LiveBackend + WorldSnapshot
contract so tests run cleanly without external dependencies or live RuneLite.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from osrs_terminal import cli, mcp_server, rpc_server, tui


@dataclasses.dataclass
class FakeWorldSnapshot:
    source: str = "live-trace"
    connected: bool = True
    logged_in: bool = True
    stale_ms: int | None = 180
    tick: int = 4210
    world: int | None = 301
    area_label: str = "Lumbridge Courtyard"
    player: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {
            "x": 3222,
            "y": 3218,
            "plane": 0,
            "hp": 48,
            "max_hp": 50,
            "prayer": 32,
            "max_prayer": 43,
            "run_energy": 87,
            "interacting": "Goblin",
            "dest_remaining": 6,
            "is_running": True,
            "is_idle": True,
            "idle_ticks": 3,
        }
    )
    skills: dict[str, dict[str, Any]] = dataclasses.field(
        default_factory=lambda: {"Hitpoints": {"level": 50, "boosted": 48, "xp": 101333}}
    )
    inventory: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [
            {"slot": 0, "id": 385, "name": "Shark", "qty": 4},
            {"slot": 1, "id": 995, "name": "Coins", "qty": 12500},
        ]
    )
    equipment: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [{"slot": 3, "id": 1333, "name": "Rune scimitar", "qty": 1}]
    )
    ge_offers: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [
            {
                "slot": 0,
                "state": "BUYING",
                "item_id": 385,
                "name": "Shark",
                "total_qty": 100,
                "qty_sold": 45,
                "price": 750,
                "spent": 33750,
            }
        ]
    )
    npcs: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [
            {"id": 3028, "name": "Goblin", "combat_level": 2, "x": 3224, "y": 3219, "plane": 0, "alive": True},
            {"id": 3106, "name": "Hans", "combat_level": 0, "x": 3220, "y": 3218, "plane": 0, "alive": True},
        ]
    )
    objects: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [
            {"id": 1535, "name": "Castle Gate", "x": 3221, "y": 3220, "plane": 0, "actions": ["Open", "Examine"]},
        ]
    )
    ground_items: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [
            {"id": 526, "name": "Bones", "qty": 1, "x": 3223, "y": 3217, "plane": 0},
        ]
    )
    menu: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {
            "open": True,
            "box": [100, 120, 180, 60],
            "first_action": "Attack Goblin",
            "first_entry": {"option": "Attack", "target": "Goblin", "is_walk_only": False},
            "entries": [{"option": "Attack", "target": "Goblin (level-2)", "row_box": [102, 140, 176, 15]}],
        }
    )
    dialogue: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {
            "open": True,
            "kind": "options",
            "widget_group": 219,
            "is_please_wait": False,
            "continue_box": None,
            "dialogue_hash": "a1b2c3d4",
            "speaker": "Hans",
            "text": "Hello! Are you looking for Lumbridge Castle?",
            "options": ["Yes please", "No thanks"],
            "option_items": [
                {"key": "1", "index": 0, "text": "Yes please", "box": [120, 380, 200, 18]},
                {"key": "2", "index": 1, "text": "No thanks", "box": [120, 400, 200, 18]},
            ],
        }
    )
    window: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {
            "canvas_size": [765, 503],
            "viewport": [0, 0, 512, 334],
            "origin": [10, 40],
            "focus_owner": "Canvas",
            "camera_yaw_pitch": [1024, 256],
        }
    )
    ui_modals: dict[str, Any] = dataclasses.field(default_factory=dict)
    recent_events: list[str] = dataclasses.field(
        default_factory=lambda: ["Tick 4209: Goblin moved east", "Tick 4210: GE offer updated"]
    )
    client_pointer: list[int] | None = dataclasses.field(default_factory=lambda: [240, 180])
    last_selection: dict[str, Any] | None = dataclasses.field(
        default_factory=lambda: {"option": "Talk-to", "target": "Hans", "tick": 4209, "is_walk_only": False}
    )
    input_prompt: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {"open": True, "input_type": 7, "title": "Enter amount:", "value": "500"}
    )
    recent_chat: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [
            {"tick": 4208, "type": "GAMEMESSAGE", "text": "Welcome to Old School RuneScape."},
            {"tick": 4210, "type": "GAMEMESSAGE", "text": "I can't reach that!"},
        ]
    )
    dismissible_npcs: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [{"id": 5429, "name": "Frog", "x": 3223, "y": 3218, "plane": 0, "actions": ["Talk-to", "Dismiss"]}]
    )
    combat: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {
            "in_combat": True,
            "attackers": [{"id": 3028, "name": "Goblin"}],
            "recent_hitsplats": [{"tick": 4210, "amount": 2, "type": "DAMAGE_ME"}],
        }
    )
    inventory_meta: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {"used_slots": 2, "free_slots": 26, "is_full": False, "is_empty": False}
    )
    active_tab: int | None = 3
    tabs: dict[str, Any] = dataclasses.field(default_factory=lambda: {"inventory": [625, 168, 33, 36]})
    recent_xp_drops: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [{"tick": 4210, "skill": "Mining", "delta": 35, "xp": 12450}]
    )
    recent_varbit_diffs: list[dict[str, Any]] = dataclasses.field(
        default_factory=lambda: [{"ts_ms": 1795793362135, "tick": 4210, "varbit_id": 62, "varp_id": 107, "old_val": 0, "new_val": 1}]
    )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


class FakeLiveBackend:
    """In-memory mock implementing the exact v0.2 `osrs_terminal.backend.LiveBackend` API."""

    def __init__(
        self,
        *,
        mode: str = "mock",
        rpc_url: str | None = None,
        trace_dir: str | None = None,
        atlas_db: str | None = None,
        wikisync: bool = True,
    ) -> None:
        self.init_kwargs = {
            "mode": mode,
            "rpc_url": rpc_url,
            "trace_dir": trace_dir,
            "atlas_db": atlas_db,
            "wikisync": wikisync,
        }
        self.snap = FakeWorldSnapshot()
        self.closed = False
        self.calls: list[tuple[str, Any]] = []

    def health(self) -> dict[str, Any]:
        self.calls.append(("health", None))
        return {
            "ok": True,
            "source": self.snap.source,
            "connected": self.snap.connected,
            "logged_in": self.snap.logged_in,
            "tick": self.snap.tick,
            "stale_ms": self.snap.stale_ms,
            "atlas_available": True,
            "wikisync": self.init_kwargs["wikisync"],
        }

    def snapshot(
        self,
        *,
        compact: bool = True,
        actionable_only: bool = True,
        entity_radius: int = 16,
        entity_limit: int = 16,
    ) -> FakeWorldSnapshot:
        self.calls.append(
            (
                "snapshot",
                {
                    "compact": compact,
                    "actionable_only": actionable_only,
                    "entity_radius": entity_radius,
                    "entity_limit": entity_limit,
                },
            )
        )
        return self.snap

    def snapshot_fields(self, fields: list[str] | None = None, *, compact: bool = True) -> dict[str, Any]:
        self.calls.append(("snapshot_fields", {"fields": fields, "compact": compact}))
        full = self.snap.to_dict()
        if not fields:
            return full
        return {k: full[k] for k in fields if k in full}

    def entities(
        self,
        radius: int = 20,
        *,
        name: str | None = None,
        actionable: bool = True,
        tile: tuple[int, int, int] | None = None,
        limit: int = 64,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "entities",
                {"radius": radius, "name": name, "actionable": actionable, "tile": tile, "limit": limit},
            )
        )
        npcs = list(self.snap.npcs)
        objs = list(self.snap.objects)
        if not actionable:
            objs.append({"id": 9999, "name": "Decorative Tree", "x": 3223, "y": 3219, "plane": 0, "actions": []})
        if name:
            q = name.lower()
            npcs = [n for n in npcs if q in str(n.get("name", "")).lower()]
            objs = [o for o in objs if q in str(o.get("name", "")).lower()]
        return {
            "radius": radius,
            "name": name,
            "actionable": actionable,
            "tile": list(tile) if tile is not None else None,
            "limit": limit,
            "cache_hit": True,
            "build_us": 420,
            "npcs": npcs[:limit],
            "objects": objs[:limit],
            "ground_items": self.snap.ground_items[:limit],
        }

    def player_state(self) -> dict[str, Any]:
        self.calls.append(("player_state", None))
        return {
            "source": self.snap.source,
            "tick": self.snap.tick,
            "area_label": self.snap.area_label,
            "player": dict(self.snap.player),
            "combat": dict(self.snap.combat),
        }

    def dialogue_state(self) -> dict[str, Any]:
        self.calls.append(("dialogue_state", None))
        return {
            "source": self.snap.source,
            "tick": self.snap.tick,
            "dialogue": dict(self.snap.dialogue),
            "input_prompt": dict(self.snap.input_prompt),
        }

    def dialogue_next(
        self,
        *,
        choices: list[str] | None = None,
        preset: str | None = None,
        cache_path: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(("dialogue_next", {"choices": choices, "preset": preset, "cache_path": cache_path}))
        if choices or preset:
            return {
                "status": "choose",
                "action": "press_key",
                "key": "1",
                "click_box": [120, 380, 200, 18],
                "matched_option": "Yes please",
                "options": self.snap.dialogue["option_items"],
                "recommended_wait": ["dialogue_advance"],
                "prediction": {"expected_continues": 3, "runs": 2, "options_seen": ["Yes please"]},
                "dialogue": dict(self.snap.dialogue),
            }
        return {
            "status": "advance",
            "action": "press_space",
            "key": "space",
            "click_box": [220, 440, 140, 20],
            "recommended_wait": ["dialogue_advance"],
            "dialogue": dict(self.snap.dialogue),
        }

    def menu_state(self) -> dict[str, Any]:
        self.calls.append(("menu_state", None))
        return {
            "source": self.snap.source,
            "tick": self.snap.tick,
            "menu": dict(self.snap.menu),
        }

    def inventory_state(self) -> dict[str, Any]:
        self.calls.append(("inventory_state", None))
        return {
            "source": self.snap.source,
            "tick": self.snap.tick,
            "inventory": [
                {"slot": 0, "id": 385, "name": "Shark", "qty": 4, "actions": ["Eat", "Drop"], "box": [560, 210, 36, 32]},
                {"slot": 1, "id": 995, "name": "Coins", "qty": 12500, "actions": ["Drop"], "box": [602, 210, 36, 32]},
            ],
            "inventory_meta": dict(self.snap.inventory_meta),
            "active_tab": self.snap.active_tab,
            "tabs": dict(self.snap.tabs),
        }

    def inv_next(
        self,
        *,
        op: str,
        item: str | None = None,
        target_item: str | None = None,
        keep: list[str] | None = None,
    ) -> dict[str, Any]:
        self.calls.append(("inv_next", {"op": op, "item": item, "target_item": target_item, "keep": keep}))
        if op == "drop_all":
            return {
                "status": "ready",
                "op": op,
                "slot": 0,
                "item_id": 385,
                "item_name": "Shark",
                "qty": 4,
                "action_verb": "Drop",
                "shift_click": True,
                "slot_box": [560, 210, 36, 32],
                "batch_slots": [{"slot": 0, "item_name": "Shark", "box": [560, 210, 36, 32]}],
                "recommended_wait": ["inv_delta"],
            }
        if op == "use_on_batch":
            return {
                "status": "ready",
                "op": op,
                "item_name": item or "Guam leaf",
                "target_item_name": target_item or "Vial of water",
                "batch_pairs": [
                    {"source_slot": 0, "source_box": [560, 210, 36, 32], "target_slot": 14, "target_box": [644, 318, 36, 32]},
                    {"source_slot": 1, "source_box": [602, 210, 36, 32], "target_slot": 15, "target_box": [686, 318, 36, 32]},
                ],
                "recommended_wait": ["inv_delta"],
            }
        return {
            "status": "ready",
            "op": op,
            "slot": 0,
            "item_id": 385,
            "item_name": item or "Shark",
            "qty": 4,
            "action_verb": "Eat" if op == "eat" else op.title(),
            "shift_click": False,
            "slot_box": [560, 210, 36, 32],
            "target_slot": 1 if op == "use_on" else None,
            "target_slot_box": [602, 210, 36, 32] if op == "use_on" else None,
            "recommended_wait": ["inv_delta"],
        }

    def object_next(
        self,
        *,
        name: str,
        action: str | None = None,
        stop_when_full: bool = True,
        max_distance: int = 16,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "object_next",
                {"name": name, "action": action, "stop_when_full": stop_when_full, "max_distance": max_distance},
            )
        )
        return {
            "status": "interact",
            "object": {"id": 10820, "name": name, "tile": [3224, 3220, 0], "distance": 2},
            "action_verb": action or "Chop down",
            "aim_points": [[280, 190], [285, 185]],
            "click_box": [265, 170, 30, 40],
            "distance": 2,
            "recommended_wait": ["xp_drop", "idle_ticks=2", "inv_full", "combat"],
        }

    def varbits(self, ids: list[int]) -> dict[str, Any]:
        self.calls.append(("varbits", list(ids)))
        return {
            "source": self.snap.source,
            "varbits": {str(i): i % 7 for i in ids},
        }

    def varbit_diffs(self, since_tick: int = 0, limit: int = 50) -> dict[str, Any]:
        self.calls.append(("varbit_diffs", {"since_tick": since_tick, "limit": limit}))
        diffs = [d for d in self.snap.recent_varbit_diffs if d["tick"] >= since_tick][:limit]
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": self.snap.source,
            "tick": self.snap.tick,
            "diffs": diffs,
        }

    def record_transcript(
        self,
        *,
        duration_s: float = 30.0,
        poll_interval_ms: int = 600,
        out_log: str | None = None,
        out_jsonl: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "record_transcript",
                {"duration_s": duration_s, "poll_interval_ms": poll_interval_ms, "out_log": out_log, "out_jsonl": out_jsonl},
            )
        )
        return {
            "schema": "osrs-terminal.transcript.v1",
            "duration_s": duration_s,
            "ticks_observed": 5,
            "changed_ticks": 2,
            "unchanged_ticks": 3,
            "lines_written": 2,
            "bytes_written": 118,
            "estimated_kb_per_hr": 138.3,
            "sample_lines": ["[t4210 +0.6s] MOVE (3222,3218,0)->(3224,3218,0) | VARBIT 62: 0->1"],
            "out_log": out_log,
            "out_jsonl": out_jsonl,
        }

    def wait_until(
        self,
        predicates: list[str],
        *,
        timeout_s: float = 15.0,
        poll_interval_ms: int = 200,
    ) -> dict[str, Any]:
        self.calls.append(("wait_until", {"predicates": list(predicates), "timeout_s": timeout_s, "poll_interval_ms": poll_interval_ms}))
        return {
            "matched": True,
            "predicate": predicates[0] if predicates else None,
            "elapsed_ms": 240,
            "start_tick": 4210,
            "end_tick": 4211,
            "start_tile": [3222, 3218, 0],
            "end_tile": [3223, 3218, 0],
            "deltas": {"dialogue_opened": True},
        }

    def run_scorecard(
        self,
        *,
        duration_s: float = 10.0,
        poll_interval_ms: int = 500,
        out_jsonl: str | None = None,
        replay_dir: str | None = None,
        target_npc: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "run_scorecard",
                {
                    "duration_s": duration_s,
                    "poll_interval_ms": poll_interval_ms,
                    "out_jsonl": out_jsonl,
                    "replay_dir": replay_dir,
                    "target_npc": target_npc,
                },
            )
        )
        out: dict[str, Any] = {
            "elapsed_s": duration_s,
            "samples": 4,
            "ticks_observed": 3,
            "moving_ticks": 2,
            "moving_ratio": 0.667,
            "stationary_streak_s": 0.5,
            "stops_gt5s": 0,
            "inter_hop_gap_p50_s": 0.6,
            "inter_hop_gap_max_s": 1.2,
            "walk_instead_of_talk_count": 0,
            "focus_loss_count": 0,
            "stale_sample_count": 0,
            "combat_hits_taken": 1,
            "dismissible_events_seen": 1,
            "rpc_p50_ms": 14.2,
            "anomalies": [{"kind": "random_event_dismissible", "detail": "Frog @(3223,3218)"}],
        }
        if target_npc:
            out["npc_encounter"] = {
                "target_name": target_npc,
                "entered_room": True,
                "reached_dialogue": True,
                "room_to_dialogue_s": 3.6,
                "total_attempts": 2,
                "cancel_count": 1,
                "walk_instead_of_talk_count": 0,
            }
        return out

    def replay_npc_targeting(
        self,
        trace_path: str,
        target_name: str,
        *,
        radius: int = 12,
        max_lines: int = 200000,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "replay_npc_targeting",
                {"trace_path": trace_path, "target_name": target_name, "radius": radius, "max_lines": max_lines},
            )
        )
        return {
            "summary": {
                "target_name": target_name,
                "entered_room": True,
                "reached_dialogue": True,
                "room_to_dialogue_s": 4.2,
                "total_attempts": 3,
                "cancel_count": 1,
                "walk_instead_of_talk_count": 1,
                "wrong_target_count": 0,
                "off_screen_samples": 0,
                "moving_samples": 2,
            },
            "room_to_dialogue_s": 4.2,
            "cancel_count": 1,
            "walk_instead_of_talk_count": 1,
            "failure_causes": {"cancelled_menu": 1, "ground_menu_walk_only": 1},
            "failed_attempts": [
                {"ts_ms": 1000, "tick": 4208, "cause": "ground_menu_walk_only", "option": "Walk here", "target": ""},
                {"ts_ms": 1600, "tick": 4209, "cause": "cancelled_menu", "option": "Cancel", "target": ""},
            ],
            "verified_named_row_selection": {"option": "Talk-to", "target": target_name, "tick": 4210},
        }

    def collision_grid(self, radius_x: int = 14, radius_y: int = 7) -> tuple[int, int, list[list[int]]]:
        self.calls.append(("collision_grid", (radius_x, radius_y)))
        px = int(self.snap.player["x"])
        py = int(self.snap.player["y"])
        ox = px - radius_x
        oy = py - radius_y
        w = radius_x * 2 + 1
        h = radius_y * 2 + 1
        rows = [[0 for _ in range(w)] for _ in range(h)]
        rows[0][0] = tui.COLLISION_LOC
        rows[0][1] = tui.COLLISION_BLOCK_ALL
        rows[0][2] = 0x00000002
        return ox, oy, rows

    def nearest_poi(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        self.calls.append(("nearest_poi", (query, limit)))
        return [
            {"name": "Lumbridge Castle Bank", "kind": "bank", "x": 3208, "y": 3220, "plane": 2, "distance": 14},
        ][:limit]

    def search_atlas(self, query: str, kind: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        self.calls.append(("search_atlas", (query, kind, limit)))
        return [
            {"id": 385, "name": "Shark", "kind": kind or "item", "summary": "Heals 20 HP"},
        ][:limit]

    def inspect_tile(self, x: int, y: int, plane: int | None = None) -> dict[str, Any]:
        self.calls.append(("inspect_tile", (x, y, plane)))
        return {
            "x": x,
            "y": y,
            "plane": 0 if plane is None else plane,
            "area_label": "Lumbridge Courtyard",
            "walkable": True,
            "flags": 0,
        }

    def plan_route(self, dest: str | tuple[int, int, int]) -> dict[str, Any]:
        self.calls.append(("plan_route", dest))
        return {
            "ok": True,
            "destination": str(dest),
            "from": [3222, 3218, 0],
            "to": [3225, 3218, 0],
            "distance": 3,
            "path": [[3222, 3218], [3223, 3218], [3224, 3218], [3225, 3218]],
            "obstacles": [
                {"kind": "door", "action": "Open", "id": 1535, "name": "Castle Gate", "tile": [3223, 3218, 0]},
            ],
        }

    def project_tiles(self, tiles: list[tuple[int, int] | tuple[int, int, int]]) -> dict[str, Any]:
        self.calls.append(("project_tiles", list(tiles)))
        px = int(self.snap.player["x"])
        py = int(self.snap.player["y"])
        projs: list[dict[str, Any]] = []
        for idx, t in enumerate(tiles):
            tx, ty = int(t[0]), int(t[1])
            tp = int(t[2]) if len(t) == 3 else 0
            dist = max(abs(tx - px), abs(ty - py))
            projs.append(
                {
                    "tile": [tx, ty, tp],
                    "distance": dist,
                    "in_scene": dist <= 52,
                    "on_minimap": dist <= 18,
                    "minimap_point": [640 + idx, 90 + idx] if dist <= 18 else None,
                    "in_viewport": dist <= 12,
                    "canvas_point": [260 + idx, 180 + idx] if dist <= 12 else None,
                }
            )
        return {"source": self.snap.source, "exact": True, "projections": projs}

    def next_hop(
        self,
        dest: str | tuple[int, int, int],
        *,
        lead_tiles: int = 5,
        hop_tiles: int = 12,
        arrive_radius: int = 2,
    ) -> dict[str, Any]:
        self.calls.append(("next_hop", {"dest": dest, "lead_tiles": lead_tiles, "hop_tiles": hop_tiles, "arrive_radius": arrive_radius}))
        return {
            "status": "queue_next_hop",
            "dest_label": str(dest),
            "dest": [3213, 3424, 0],
            "waypoint": [3222, 3230, 0],
            "remaining_tiles_to_goal": 194,
            "dest_remaining": 3,
            "lead_tiles": lead_tiles,
            "projection": {
                "minimap_point": [642, 72],
                "on_minimap": True,
                "canvas_point": [256, 120],
                "in_viewport": True,
                "exact": True,
            },
            "recommended_wait": [f"dest_remaining<={lead_tiles}", "combat", "dismissible", "stationary_ticks=2"],
        }

    def ge_price(self, item_query: str, *, offline: bool = False) -> dict[str, Any]:
        self.calls.append(("ge_price", (item_query, offline)))
        return {
            "query": item_query,
            "id": 385,
            "name": "Shark",
            "high": 760,
            "low": 745,
            "source": "offline-cache" if offline else "wiki",
        }

    def ge_state(self) -> dict[str, Any]:
        self.calls.append(("ge_state", None))
        return {
            "open": True,
            "mode": "overview",
            "inventory_coins": 15_000_000,
            "collect_box": [410, 80, 60, 22],
            "slots": [
                {
                    "slot": 0,
                    "state": "BUYING",
                    "item_id": 385,
                    "item_name": "Shark",
                    "total_qty": 100,
                    "qty_sold": 45,
                    "price": 750,
                    "spent": 33750,
                    "slot_box": [40, 120, 110, 90],
                    "buy_box": None,
                    "sell_box": None,
                },
                {
                    "slot": 1,
                    "state": "EMPTY",
                    "item_id": 0,
                    "item_name": "",
                    "total_qty": 0,
                    "qty_sold": 0,
                    "price": 0,
                    "spent": 0,
                    "slot_box": [160, 120, 110, 90],
                    "buy_box": [170, 150, 40, 40],
                    "sell_box": [220, 150, 40, 40],
                },
            ],
            "setup": {"active": False, "confirm_box": None, "back_box": None, "controls": []},
            "search_results": [],
            "input_prompt": {"open": False, "input_type": 0, "title": "", "value": ""},
        }

    def ge_next(
        self,
        *,
        action: str,
        item: str | None = None,
        qty: int = 1,
        price: int | None = None,
        slot: int | None = None,
        bump_pct: int = 5,
        to_bank: bool = True,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "ge_next",
                {"action": action, "item": item, "qty": qty, "price": price, "slot": slot, "bump_pct": bump_pct, "to_bank": to_bank},
            )
        )
        return {
            "status": "open_slot" if action in ("buy", "sell") else action,
            "action": action,
            "slot": 1 if slot is None else slot,
            "to_bank": to_bank,
            "click_box": [170, 150, 40, 40],
            "recommended_wait": ["ge_filled", "tick=+2"],
        }

    def ge_batch(
        self,
        items: list[dict[str, Any]],
        *,
        to_bank: bool = True,
        default_bump_pct: int = 10,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "ge_batch",
                {"items": items, "to_bank": to_bank, "default_bump_pct": default_bump_pct},
            )
        )
        first = items[0] if items else {"item": "Shark", "qty": 1, "action": "buy"}
        return {
            "batch_status": "place_next",
            "active_item": first["item"],
            "to_bank": to_bank,
            "default_bump_pct": default_bump_pct,
            "progress": {
                "total": len(items),
                "ready_to_collect": 0,
                "in_flight": 1,
                "remaining": len(items),
                "empty_slots": 7,
            },
            "step": {
                "status": "confirm",
                "action": first.get("action", "buy"),
                "verified_draft": True,
                "draft": {
                    "item_id": 385,
                    "item_name": first["item"],
                    "qty": first.get("qty", 1),
                    "price": first.get("price") or 800,
                    "total_cost": int(first.get("qty", 1)) * int(first.get("price") or 800),
                },
                "click_box": [184, 268, 152, 40],
                "recommended_wait": ["ge_filled", "tick=+2"],
            },
        }

    def bank_state(self, *, name: str | None = None) -> dict[str, Any]:
        self.calls.append(("bank_state", {"name": name}))
        items = [
            {"id": 385, "name": "Shark", "qty": 250, "box": [70, 110, 36, 32]},
            {"id": 1521, "name": "Oak logs", "qty": 500, "box": [112, 110, 36, 32]},
        ]
        if name:
            q = name.lower()
            items = [it for it in items if q in it["name"].lower()]
        return {
            "open": True,
            "withdraw_mode": "all",
            "withdraw_as_note": False,
            "visible_items": items,
            "controls": {
                "deposit_inventory_box": [430, 300, 34, 34],
                "deposit_equipment_box": [468, 300, 34, 34],
                "close_box": [485, 25, 22, 22],
            },
        }

    def bank_next(
        self,
        *,
        action: str,
        item: str | None = None,
        qty: str = "all",
        noted: bool = False,
    ) -> dict[str, Any]:
        self.calls.append(("bank_next", {"action": action, "item": item, "qty": qty, "noted": noted}))
        return {
            "status": "withdraw_item" if action == "withdraw" else action,
            "action": action,
            "item": item,
            "qty": qty,
            "noted": noted,
            "click_box": [70, 110, 36, 32],
            "recommended_wait": ["inv_delta"],
        }

    def bank_batch(
        self,
        items: list[dict[str, Any]],
        *,
        deposit_first: bool = True,
    ) -> dict[str, Any]:
        self.calls.append(("bank_batch", {"items": items, "deposit_first": deposit_first}))
        first = items[0] if items else {"item": "Shark", "qty": 10, "noted": False}
        return {
            "batch_status": "withdraw_next",
            "current_item": first["item"],
            "already_set_x": True,
            "deposit_first": deposit_first,
            "progress": {"done": 0, "remaining": len(items), "total": len(items)},
            "step": {
                "status": "withdraw_item",
                "action": "withdraw",
                "item": first["item"],
                "qty": str(first.get("qty", "all")),
                "noted": bool(first.get("noted", False)),
                "click_box": [70, 110, 36, 32],
                "recommended_wait": ["inv_delta"],
            },
        }

    def poh_state(self) -> dict[str, Any]:
        self.calls.append(("poh_state", None))
        return {
            "source": self.snap.source,
            "mode": "house_board",
            "house_board": {
                "open": True,
                "visit_last_box": [320, 290, 90, 24],
                "hosts": [
                    {
                        "index": 0,
                        "host_name": "Workless",
                        "gilded_altar": True,
                        "nexus": True,
                        "jewellery_box": True,
                        "pool": True,
                        "enter_box": [430, 140, 48, 20],
                    }
                ],
            },
            "portal_nexus": {"open": False, "entries": []},
            "jewellery_box": {"open": False, "entries": []},
        }

    def poh_next(
        self,
        *,
        target: str | None = None,
        prefer_visit_last: bool = True,
        require_altar: bool = False,
    ) -> dict[str, Any]:
        self.calls.append(
            ("poh_next", {"target": target, "prefer_visit_last": prefer_visit_last, "require_altar": require_altar})
        )
        if target:
            return {
                "status": "select_nexus",
                "key": "c",
                "label": target,
                "click_box": [180, 160, 120, 20],
                "recommended_wait": ["plane_changed", "tick=+3"],
            }
        return {
            "status": "visit_last" if prefer_visit_last else "enter_host",
            "host": "Workless",
            "click_box": [320, 290, 90, 24] if prefer_visit_last else [430, 140, 48, 20],
            "recommended_wait": ["tick=+3"],
        }

    def ui_modals_state(self, *, world: int | None = None) -> dict[str, Any]:
        self.calls.append(("ui_modals_state", {"world": world}))
        return {
            "source": self.snap.source,
            "in_cutscene": False,
            "quest_scroll": {"open": True, "title": "You have completed Cook's Assistant!", "close_box": [482, 40, 24, 24]},
            "welcome_screen": {"open": False, "play_box": None},
            "world_switcher": {
                "open": True,
                "current_world": 301,
                "worlds": [{"world": world or 330, "members": True, "players": 1400, "activity": "House Party", "box": [560, 240, 140, 16]}],
            },
        }

    def ui_modal_next(self, *, target_world: int | None = None) -> dict[str, Any]:
        self.calls.append(("ui_modal_next", {"target_world": target_world}))
        if target_world is not None:
            return {
                "status": "select_world",
                "world": target_world,
                "click_box": [560, 240, 140, 16],
                "recommended_wait": ["tick=+3"],
            }
        return {
            "status": "close_quest_scroll",
            "key": "Escape",
            "click_box": [482, 40, 24, 24],
            "recommended_wait": ["tick=+1"],
        }

    def travel_ui(self) -> dict[str, Any]:
        self.calls.append(("travel_ui", None))
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": self.snap.source,
            "tick": self.snap.tick,
            "logged_in": True,
            "active_ui": "fairy_ring",
            "fairy_ring": {
                "open": True,
                "current_code": "AIR",
                "dials": {
                    "left": {"varbit": 3985, "raw": 0, "letter": "A", "cw_box": [110, 210, 24, 24], "ccw_box": [80, 210, 24, 24]},
                    "middle": {"varbit": 3986, "raw": 0, "letter": "I", "cw_box": [210, 210, 24, 24], "ccw_box": [180, 210, 24, 24]},
                    "right": {"varbit": 3987, "raw": 2, "letter": "R", "cw_box": [310, 210, 24, 24], "ccw_box": [280, 210, 24, 24]},
                },
                "confirm_box": [200, 280, 120, 32],
                "travel_log_open": True,
                "travel_log_entries": [
                    {"code": "DKR", "label": "Edgeville", "favorite": True, "box": [560, 240, 150, 18]},
                ],
            },
            "spirit_tree": {"open": False, "title": "", "options": []},
            "glider": {"open": False, "destinations": []},
            "charter": {"open": False, "destinations": []},
        }

    def travel_ui_next(self, target: str) -> dict[str, Any]:
        self.calls.append(("travel_ui_next", {"target": target}))
        return {
            "status": "click_travel_log",
            "active_ui": "fairy_ring",
            "target": target,
            "target_code": "DKR",
            "label": "Edgeville",
            "click_box": [560, 240, 150, 18],
            "recommended_wait": ["varbit_change=3985", "tick=+2"],
        }

    def farming_state(self) -> dict[str, Any]:
        self.calls.append(("farming_state", None))
        return {
            "source": self.snap.source,
            "region_id": 11062,
            "patches": [
                {"slot": "herb", "varbit": 4774, "raw": 10, "state": "ready", "crop": "Ranarr", "stage": 4},
            ],
            "birdhouses": [
                {"location": "verdant_south", "varp": 1626, "raw": 27, "state": "ready", "tier": "yew"},
            ],
        }

    def farm_next(self, *, birdhouses: bool = False, seed: str | None = None) -> dict[str, Any]:
        self.calls.append(("farm_next", {"birdhouses": birdhouses, "seed": seed}))
        if birdhouses:
            return {
                "status": "dismantle_birdhouse",
                "kind": "birdhouse",
                "location": "verdant_south",
                "tier": "yew",
                "recommended_wait": ["xp_drop=Hunter", "inv_delta"],
            }
        return {
            "status": "harvest",
            "kind": "patch",
            "slot": "herb",
            "crop": "Ranarr",
            "seed": seed,
            "recommended_wait": ["xp_drop=Farming", "inv_delta"],
        }

    def shop_state(self) -> dict[str, Any]:
        self.calls.append(("shop_state", None))
        return {
            "source": self.snap.source,
            "open": True,
            "title": "Aubury's Rune Shop",
            "buy_mode": "10",
            "items": [
                {"slot": 0, "item_id": 556, "name": "Air rune", "qty": 5000, "box": [80, 95, 36, 32]},
            ],
        }

    def shop_next(self, *, action: str = "buy", item: str | None = None, qty: int = 1) -> dict[str, Any]:
        self.calls.append(("shop_next", {"action": action, "item": item, "qty": qty}))
        return {
            "status": "buy_item" if action == "buy" else "sell_item",
            "action": action,
            "item_name": item or "Air rune",
            "slot": 0,
            "stock": 5000,
            "qty": qty,
            "buy_option": "Buy 50" if qty >= 50 else "Buy 10",
            "click_box": [80, 95, 36, 32],
            "recommended_wait": ["inv_delta"],
        }

    def clue_state(self) -> dict[str, Any]:
        self.calls.append(("clue_state", None))
        return {
            "source": self.snap.source,
            "open": True,
            "kind": "puzzle_box",
            "text_lines": [],
            "map_widget_id": None,
            "puzzle": {"tiles": list(range(24)) + [-1], "empty_index": 24, "tile_boxes": [[100, 100, 32, 32]] * 25},
        }

    def clue_next(self) -> dict[str, Any]:
        self.calls.append(("clue_next", None))
        return {
            "status": "click_puzzle_tile",
            "kind": "puzzle_box",
            "move_tile_index": 23,
            "moves_remaining": 1,
            "click_box": [100, 100, 32, 32],
            "recommended_wait": ["tick=+1"],
        }

    def makex_state(self) -> dict[str, Any]:
        self.calls.append(("makex_state", None))
        return {
            "open": True,
            "title": "What would you like to make?",
            "items": [
                {"index": 0, "key": "1", "item_id": 50, "name": "Shortbow (u)", "box": [110, 390, 64, 64]},
                {"index": 1, "key": "2", "item_id": 48, "name": "Longbow (u)", "box": [190, 390, 64, 64]},
            ],
        }

    def makex_next(self, *, item: str | None = None) -> dict[str, Any]:
        self.calls.append(("makex_next", {"item": item}))
        return {
            "status": "start_makex",
            "key": "Space" if not item else "2",
            "matched_item": item or "Shortbow (u)",
            "click_box": [110, 390, 64, 64],
            "recommended_wait": ["idle_ticks=3", "inv_delta", "dialogue"],
        }

    def spells_state(self) -> dict[str, Any]:
        self.calls.append(("spells_state", None))
        return {
            "spellbook": "standard",
            "magic_level": 60,
            "magic_tab_open": True,
            "magic_tab_box": [725, 168, 33, 36],
            "alch_cooldown_ticks": 0,
            "spells": [
                {"name": "High Level Alchemy", "box": [705, 315, 24, 24]},
                {"name": "Varrock Teleport", "box": [585, 265, 24, 24]},
            ],
        }

    def spell_next(self, *, spell: str, target_item: str | None = None, alch_slot: int = 11) -> dict[str, Any]:
        self.calls.append(("spell_next", {"spell": spell, "target_item": target_item, "alch_slot": alch_slot}))
        return {
            "status": "cast_on_item",
            "spell": "High Level Alchemy" if "alch" in spell.lower() else spell,
            "spell_box": [705, 315, 24, 24],
            "target_slot": alch_slot,
            "target_item_name": target_item or "Yew longbow",
            "target_slot_box": [702, 312, 36, 32],
            "slot_aligned": alch_slot == 11,
            "recommended_wait": ["xp_drop=Magic"],
        }

    def prayer_state(self) -> dict[str, Any]:
        self.calls.append(("prayer_state", None))
        return {
            "prayer_points": 32,
            "max_prayer": 43,
            "quick_prayer_active": False,
            "quick_prayer_orb_box": [540, 88, 26, 26],
            "prayer_tab_open": True,
            "active_prayers": ["Protect from Melee"],
            "prayers": [
                {"name": "Protect from Melee", "active": True, "box": [660, 290, 34, 34]},
                {"name": "Protect from Missiles", "active": False, "box": [622, 290, 34, 34]},
            ],
        }

    def prayer_next(self, *, pray: str | None = None, quick: bool = False, enable: bool = True) -> dict[str, Any]:
        self.calls.append(("prayer_next", {"pray": pray, "quick": quick, "enable": enable}))
        return {
            "status": "toggle_quick_prayer" if quick else "toggle_prayer",
            "prayer": "quick" if quick else (pray or "Protect from Melee"),
            "quick": quick,
            "enable": enable,
            "click_box": [540, 88, 26, 26] if quick else [660, 290, 34, 34],
            "recommended_wait": ["tick=+1"],
        }

    def loot_next(
        self,
        *,
        min_value_gp: int = 500,
        always_loot: list[str] | None = None,
        max_distance: int = 12,
        live_prices: bool = False,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "loot_next",
                {
                    "min_value_gp": min_value_gp,
                    "always_loot": always_loot,
                    "max_distance": max_distance,
                    "live_prices": live_prices,
                },
            )
        )
        return {
            "status": "loot",
            "item": {"id": 11849, "name": "Mark of grace", "qty": 1, "tile": [3223, 3217, 0]},
            "est_value_gp": 12_000,
            "always_priority": True,
            "click_point": [290, 210],
            "distance": 1,
            "recommended_wait": ["inv_delta"],
        }

    def combat_next(
        self,
        *,
        target: str | None = None,
        eat_hp: int | None = None,
        eat_pct: float = 0.55,
        pray_below: int = 15,
        protect: str | None = None,
        spec_at: int | None = None,
        max_distance: int = 12,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "combat_next",
                {
                    "target": target,
                    "eat_hp": eat_hp,
                    "eat_pct": eat_pct,
                    "pray_below": pray_below,
                    "protect": protect,
                    "spec_at": spec_at,
                    "max_distance": max_distance,
                },
            )
        )
        return {
            "status": "attack",
            "target": target or "Goblin",
            "npc": {"id": 3028, "name": target or "Goblin", "tile": [3224, 3219, 0]},
            "aim_points": [[260, 175], [264, 170]],
            "distance": 2,
            "recommended_wait": ["combat", "tick=+2"],
        }

    def equipment_state(self) -> dict[str, Any]:
        self.calls.append(("equipment_state", None))
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": self.snap.source,
            "tick": self.snap.tick,
            "logged_in": True,
            "equipment_tab_open": True,
            "equipment_tab_box": [658, 168, 33, 36],
            "equipment": [
                {
                    "slot": 2,
                    "slot_name": "amulet",
                    "id": 11978,
                    "name": "Amulet of glory(6)",
                    "qty": 1,
                    "actions": ["Remove", "Edgeville", "Karamja", "Draynor Village", "Al Kharid"],
                    "slot_box": [642, 248, 36, 36],
                },
                {
                    "slot": 3,
                    "slot_name": "weapon",
                    "id": 1381,
                    "name": "Staff of air",
                    "qty": 1,
                    "actions": ["Remove"],
                    "slot_box": [586, 287, 36, 36],
                },
            ],
        }

    def teleport_next(
        self,
        dest: str | tuple[int, int, int],
        *,
        unlocked_networks: list[str] | None = None,
        allow_home_tele: bool = True,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "teleport_next",
                {"dest": dest, "unlocked_networks": unlocked_networks, "allow_home_tele": allow_home_tele},
            )
        )
        return {
            "status": "teleport",
            "dest": dest,
            "dest_label": str(dest),
            "total_s": 5.4,
            "walk_only_s": 42.0,
            "time_saved_s": 36.6,
            "query_ms": 0.4,
            "steps": [{"label": "Rub worn Amulet of glory(6) -> Draynor Village", "seconds": 3.0}],
            "next_action": {
                "kind": "jewellery_teleport",
                "item_name": "Amulet of glory(6)",
                "item_source": "equipment",
                "slot": 2,
                "slot_box": [642, 248, 36, 36],
                "option": "Draynor Village",
            },
            "missing_high_roi_unlocks": [
                {"name": "Teleport to house (W330)", "time_saved_s": 18.0, "reason": "1-slot Nexus + Jewellery Box"}
            ],
        }

    def ge_reprice(
        self,
        *,
        offline: bool = False,
        bump_pct: int = 5,
    ) -> dict[str, Any]:
        self.calls.append(("ge_reprice", {"offline": offline, "bump_pct": bump_pct}))
        return {
            "status": "reprice",
            "offline": offline,
            "bump_pct": bump_pct,
            "stale_offers": [
                {
                    "slot": 0,
                    "state": "BUYING",
                    "item_id": 385,
                    "item_name": "Shark",
                    "current_price": 700,
                    "suggested_price": 798,
                    "delta_gp": 98,
                    "reason": "Below Wiki insta-buy (760 gp)",
                    "abort_box": [32, 85, 110, 108],
                }
            ],
        }

    def run_alpha_scan(
        self,
        *,
        budget_gp: int = 15_000_000,
        category: str = "all",
        offline: bool = False,
        limit: int = 10,
    ) -> dict[str, Any]:
        self.calls.append(
            ("run_alpha_scan", {"budget_gp": budget_gp, "category": category, "offline": offline, "limit": limit})
        )
        return {
            "schema": "osrs-terminal.alpha.v1",
            "offline": offline,
            "budget_gp": budget_gp,
            "category": category,
            "flips": [
                {
                    "name": "Abyssal whip",
                    "profit_per_unit_gp": 14_600,
                    "roi_pct": 0.98,
                    "est_gp_per_hr": 1_022_000,
                    "capital_needed_gp": 10_465_000,
                    "volume_1h": 320,
                    "buy_limit_4h": 70,
                    "liquidity_ok": True,
                    "notes": "Post-2% GE tax",
                }
            ][:limit],
            "high_alch": [
                {
                    "name": "Rune platebody",
                    "profit_per_unit_gp": 850,
                    "roi_pct": 2.2,
                    "est_gp_per_hr": 1_020_000,
                    "capital_needed_gp": 2_700_000,
                    "volume_1h": 500,
                    "buy_limit_4h": 70,
                    "liquidity_ok": True,
                    "notes": "78k Magic XP/hr",
                }
            ][:limit],
            "decanting": [
                {
                    "name": "Stamina potion(3)->(4)",
                    "profit_per_unit_gp": 420,
                    "roi_pct": 6.2,
                    "est_gp_per_hr": 1_680_000,
                    "capital_needed_gp": 6_800_000,
                    "volume_1h": 450,
                    "buy_limit_4h": 2000,
                    "liquidity_ok": True,
                    "notes": "Bob Barter instant decant",
                }
            ][:limit],
            "sets": [
                {
                    "name": "Dharok's armour set (pack)",
                    "profit_per_unit_gp": 28_000,
                    "roi_pct": 1.1,
                    "est_gp_per_hr": 1_120_000,
                    "capital_needed_gp": 2_500_000,
                    "volume_1h": 40,
                    "buy_limit_4h": 8,
                    "liquidity_ok": True,
                    "notes": "Instant GE clerk set pack",
                }
            ][:limit],
            "processing_and_clues": {
                "processing": [
                    {
                        "name": "Clean grimy ranarr weed",
                        "profit_per_unit_gp": 140,
                        "roi_pct": 2.1,
                        "est_gp_per_hr": 700_000,
                        "volume_1h": 1500,
                        "liquidity_ok": True,
                        "notes": "Fast herb cleaning",
                    }
                ],
                "clues": [
                    {
                        "name": "Eclectic impling -> Medium clue",
                        "profit_per_unit_gp": 125_000,
                        "roi_pct": 18.5,
                        "est_gp_per_hr": 2_500_000,
                        "volume_1h": 800,
                        "liquidity_ok": True,
                        "notes": "Server-side RNG; EV/hr edge",
                    }
                ],
            },
            "top_summary": [{"category": "decanting", "name": "Stamina potion(3)->(4)", "est_gp_per_hr": 1_680_000}],
        }

    def close(self) -> None:
        self.closed = True


class TestTui(unittest.TestCase):
    def test_render_frame_contains_map_symbols_and_v02_panels(self) -> None:
        backend = FakeLiveBackend()
        frame = tui.render_frame(
            backend,
            radius_x=6,
            radius_y=4,
            color=False,
            route_tiles=[(3223, 3218), (3224, 3218)],
        )
        self.assertIn("OSRS Terminal | src=live-trace (LIVE)", frame)
        self.assertIn("tick=4210", frame)
        self.assertIn("stale=180ms", frame)
        self.assertIn("pos=(3222,3218,P0) [Lumbridge Courtyard]", frame)
        self.assertIn("@", frame)
        self.assertIn("G", frame)
        self.assertIn("*", frame)
        self.assertIn("o", frame)
        self.assertIn("#", frame)
        self.assertIn("~", frame)
        self.assertIn("|", frame)
        # v0.2 HUD banners/badges/receipts/chat
        self.assertIn("[INPUT] Enter amount:: 500", frame)
        self.assertIn("[COMBAT] attackers=Goblin | hits=[2]", frame)
        self.assertIn("[RANDOM EVENT] Frog @(3223,3218) [Dismiss]", frame)
        self.assertIn("Last: Talk-to Hans t=4209", frame)
        self.assertIn("XP: +35 Mining (total 12,450)", frame)
        self.assertIn("Varbit: varbit #62 0->1 t=4210", frame)
        self.assertIn("Chat:", frame)
        self.assertIn("I can't reach that!", frame)
        # Core panels
        self.assertIn("[Player]", frame)
        self.assertIn("48/50", frame)
        self.assertIn("Run 87%", frame)
        self.assertIn("[Menu]", frame)
        self.assertIn("Attack Goblin", frame)
        self.assertIn("[Dialogue]", frame)
        self.assertIn("Hans:", frame)
        self.assertIn("[Nearby NPCs]", frame)
        self.assertIn("[Nearby Objects]", frame)
        self.assertIn("Events:", frame)
        self.assertIn("GE offer updated", frame)

    def test_render_frame_ansi_color_codes(self) -> None:
        backend = FakeLiveBackend()
        colored = tui.render_frame(backend, radius_x=5, radius_y=3, color=True)
        plain = tui.render_frame(backend, radius_x=5, radius_y=3, color=False)
        self.assertIn("\033[", colored)
        self.assertNotIn("\033[", plain)

    def test_live_backend_rich_formatter_shapes_and_obstacles(self) -> None:
        backend = FakeLiveBackend()
        backend.snap.player["interacting"] = {"kind": "npc", "id": 3010, "name": "Guard"}
        frame = tui.render_frame(backend, radius_x=4, radius_y=2, color=False)
        self.assertIn("Target: Guard", frame)
        self.assertNotIn("{'kind'", frame)

        route_str = tui.format_route(
            {
                "ok": True,
                "method": "waypoints",
                "start": [3222, 3218, 0],
                "dest": [3213, 3424, 0],
                "dest_label": "Varrock",
                "distance_tiles": 206,
                "estimated_ticks": 103,
                "estimated_seconds": 61.8,
                "waypoints": [[3222, 3218, 0], [3213, 3424, 0]],
                "obstacles": [
                    {"kind": "door", "action": "Open", "id": 23972, "name": "Door", "tile": [3107, 3162, 0]},
                    {"kind": "stairs", "action": "Climb-up", "id": 16671, "name": "Staircase", "tile": [3205, 3209, 0]},
                ],
                "steps": ["Head N 206t -> (3213, 3424, P0) [Varrock]"],
            }
        )
        self.assertIn("Route -> Varrock: OK (206 tiles, 103t / ~61.8s via waypoints)", route_str)
        self.assertNotIn("['Head", route_str)
        self.assertIn("obstacles (2):", route_str)
        self.assertIn("[door] Open Door (id=23972) @(3107, 3162, P0)", route_str)
        self.assertIn("[stairs] Climb-up Staircase (id=16671) @(3205, 3209, P0)", route_str)
        self.assertIn("1. Head N 206t", route_str)

        poi_str = tui.format_pois([{"name": "Bank booth", "category": "bank", "x": 3208, "y": 3220, "plane": 2, "dist": 14, "area_label": "Lumbridge Castle"}])
        self.assertIn("[bank]", poi_str)
        self.assertIn("Lumbridge Castle", poi_str)

        tile_str = tui.format_tile(
            {
                "x": 3224,
                "y": 3218,
                "plane": 0,
                "area_label": "Lumbridge",
                "walkable": False,
                "collision_flags_hex": "0x00000100",
                "collision_flag_names": ["LOC"],
                "safespot": {"east": True, "west": False},
                "nearby_pois": [{"name": "Bank booth", "category": "bank", "x": 3226, "y": 3218, "plane": 0, "dist": 2}],
                "nearest_bank": {"name": "Bank booth", "x": 3226, "y": 3218, "plane": 0, "dist": 2, "area_label": "Lumbridge"},
            }
        )
        self.assertIn("0x00000100", tile_str)
        self.assertIn("LOC", tile_str)
        self.assertIn("safespot: east", tile_str)
        self.assertIn("nearest_bank: Bank booth", tile_str)

        search_str = tui.format_search_results([{"kind": "item", "id": 4151, "title": "Abyssal whip", "subtitle": "Item #4151", "snippet": "High alch: 72000 gp"}])
        self.assertIn("Item #4151", search_str)
        self.assertIn("High alch: 72000 gp", search_str)

        ge_str = tui.format_ge_price(
            {
                "ok": True,
                "item_id": 385,
                "name": "Shark",
                "high": 820,
                "low": 795,
                "ge_tax": 16,
                "net_margin_gp": 9,
                "high_alch": 60,
                "source": "offline_mock",
                "warning": "Offline estimate",
                "note": "Cached",
            }
        )
        self.assertIn("Shark (#385)", ge_str)
        self.assertIn("ge_tax:", ge_str)
        self.assertIn("net_margin:", ge_str)
        self.assertIn("high_alch:", ge_str)
        self.assertIn("warning: Offline estimate", ge_str)
        self.assertIn("note: Cached", ge_str)

        health_str = tui.format_health(
            {
                "ok": True,
                "source": "live-trace",
                "rpc": {"configured": False},
                "live_trace": {"available": True, "path": "/tmp/trace.jsonl"},
                "wikisync": {"available": True, "port": 37767},
                "atlas": {"available": True, "regions_decoded": 120},
            }
        )
        self.assertNotIn("{", health_str)
        self.assertIn("wikisync: available=True, port=37767", health_str)
        self.assertIn("atlas: available=True, regions_decoded=120", health_str)

    def test_v021_entity_geometry_tags_and_replay_formatters(self) -> None:
        ent_str = tui.format_entities(
            {
                "npcs": [
                    {
                        "id": 11432,
                        "name": "Archmage Sedridor",
                        "combat_level": 0,
                        "x": 3105,
                        "y": 9571,
                        "distance": 4,
                        "hull_points": [[210, 140], [212, 130], [206, 144], [216, 144]],
                        "is_moving": True,
                        "in_viewport": True,
                    },
                    {
                        "id": 3028,
                        "name": "Goblin",
                        "combat_level": 2,
                        "x": 3120,
                        "y": 9571,
                        "distance": 15,
                        "hull_points": [],
                        "is_moving": False,
                        "in_viewport": False,
                    },
                ],
                "objects": [
                    {
                        "id": 23972,
                        "name": "Door",
                        "x": 3107,
                        "y": 9570,
                        "actions": ["Open"],
                        "distance": 2,
                        "hull_points": [[300, 200], [305, 195]],
                        "in_viewport": True,
                    }
                ],
                "ground_items": [],
            }
        )
        self.assertIn("Archmage Sedridor (id=11432) @(3105,9571) dist=4t pts=4 [MOVING]", ent_str)
        self.assertIn("Goblin lvl 2 (id=3028) @(3120,9571) dist=15t [OFFSCREEN]", ent_str)
        self.assertIn("Door [Open] (id=23972) @(3107,9570) dist=2t pts=2", ent_str)

        sc_str = tui.format_scorecard(
            {
                "elapsed_s": 5.0,
                "samples": 10,
                "ticks_observed": 8,
                "npc_encounter": {
                    "target_name": "Archmage Sedridor",
                    "reached_dialogue": True,
                    "room_to_dialogue_s": 3.6,
                    "cancel_count": 1,
                    "walk_instead_of_talk_count": 2,
                },
                "anomalies": [],
            }
        )
        self.assertIn("npc_encounter (Archmage Sedridor): reached_dialogue=True | room_to_dialogue_s=3.6s | cancel_count=1 | walk_instead_of_talk_count=2", sc_str)

        rep_str = tui.format_npc_replay(
            FakeLiveBackend().replay_npc_targeting("/tmp/x.jsonl", "Archmage Sedridor")
        )
        self.assertIn("NPC Replay (Archmage Sedridor): entered_room=True | reached_dialogue=True | room_to_dialogue_s=4.2s", rep_str)
        self.assertIn("failure_causes: cancelled_menu=1, ground_menu_walk_only=1", rep_str)
        self.assertIn("verified_selection: Talk-to Archmage Sedridor (tick=4210)", rep_str)
        self.assertIn("failed_attempts (2):", rep_str)

    def test_v022_formatters_projections_next_hop_player_scorecard(self) -> None:
        backend = FakeLiveBackend()
        p_str = tui.format_player_state(backend.player_state())
        self.assertIn("[RUN dest_rem=6 IDLE(3t)]", p_str)

        p_anim = tui.format_player_state({"source": "rpc", "tick": 10, "player": {"x": 3222, "y": 3218, "plane": 0, "animation": 624, "is_idle": False}})
        self.assertIn("[ANIM=624]", p_anim)

        sc_str = tui.format_scorecard(backend.run_scorecard(duration_s=5.0))
        self.assertIn("moving_ratio: 0.667", sc_str)
        self.assertIn("inter_hop_gap_max_s: 1.2", sc_str)

        proj_str = tui.format_projections(backend.project_tiles([(3222, 3218), (3290, 3290, 0)]))
        self.assertIn("Projections (2, exact=True", proj_str)
        self.assertIn("minimap=[640, 90]", proj_str)
        self.assertIn("[OUT_OF_SCENE]", proj_str)

        nh_str = tui.format_next_hop(backend.next_hop("varrock", lead_tiles=5))
        self.assertIn("Next Hop -> varrock: queue_next_hop", nh_str)
        self.assertIn("waypoint: (3222, 3230, P0)", nh_str)
        self.assertIn("minimap=[642, 72]", nh_str)
        self.assertIn("dest_remaining<=5", nh_str)

        nh_obs = tui.format_next_hop(
            {
                "status": "obstacle",
                "dest_label": "Wizards' Tower",
                "obstacle": {"action": "Open", "name": "Door", "id": 23972, "tile": [3107, 3162, 0]},
            }
        )
        self.assertIn("obstacle: Open Door @(3107, 3162, P0)", nh_obs)

    def test_v023_dialogue_state_and_dialogue_next_formatters(self) -> None:
        backend = FakeLiveBackend()
        dlg_str = tui.format_dialogue_state(backend.dialogue_state())
        self.assertIn("Dialogue: OPEN [OPTIONS] (group=219, hash=a1b2c3d4)", dlg_str)
        self.assertIn("[1] Yes please box=[120, 380, 200, 18]", dlg_str)
        self.assertIn("[2] No thanks", dlg_str)

        dn_choose = tui.format_dialogue_next(backend.dialogue_next(choices=["Yes"], preset="rune_mysteries"))
        self.assertIn("Dialogue Next: choose | action=press_key key=1", dn_choose)
        self.assertIn("matched_option: Yes please", dn_choose)
        self.assertIn("recommended_wait: dialogue_advance", dn_choose)
        self.assertIn("expected_continues=3", dn_choose)

        dn_adv = tui.format_dialogue_next(backend.dialogue_next())
        self.assertIn("Dialogue Next: advance | action=press_space key=space", dn_adv)

        dn_wait = tui.format_dialogue_next(
            {"status": "wait", "action": "wait_tick", "key": None, "click_box": None, "dialogue": {"kind": "please_wait", "text": "Please wait..."}}
        )
        self.assertIn("Dialogue Next: wait | action=wait_tick", dn_wait)
        self.assertIn("[PLEASE_WAIT]", dn_wait)

    def test_v030_inventory_inv_next_object_next_formatters(self) -> None:
        backend = FakeLiveBackend()
        inv_str = tui.format_inventory_state(backend.inventory_state())
        self.assertIn("Inventory (2/28, free=26, tab=3, source=live-trace):", inv_str)
        self.assertIn("[0] Shark x4 [Eat, Drop] box=[560, 210, 36, 32]", inv_str)

        in_str = tui.format_inv_next(backend.inv_next(op="drop_all", keep=["Coins"]))
        self.assertIn("Inv Next (drop_all): ready", in_str)
        self.assertIn("action: Drop [shift-click]", in_str)
        self.assertIn("batch_slots (1): [0]", in_str)

        obj_str = tui.format_object_next(backend.object_next(name="Oak", action="Chop down"))
        self.assertIn("Object Next: interact", obj_str)
        self.assertIn("object: Oak (id=10820) @(3224, 3220, P0) dist=2t", obj_str)
        self.assertIn("aim_points (2): first=[280, 190]", obj_str)
        self.assertIn("recommended_wait: xp_drop, idle_ticks=2, inv_full, combat", obj_str)

        alpha_str = tui.format_alpha_scan(backend.run_alpha_scan(budget_gp=15_000_000, offline=True, limit=5))
        self.assertIn("OSRS Alpha Scan (budget=15,000,000 gp, mode=offline):", alpha_str)
        self.assertIn("Top Highlights:", alpha_str)
        self.assertIn("GE Flips (1):", alpha_str)
        self.assertIn("Decanting Arbitrage (1):", alpha_str)
        self.assertIn("Set Packing (1):", alpha_str)
        self.assertIn("High Alch (1):", alpha_str)
        self.assertIn("Processing Spreads (1):", alpha_str)
        self.assertIn("Clue & Impling EV (1):", alpha_str)
        self.assertIn("Abyssal whip", alpha_str)
        self.assertIn("Stamina potion(3)->(4)", alpha_str)

    def test_v031_ge_bank_makex_formatters(self) -> None:
        backend = FakeLiveBackend()
        ge_s = tui.format_ge_state(backend.ge_state())
        self.assertIn("Grand Exchange (OPEN, mode=overview, coins=15,000,000 gp):", ge_s)
        self.assertIn("[0] BUYING     Shark 45/100 @ 750 gp", ge_s)

        ge_n = tui.format_ge_next(backend.ge_next(action="buy", item="Shark", qty=100, price=760))
        self.assertIn("GE Next (buy): open_slot", ge_n)
        self.assertIn("click_box: [170, 150, 40, 40]", ge_n)

        bk_s = tui.format_bank_state(backend.bank_state(name="shark"))
        self.assertIn("Bank: OPEN (mode=all, noted=False) | visible_items=1", bk_s)
        self.assertIn("Shark x250", bk_s)

        bk_n = tui.format_bank_next(backend.bank_next(action="withdraw", item="Shark", qty="10", noted=True))
        self.assertIn("Bank Next (withdraw): withdraw_item", bk_n)
        self.assertIn("noted: True", bk_n)

        mx_s = tui.format_makex_state(backend.makex_state())
        self.assertIn("Make-X: OPEN (What would you like to make?) | items=2", mx_s)
        self.assertIn("[1] Shortbow (u)", mx_s)

        mx_n = tui.format_makex_next(backend.makex_next(item="Longbow"))
        self.assertIn("Make-X Next: start_makex key=2", mx_n)
        self.assertIn("matched_item: Longbow", mx_n)

    def test_v032_varbit_diffs_transcript_and_entity_cache_formatters(self) -> None:
        backend = FakeLiveBackend()
        ent_s = tui.format_entities(backend.entities(radius=12))
        self.assertIn("Entities (cache_hit=True, build_us=420):", ent_s)

        vbd_s = tui.format_varbit_diffs(backend.varbit_diffs(since_tick=0, limit=10))
        self.assertIn("Varbit Diffs (1, tick=4210, source=live-trace):", vbd_s)
        self.assertIn("[t4210] varbit=62 (varp=107): 0 -> 1", vbd_s)

        tr_s = tui.format_transcript_summary(backend.record_transcript(duration_s=3.0, out_log="/tmp/t.log"))
        self.assertIn("Transcript (3.0s): ticks=5 (changed=2, unchanged=3)", tr_s)
        self.assertIn("est=138.3 KB/hr", tr_s)
        self.assertIn("VARBIT 62: 0->1", tr_s)

    def test_v033_spells_prayer_loot_combat_formatters(self) -> None:
        backend = FakeLiveBackend()
        sp_s = tui.format_spells_state(backend.spells_state())
        self.assertIn("Spells (book=standard, magic=60, tab_open=True, alch_cd=0t, visible=2):", sp_s)
        self.assertIn("High Level Alchemy", sp_s)

        sp_n = tui.format_spell_next(backend.spell_next(spell="high_alch", target_item="Yew longbow", alch_slot=11))
        self.assertIn("Spell Next (High Level Alchemy): cast_on_item", sp_n)
        self.assertIn("slot_aligned: True", sp_n)

        pr_s = tui.format_prayer_state(backend.prayer_state())
        self.assertIn("Prayer (32/43, quick=False, tab_open=True, active=1):", pr_s)
        self.assertIn("Protect from Melee [ON]", pr_s)

        pr_n = tui.format_prayer_next(backend.prayer_next(quick=True, enable=True))
        self.assertIn("Prayer Next (quick): toggle_quick_prayer", pr_n)

        lt_n = tui.format_loot_next(backend.loot_next(min_value_gp=500))
        self.assertIn("Loot Next: loot", lt_n)
        self.assertIn("Mark of grace x1 @(3223, 3217, P0) [ALWAYS]", lt_n)
        self.assertIn("est_value_gp: 12,000 gp", lt_n)

        cb_n = tui.format_combat_next(backend.combat_next(target="Goblin", protect="melee"))
        self.assertIn("Combat Next: attack", cb_n)
        self.assertIn("npc: Goblin @(3224, 3219, P0)", cb_n)

    def test_v034_equipment_teleport_ge_reprice_formatters(self) -> None:
        backend = FakeLiveBackend()
        eq_s = tui.format_equipment_state(backend.equipment_state())
        self.assertIn("Equipment (2 worn, tab_open=True, source=live-trace):", eq_s)
        self.assertIn("[amulet] Amulet of glory(6)", eq_s)
        self.assertIn("Draynor Village", eq_s)

        tp_s = tui.format_teleport_next(backend.teleport_next("draynor", unlocked_networks=["fairy_rings"], allow_home_tele=False))
        self.assertIn("Teleport Next -> draynor: teleport (total=5.4s, walk=42.0s, saved=36.6s, query=0.4ms)", tp_s)
        self.assertIn("Amulet of glory(6) [equipment] opt=Draynor Village", tp_s)
        self.assertIn("Teleport to house (W330)", tp_s)

        gr_s = tui.format_ge_reprice(backend.ge_reprice(offline=True, bump_pct=5))
        self.assertIn("GE Reprice: reprice (bump=5%, offline) | flagged=1", gr_s)
        self.assertIn("[0] BUYING Shark: 700 -> 798 gp (delta=+98 gp)", gr_s)
        self.assertIn("abort_box=[32, 85, 110, 108]", gr_s)

    def test_v035_ge_draft_batch_parser_and_formatter(self) -> None:
        self.assertEqual(tui.parse_ge_batch_item("Shark:50"), {"item": "Shark", "qty": 50, "price": None, "action": "buy"})
        self.assertEqual(tui.parse_ge_batch_item("Shark:50:800"), {"item": "Shark", "qty": 50, "price": 800, "action": "buy"})
        self.assertEqual(tui.parse_ge_batch_item("sell:Oak logs:200:45"), {"item": "Oak logs", "qty": 200, "price": 45, "action": "sell"})
        with self.assertRaises(ValueError):
            tui.parse_ge_batch_item("Shark")
        with self.assertRaises(ValueError):
            tui.parse_ge_batch_item("Shark:0")

        ge_draft_s = tui.format_ge_state(
            {
                "open": True,
                "mode": "offer_setup",
                "inventory_coins": 500_000,
                "collect_to_bank_box": [410, 62, 48, 22],
                "collect_to_inv_box": [356, 62, 48, 22],
                "slots": [],
                "setup": {
                    "active": True,
                    "offer_type": "buy",
                    "selected_item_id": 385,
                    "selected_item_name": "Shark",
                    "offer_qty": 100,
                    "offer_price": 800,
                    "guide_price": 760,
                    "total_cost": 80_000,
                    "confirm_box": [184, 268, 152, 40],
                    "controls": [{"label": "Confirm"}],
                },
            }
        )
        self.assertIn("collect_to_bank_box: [410, 62, 48, 22]", ge_draft_s)
        self.assertIn("draft: buy Shark x100 @ 800 gp (guide=760) = 80,000 gp", ge_draft_s)

        gb_s = tui.format_ge_batch(FakeLiveBackend().ge_batch([{"item": "Shark", "qty": 50, "price": 800, "action": "buy"}]))
        self.assertIn("GE Batch: place_next (total=1, ready=0, in_flight=1, remaining=1, empty_slots=7)", gb_s)
        self.assertIn("verified_draft: True", gb_s)
        self.assertIn("draft: Shark x50 @ 800 gp = 40,000 gp", gb_s)

    def test_v036_poh_bank_batch_modals_use_on_batch_and_banners(self) -> None:
        self.assertEqual(tui.parse_bank_batch_item("Shark:14"), {"item": "Shark", "qty": 14, "noted": False})
        self.assertEqual(tui.parse_bank_batch_item("Dragon bones:all:noted"), {"item": "Dragon bones", "qty": "all", "noted": True})
        with self.assertRaises(ValueError):
            tui.parse_bank_batch_item("Shark")
        with self.assertRaises(ValueError):
            tui.parse_bank_batch_item("Shark:0")

        backend = FakeLiveBackend()
        poh_s = tui.format_poh_state(backend.poh_state())
        self.assertIn("PoH (house_board, source=live-trace):", poh_s)
        self.assertIn("Workless [gilded_altar, nexus, jewellery_box, pool]", poh_s)

        poh_n = tui.format_poh_next(backend.poh_next(target="Varrock"))
        self.assertIn("PoH Next: select_nexus", poh_n)
        self.assertIn("key: c", poh_n)

        bb_s = tui.format_bank_batch(backend.bank_batch([{"item": "Shark", "qty": 14, "noted": False}]))
        self.assertIn("Bank Batch: withdraw_next (done=0, remaining=1, total=1)", bb_s)
        self.assertIn("already_set_x: True", bb_s)

        mod_s = tui.format_ui_modals(backend.ui_modals_state(world=330))
        self.assertIn("UI Modals: cutscene=False | quest_scroll=True | welcome=False | world_switcher=True", mod_s)
        self.assertIn("W330 [P2P] players=1400 — House Party", mod_s)

        mod_n = tui.format_ui_modal_next(backend.ui_modal_next(target_world=330))
        self.assertIn("Modal Next: select_world", mod_n)
        self.assertIn("world: 330", mod_n)

        uob_s = tui.format_inv_next(backend.inv_next(op="use_on_batch", item="Guam leaf", target_item="Vial of water"))
        self.assertIn("batch_pairs (2): [0->14, 1->15]", uob_s)

        backend.snap.ui_modals = {
            "in_cutscene": True,
            "quest_scroll_open": True,
            "welcome_open": True,
            "poh_mode": "portal_nexus",
        }
        frame = tui.render_frame(backend, radius_x=4, radius_y=2, color=False)
        self.assertIn("[CUTSCENE]", frame)
        self.assertIn("[QUEST SCROLL]", frame)
        self.assertIn("[WELCOME]", frame)
        self.assertIn("[POH:portal_nexus]", frame)

    def test_v037_travel_ui_formatters_dataclass_and_banner(self) -> None:
        backend = FakeLiveBackend()
        tu_s = tui.format_travel_ui(backend.travel_ui())
        self.assertIn("Travel UI (active=fairy_ring, source=live-trace):", tu_s)
        self.assertIn("fairy_ring: OPEN code=AIR [L=A(raw=0), M=I(raw=0), R=R(raw=2)]", tu_s)
        self.assertIn("[DKR] Edgeville [FAV] box=[560, 240, 150, 18]", tu_s)

        st_s = tui.format_travel_ui(
            {
                "active_ui": "spirit_tree",
                "source": "rpc",
                "spirit_tree": {
                    "open": True,
                    "title": "Spirit Tree",
                    "options": [{"hotkey": "1", "label": "Tree Gnome Village", "enabled": True, "box": [120, 150, 200, 18]}],
                },
                "glider": {
                    "open": True,
                    "destinations": [{"name": "Ta Quir Priw", "location": "Grand Tree", "code": "Gnome", "box": [220, 110, 40, 40]}],
                },
                "charter": {
                    "open": True,
                    "destinations": [{"name": "Brimhaven", "fare_gp": 1600, "enabled": True, "box": [150, 220, 90, 20]}],
                },
            }
        )
        self.assertIn("spirit_tree: OPEN (Spirit Tree)", st_s)
        self.assertIn("[1] Tree Gnome Village", st_s)
        self.assertIn("Ta Quir Priw (Grand Tree) [Gnome]", st_s)
        self.assertIn("Brimhaven — 1,600 gp", st_s)

        @dataclasses.dataclass
        class _DummyTravelState:
            active_ui: str = "glider"
            source: str = "rpc"

            def to_dict(self) -> dict[str, Any]:
                return {"active_ui": self.active_ui, "source": self.source, "glider": {"open": True, "destinations": []}}

        self.assertIn("Travel UI (active=glider, source=rpc):", tui.format_travel_ui(_DummyTravelState()))

        tun_s = tui.format_travel_ui_next(backend.travel_ui_next("DKR"))
        self.assertIn("Travel UI Next (fairy_ring): click_travel_log", tun_s)
        self.assertIn("target_code: DKR", tun_s)
        self.assertIn("click_box: [560, 240, 150, 18]", tun_s)

        backend.snap.ui_modals = {"travel_ui": "fairy_ring"}
        frame = tui.render_frame(backend, radius_x=4, radius_y=2, color=False)
        self.assertIn("[TRAVEL:fairy_ring]", frame)

    def test_v039_farming_shop_clue_slayer_anvil_minigame_formatters(self) -> None:
        backend = FakeLiveBackend()
        fm_s = tui.format_farming_state(backend.farming_state())
        self.assertIn("Farming (region=11062, patches=1, birdhouses=1, source=live-trace):", fm_s)
        self.assertIn("[herb] ready (Ranarr) stage=4", fm_s)
        self.assertIn("verdant_south: ready [yew]", fm_s)

        fn_s = tui.format_farm_next(backend.farm_next(birdhouses=True))
        self.assertIn("Farm Next: dismantle_birdhouse", fn_s)
        self.assertIn("location: verdant_south", fn_s)

        sh_s = tui.format_shop_state(backend.shop_state())
        self.assertIn("Shop: OPEN (Aubury's Rune Shop), mode=10 | items=1", sh_s)
        self.assertIn("[0] Air rune x5,000", sh_s)

        sn_s = tui.format_shop_next(backend.shop_next(action="buy", item="Air rune", qty=50))
        self.assertIn("Shop Next (buy): buy_item", sn_s)
        self.assertIn("buy_option: Buy 50", sn_s)

        cl_s = tui.format_clue_state(backend.clue_state())
        self.assertIn("Clue: OPEN (kind=puzzle_box)", cl_s)
        self.assertIn("puzzle: 5x5 empty_index=24 tiles=25", cl_s)

        cn_s = tui.format_clue_next(backend.clue_next())
        self.assertIn("Clue Next (puzzle_box): click_puzzle_tile", cn_s)
        self.assertIn("move_tile_index: 23", cn_s)

        anv_s = tui.format_makex_state(
            {
                "open": True,
                "interface": "anvil",
                "bar_count": 15,
                "qty_mode": "all",
                "items": [{"index": 0, "name": "Mithril platebody", "bars_required": 5, "eligible": True, "box": [80, 90, 40, 40]}],
            }
        )
        self.assertIn("Smithing Anvil: OPEN (bars=15, qty=all) | items=1", anv_s)
        self.assertIn("[0] Mithril platebody (5b)", anv_s)

        mg_s = tui.format_travel_ui(
            {
                "active_ui": "minigame_tab",
                "source": "rpc",
                "minigame_tab": {
                    "open": True,
                    "selected_activity": "Pest Control",
                    "cooldown_s": 0,
                    "dropdown_box": [560, 210, 150, 20],
                    "teleport_box": [590, 420, 100, 24],
                    "activities": [{"name": "Pest Control", "box": [560, 230, 150, 16]}],
                },
            }
        )
        self.assertIn("minigame_tab: OPEN selected=Pest Control, cooldown=0s (1 activities)", mg_s)

        p_slay = tui.format_player_state(
            {
                "source": "rpc",
                "tick": 100,
                "player": {"x": 3222, "y": 3218, "plane": 0, "hp": 50, "max_hp": 50, "prayer": 43, "max_prayer": 43, "run_energy": 100},
                "slayer": {"task_id": 42, "remaining": 87, "master_id": 3, "master_name": "Chaeldar"},
            }
        )
        self.assertIn("slayer: 87 remaining (task#42, master=Chaeldar)", p_slay)

        backend.snap.player["slayer"] = {"task_id": 42, "remaining": 87, "master_id": 3, "master_name": "Chaeldar"}
        frame_slay = tui.render_frame(backend, radius_x=4, radius_y=2, color=False)
        self.assertIn("Slayer: 87 task#42 (Chaeldar)", frame_slay)

    def test_run_watch_renders_and_exits_cleanly(self) -> None:
        backend = FakeLiveBackend()
        buf = io.StringIO()
        rc = tui.run_watch(backend, interval_ms=50, color=False, max_frames=2, stream=buf)
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        self.assertIn("\033[2J\033[H", text)
        self.assertIn("\033[H\033[J", text)
        self.assertIn("Watching every 50ms", text)

    def test_run_repl_commands_including_v02(self) -> None:
        backend = FakeLiveBackend()
        script = iter(
            [
                "health",
                "entities 12 --name gob",
                "player",
                "dialogue",
                "dialogue-next --choose Yes --preset rune_mysteries",
                "menu",
                "varbits 4070 4071",
                "varbit-diffs --since-tick 4200 --limit 10",
                "record --duration 3 --poll-ms 600 --out /tmp/r.log --jsonl /tmp/r.jsonl",
                "project 3222,3218 3225,3218,0",
                "next-hop varrock --lead 4 --hop 10 --arrive 2",
                "wait dialogue tick=+2 --timeout 5",
                "scorecard --duration 2 --poll-ms 250",
                "inventory",
                "equipment",
                "inv-next drop_all --keep Coins",
                "object-next Oak --action Chop --max-dist 12 --allow-full",
                "inv",
                "ge",
                "ge-next buy --item Shark --qty 50 --price 760 --bump 5 --to-inv",
                "ge-batch --item Shark:50:800 --item sell:Rope:5 --bump 12 --to-inv",
                "ge-reprice --offline --bump 7",
                "bank --name shark",
                "bank-next withdraw --item Shark --qty 10 --noted",
                "bank-batch --item Shark:14 --item 'Dragon bones:all:noted' --no-deposit",
                "poh",
                "poh-next --target Varrock --altar --no-visit-last",
                "travel-ui",
                "travel-ui-next --target DKR",
                "farming",
                "farm-next --birdhouses --seed Yew",
                "shop",
                "shop-next --action buy --item 'Air rune' --qty 50",
                "clue",
                "clue-next",
                "modals --world 330",
                "modal-next --world 330",
                "makex",
                "makex-next --item Longbow",
                "spells",
                "spell-next high_alch --item Yew --alch-slot 11",
                "prayer",
                "prayer-next --quick",
                "loot-next --min-gp 500 --always Clue",
                "combat-next --target Goblin --protect melee --spec-at 50",
                "poi bank",
                "route varrock",
                "teleport-next draynor --unlock fairy_rings,spirit_trees --no-home-tele",
                "search shark --kind item",
                "tile",
                "tile 3222 3218 0",
                "price shark --offline",
                "alpha --offline --category flips --budget 10000000 --limit 5",
                "help",
                "boguscmd",
                "quit",
            ]
        )
        outputs: list[str] = []
        rc = tui.run_repl(
            backend,
            color=False,
            input_fn=lambda _prompt: next(script),
            output_fn=outputs.append,
        )
        self.assertEqual(rc, 0)
        joined = "\n".join(outputs)
        self.assertIn("Status: OK", joined)
        self.assertIn("NPCs (1):", joined)
        self.assertIn("Player (live-trace, tick=4210):", joined)
        self.assertIn("Dialogue: OPEN", joined)
        self.assertIn("Dialogue Next: choose | action=press_key key=1", joined)
        self.assertIn("Menu: OPEN", joined)
        self.assertIn("Varbits (2, source=live-trace):", joined)
        self.assertIn("Varbit Diffs (1, tick=4210, source=live-trace):", joined)
        self.assertIn("Transcript (3.0s): ticks=5", joined)
        self.assertIn("Projections (2, exact=True", joined)
        self.assertIn("Next Hop -> varrock: queue_next_hop", joined)
        self.assertIn("Wait: MATCHED (dialogue)", joined)
        self.assertIn("Scorecard: 2.0s", joined)
        self.assertIn("Inventory (2/28, free=26, tab=3", joined)
        self.assertIn("Equipment (2 worn, tab_open=True", joined)
        self.assertIn("Inv Next (drop_all): ready", joined)
        self.assertIn("Object Next: interact", joined)
        self.assertIn("Inventory (2/28):", joined)
        self.assertIn("Grand Exchange (OPEN, mode=overview, coins=15,000,000 gp):", joined)
        self.assertIn("GE Next (buy): open_slot", joined)
        self.assertIn("GE Batch: place_next (total=2", joined)
        self.assertIn("GE Reprice: reprice (bump=7%, offline) | flagged=1", joined)
        self.assertIn("Bank: OPEN (mode=all, noted=False) | visible_items=1", joined)
        self.assertIn("Bank Next (withdraw): withdraw_item", joined)
        self.assertIn("Bank Batch: withdraw_next (done=0, remaining=2, total=2)", joined)
        self.assertIn("PoH (house_board, source=live-trace):", joined)
        self.assertIn("PoH Next: select_nexus", joined)
        self.assertIn("Travel UI (active=fairy_ring, source=live-trace):", joined)
        self.assertIn("Travel UI Next (fairy_ring): click_travel_log", joined)
        self.assertIn("Farming (region=11062, patches=1, birdhouses=1", joined)
        self.assertIn("Farm Next: dismantle_birdhouse", joined)
        self.assertIn("Shop: OPEN (Aubury's Rune Shop)", joined)
        self.assertIn("Shop Next (buy): buy_item", joined)
        self.assertIn("Clue: OPEN (kind=puzzle_box)", joined)
        self.assertIn("Clue Next (puzzle_box): click_puzzle_tile", joined)
        self.assertIn("UI Modals: cutscene=False | quest_scroll=True", joined)
        self.assertIn("Modal Next: select_world", joined)
        self.assertIn("Make-X: OPEN (What would you like to make?) | items=2", joined)
        self.assertIn("Make-X Next: start_makex key=2", joined)
        self.assertIn("Spells (book=standard, magic=60", joined)
        self.assertIn("Spell Next (High Level Alchemy): cast_on_item", joined)
        self.assertIn("Prayer (32/43", joined)
        self.assertIn("Prayer Next (quick): toggle_quick_prayer", joined)
        self.assertIn("Loot Next: loot", joined)
        self.assertIn("Combat Next: attack", joined)
        self.assertIn("Lumbridge Castle Bank", joined)
        self.assertIn("Route -> varrock: OK", joined)
        self.assertIn("Teleport Next -> draynor: teleport", joined)
        self.assertIn("obstacles (1):", joined)
        self.assertIn("Atlas Results (1):", joined)
        self.assertIn("Tile (3222, 3218, P0):", joined)
        self.assertIn("GE Price: Shark (#385) (source=offline-cache)", joined)
        self.assertIn("OSRS Alpha Scan (budget=10,000,000 gp, mode=offline):", joined)
        self.assertIn("Unknown command: 'boguscmd'", joined)


class TestRpcServer(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = FakeLiveBackend()
        self.server = rpc_server.create_rpc_server(self.backend, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _http(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        url = f"http://127.0.0.1:{self.port}{path}"
        req = Request(url, data=body, method=method, headers=headers or {})
        try:
            with urlopen(req, timeout=3) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def _rpc(self, method: str, params: dict[str, Any] | None = None, *, req_id: int = 1, origin: str | None = None) -> tuple[int, dict[str, Any]]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        headers = {"Content-Type": "application/json"}
        if origin is not None:
            headers["Origin"] = origin
        return self._http("POST", "/rpc", body=json.dumps(payload).encode("utf-8"), headers=headers)

    def test_refuses_non_loopback_bind(self) -> None:
        with self.assertRaises(ValueError):
            rpc_server.create_rpc_server(self.backend, host="0.0.0.0", port=0)

    def test_get_health_and_state_with_fields(self) -> None:
        code_h, health = self._http("GET", "/health")
        self.assertEqual(code_h, 200)
        self.assertTrue(health["ok"])

        code_s, state = self._http("GET", "/state")
        self.assertEqual(code_s, 200)
        self.assertEqual(state["area_label"], "Lumbridge Courtyard")

        code_f, filtered = self._http("GET", "/state?compact=false&fields=tick,player")
        self.assertEqual(code_f, 200)
        self.assertEqual(sorted(filtered.keys()), ["player", "tick"])

    def test_all_jsonrpc_methods_v02(self) -> None:
        cases = [
            ("health", {}, lambda r: r["ok"] is True),
            ("state.get", {}, lambda r: r["tick"] == 4210),
            ("state.get", {"compact": False, "fields": ["tick", "dialogue"]}, lambda r: sorted(r.keys()) == ["dialogue", "tick"]),
            ("state.wait", {"predicates": ["dialogue", "tick=+2"], "timeout_s": 5}, lambda r: r["matched"] is True and r["predicate"] == "dialogue"),
            ("player.get", {}, lambda r: r["player"]["x"] == 3222),
            ("dialogue.get", {}, lambda r: r["dialogue"]["open"] is True and r["input_prompt"]["open"] is True),
            ("dialogue.next", {"choices": ["Yes"], "preset": "rune_mysteries"}, lambda r: r["status"] == "choose" and r["key"] == "1"),
            ("menu.get", {}, lambda r: r["menu"]["open"] is True),
            ("inventory.get", {}, lambda r: r["inventory_meta"]["free_slots"] == 26 and r["active_tab"] == 3),
            ("equipment.get", {}, lambda r: len(r["equipment"]) == 2 and r["equipment"][0]["slot_name"] == "amulet"),
            ("inventory.next", {"op": "drop_all", "keep": ["Coins"]}, lambda r: r["status"] == "ready" and r["shift_click"] is True),
            ("object.next", {"name": "Oak", "action": "Chop down", "stop_when_full": False, "max_distance": 12}, lambda r: r["status"] == "interact" and r["distance"] == 2),
            ("varbits.get", {"ids": [4070, 4071]}, lambda r: "4070" in r["varbits"] and "4071" in r["varbits"]),
            ("varbits.diffs", {"since_tick": 4200, "limit": 10}, lambda r: len(r["diffs"]) == 1 and r["diffs"][0]["varbit_id"] == 62),
            ("transcript.record", {"duration_s": 3.0, "poll_interval_ms": 600, "out_log": "/tmp/r.log"}, lambda r: r["schema"] == "osrs-terminal.transcript.v1" and r["changed_ticks"] == 2),
            ("scorecard.run", {"duration_s": 2.0, "poll_interval_ms": 250, "target_npc": "Archmage Sedridor"}, lambda r: r["samples"] == 4 and r["npc_encounter"]["target_name"] == "Archmage Sedridor"),
            (
                "entities.list",
                {"radius": 15, "name": "gob", "actionable": True, "tile": "3224,3219,0", "limit": 10},
                lambda r: r["radius"] == 15 and r["name"] == "gob" and r["actionable"] is True and r["tile"] == [3224, 3219, 0] and len(r["npcs"]) == 1,
            ),
            ("collision.grid", {"radius_x": 4, "radius_y": 3}, lambda r: len(r["rows"]) == 7 and len(r["rows"][0]) == 9),
            ("poi.nearest", {"query": "bank", "limit": 3}, lambda r: r[0]["kind"] == "bank"),
            ("atlas.search", {"query": "shark", "kind": "item", "limit": 5}, lambda r: r[0]["name"] == "Shark"),
            ("tile.inspect", {"x": 3222, "y": 3218, "plane": 0}, lambda r: r["walkable"] is True),
            ("tile.inspect", {}, lambda r: r["x"] == 3222 and r["y"] == 3218),
            ("route.plan", {"dest": "varrock"}, lambda r: r["ok"] is True and r["distance"] == 3),
            ("route.next_hop", {"dest": "varrock", "lead_tiles": 4, "hop_tiles": 10, "arrive_radius": 2}, lambda r: r["status"] == "queue_next_hop" and r["lead_tiles"] == 4),
            ("teleport.next", {"dest": "draynor", "unlocked_networks": ["fairy_rings", "spirit_trees"], "allow_home_tele": False}, lambda r: r["status"] == "teleport" and r["time_saved_s"] == 36.6),
            ("tiles.project", {"tiles": ["3222,3218", [3225, 3218, 0]]}, lambda r: r["exact"] is True and len(r["projections"]) == 2),
            ("ge.price", {"item": "shark", "offline": True}, lambda r: r["high"] == 760 and r["source"] == "offline-cache"),
            ("ge.get", {}, lambda r: r["open"] is True and r["mode"] == "overview"),
            ("ge.next", {"action": "buy", "item": "Shark", "qty": 50, "price": 760, "slot": 1, "bump_pct": 5, "to_bank": False}, lambda r: r["status"] == "open_slot" and r["slot"] == 1 and r["to_bank"] is False),
            ("ge.batch", {"items": [{"item": "Shark", "qty": 50, "price": 800}, "sell:Rope:5"], "to_bank": True, "default_bump_pct": 10}, lambda r: r["batch_status"] == "place_next" and r["progress"]["total"] == 2),
            ("ge.reprice", {"offline": True, "bump_pct": 7}, lambda r: r["status"] == "reprice" and r["bump_pct"] == 7 and len(r["stale_offers"]) == 1),
            ("bank.get", {"name": "shark"}, lambda r: r["open"] is True and len(r["visible_items"]) == 1),
            ("bank.next", {"action": "withdraw", "item": "Shark", "qty": "10", "noted": True}, lambda r: r["status"] == "withdraw_item" and r["noted"] is True),
            ("bank.batch", {"items": [{"item": "Shark", "qty": 14}, "Dragon bones:all:noted"], "deposit_first": False}, lambda r: r["batch_status"] == "withdraw_next" and r["progress"]["total"] == 2 and r["deposit_first"] is False),
            ("poh.get", {}, lambda r: r["mode"] == "house_board" and len(r["house_board"]["hosts"]) == 1),
            ("poh.next", {"target": "Varrock", "prefer_visit_last": False, "require_altar": True}, lambda r: r["status"] == "select_nexus" and r["key"] == "c"),
            ("travel_ui.get", {}, lambda r: r["active_ui"] == "fairy_ring" and r["fairy_ring"]["current_code"] == "AIR"),
            ("travel_ui.next", {"target": "DKR"}, lambda r: r["status"] == "click_travel_log" and r["target_code"] == "DKR"),
            ("farming.get", {}, lambda r: r["region_id"] == 11062 and len(r["patches"]) == 1),
            ("farming.next", {"birdhouses": True, "seed": "Yew"}, lambda r: r["status"] == "dismantle_birdhouse"),
            ("shop.get", {}, lambda r: r["open"] is True and r["title"] == "Aubury's Rune Shop"),
            ("shop.next", {"action": "buy", "item": "Air rune", "qty": 50}, lambda r: r["status"] == "buy_item" and r["buy_option"] == "Buy 50"),
            ("clue.get", {}, lambda r: r["open"] is True and r["kind"] == "puzzle_box"),
            ("clue.next", {}, lambda r: r["status"] == "click_puzzle_tile" and r["move_tile_index"] == 23),
            ("modals.get", {"world": 330}, lambda r: r["quest_scroll"]["open"] is True and r["world_switcher"]["worlds"][0]["world"] == 330),
            ("modals.next", {"target_world": 330}, lambda r: r["status"] == "select_world" and r["world"] == 330),
            ("makex.get", {}, lambda r: r["open"] is True and len(r["items"]) == 2),
            ("makex.next", {"item": "Longbow"}, lambda r: r["status"] == "start_makex" and r["key"] == "2"),
            ("spells.get", {}, lambda r: r["magic_level"] == 60 and len(r["spells"]) == 2),
            ("spells.next", {"spell": "high_alch", "target_item": "Yew", "alch_slot": 11}, lambda r: r["status"] == "cast_on_item" and r["slot_aligned"] is True),
            ("prayer.get", {}, lambda r: r["prayer_points"] == 32),
            ("prayer.next", {"pray": "melee", "quick": False, "enable": True}, lambda r: r["status"] == "toggle_prayer"),
            ("loot.next", {"min_value_gp": 500, "always_loot": ["Clue"], "max_distance": 12, "live_prices": False}, lambda r: r["status"] == "loot" and r["always_priority"] is True),
            ("combat.next", {"target": "Goblin", "eat_hp": 25, "eat_pct": 0.5, "pray_below": 15, "protect": "melee", "spec_at": 50, "max_distance": 12}, lambda r: r["status"] == "attack" and r["target"] == "Goblin"),
            ("market.alpha", {"category": "decanting", "budget_gp": 10_000_000, "limit": 5, "offline": True}, lambda r: r["schema"] == "osrs-terminal.alpha.v1" and r["offline"] is True and r["budget_gp"] == 10_000_000),
        ]
        for idx, (method, params, check) in enumerate(cases, start=1):
            code, resp = self._rpc(method, params, req_id=idx)
            self.assertEqual(code, 200, f"{method} HTTP status")
            self.assertEqual(resp["id"], idx)
            self.assertNotIn("error", resp, f"{method} returned error: {resp}")
            self.assertTrue(check(resp["result"]), f"{method} check failed: {resp}")

    def test_rpc_error_cases(self) -> None:
        code, resp = self._rpc("unknown.method", {})
        self.assertEqual(code, 200)
        self.assertEqual(resp["error"]["code"], -32601)

        for method in ("poi.nearest", "state.wait", "varbits.get", "tiles.project", "route.next_hop", "teleport.next", "travel_ui.next", "inventory.next", "object.next", "ge.next", "ge.batch", "bank.next", "bank.batch", "spells.next"):
            code, resp = self._rpc(method, {})
            self.assertEqual(code, 200)
            self.assertEqual(resp["error"]["code"], -32602, f"{method} should reject empty params")

        code_too_many, resp_too_many = self._rpc("tiles.project", {"tiles": [[3200 + i, 3200] for i in range(33)]})
        self.assertEqual(code_too_many, 200)
        self.assertEqual(resp_too_many["error"]["code"], -32602)

        code_bad_cat, resp_bad_cat = self._rpc("market.alpha", {"category": "invalid_cat", "offline": True})
        self.assertEqual(code_bad_cat, 200)
        self.assertEqual(resp_bad_cat["error"]["code"], -32602)

        code, resp = self._http("POST", "/rpc", body=b"{bad json", headers={"Content-Type": "application/json"})
        self.assertEqual(code, 200)
        self.assertEqual(resp["error"]["code"], -32700)

    def test_rpc_npc_replay_valid_and_missing_file(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            tf.write('{"tick": 1}\n')
            tmp_path = tf.name
        try:
            code, resp = self._rpc("npc.replay", {"trace_path": tmp_path, "target": "Archmage Sedridor", "radius": 10})
            self.assertEqual(code, 200)
            self.assertNotIn("error", resp)
            self.assertEqual(resp["result"]["room_to_dialogue_s"], 4.2)
            self.assertEqual(resp["result"]["summary"]["target_name"], "Archmage Sedridor")
        finally:
            os.unlink(tmp_path)

        code_miss, resp_miss = self._rpc("npc.replay", {"trace_path": "/nonexistent/trace-file.jsonl", "target": "Hans"})
        self.assertEqual(code_miss, 200)
        self.assertEqual(resp_miss["error"]["code"], -32602)

    def test_origin_guard_rejects_non_localhost_and_allows_localhost(self) -> None:
        for bad_origin in (
            "https://evil.example",
            "http://localhost.evil.com",
            "http://127.0.0.1@evil.example",
            "http://localhost:3000/badpath",
            "null",
            "",
            "file:///etc/passwd",
        ):
            code_rpc, _ = self._rpc("health", {}, origin=bad_origin)
            self.assertEqual(code_rpc, 403, f"POST /rpc should reject {bad_origin!r}")
            code_state, _ = self._http("GET", "/state", headers={"Origin": bad_origin})
            self.assertEqual(code_state, 403, f"GET /state should reject {bad_origin!r}")
            code_health, _ = self._http("GET", "/health", headers={"Origin": bad_origin})
            self.assertEqual(code_health, 403, f"GET /health should reject {bad_origin!r}")

        for good_origin in ("http://localhost:3000", "http://127.0.0.1:8080", "https://localhost", "http://[::1]:5173"):
            code_rpc, resp = self._rpc("health", {}, origin=good_origin)
            self.assertEqual(code_rpc, 200, f"POST /rpc should allow {good_origin!r}")
            self.assertTrue(resp["result"]["ok"])


class TestMcpServer(unittest.TestCase):
    def test_initialize_list_and_call_all_54_tools_stdio(self) -> None:
        backend = FakeLiveBackend()
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            tf.write('{"tick": 1}\n')
            tmp_trace = tf.name
        try:
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "osrs_health", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "osrs_state", "arguments": {"compact": True, "fields": ["tick", "player"]}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "osrs_look", "arguments": {"radius_x": 5, "radius_y": 3}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "osrs_entities", "arguments": {"radius": 18, "name": "gob", "actionable": True, "tile": "3224,3219,0", "limit": 10}}},
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "osrs_wait", "arguments": {"predicates": ["varbit_change=62", "ge_filled"], "timeout_s": 5}}},
                {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "osrs_project_tiles", "arguments": {"tiles": ["3222,3218", [3225, 3218, 0]]}}},
                {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "osrs_next_hop", "arguments": {"dest": "varrock", "lead_tiles": 4, "hop_tiles": 10, "arrive_radius": 2}}},
                {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "osrs_player", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "osrs_dialogue", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "osrs_dialogue_next", "arguments": {"choices": ["Yes"], "preset": "rune_mysteries"}}},
                {"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "osrs_menu", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "osrs_inventory", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 15, "method": "tools/call", "params": {"name": "osrs_inv_next", "arguments": {"op": "drop_all", "keep": ["Coins"]}}},
                {"jsonrpc": "2.0", "id": 16, "method": "tools/call", "params": {"name": "osrs_object_next", "arguments": {"name": "Oak", "action": "Chop down", "stop_when_full": True, "max_distance": 16}}},
                {"jsonrpc": "2.0", "id": 17, "method": "tools/call", "params": {"name": "osrs_varbits", "arguments": {"ids": [4070, 4071]}}},
                {"jsonrpc": "2.0", "id": 18, "method": "tools/call", "params": {"name": "osrs_varbit_diffs", "arguments": {"since_tick": 4200, "limit": 10}}},
                {"jsonrpc": "2.0", "id": 19, "method": "tools/call", "params": {"name": "osrs_record_transcript", "arguments": {"duration_s": 3, "poll_interval_ms": 600, "out_log": "/tmp/r.log"}}},
                {"jsonrpc": "2.0", "id": 20, "method": "tools/call", "params": {"name": "osrs_scorecard", "arguments": {"duration_s": 2, "poll_interval_ms": 250, "target_npc": "Archmage Sedridor"}}},
                {"jsonrpc": "2.0", "id": 21, "method": "tools/call", "params": {"name": "osrs_replay_npc", "arguments": {"trace_path": tmp_trace, "target": "Archmage Sedridor", "radius": 12}}},
                {"jsonrpc": "2.0", "id": 22, "method": "tools/call", "params": {"name": "osrs_nearest_poi", "arguments": {"query": "bank"}}},
                {"jsonrpc": "2.0", "id": 23, "method": "tools/call", "params": {"name": "osrs_search_atlas", "arguments": {"query": "shark", "kind": "item"}}},
                {"jsonrpc": "2.0", "id": 24, "method": "tools/call", "params": {"name": "osrs_inspect_tile", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 25, "method": "tools/call", "params": {"name": "osrs_plan_route", "arguments": {"dest": "varrock"}}},
                {"jsonrpc": "2.0", "id": 26, "method": "tools/call", "params": {"name": "osrs_ge_price", "arguments": {"item": "shark", "offline": True}}},
                {"jsonrpc": "2.0", "id": 27, "method": "tools/call", "params": {"name": "osrs_alpha_scan", "arguments": {"category": "all", "budget_gp": 12_000_000, "limit": 5, "offline": True}}},
                {"jsonrpc": "2.0", "id": 28, "method": "tools/call", "params": {"name": "osrs_ge", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 29, "method": "tools/call", "params": {"name": "osrs_ge_next", "arguments": {"action": "buy", "item": "Shark", "qty": 50, "price": 760, "slot": 1, "bump_pct": 5, "to_bank": False}}},
                {"jsonrpc": "2.0", "id": 45, "method": "tools/call", "params": {"name": "osrs_ge_batch", "arguments": {"items": [{"item": "Shark", "qty": 50, "price": 800}], "to_bank": True, "default_bump_pct": 10}}},
                {"jsonrpc": "2.0", "id": 30, "method": "tools/call", "params": {"name": "osrs_bank", "arguments": {"name": "shark"}}},
                {"jsonrpc": "2.0", "id": 31, "method": "tools/call", "params": {"name": "osrs_bank_next", "arguments": {"action": "withdraw", "item": "Shark", "qty": "10", "noted": True}}},
                {"jsonrpc": "2.0", "id": 32, "method": "tools/call", "params": {"name": "osrs_makex", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 33, "method": "tools/call", "params": {"name": "osrs_makex_next", "arguments": {"item": "Longbow"}}},
                {"jsonrpc": "2.0", "id": 34, "method": "tools/call", "params": {"name": "osrs_spells", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 35, "method": "tools/call", "params": {"name": "osrs_spell_next", "arguments": {"spell": "high_alch", "target_item": "Yew", "alch_slot": 11}}},
                {"jsonrpc": "2.0", "id": 36, "method": "tools/call", "params": {"name": "osrs_prayer", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 37, "method": "tools/call", "params": {"name": "osrs_prayer_next", "arguments": {"pray": "melee", "quick": False, "enable": True}}},
                {"jsonrpc": "2.0", "id": 38, "method": "tools/call", "params": {"name": "osrs_loot_next", "arguments": {"min_value_gp": 500, "always_loot": ["Clue"], "max_distance": 12}}},
                {"jsonrpc": "2.0", "id": 39, "method": "tools/call", "params": {"name": "osrs_combat_next", "arguments": {"target": "Goblin", "protect": "melee", "spec_at": 50}}},
                {"jsonrpc": "2.0", "id": 40, "method": "tools/call", "params": {"name": "osrs_equipment", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 41, "method": "tools/call", "params": {"name": "osrs_teleport_next", "arguments": {"dest": "draynor", "unlocked_networks": ["fairy_rings"], "allow_home_tele": False}}},
                {"jsonrpc": "2.0", "id": 42, "method": "tools/call", "params": {"name": "osrs_ge_reprice", "arguments": {"offline": True, "bump_pct": 7}}},
                {"jsonrpc": "2.0", "id": 46, "method": "tools/call", "params": {"name": "osrs_poh", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 47, "method": "tools/call", "params": {"name": "osrs_poh_next", "arguments": {"target": "Varrock", "prefer_visit_last": False, "require_altar": True}}},
                {"jsonrpc": "2.0", "id": 48, "method": "tools/call", "params": {"name": "osrs_bank_batch", "arguments": {"items": [{"item": "Shark", "qty": 14}], "deposit_first": False}}},
                {"jsonrpc": "2.0", "id": 49, "method": "tools/call", "params": {"name": "osrs_modals", "arguments": {"world": 330}}},
                {"jsonrpc": "2.0", "id": 50, "method": "tools/call", "params": {"name": "osrs_modal_next", "arguments": {"target_world": 330}}},
                {"jsonrpc": "2.0", "id": 51, "method": "tools/call", "params": {"name": "osrs_travel_ui", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 52, "method": "tools/call", "params": {"name": "osrs_travel_ui_next", "arguments": {"target": "DKR"}}},
                {"jsonrpc": "2.0", "id": 53, "method": "tools/call", "params": {"name": "osrs_farming", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 54, "method": "tools/call", "params": {"name": "osrs_farm_next", "arguments": {"birdhouses": True}}},
                {"jsonrpc": "2.0", "id": 55, "method": "tools/call", "params": {"name": "osrs_shop", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 56, "method": "tools/call", "params": {"name": "osrs_shop_next", "arguments": {"action": "buy", "item": "Air rune", "qty": 50}}},
                {"jsonrpc": "2.0", "id": 57, "method": "tools/call", "params": {"name": "osrs_clue", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 58, "method": "tools/call", "params": {"name": "osrs_clue_next", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 43, "method": "tools/call", "params": {"name": "osrs_replay_npc", "arguments": {"trace_path": "/nonexistent/trace.jsonl", "target": "Hans"}}},
                {"jsonrpc": "2.0", "id": 44, "method": "tools/call", "params": {"name": "osrs_unknown", "arguments": {}}},
            ]
            stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
            stdout = io.StringIO()
            rc = mcp_server.run_mcp_stdio(backend, stdin=stdin, stdout=stdout)
            self.assertEqual(rc, 0)
        finally:
            os.unlink(tmp_trace)

        responses = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(responses), 58)
        by_id = {r["id"]: r for r in responses}

        init = by_id[1]["result"]
        self.assertEqual(init["protocolVersion"], "2024-11-05")
        self.assertEqual(init["serverInfo"]["name"], "osrs-terminal-mcp")
        self.assertEqual(init["serverInfo"]["version"], "0.3.12")

        tool_names = [t["name"] for t in by_id[2]["result"]["tools"]]
        expected_tools = [
            "osrs_health",
            "osrs_state",
            "osrs_look",
            "osrs_entities",
            "osrs_wait",
            "osrs_project_tiles",
            "osrs_next_hop",
            "osrs_player",
            "osrs_dialogue",
            "osrs_dialogue_next",
            "osrs_menu",
            "osrs_inventory",
            "osrs_inv_next",
            "osrs_object_next",
            "osrs_varbits",
            "osrs_varbit_diffs",
            "osrs_record_transcript",
            "osrs_scorecard",
            "osrs_replay_npc",
            "osrs_nearest_poi",
            "osrs_search_atlas",
            "osrs_inspect_tile",
            "osrs_plan_route",
            "osrs_ge_price",
            "osrs_alpha_scan",
            "osrs_ge",
            "osrs_ge_next",
            "osrs_ge_batch",
            "osrs_bank",
            "osrs_bank_next",
            "osrs_makex",
            "osrs_makex_next",
            "osrs_spells",
            "osrs_spell_next",
            "osrs_prayer",
            "osrs_prayer_next",
            "osrs_loot_next",
            "osrs_combat_next",
            "osrs_equipment",
            "osrs_teleport_next",
            "osrs_ge_reprice",
            "osrs_poh",
            "osrs_poh_next",
            "osrs_bank_batch",
            "osrs_modals",
            "osrs_modal_next",
            "osrs_travel_ui",
            "osrs_travel_ui_next",
            "osrs_farming",
            "osrs_farm_next",
            "osrs_shop",
            "osrs_shop_next",
            "osrs_clue",
            "osrs_clue_next",
        ]
        self.assertEqual(tool_names, expected_tools)

        self.assertTrue(json.loads(by_id[3]["result"]["content"][0]["text"])["ok"])
        self.assertEqual(sorted(json.loads(by_id[4]["result"]["content"][0]["text"]).keys()), ["player", "tick"])
        self.assertIn("OSRS Terminal", by_id[5]["result"]["content"][0]["text"])
        ent_res = json.loads(by_id[6]["result"]["content"][0]["text"])
        self.assertEqual((ent_res["radius"], ent_res["name"], ent_res["actionable"]), (18, "gob", True))
        self.assertTrue(json.loads(by_id[7]["result"]["content"][0]["text"])["matched"])
        proj_res = json.loads(by_id[8]["result"]["content"][0]["text"])
        self.assertTrue(proj_res["exact"])
        self.assertEqual(len(proj_res["projections"]), 2)
        nh_res = json.loads(by_id[9]["result"]["content"][0]["text"])
        self.assertEqual(nh_res["status"], "queue_next_hop")
        self.assertEqual(nh_res["lead_tiles"], 4)
        self.assertEqual(json.loads(by_id[10]["result"]["content"][0]["text"])["player"]["x"], 3222)
        self.assertTrue(json.loads(by_id[11]["result"]["content"][0]["text"])["dialogue"]["open"])
        dn_res = json.loads(by_id[12]["result"]["content"][0]["text"])
        self.assertEqual((dn_res["status"], dn_res["key"]), ("choose", "1"))
        self.assertTrue(json.loads(by_id[13]["result"]["content"][0]["text"])["menu"]["open"])
        self.assertEqual(json.loads(by_id[14]["result"]["content"][0]["text"])["inventory_meta"]["free_slots"], 26)
        in_res = json.loads(by_id[15]["result"]["content"][0]["text"])
        self.assertEqual((in_res["status"], in_res["shift_click"]), ("ready", True))
        obj_res = json.loads(by_id[16]["result"]["content"][0]["text"])
        self.assertEqual((obj_res["status"], obj_res["distance"]), ("interact", 2))
        self.assertIn("4070", json.loads(by_id[17]["result"]["content"][0]["text"])["varbits"])
        self.assertEqual(json.loads(by_id[18]["result"]["content"][0]["text"])["diffs"][0]["varbit_id"], 62)
        self.assertEqual(json.loads(by_id[19]["result"]["content"][0]["text"])["schema"], "osrs-terminal.transcript.v1")
        sc_res = json.loads(by_id[20]["result"]["content"][0]["text"])
        self.assertEqual(sc_res["samples"], 4)
        self.assertEqual(sc_res["npc_encounter"]["target_name"], "Archmage Sedridor")
        rep_res = json.loads(by_id[21]["result"]["content"][0]["text"])
        self.assertEqual(rep_res["room_to_dialogue_s"], 4.2)
        self.assertEqual(json.loads(by_id[22]["result"]["content"][0]["text"])[0]["kind"], "bank")
        self.assertEqual(json.loads(by_id[23]["result"]["content"][0]["text"])[0]["name"], "Shark")
        self.assertEqual(json.loads(by_id[24]["result"]["content"][0]["text"])["x"], 3222)
        self.assertEqual(json.loads(by_id[25]["result"]["content"][0]["text"])["distance"], 3)
        self.assertEqual(json.loads(by_id[26]["result"]["content"][0]["text"])["source"], "offline-cache")
        alpha_res = json.loads(by_id[27]["result"]["content"][0]["text"])
        self.assertEqual((alpha_res["schema"], alpha_res["budget_gp"], alpha_res["offline"]), ("osrs-terminal.alpha.v1", 12_000_000, True))
        self.assertTrue(json.loads(by_id[28]["result"]["content"][0]["text"])["open"])
        self.assertEqual(json.loads(by_id[29]["result"]["content"][0]["text"])["status"], "open_slot")
        self.assertFalse(json.loads(by_id[29]["result"]["content"][0]["text"])["to_bank"])
        self.assertEqual(json.loads(by_id[45]["result"]["content"][0]["text"])["batch_status"], "place_next")
        self.assertEqual(len(json.loads(by_id[30]["result"]["content"][0]["text"])["visible_items"]), 1)
        self.assertEqual(json.loads(by_id[31]["result"]["content"][0]["text"])["status"], "withdraw_item")
        self.assertEqual(len(json.loads(by_id[32]["result"]["content"][0]["text"])["items"]), 2)
        self.assertEqual(json.loads(by_id[33]["result"]["content"][0]["text"])["key"], "2")
        self.assertEqual(json.loads(by_id[34]["result"]["content"][0]["text"])["magic_level"], 60)
        self.assertEqual(json.loads(by_id[35]["result"]["content"][0]["text"])["status"], "cast_on_item")
        self.assertEqual(json.loads(by_id[36]["result"]["content"][0]["text"])["prayer_points"], 32)
        self.assertEqual(json.loads(by_id[37]["result"]["content"][0]["text"])["status"], "toggle_prayer")
        self.assertEqual(json.loads(by_id[38]["result"]["content"][0]["text"])["status"], "loot")
        self.assertEqual(json.loads(by_id[39]["result"]["content"][0]["text"])["status"], "attack")
        self.assertEqual(len(json.loads(by_id[40]["result"]["content"][0]["text"])["equipment"]), 2)
        self.assertEqual(json.loads(by_id[41]["result"]["content"][0]["text"])["status"], "teleport")
        self.assertEqual(json.loads(by_id[42]["result"]["content"][0]["text"])["bump_pct"], 7)
        self.assertEqual(json.loads(by_id[46]["result"]["content"][0]["text"])["mode"], "house_board")
        self.assertEqual(json.loads(by_id[47]["result"]["content"][0]["text"])["status"], "select_nexus")
        self.assertEqual(json.loads(by_id[48]["result"]["content"][0]["text"])["batch_status"], "withdraw_next")
        self.assertTrue(json.loads(by_id[49]["result"]["content"][0]["text"])["quest_scroll"]["open"])
        self.assertEqual(json.loads(by_id[50]["result"]["content"][0]["text"])["world"], 330)
        self.assertEqual(json.loads(by_id[51]["result"]["content"][0]["text"])["active_ui"], "fairy_ring")
        self.assertEqual(json.loads(by_id[52]["result"]["content"][0]["text"])["target_code"], "DKR")
        self.assertEqual(json.loads(by_id[53]["result"]["content"][0]["text"])["region_id"], 11062)
        self.assertEqual(json.loads(by_id[54]["result"]["content"][0]["text"])["status"], "dismantle_birdhouse")
        self.assertEqual(json.loads(by_id[55]["result"]["content"][0]["text"])["title"], "Aubury's Rune Shop")
        self.assertEqual(json.loads(by_id[56]["result"]["content"][0]["text"])["buy_option"], "Buy 50")
        self.assertEqual(json.loads(by_id[57]["result"]["content"][0]["text"])["kind"], "puzzle_box")
        self.assertEqual(json.loads(by_id[58]["result"]["content"][0]["text"])["move_tile_index"], 23)
        self.assertTrue(by_id[43]["result"].get("isError"))
        self.assertTrue(by_id[44]["result"].get("isError"))


class TestCli(unittest.TestCase):
    def _run_cli(self, argv: list[str], backend: FakeLiveBackend | None = None) -> tuple[int, str, FakeLiveBackend]:
        b = backend or FakeLiveBackend()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(argv, backend=b)
        return rc, buf.getvalue(), b

    def test_global_flags_passed_to_backend_factory(self) -> None:
        created: list[FakeLiveBackend] = []

        def factory(**kwargs: Any) -> FakeLiveBackend:
            inst = FakeLiveBackend(**kwargs)
            created.append(inst)
            return inst

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(
                [
                    "--mode",
                    "rpc",
                    "--rpc-url",
                    "http://127.0.0.1:37800",
                    "--trace-dir",
                    "/tmp/traces",
                    "--atlas-db",
                    "/tmp/atlas.sqlite",
                    "--no-wikisync",
                    "status",
                    "--json",
                ],
                backend_cls=factory,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].closed)
        self.assertEqual(
            created[0].init_kwargs,
            {
                "mode": "rpc",
                "rpc_url": "http://127.0.0.1:37800",
                "trace_dir": "/tmp/traces",
                "atlas_db": "/tmp/atlas.sqlite",
                "wikisync": False,
            },
        )

    def test_status_compact_full_and_fields(self) -> None:
        rc, out, b = self._run_cli(["status", "--json"])
        self.assertEqual(rc, 0)
        snap_call = [c for c in b.calls if c[0] == "snapshot"][0]
        self.assertTrue(snap_call[1]["compact"])
        self.assertEqual(len(out.strip().splitlines()), 1, "default compact status --json should be single-line")
        self.assertEqual(json.loads(out)["snapshot"]["tick"], 4210)

        rc, out_full, b_full = self._run_cli(["status", "--full", "--json"])
        self.assertEqual(rc, 0)
        snap_call_full = [c for c in b_full.calls if c[0] == "snapshot"][0]
        self.assertFalse(snap_call_full[1]["compact"])
        self.assertGreater(len(out_full.strip().splitlines()), 1, "--full status --json should be pretty-printed")

        rc, out_fields, b_fields = self._run_cli(["status", "--fields", "player,dialogue", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(json.loads(out_fields)["snapshot"].keys()), ["dialogue", "player"])
        sf_call = [c for c in b_fields.calls if c[0] == "snapshot_fields"][0]
        self.assertEqual(sf_call[1]["fields"], ["player", "dialogue"])

    def test_v02_subcommands_entities_wait_micro_scorecard(self) -> None:
        rc, out, b = self._run_cli(["entities", "--radius", "12", "--name", "gob", "--tile", "3224,3219,0", "--limit", "10", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(out)
        self.assertEqual((parsed["radius"], parsed["name"], parsed["actionable"], parsed["limit"]), (12, "gob", True, 10))
        self.assertEqual(parsed["tile"], [3224, 3219, 0])
        self.assertEqual(len(parsed["npcs"]), 1)

        rc, out_all, _ = self._run_cli(["entities", "--all", "--json"])
        self.assertEqual(rc, 0)
        self.assertFalse(json.loads(out_all)["actionable"])
        self.assertEqual(len(json.loads(out_all)["objects"]), 2)

        rc, out_wait, b_wait = self._run_cli(["wait", "--until", "dialogue", "--until", "tick=+2", "--timeout", "7.5", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out_wait)["matched"])
        wcall = [c for c in b_wait.calls if c[0] == "wait_until"][0]
        self.assertEqual(wcall[1]["predicates"], ["dialogue", "tick=+2"])
        self.assertEqual(wcall[1]["timeout_s"], 7.5)

        rc, out_p, _ = self._run_cli(["player", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_p)["player"]["x"], 3222)

        rc, out_d, _ = self._run_cli(["dialogue", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out_d)["dialogue"]["open"])

        rc, out_dn, b_dn = self._run_cli(
            ["dialogue-next", "--choose", "Yes", "--choose", "Sure", "--preset", "rune_mysteries", "--cache-path", "/tmp/dc.json", "--json"]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_dn)["status"], "choose")
        dn_call = [c for c in b_dn.calls if c[0] == "dialogue_next"][0][1]
        self.assertEqual(dn_call, {"choices": ["Yes", "Sure"], "preset": "rune_mysteries", "cache_path": "/tmp/dc.json"})

        rc_dnt, out_dnt, _ = self._run_cli(["dialogue-next", "--preset", "rune_mysteries"])
        self.assertEqual(rc_dnt, 0)
        self.assertIn("Dialogue Next: choose | action=press_key key=1", out_dnt)

        rc, out_m, _ = self._run_cli(["menu", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out_m)["menu"]["open"])

        rc, out_v, _ = self._run_cli(["varbits", "4070", "4071", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(json.loads(out_v)["varbits"].keys()), ["4070", "4071"])

        rc, out_vbd, b_vbd = self._run_cli(["varbit-diffs", "--since-tick", "4200", "--limit", "10", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_vbd)["diffs"][0]["varbit_id"], 62)
        self.assertEqual([c for c in b_vbd.calls if c[0] == "varbit_diffs"][0][1], {"since_tick": 4200, "limit": 10})

        rc, out_rec, b_rec = self._run_cli(["record", "--duration", "3", "--poll-ms", "600", "--out", "/tmp/r.log", "--jsonl", "/tmp/r.jsonl", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_rec)["schema"], "osrs-terminal.transcript.v1")
        self.assertEqual(
            [c for c in b_rec.calls if c[0] == "record_transcript"][0][1],
            {"duration_s": 3.0, "poll_interval_ms": 600, "out_log": "/tmp/r.log", "out_jsonl": "/tmp/r.jsonl"},
        )

        rc, out_inv, _ = self._run_cli(["inventory", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_inv)["inventory_meta"]["free_slots"], 26)

        rc, out_eq, _ = self._run_cli(["equipment", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out_eq)["equipment"]), 2)

        rc, out_in, b_in = self._run_cli(["inv-next", "drop_all", "--keep", "Coins", "--keep", "Axe", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out_in)["shift_click"])
        in_call = [c for c in b_in.calls if c[0] == "inv_next"][0][1]
        self.assertEqual(in_call, {"op": "drop_all", "item": None, "target_item": None, "keep": ["Coins", "Axe"]})

        rc, out_on, b_on = self._run_cli(["object-next", "Oak", "tree", "--action", "Chop", "--max-dist", "10", "--allow-full", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_on)["status"], "interact")
        on_call = [c for c in b_on.calls if c[0] == "object_next"][0][1]
        self.assertEqual(on_call, {"name": "Oak tree", "action": "Chop", "stop_when_full": False, "max_distance": 10})

        rc, out_ge, _ = self._run_cli(["ge", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out_ge)["open"])

        rc, out_gn, b_gn = self._run_cli(["ge-next", "buy", "--item", "Shark", "--qty", "50", "--price", "760", "--slot", "1", "--bump", "10", "--to-inv", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_gn)["status"], "open_slot")
        gn_call = [c for c in b_gn.calls if c[0] == "ge_next"][0][1]
        self.assertEqual(gn_call, {"action": "buy", "item": "Shark", "qty": 50, "price": 760, "slot": 1, "bump_pct": 10, "to_bank": False})

        rc_gb, out_gb, b_gb = self._run_cli(
            ["ge-batch", "--item", "Shark:50:800", "--item", "sell:Oak logs:100", "--bump", "12", "--to-inv", "--json"]
        )
        self.assertEqual(rc_gb, 0)
        self.assertEqual(json.loads(out_gb)["batch_status"], "place_next")
        self.assertEqual(
            [c for c in b_gb.calls if c[0] == "ge_batch"][0][1],
            {
                "items": [
                    {"item": "Shark", "qty": 50, "price": 800, "action": "buy"},
                    {"item": "Oak logs", "qty": 100, "price": None, "action": "sell"},
                ],
                "to_bank": False,
                "default_bump_pct": 12,
            },
        )

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            json.dump([{"item": "Rope", "qty": 6}, {"item": "Hammer", "qty": 1, "price": 500, "action": "buy"}], tf)
            batch_path = tf.name
        try:
            rc_gbf, out_gbf, b_gbf = self._run_cli(["ge-batch", "--file", batch_path, "--json"])
            self.assertEqual(rc_gbf, 0)
            self.assertEqual(json.loads(out_gbf)["progress"]["total"], 2)
            self.assertTrue([c for c in b_gbf.calls if c[0] == "ge_batch"][0][1]["to_bank"])
        finally:
            os.unlink(batch_path)

        err_gb = io.StringIO()
        with contextlib.redirect_stderr(err_gb):
            rc_gb_empty = cli.main(["ge-batch"], backend=FakeLiveBackend())
        self.assertEqual(rc_gb_empty, 2)
        self.assertIn("requires at least one", err_gb.getvalue())

        err_gb_bad = io.StringIO()
        with contextlib.redirect_stderr(err_gb_bad):
            rc_gb_bad = cli.main(["ge-batch", "--item", "MalformedSpec"], backend=FakeLiveBackend())
        self.assertEqual(rc_gb_bad, 2)
        self.assertIn("Invalid GE batch item spec", err_gb_bad.getvalue())

        rc, out_gr, b_gr = self._run_cli(["ge-reprice", "--offline", "--bump", "7", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_gr)["status"], "reprice")
        self.assertEqual([c for c in b_gr.calls if c[0] == "ge_reprice"][0][1], {"offline": True, "bump_pct": 7})

        rc, out_bk, b_bk = self._run_cli(["bank", "--name", "shark", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out_bk)["visible_items"]), 1)
        self.assertEqual([c for c in b_bk.calls if c[0] == "bank_state"][0][1], {"name": "shark"})

        rc, out_bn, b_bn = self._run_cli(["bank-next", "withdraw", "--item", "Shark", "--qty", "10", "--noted", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_bn)["status"], "withdraw_item")
        bn_call = [c for c in b_bn.calls if c[0] == "bank_next"][0][1]
        self.assertEqual(bn_call, {"action": "withdraw", "item": "Shark", "qty": "10", "noted": True})

        rc_bb, out_bb, b_bb = self._run_cli(
            ["bank-batch", "--item", "Shark:14", "--item", "Dragon bones:all:noted", "--no-deposit", "--json"]
        )
        self.assertEqual(rc_bb, 0)
        self.assertEqual(json.loads(out_bb)["batch_status"], "withdraw_next")
        self.assertEqual(
            [c for c in b_bb.calls if c[0] == "bank_batch"][0][1],
            {
                "items": [
                    {"item": "Shark", "qty": 14, "noted": False},
                    {"item": "Dragon bones", "qty": "all", "noted": True},
                ],
                "deposit_first": False,
            },
        )

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            json.dump([{"item": "Shark", "qty": 10}, {"item": "Prayer potion(4)", "qty": 4, "noted": False}], tf)
            bb_path = tf.name
        try:
            rc_bbf, out_bbf, b_bbf = self._run_cli(["bank-batch", "--file", bb_path, "--json"])
            self.assertEqual(rc_bbf, 0)
            self.assertEqual(json.loads(out_bbf)["progress"]["total"], 2)
            self.assertTrue([c for c in b_bbf.calls if c[0] == "bank_batch"][0][1]["deposit_first"])
        finally:
            os.unlink(bb_path)

        err_bb = io.StringIO()
        with contextlib.redirect_stderr(err_bb):
            rc_bb_empty = cli.main(["bank-batch"], backend=FakeLiveBackend())
        self.assertEqual(rc_bb_empty, 2)
        self.assertIn("requires at least one", err_bb.getvalue())

        rc_poh, out_poh, _ = self._run_cli(["poh", "--json"])
        self.assertEqual(rc_poh, 0)
        self.assertEqual(json.loads(out_poh)["mode"], "house_board")

        rc_pn2, out_pn2, b_pn2 = self._run_cli(["poh-next", "--target", "Varrock", "--altar", "--no-visit-last", "--json"])
        self.assertEqual(rc_pn2, 0)
        self.assertEqual(json.loads(out_pn2)["status"], "select_nexus")
        self.assertEqual(
            [c for c in b_pn2.calls if c[0] == "poh_next"][0][1],
            {"target": "Varrock", "prefer_visit_last": False, "require_altar": True},
        )

        rc_tu, out_tu, _ = self._run_cli(["travel-ui", "--json"])
        self.assertEqual(rc_tu, 0)
        self.assertEqual(json.loads(out_tu)["active_ui"], "fairy_ring")

        rc_tun, out_tun, b_tun = self._run_cli(["travel-ui-next", "--target", "DKR", "--json"])
        self.assertEqual(rc_tun, 0)
        self.assertEqual(json.loads(out_tun)["status"], "click_travel_log")
        self.assertEqual([c for c in b_tun.calls if c[0] == "travel_ui_next"][0][1], {"target": "DKR"})

        rc_tun_pos, out_tun_pos, b_tun_pos = self._run_cli(["travel-ui-next", "Grand", "Tree", "--json"])
        self.assertEqual(rc_tun_pos, 0)
        self.assertEqual([c for c in b_tun_pos.calls if c[0] == "travel_ui_next"][0][1], {"target": "Grand Tree"})

        err_tun = io.StringIO()
        with contextlib.redirect_stderr(err_tun):
            rc_tun_empty = cli.main(["travel-ui-next"], backend=FakeLiveBackend())
        self.assertEqual(rc_tun_empty, 2)
        self.assertIn("requires --target", err_tun.getvalue())

        rc_fm, out_fm, _ = self._run_cli(["farming", "--json"])
        self.assertEqual(rc_fm, 0)
        self.assertEqual(json.loads(out_fm)["region_id"], 11062)

        rc_fn, out_fn, b_fn = self._run_cli(["farm-next", "--birdhouses", "--seed", "Yew", "--json"])
        self.assertEqual(rc_fn, 0)
        self.assertEqual(json.loads(out_fn)["status"], "dismantle_birdhouse")
        self.assertEqual([c for c in b_fn.calls if c[0] == "farm_next"][0][1], {"birdhouses": True, "seed": "Yew"})

        rc_sh, out_sh, _ = self._run_cli(["shop", "--json"])
        self.assertEqual(rc_sh, 0)
        self.assertEqual(json.loads(out_sh)["title"], "Aubury's Rune Shop")

        rc_sn2, out_sn2, b_sn2 = self._run_cli(["shop-next", "--action", "buy", "--item", "Air rune", "--qty", "50", "--json"])
        self.assertEqual(rc_sn2, 0)
        self.assertEqual(json.loads(out_sn2)["buy_option"], "Buy 50")
        self.assertEqual([c for c in b_sn2.calls if c[0] == "shop_next"][0][1], {"action": "buy", "item": "Air rune", "qty": 50})

        rc_cl, out_cl, _ = self._run_cli(["clue", "--json"])
        self.assertEqual(rc_cl, 0)
        self.assertEqual(json.loads(out_cl)["kind"], "puzzle_box")

        rc_cn, out_cn, _ = self._run_cli(["clue-next", "--json"])
        self.assertEqual(rc_cn, 0)
        self.assertEqual(json.loads(out_cn)["move_tile_index"], 23)

        rc_mod, out_mod, b_mod = self._run_cli(["modals", "--world", "330", "--json"])
        self.assertEqual(rc_mod, 0)
        self.assertEqual(json.loads(out_mod)["world_switcher"]["worlds"][0]["world"], 330)
        self.assertEqual([c for c in b_mod.calls if c[0] == "ui_modals_state"][0][1], {"world": 330})

        rc_mn2, out_mn2, b_mn2 = self._run_cli(["modal-next", "--world", "330", "--json"])
        self.assertEqual(rc_mn2, 0)
        self.assertEqual(json.loads(out_mn2)["status"], "select_world")
        self.assertEqual([c for c in b_mn2.calls if c[0] == "ui_modal_next"][0][1], {"target_world": 330})

        rc_uob, out_uob, _ = self._run_cli(["inv-next", "use_on_batch", "--item", "Guam leaf", "--target", "Vial of water", "--json"])
        self.assertEqual(rc_uob, 0)
        self.assertEqual(len(json.loads(out_uob)["batch_pairs"]), 2)

        rc, out_mx, _ = self._run_cli(["makex", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out_mx)["items"]), 2)

        rc, out_mn, b_mn = self._run_cli(["makex-next", "--item", "Longbow", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_mn)["key"], "2")
        self.assertEqual([c for c in b_mn.calls if c[0] == "makex_next"][0][1], {"item": "Longbow"})

        rc, out_sp, _ = self._run_cli(["spells", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_sp)["magic_level"], 60)

        rc, out_sn, b_sn = self._run_cli(["spell-next", "high_alch", "--item", "Yew", "--alch-slot", "11", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_sn)["status"], "cast_on_item")
        self.assertEqual([c for c in b_sn.calls if c[0] == "spell_next"][0][1], {"spell": "high_alch", "target_item": "Yew", "alch_slot": 11})

        rc, out_pr, _ = self._run_cli(["prayer", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_pr)["prayer_points"], 32)

        rc, out_pn, b_pn = self._run_cli(["prayer-next", "--pray", "melee", "--off", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual([c for c in b_pn.calls if c[0] == "prayer_next"][0][1], {"pray": "melee", "quick": False, "enable": False})

        rc, out_lt, b_lt = self._run_cli(["loot-next", "--min-gp", "1000", "--always", "Clue", "--always", "Mark", "--max-dist", "10", "--live-prices", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_lt)["status"], "loot")
        self.assertEqual(
            [c for c in b_lt.calls if c[0] == "loot_next"][0][1],
            {"min_value_gp": 1000, "always_loot": ["Clue", "Mark"], "max_distance": 10, "live_prices": True},
        )

        rc, out_cb, b_cb = self._run_cli(["combat-next", "--target", "Goblin", "--eat-hp", "25", "--eat-pct", "0.5", "--pray-below", "12", "--protect", "melee", "--spec-at", "50", "--max-dist", "8", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_cb)["status"], "attack")
        self.assertEqual(
            [c for c in b_cb.calls if c[0] == "combat_next"][0][1],
            {"target": "Goblin", "eat_hp": 25, "eat_pct": 0.5, "pray_below": 12, "protect": "melee", "spec_at": 50, "max_distance": 8},
        )

        rc, out_sc, b_sc = self._run_cli(
            [
                "scorecard",
                "--duration",
                "3",
                "--poll-ms",
                "250",
                "--target-npc",
                "Archmage Sedridor",
                "--out",
                "/tmp/sc.jsonl",
                "--replay-dir",
                "/tmp/rep",
                "--json",
            ]
        )
        self.assertEqual(rc, 0)
        sc_parsed = json.loads(out_sc)
        self.assertEqual(sc_parsed["samples"], 4)
        self.assertEqual(sc_parsed["npc_encounter"]["target_name"], "Archmage Sedridor")
        sc_call = [c for c in b_sc.calls if c[0] == "run_scorecard"][0]
        self.assertEqual(
            sc_call[1],
            {
                "duration_s": 3.0,
                "poll_interval_ms": 250,
                "out_jsonl": "/tmp/sc.jsonl",
                "replay_dir": "/tmp/rep",
                "target_npc": "Archmage Sedridor",
            },
        )

        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
            tf.write('{"tick": 1}\n')
            tmp_trace = tf.name
        try:
            rc, out_rep, b_rep = self._run_cli(
                ["replay-npc", tmp_trace, "--target", "Archmage Sedridor", "--radius", "10", "--max-lines", "5000", "--json"]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out_rep)["room_to_dialogue_s"], 4.2)
            rc_txt, out_txt, _ = self._run_cli(["replay-npc", tmp_trace, "--target", "Archmage Sedridor"])
            self.assertEqual(rc_txt, 0)
            self.assertIn("NPC Replay (Archmage Sedridor):", out_txt)
        finally:
            os.unlink(tmp_trace)

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc_missing = cli.main(["replay-npc", "/nonexistent/trace.jsonl", "--target", "Hans"], backend=FakeLiveBackend())
        self.assertEqual(rc_missing, 2)
        self.assertIn("not a regular file", err_buf.getvalue())

        rc_proj, out_proj, b_proj = self._run_cli(["project", "3222,3218", "3225,3218,0", "--json"])
        self.assertEqual(rc_proj, 0)
        self.assertEqual(len(json.loads(out_proj)["projections"]), 2)
        self.assertEqual([c for c in b_proj.calls if c[0] == "project_tiles"][0][1], [(3222, 3218), (3225, 3218, 0)])

        err_proj = io.StringIO()
        with contextlib.redirect_stderr(err_proj):
            rc_bad_proj = cli.main(["project", *[f"{3200 + i},3200" for i in range(33)]], backend=FakeLiveBackend())
        self.assertEqual(rc_bad_proj, 2)
        self.assertIn("At most 32 tiles", err_proj.getvalue())

        rc_nh, out_nh, b_nh = self._run_cli(["next-hop", "varrock", "--lead", "4", "--hop", "10", "--arrive", "2", "--json"])
        self.assertEqual(rc_nh, 0)
        self.assertEqual(json.loads(out_nh)["status"], "queue_next_hop")
        nh_call = [c for c in b_nh.calls if c[0] == "next_hop"][0][1]
        self.assertEqual(nh_call, {"dest": "varrock", "lead_tiles": 4, "hop_tiles": 10, "arrive_radius": 2})

        rc_nh_txt, out_nh_txt, _ = self._run_cli(["next-hop", "3213,3424,0"])
        self.assertEqual(rc_nh_txt, 0)
        self.assertIn("Next Hop ->", out_nh_txt)

    def test_subcommands_json_and_text(self) -> None:
        rc, out, _ = self._run_cli(["look", "--no-color"])
        self.assertEqual(rc, 0)
        self.assertIn("OSRS Terminal", out)
        self.assertNotIn("\033[", out)

        rc, out, _ = self._run_cli(["poi", "bank", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)[0]["kind"], "bank")

        rc, out, _ = self._run_cli(["route", "varrock", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["distance"], 3)

        rc_tp, out_tp, b_tp = self._run_cli(
            ["teleport-next", "draynor", "--unlock", "fairy_rings,spirit_trees", "--no-home-tele", "--json"]
        )
        self.assertEqual(rc_tp, 0)
        self.assertEqual(json.loads(out_tp)["status"], "teleport")
        self.assertEqual(
            [c for c in b_tp.calls if c[0] == "teleport_next"][0][1],
            {"dest": "draynor", "unlocked_networks": ["fairy_rings", "spirit_trees"], "allow_home_tele": False},
        )

        rc, out, _ = self._run_cli(["search", "shark", "--kind", "item", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)[0]["name"], "Shark")

        rc, out, _ = self._run_cli(["tile", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["x"], 3222)

        rc, out, _ = self._run_cli(["tile", "3200", "3210", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(out)
        self.assertEqual((parsed["x"], parsed["y"]), (3200, 3210))

        rc, out, _ = self._run_cli(["price", "shark", "--offline", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["source"], "offline-cache")

        rc_a, out_a, b_a = self._run_cli(
            ["alpha", "--category", "decanting", "--budget", "12000000", "--limit", "5", "--offline", "--json"]
        )
        self.assertEqual(rc_a, 0)
        parsed_a = json.loads(out_a)
        self.assertEqual((parsed_a["schema"], parsed_a["budget_gp"], parsed_a["offline"]), ("osrs-terminal.alpha.v1", 12_000_000, True))
        a_call = [c for c in b_a.calls if c[0] == "run_alpha_scan"][0][1]
        self.assertEqual(a_call, {"budget_gp": 12_000_000, "category": "decanting", "offline": True, "limit": 5})

        rc_at, out_at, _ = self._run_cli(["alpha", "--offline"])
        self.assertEqual(rc_at, 0)
        self.assertIn("OSRS Alpha Scan", out_at)
        self.assertIn("Stamina potion(3)->(4)", out_at)

        created_after: list[FakeLiveBackend] = []
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["status", "--mode", "mock", "--no-wikisync", "--json"], backend_cls=lambda **kw: (created_after.append(FakeLiveBackend(**kw)) or created_after[-1]))
        self.assertEqual(rc, 0)
        self.assertEqual(created_after[0].init_kwargs["mode"], "mock")
        self.assertFalse(created_after[0].init_kwargs["wikisync"])

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc = cli.main(["serve", "--host", "0.0.0.0"], backend=FakeLiveBackend())
        self.assertEqual(rc, 2)
        self.assertIn("non-loopback", err_buf.getvalue())

    def test_bin_osrs_term_is_executable_and_prints_help(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        bin_path = repo_root / "bin" / "osrs-term"
        self.assertTrue(bin_path.is_file())
        self.assertTrue(os.access(bin_path, os.X_OK), "bin/osrs-term must be executable")
        proc = subprocess.run(
            [str(bin_path), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("osrs-term", proc.stdout)
        for sub in (
            "status",
            "look",
            "watch",
            "tui",
            "entities",
            "wait",
            "project",
            "next-hop",
            "player",
            "dialogue",
            "dialogue-next",
            "menu",
            "inventory",
            "equipment",
            "inv-next",
            "object-next",
            "ge",
            "ge-next",
            "ge-batch",
            "ge-reprice",
            "bank",
            "bank-next",
            "bank-batch",
            "poh",
            "poh-next",
            "travel-ui",
            "travel-ui-next",
            "farming",
            "farm-next",
            "shop",
            "shop-next",
            "clue",
            "clue-next",
            "modals",
            "modal-next",
            "makex",
            "makex-next",
            "spells",
            "spell-next",
            "prayer",
            "prayer-next",
            "loot-next",
            "combat-next",
            "varbits",
            "varbit-diffs",
            "record",
            "scorecard",
            "replay-npc",
            "poi",
            "route",
            "teleport-next",
            "search",
            "tile",
            "price",
            "alpha",
            "serve",
            "mcp",
        ):
            self.assertIn(sub, proc.stdout)

        mod_proc = subprocess.run(
            [sys.executable, "-m", "osrs_terminal", "--help"],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONPATH": str(repo_root / "src")},
            check=False,
        )
        self.assertEqual(mod_proc.returncode, 0, mod_proc.stderr)
        self.assertIn("osrs-term", mod_proc.stdout)


if __name__ == "__main__":
    unittest.main()
