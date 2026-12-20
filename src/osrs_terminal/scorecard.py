"""Watcher Anomaly Scorecard, NPC Encounter Benchmark & Replay Engine (stdlib only).

Tracks rolling movement/selection/focus/staleness/combat/random-event KPIs,
benchmarks room-to-dialogue NPC targeting encounters across live or recorded traces,
and emits structured anomaly records (+ optional replay fixture snapshots).
"""

from __future__ import annotations

import json
import statistics
import time
from collections import Counter, deque
from pathlib import Path
from typing import Any

from .live_bridge import FORBIDDEN_KEY_SUBSTRINGS
from .models import WorldSnapshot

_REDACT_STRING_IDENTITY_KEYS: frozenset[str] = frozenset(
    {
        "username",
        "rsn",
        "display_name",
        "displayname",
        "player_name",
        "playername",
        "account",
        "ip",
    }
)


def _redact_trace_node(node: Any) -> Any:
    """Redact credentials/tokens/plaintext usernames while preserving structured game dicts."""
    if isinstance(node, list):
        return [_redact_trace_node(item) for item in node]
    if not isinstance(node, dict):
        return node
    cleaned: dict[str, Any] = {}
    for k, v in node.items():
        ks = str(k)
        kl = ks.lower()
        if any(bad in kl for bad in FORBIDDEN_KEY_SUBSTRINGS):
            continue
        if kl in _REDACT_STRING_IDENTITY_KEYS:
            continue
        # Only strip "player" if it is a plaintext identity string (keep numeric player dict!)
        if kl == "player" and isinstance(v, str):
            continue
        cleaned[ks] = _redact_trace_node(v)
    return cleaned


def _compact_frame_for_replay(snap: WorldSnapshot) -> dict[str, Any]:
    """Build a compact, privacy-safe replay frame (zero tokens/credentials/RSNs)."""
    return {
        "source": snap.source,
        "connected": snap.connected,
        "logged_in": snap.logged_in,
        "stale_ms": snap.stale_ms,
        "tick": snap.tick,
        "area_label": snap.area_label,
        "player": dict(snap.player),
        "npcs": [
            {
                k: n[k]
                for k in ("id", "index", "name", "tile", "x", "y", "plane", "distance", "in_viewport", "is_moving", "hull_points")
                if k in n
            }
            for n in (snap.npcs or [])[:8]
            if isinstance(n, dict)
        ],
        "client_pointer": list(snap.client_pointer) if snap.client_pointer else None,
        "last_selection": dict(snap.last_selection) if snap.last_selection else None,
        "menu": {
            "open": snap.menu.get("open", False),
            "first_action": snap.menu.get("first_action"),
            "entries_count": len(snap.menu.get("entries") or []),
        },
        "dialogue": {
            "open": snap.dialogue.get("open", False),
            "speaker": snap.dialogue.get("speaker"),
            "text": snap.dialogue.get("text"),
        },
        "input_prompt": dict(snap.input_prompt),
        "window": {
            "focus_owner": snap.window.get("focus_owner"),
            "input_ready": snap.window.get("input_ready"),
        },
        "recent_chat": list(snap.recent_chat[-5:]),
        "dismissible_npcs": list(snap.dismissible_npcs[:4]),
        "combat": dict(snap.combat),
    }


def _name_matches(candidate: Any, target_lower: str) -> bool:
    if not target_lower or not isinstance(candidate, str):
        return False
    cand = candidate.strip().lower()
    if not cand:
        return False
    return target_lower in cand or cand in target_lower


def _extract_tile(obj: Any, default_plane: int = 0) -> tuple[int, int, int] | None:
    if isinstance(obj, (list, tuple)) and len(obj) >= 2:
        return (int(obj[0]), int(obj[1]), int(obj[2]) if len(obj) >= 3 else default_plane)
    if isinstance(obj, dict):
        if "tile" in obj and isinstance(obj["tile"], (list, tuple)) and len(obj["tile"]) >= 2:
            t = obj["tile"]
            return (int(t[0]), int(t[1]), int(t[2]) if len(t) >= 3 else default_plane)
        if "world_tile" in obj and isinstance(obj["world_tile"], (list, tuple)) and len(obj["world_tile"]) >= 2:
            t = obj["world_tile"]
            return (int(t[0]), int(t[1]), int(t[2]) if len(t) >= 3 else default_plane)
        if obj.get("x") is not None and obj.get("y") is not None:
            return (int(obj["x"]), int(obj["y"]), int(obj.get("plane", default_plane) or 0))
    return None


class NpcEncounterTracker:
    """Benchmarks room-to-dialogue NPC targeting across live snapshots or recorded traces."""

    def __init__(self, target_name: str, *, radius: int = 12) -> None:
        self.target_name = str(target_name).strip()
        self._target_lower = self.target_name.lower()
        self.radius = max(1, int(radius))

        self.entered_room: bool = False
        self.reached_dialogue: bool = False
        self.room_entry_ts_ms: int | None = None
        self.room_entry_tick: int | None = None
        self.first_dialogue_ts_ms: int | None = None
        self.first_dialogue_tick: int | None = None

        self.total_attempts: int = 0
        self.cancel_count: int = 0
        self.walk_instead_of_talk_count: int = 0
        self.wrong_target_count: int = 0
        self.off_screen_samples: int = 0
        self.moving_samples: int = 0

        self.verified_named_row_selection: dict[str, Any] | None = None
        self.failed_attempts: list[dict[str, Any]] = []
        self._failure_causes: Counter[str] = Counter()

        self._last_ts_ms: int | None = None
        self._last_tick: int = 0
        self._seen_target_ids: set[tuple[int, int]] = set()
        self._npc_last_tile: dict[tuple[int, int], tuple[int, int, int]] = {}
        self._last_target_moving: bool = False
        self._last_target_off_screen: bool = False
        self._last_exact_name_miss: bool = False
        self._last_selection_key: tuple[Any, ...] | None = None
        self._counted_exact_miss_ticks: set[int] = set()

    def _normalize_frame(self, frame: WorldSnapshot | dict[str, Any], *, ts_ms: int | None = None) -> dict[str, Any]:
        if isinstance(frame, WorldSnapshot):
            d = frame.to_dict()
            d["ts_ms"] = ts_ms if ts_ms is not None else int(time.time() * 1000)
            return d
        if isinstance(frame, dict):
            # Support scorecard JSONL wrapper {"ts_ms": ..., "frame": {...}}
            if isinstance(frame.get("frame"), dict):
                merged = dict(frame["frame"])
                if "ts_ms" not in merged and frame.get("ts_ms") is not None:
                    merged["ts_ms"] = frame["ts_ms"]
                return merged
            return frame
        return {}

    def _record_failure(self, *, ts_ms: int | None, tick: int, cause: str, detail: str = "") -> None:
        self._failure_causes[cause] += 1
        entry: dict[str, Any] = {"ts_ms": ts_ms, "tick": tick, "cause": cause}
        if detail:
            entry["detail"] = detail
        self.failed_attempts.append(entry)

    def _mark_dialogue_reached(self, *, ts_ms: int | None, tick: int) -> None:
        if self.reached_dialogue:
            return
        self.reached_dialogue = True
        self.first_dialogue_ts_ms = ts_ms
        self.first_dialogue_tick = tick

    def record(self, frame: WorldSnapshot | dict[str, Any], *, ts_ms: int | None = None) -> None:
        """Ingest one live snapshot or trace JSONL record."""
        if self.reached_dialogue:
            return

        rec = self._normalize_frame(frame, ts_ms=ts_ms)
        if not rec:
            return

        rec_ts: int | None = None
        if rec.get("ts_ms") is not None:
            rec_ts = int(rec["ts_ms"])
        elif ts_ms is not None:
            rec_ts = int(ts_ms)
        tick = int(rec.get("tick", 0) or 0)
        if rec_ts is not None:
            self._last_ts_ms = rec_ts
        if tick > 0:
            self._last_tick = tick

        is_probe_v1 = rec.get("schema") == "freerunescape.npc-target.v1" or "event" in rec
        event_kind = str(rec.get("event") or "sample") if is_probe_v1 else "snapshot"

        # 1. Extract player tile & viewport
        player_tile = _extract_tile(rec.get("player")) or _extract_tile(rec.get("player_tile"))
        viewport = rec.get("viewport") or (rec.get("window") or {}).get("viewport")
        vp_rect: tuple[int, int, int, int] | None = None
        if isinstance(viewport, (list, tuple)) and len(viewport) >= 4:
            vp_rect = (int(viewport[0]), int(viewport[1]), int(viewport[2]), int(viewport[3]))

        # 2. Scan NPCs for target match, room entry, moving & off-screen metrics
        raw_npcs = rec.get("npcs") if isinstance(rec.get("npcs"), list) else []
        probe_target = str(rec.get("target_name") or "").strip()
        matched_target_npcs: list[dict[str, Any]] = []

        for npc in raw_npcs:
            if not isinstance(npc, dict):
                continue
            npc_name = str(npc.get("name") or (probe_target if is_probe_v1 else "")).strip()
            nid = int(npc.get("id", 0) or 0)
            nidx = int(npc.get("index", 0) or 0)
            ntile = _extract_tile(npc, default_plane=player_tile[2] if player_tile else 0)

            is_target = _name_matches(npc_name, self._target_lower) or (nid, nidx) in self._seen_target_ids
            if not is_target:
                continue

            self._seen_target_ids.add((nid, nidx))
            # Check plane + radius if both player_tile and ntile exist
            within_room = True
            if player_tile is not None and ntile is not None:
                if ntile[2] != player_tile[2]:
                    within_room = False
                elif max(abs(ntile[0] - player_tile[0]), abs(ntile[1] - player_tile[1])) > self.radius:
                    within_room = False

            if within_room:
                matched_target_npcs.append(npc)

        # Detect exact-name probe mismatch (e.g. probe target_name="Sedridor" vs "Archmage Sedridor" with npcs=[])
        if is_probe_v1 and event_kind in ("sample", "menu_opened") and probe_target and not raw_npcs:
            if probe_target.lower() != self._target_lower and _name_matches(probe_target, self._target_lower):
                self._last_exact_name_miss = True
                if self.entered_room and tick not in self._counted_exact_miss_ticks and bool(rec.get("menu_open")):
                    self._counted_exact_miss_ticks.add(tick)
                    self.total_attempts += 1
                    self._record_failure(
                        ts_ms=rec_ts,
                        tick=tick,
                        cause="exact_name_miss",
                        detail=f"Probe target {probe_target!r} returned 0 actors",
                    )
        else:
            self._last_exact_name_miss = False

        if matched_target_npcs:
            if not self.entered_room:
                self.entered_room = True
                self.room_entry_ts_ms = rec_ts
                self.room_entry_tick = tick

            any_moving = False
            any_in_vp = False
            for npc in matched_target_npcs:
                nid = int(npc.get("id", 0) or 0)
                nidx = int(npc.get("index", 0) or 0)
                ntile = _extract_tile(npc)
                prev_t = self._npc_last_tile.get((nid, nidx))
                moved_tile = prev_t is not None and ntile is not None and prev_t != ntile
                if ntile is not None:
                    self._npc_last_tile[(nid, nidx)] = ntile
                if bool(npc.get("is_moving")) or moved_tile:
                    any_moving = True

                in_vp = npc.get("in_viewport")
                if in_vp is None:
                    pts: list[Any] = list(npc.get("hull_points") or [])
                    if npc.get("canvas_point"):
                        pts.append(npc["canvas_point"])
                    if npc.get("canvas_geometry_hint"):
                        pts.append(npc["canvas_geometry_hint"])
                    if pts and vp_rect is not None:
                        vx, vy, vw, vh = vp_rect
                        in_vp = any(
                            isinstance(p, (list, tuple)) and len(p) >= 2 and vx <= int(p[0]) < vx + vw and vy <= int(p[1]) < vy + vh
                            for p in pts
                        )
                    else:
                        in_vp = bool(pts)
                if in_vp:
                    any_in_vp = True

            self._last_target_moving = any_moving
            self._last_target_off_screen = not any_in_vp
            if any_moving:
                self.moving_samples += 1
            if not any_in_vp:
                self.off_screen_samples += 1

        # 3. Inspect selection events (both osrs-terminal `last_selection` and probe `menu_selected`)
        sel: dict[str, Any] | None = None
        if is_probe_v1 and event_kind == "menu_selected":
            action_type = str(rec.get("action_type") or "")
            opt = str(rec.get("option") or "")
            sel_ent = rec.get("selected_entity") if isinstance(rec.get("selected_entity"), dict) else None
            sel_npc = rec.get("npc") if isinstance(rec.get("npc"), dict) else None
            if not opt and sel_ent:
                opt = str(sel_ent.get("option") or "")
            sel_target = probe_target if rec.get("named_target") else str((sel_ent or {}).get("kind") or "")
            sel = {
                "ts_ms": rec_ts,
                "tick": tick,
                "option": opt,
                "target": sel_target,
                "type": action_type,
                "named_target": bool(rec.get("named_target")),
                "npc": sel_npc,
                "selected_entity": sel_ent,
                "is_walk_only": action_type.upper() in ("WALK", "WALK_HERE") or opt.lower() == "walk here",
            }
        elif isinstance(rec.get("last_selection"), dict):
            raw_sel = rec["last_selection"]
            sel = dict(raw_sel)
            sel.setdefault("ts_ms", rec_ts)
            sel.setdefault("tick", tick)

        if sel is not None and self.entered_room:
            sel_key = (sel.get("ts_ms"), sel.get("tick"), sel.get("type"), sel.get("option"), sel.get("target"))
            if sel_key != self._last_selection_key:
                self._last_selection_key = sel_key
                self._classify_selection(sel, fallback_ts=rec_ts, fallback_tick=tick)

        # 4. Check dialogue completion
        dlg = rec.get("dialogue") if isinstance(rec.get("dialogue"), dict) else None
        if self.entered_room and dlg and bool(dlg.get("open", False)):
            speaker = str(dlg.get("speaker") or "")
            if (
                _name_matches(speaker, self._target_lower)
                or self.verified_named_row_selection is not None
                or not speaker
            ):
                self._mark_dialogue_reached(ts_ms=rec_ts, tick=tick)
                return

        # In probe v1 traces without widget dialogue, interacting_with target after verified Talk-to confirms contact
        if self.entered_room and self.verified_named_row_selection is not None:
            inter = rec.get("interacting_with")
            if isinstance(inter, dict):
                ikey = (int(inter.get("id", 0) or 0), int(inter.get("index", 0) or 0))
                if ikey in self._seen_target_ids:
                    self._mark_dialogue_reached(ts_ms=rec_ts, tick=tick)
                    return

    def _classify_selection(self, sel: dict[str, Any], *, fallback_ts: int | None, fallback_tick: int) -> None:
        sel_ts = int(sel["ts_ms"]) if sel.get("ts_ms") is not None else fallback_ts
        sel_tick = int(sel["tick"]) if sel.get("tick") is not None else fallback_tick
        action_type = str(sel.get("type") or "").upper()
        opt = str(sel.get("option") or "").strip()
        opt_low = opt.lower()
        target = str(sel.get("target") or "").strip()
        is_walk_only = bool(sel.get("is_walk_only")) or action_type in ("WALK", "WALK_HERE") or opt_low == "walk here"

        # Dialogue continue after a verified Talk-to completes the encounter
        if "WIDGET_CONTINUE" in action_type and self.verified_named_row_selection is not None:
            self._mark_dialogue_reached(ts_ms=sel_ts, tick=sel_tick)
            return

        # Check if this is a verified named Talk-to / NPC_FIRST_OPTION for our target
        npc_actor = sel.get("npc") if isinstance(sel.get("npc"), dict) else None
        sel_ent = sel.get("selected_entity") if isinstance(sel.get("selected_entity"), dict) else None
        actor_key = None
        if npc_actor:
            actor_key = (int(npc_actor.get("id", 0) or 0), int(npc_actor.get("index", 0) or 0))
        elif sel_ent and isinstance(sel_ent.get("actor"), dict):
            a = sel_ent["actor"]
            actor_key = (int(a.get("id", 0) or 0), int(a.get("index", 0) or 0))

        matches_target = (
            bool(sel.get("named_target"))
            or _name_matches(target, self._target_lower)
            or (actor_key is not None and actor_key in self._seen_target_ids)
        )
        is_talk_action = (
            "talk" in opt_low
            or action_type in ("NPC_FIRST_OPTION", "NPC_SECOND_OPTION")
        )

        if matches_target and is_talk_action:
            self.total_attempts += 1
            self.verified_named_row_selection = {
                "ts_ms": sel_ts,
                "tick": sel_tick,
                "option": opt or "Talk-to",
                "target": target or self.target_name,
                "type": action_type,
            }
            return

        if action_type == "CANCEL" or opt_low == "cancel":
            self.total_attempts += 1
            self.cancel_count += 1
            cause = "off_screen" if self._last_target_off_screen else ("exact_name_miss" if self._last_exact_name_miss else "cancelled_menu")
            self._record_failure(ts_ms=sel_ts, tick=sel_tick, cause=cause, detail="Menu cancelled without selecting target")
            return

        if is_walk_only:
            self.total_attempts += 1
            self.walk_instead_of_talk_count += 1
            if self._last_target_off_screen:
                cause = "off_screen"
            elif self._last_target_moving:
                cause = "npc_moving"
            else:
                cause = "ground_menu_walk_only"
            self._record_failure(ts_ms=sel_ts, tick=sel_tick, cause=cause, detail=f"Selected {opt or action_type} instead of Talk-to")
            return

        # Clicked a different NPC / object / entity instead of target
        if action_type.startswith(("NPC_", "GAME_OBJECT_", "GROUND_ITEM_")) or (sel_ent and sel_ent.get("kind") in ("npc", "object")):
            self.total_attempts += 1
            self.wrong_target_count += 1
            self._record_failure(
                ts_ms=sel_ts,
                tick=sel_tick,
                cause="wrong_target",
                detail=f"Selected {opt or action_type} on {target or (sel_ent or {}).get('kind', 'other')}",
            )

    def elapsed_in_room_s(self) -> float | None:
        if not self.entered_room:
            return None
        end_ts = self.first_dialogue_ts_ms if self.reached_dialogue else self._last_ts_ms
        if self.room_entry_ts_ms is not None and end_ts is not None:
            return round(max(0.0, (end_ts - self.room_entry_ts_ms) / 1000.0), 2)
        end_tick = self.first_dialogue_tick if self.reached_dialogue else self._last_tick
        if self.room_entry_tick is not None and end_tick is not None and end_tick >= self.room_entry_tick:
            return round((end_tick - self.room_entry_tick) * 0.6, 2)
        return None

    def summary(self) -> dict[str, Any]:
        r2d = self.elapsed_in_room_s() if self.reached_dialogue else None
        return {
            "target_name": self.target_name,
            "entered_room": self.entered_room,
            "reached_dialogue": self.reached_dialogue,
            "room_entry_ts_ms": self.room_entry_ts_ms,
            "first_dialogue_ts_ms": self.first_dialogue_ts_ms,
            "room_to_dialogue_s": r2d,
            "total_attempts": self.total_attempts,
            "cancel_count": self.cancel_count,
            "walk_instead_of_talk_count": self.walk_instead_of_talk_count,
            "wrong_target_count": self.wrong_target_count,
            "off_screen_samples": self.off_screen_samples,
            "moving_samples": self.moving_samples,
            "verified_named_row_selection": self.verified_named_row_selection,
            "failure_causes": dict(self._failure_causes),
            "failed_attempts": list(self.failed_attempts[:20]),
        }


MAX_TRACE_LINE_CHARS = 1_048_576


def _read_capped_line(fh: Any, cap: int) -> str:
    line = fh.readline(cap + 1)
    if len(line) > cap:
        raise ValueError(f"trace line exceeds {cap} characters")
    return line


def load_trace_frames(path: str | Path, *, max_lines: int = 200000) -> list[dict[str, Any]]:
    """Stream a JSONL (or single replay JSON) trace file safely, redacting usernames/tokens."""
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise FileNotFoundError(f"Trace file not found: {file_path}")
    cap = max(1, int(max_lines))
    line_cap = MAX_TRACE_LINE_CHARS
    frames: list[dict[str, Any]] = []

    with file_path.open("r", encoding="utf-8", errors="replace") as fh:
        # Peek first non-empty line to detect replay JSON vs JSONL
        first_chunk = ""
        while True:
            raw_line = _read_capped_line(fh, line_cap)
            if not raw_line:
                break
            stripped = raw_line.strip()
            if not stripped:
                continue
            first_chunk = stripped
            break
        if not first_chunk:
            return []

        try:
            first_obj = json.loads(first_chunk)
            if isinstance(first_obj, dict) and isinstance(first_obj.get("frames"), list):
                for item in first_obj["frames"][:cap]:
                    if isinstance(item, dict):
                        frames.append(_redact_trace_node(item))
                return frames
            if isinstance(first_obj, dict):
                frames.append(_redact_trace_node(first_obj))
        except ValueError:
            # Possibly multi-line pretty-printed replay JSON file
            rest = fh.read(line_cap + 1)
            if len(rest) > line_cap:
                raise ValueError(f"trace document exceeds {line_cap} characters")
            try:
                full = json.loads(first_chunk + "\n" + rest)
                if isinstance(full, dict) and isinstance(full.get("frames"), list):
                    return [_redact_trace_node(item) for item in full["frames"][:cap] if isinstance(item, dict)]
                if isinstance(full, dict):
                    return [_redact_trace_node(full)]
            except ValueError:
                return []

        # Continue streaming remaining JSONL lines
        while len(frames) < cap:
            raw_line = _read_capped_line(fh, line_cap)
            if not raw_line:
                break
            stripped = raw_line.strip()
            if not stripped or not stripped.startswith("{"):
                continue
            try:
                obj = json.loads(stripped)
            except ValueError:
                continue
            if isinstance(obj, dict):
                frames.append(_redact_trace_node(obj))

    return frames


def replay_npc_targeting(
    frames: list[dict[str, Any]],
    target_name: str,
    *,
    radius: int = 12,
) -> dict[str, Any]:
    """Replay recorded frames through NpcEncounterTracker and return a compact report."""
    tracker = NpcEncounterTracker(target_name, radius=radius)
    for frame in frames:
        tracker.record(frame)
    s = tracker.summary()

    failed_total = sum(s["failure_causes"].values())
    if s["reached_dialogue"]:
        outcome = f"reached dialogue in {s['room_to_dialogue_s']}s"
    elif s["entered_room"]:
        outcome = "stalled (entered room, dialogue not reached)"
    else:
        outcome = "target never observed in room"

    verified_desc = (
        f"verified {s['verified_named_row_selection']['option']} @t{s['verified_named_row_selection']['tick']}"
        if s["verified_named_row_selection"]
        else "no verified named-row selection"
    )
    summary_line = (
        f"{target_name}: {outcome} | attempts={s['total_attempts']} "
        f"(failed={failed_total}, cancels={s['cancel_count']}, walk_misses={s['walk_instead_of_talk_count']}) | "
        f"{verified_desc}"
    )

    return {
        "target_name": s["target_name"],
        "frames_processed": len(frames),
        "entered_room": s["entered_room"],
        "reached_dialogue": s["reached_dialogue"],
        "room_entry_ts_ms": s["room_entry_ts_ms"],
        "first_dialogue_ts_ms": s["first_dialogue_ts_ms"],
        "room_to_dialogue_s": s["room_to_dialogue_s"],
        "total_attempts": s["total_attempts"],
        "cancel_count": s["cancel_count"],
        "walk_instead_of_talk_count": s["walk_instead_of_talk_count"],
        "wrong_target_count": s["wrong_target_count"],
        "off_screen_samples": s["off_screen_samples"],
        "moving_samples": s["moving_samples"],
        "failure_causes": s["failure_causes"],
        "failed_attempts": s["failed_attempts"],
        "verified_named_row_selection": s["verified_named_row_selection"],
        "summary": summary_line,
    }


class ScorecardTracker:
    """Rolling telemetry KPI & anomaly detector for live OSRS gameplay."""

    def __init__(
        self,
        *,
        stale_threshold_ms: int = 2000,
        replay_window: int = 20,
        target_npc: str | None = None,
    ) -> None:
        self._stale_threshold_ms = max(250, int(stale_threshold_ms))
        self._start_s: float | None = None
        self._last_s: float | None = None
        self._samples: int = 0
        self._ticks_seen: set[int] = set()
        self._moving_ticks: int = 0

        self._last_tile: tuple[int, int, int] | None = None
        self._stationary_since_s: float | None = None
        self._stationary_streak_s: float = 0.0
        self._max_stationary_s: float = 0.0
        self._stops_gt5s: int = 0
        self._counted_stop_5s: bool = False
        self._flagged_stationary_10s: bool = False

        self._has_moved_once: bool = False
        self._gap_start_s: float | None = None
        self._inter_hop_gaps_s: list[float] = []

        self._last_selection_key: tuple[Any, ...] | None = None
        self._consecutive_walk_only: int = 0
        self._walk_instead_of_talk_count: int = 0

        self._focus_loss_count: int = 0
        self._was_focused: bool | None = None

        self._stale_sample_count: int = 0
        self._stale_active: bool = False

        self._prev_hp: int | None = None
        self._seen_hitsplats: set[tuple[Any, ...]] = set()
        self._combat_hits_taken: int = 0

        self._seen_dismissibles: set[tuple[Any, ...]] = set()
        self._dismissible_events_seen: int = 0

        self._latencies_ms: list[float] = []
        self._anomalies: list[dict[str, Any]] = []
        self._replay_ring: deque[dict[str, Any]] = deque(maxlen=max(4, int(replay_window)))

        self._npc_tracker: NpcEncounterTracker | None = (
            NpcEncounterTracker(target_npc) if (target_npc and target_npc.strip()) else None
        )
        self._flagged_npc_stall: bool = False

    @property
    def replay_frames(self) -> list[dict[str, Any]]:
        return list(self._replay_ring)

    def record(
        self,
        snap: WorldSnapshot,
        *,
        latency_ms: float | None = None,
        now_s: float | None = None,
    ) -> list[dict[str, Any]]:
        """Ingest one WorldSnapshot and return any new anomalies triggered on this sample."""
        ts = time.monotonic() if now_s is None else float(now_s)
        if self._start_s is None:
            self._start_s = ts
        self._last_s = ts
        self._samples += 1
        if latency_ms is not None:
            self._latencies_ms.append(float(latency_ms))

        self._replay_ring.append(_compact_frame_for_replay(snap))
        new_anomalies: list[dict[str, Any]] = []

        tick = int(snap.tick or 0)
        is_new_tick = tick > 0 and tick not in self._ticks_seen
        if tick > 0:
            self._ticks_seen.add(tick)

        tile = (
            int(snap.player.get("x", 0) or 0),
            int(snap.player.get("y", 0) or 0),
            int(snap.player.get("plane", 0) or 0),
        )

        # 1. Movement, stationary streaks, and inter-hop stop-and-go gaps
        if self._last_tile is None:
            self._last_tile = tile
            self._stationary_since_s = ts
            self._stationary_streak_s = 0.0
        elif tile != self._last_tile:
            if is_new_tick or tick == 0:
                self._moving_ticks += 1
            if self._has_moved_once and self._gap_start_s is not None:
                gap_s = round(max(0.0, ts - self._gap_start_s), 2)
                if gap_s > 0.0:
                    self._inter_hop_gaps_s.append(gap_s)
                    if gap_s > 2.0:
                        new_anomalies.append(
                            {
                                "kind": "stop_and_go_gap",
                                "tick": tick,
                                "tile": list(tile),
                                "detail": f"Inter-hop stationary gap of {gap_s:.2f}s (>2.0s) before moving to {list(tile)}",
                            }
                        )
            self._has_moved_once = True
            self._gap_start_s = None
            self._last_tile = tile
            self._stationary_since_s = ts
            self._stationary_streak_s = 0.0
            self._counted_stop_5s = False
            self._flagged_stationary_10s = False
        else:
            if self._stationary_since_s is None:
                self._stationary_since_s = ts
            if self._has_moved_once and self._gap_start_s is None:
                self._gap_start_s = self._stationary_since_s
            self._stationary_streak_s = max(0.0, ts - self._stationary_since_s)
            if self._stationary_streak_s > self._max_stationary_s:
                self._max_stationary_s = self._stationary_streak_s
            if self._stationary_streak_s >= 5.0 and not self._counted_stop_5s and snap.logged_in:
                self._stops_gt5s += 1
                self._counted_stop_5s = True
            if self._stationary_streak_s >= 10.0 and not self._flagged_stationary_10s and snap.logged_in:
                self._flagged_stationary_10s = True
                new_anomalies.append(
                    {
                        "kind": "stationary_gt_10s",
                        "tick": tick,
                        "tile": list(tile),
                        "detail": f"Stationary for {self._stationary_streak_s:.1f}s at {list(tile)}",
                    }
                )

        # 2. Repeated walk-only selection misses
        sel = snap.last_selection
        if isinstance(sel, dict):
            sel_key = (
                sel.get("ts_ms"),
                sel.get("tick"),
                sel.get("option"),
                sel.get("target"),
                sel.get("type"),
            )
            if sel_key != self._last_selection_key:
                self._last_selection_key = sel_key
                is_walk = bool(sel.get("is_walk_only")) or str(sel.get("type") or "").upper() in ("WALK", "WALK_HERE")
                if is_walk:
                    self._consecutive_walk_only += 1
                    self._walk_instead_of_talk_count += 1
                    if self._consecutive_walk_only == 2:
                        new_anomalies.append(
                            {
                                "kind": "repeated_selection_miss",
                                "tick": tick,
                                "tile": list(tile),
                                "detail": f"{self._consecutive_walk_only} consecutive walk-only selections",
                            }
                        )
                else:
                    self._consecutive_walk_only = 0

        # 3. Focus loss
        focus = snap.window.get("focus_owner")
        if focus is False:
            self._focus_loss_count += 1
            if self._was_focused is not False:
                new_anomalies.append(
                    {
                        "kind": "focus_lost",
                        "tick": tick,
                        "tile": list(tile),
                        "detail": "RuneLite canvas lost AWT focus",
                    }
                )
            self._was_focused = False
        elif focus is True:
            self._was_focused = True

        # 4. Stale telemetry
        if snap.stale_ms is not None and snap.stale_ms > self._stale_threshold_ms:
            self._stale_sample_count += 1
            if not self._stale_active:
                self._stale_active = True
                new_anomalies.append(
                    {
                        "kind": "stale_telemetry",
                        "tick": tick,
                        "tile": list(tile),
                        "detail": f"Telemetry stale by {snap.stale_ms}ms (>{self._stale_threshold_ms}ms)",
                    }
                )
        else:
            self._stale_active = False

        # 5. Unexpected combat damage (HP drop or new positive hitsplats)
        cur_hp = int(snap.player.get("hp", 0) or 0)
        damage_detected = 0
        if self._prev_hp is not None and cur_hp > 0 and cur_hp < self._prev_hp:
            damage_detected = max(damage_detected, self._prev_hp - cur_hp)
        if cur_hp > 0:
            self._prev_hp = cur_hp

        for hs in (snap.combat.get("recent_hitsplats") or []) if isinstance(snap.combat, dict) else []:
            if not isinstance(hs, dict):
                continue
            amt = int(hs.get("amount", 0) or 0)
            hs_key = (hs.get("ts_ms"), hs.get("tick"), amt, hs.get("type"))
            if hs_key not in self._seen_hitsplats:
                self._seen_hitsplats.add(hs_key)
                if amt > 0:
                    damage_detected = max(damage_detected, amt)

        if damage_detected > 0:
            self._combat_hits_taken += 1
            attackers = [
                str(a.get("name") or f"NPC #{a.get('id', '?')}")
                for a in (snap.combat.get("attackers") or [])
                if isinstance(a, dict)
            ]
            new_anomalies.append(
                {
                    "kind": "unexpected_damage",
                    "tick": tick,
                    "tile": list(tile),
                    "detail": f"Took {damage_detected} damage (hp={cur_hp}, attackers={attackers})",
                }
            )

        # 6. Dismissible random event NPCs
        for dnpc in snap.dismissible_npcs or []:
            if not isinstance(dnpc, dict):
                continue
            dkey = (dnpc.get("id"), dnpc.get("index"), dnpc.get("name"))
            if dkey not in self._seen_dismissibles:
                self._seen_dismissibles.add(dkey)
                self._dismissible_events_seen += 1
                new_anomalies.append(
                    {
                        "kind": "random_event_dismissible",
                        "tick": tick,
                        "tile": list(tile),
                        "detail": f"Dismissible NPC {dnpc.get('name') or dnpc.get('id')} at {dnpc.get('tile')}",
                    }
                )

        # 7. Optional NPC encounter targeting stall detector (v0.2.1)
        if self._npc_tracker is not None:
            ts_ms = int(ts * 1000) if now_s is not None else int(time.time() * 1000)
            self._npc_tracker.record(snap, ts_ms=ts_ms)
            if self._npc_tracker.entered_room and not self._npc_tracker.reached_dialogue and not self._flagged_npc_stall:
                elapsed_room = self._npc_tracker.elapsed_in_room_s() or 0.0
                if elapsed_room > 20.0 or self._npc_tracker.cancel_count >= 3:
                    self._flagged_npc_stall = True
                    new_anomalies.append(
                        {
                            "kind": "npc_targeting_stall",
                            "tick": tick,
                            "tile": list(tile),
                            "detail": (
                                f"NPC targeting stall on {self._npc_tracker.target_name!r}: "
                                f"elapsed={elapsed_room:.1f}s, cancels={self._npc_tracker.cancel_count}"
                            ),
                        }
                    )

        self._anomalies.extend(new_anomalies)
        return new_anomalies

    def summary(self) -> dict[str, Any]:
        elapsed_s = 0.0
        if self._start_s is not None and self._last_s is not None:
            elapsed_s = max(0.0, self._last_s - self._start_s)
        p50 = round(statistics.median(self._latencies_ms), 2) if self._latencies_ms else None
        ticks_obs = len(self._ticks_seen)
        moving_ratio = round(self._moving_ticks / max(1, ticks_obs), 3) if ticks_obs > 0 else 0.0
        gap_p50 = round(statistics.median(self._inter_hop_gaps_s), 2) if self._inter_hop_gaps_s else None
        gap_max = round(max(self._inter_hop_gaps_s), 2) if self._inter_hop_gaps_s else None
        out: dict[str, Any] = {
            "elapsed_s": round(elapsed_s, 2),
            "samples": self._samples,
            "ticks_observed": ticks_obs,
            "moving_ticks": self._moving_ticks,
            "moving_ratio": moving_ratio,
            "stationary_streak_s": round(self._stationary_streak_s, 2),
            "stops_gt5s": self._stops_gt5s,
            "inter_hop_gaps_s": list(self._inter_hop_gaps_s),
            "inter_hop_gap_p50_s": gap_p50,
            "inter_hop_gap_max_s": gap_max,
            "walk_instead_of_talk_count": self._walk_instead_of_talk_count,
            "focus_loss_count": self._focus_loss_count,
            "stale_sample_count": self._stale_sample_count,
            "combat_hits_taken": self._combat_hits_taken,
            "dismissible_events_seen": self._dismissible_events_seen,
            "rpc_p50_ms": p50,
            "anomalies": list(self._anomalies),
        }
        if self._npc_tracker is not None:
            out["npc_encounter"] = self._npc_tracker.summary()
        return out


def run_scorecard(
    backend: Any,
    *,
    duration_s: float = 10.0,
    poll_interval_ms: int = 500,
    out_jsonl: str | None = None,
    replay_dir: str | None = None,
    target_npc: str | None = None,
) -> dict[str, Any]:
    """Run rolling Watcher scorecard against `backend` for `duration_s` (or until Ctrl-C)."""
    tracker = ScorecardTracker(target_npc=target_npc)
    interval_s = max(0.05, float(poll_interval_ms) / 1000.0)
    dur = max(0.0, float(duration_s))
    deadline = time.monotonic() + dur

    out_path = Path(out_jsonl).expanduser() if out_jsonl else None
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
    replay_path = Path(replay_dir).expanduser() if replay_dir else None
    if replay_path is not None:
        replay_path.mkdir(parents=True, exist_ok=True)

    replay_files: list[str] = []
    anomaly_seq = 0

    try:
        while True:
            t0 = time.monotonic()
            try:
                snap = backend.snapshot(compact=True)
            except TypeError:
                snap = backend.snapshot()
            latency_ms = (time.monotonic() - t0) * 1000.0
            now = time.monotonic()

            new_anomalies = tracker.record(snap, latency_ms=latency_ms, now_s=now)

            if out_path is not None:
                rec = {
                    "ts_ms": int(time.time() * 1000),
                    "latency_ms": round(latency_ms, 2),
                    "frame": _compact_frame_for_replay(snap),
                    "new_anomalies": new_anomalies,
                }
                with out_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, separators=(",", ":")) + "\n")

            if new_anomalies and replay_path is not None:
                for anomaly in new_anomalies:
                    anomaly_seq += 1
                    fname = f"anomaly-{anomaly['kind']}-t{anomaly['tick']}-{anomaly_seq}.json"
                    fpath = replay_path / fname
                    payload = {
                        "schema": "osrs-terminal.replay.v1",
                        "captured_at_ms": int(time.time() * 1000),
                        "anomaly": anomaly,
                        "frames": tracker.replay_frames,
                    }
                    fpath.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                    replay_files.append(str(fpath))

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(interval_s, remaining))
    except KeyboardInterrupt:
        pass

    result = tracker.summary()
    if replay_files:
        result["replay_files"] = replay_files
    return result
