"""Terminal-native ANSI minimap HUD, watch mode, and interactive REPL (`osrs_terminal.tui`).

Python 3.12 stdlib only. Strictly read-only against the live RuneLite / Atlas backend.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import shlex
import sys
import time
from typing import Any, Callable, Iterable, TextIO

# ANSI escape codes
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
GOLD = "\033[33m"
CYAN = "\033[36m"
GREEN = "\033[32m"
RED = "\033[31m"
MAGENTA = "\033[35m"
BLUE = "\033[34m"
GRAY = "\033[90m"

# Canonical 32-bit OSRS / RuneLite collision bitflags
WALK_WALL_FLAGS = 0x000000FF
COLLISION_LOC = 0x00000100
COLLISION_GROUND_DECOR = 0x00040000
COLLISION_FLOOR = 0x00200000
COLLISION_BLOCK_ALL = 0x01000000


def _c(text: str, code: str, *, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def snapshot_to_dict(snap: Any) -> dict[str, Any]:
    """Normalize a WorldSnapshot dataclass or mapping into a plain dict."""
    if isinstance(snap, dict):
        return snap
    to_dict = getattr(snap, "to_dict", None)
    if callable(to_dict):
        res = to_dict()
        if isinstance(res, dict):
            return res
    if dataclasses.is_dataclass(snap):
        return dataclasses.asdict(snap)
    return dict(vars(snap))


def _extract_xy_plane(obj: dict[str, Any], default_plane: int = 0) -> tuple[int, int, int]:
    """Extract (x, y, plane) from either explicit keys or a `tile` 2/3-sequence."""
    if "x" in obj and "y" in obj and obj["x"] is not None and obj["y"] is not None:
        return int(obj["x"]), int(obj["y"]), int(obj.get("plane", default_plane) or 0)
    tile = obj.get("tile")
    if isinstance(tile, (list, tuple)) and len(tile) >= 2:
        plane = int(tile[2]) if len(tile) >= 3 and tile[2] is not None else default_plane
        return int(tile[0]), int(tile[1]), plane
    return 0, 0, default_plane


def _extract_route_tiles(route_result: Any) -> list[tuple[int, int]]:
    """Extract `(x, y)` coordinates from a `plan_route()` result dict or coordinate list."""
    if not route_result:
        return []
    candidates: Any = route_result
    if isinstance(route_result, dict):
        for key in ("path", "tiles", "waypoints", "steps", "coords"):
            val = route_result.get(key)
            if isinstance(val, (list, tuple)) and val:
                candidates = val
                break
        else:
            return []
    tiles: list[tuple[int, int]] = []
    if isinstance(candidates, (list, tuple)):
        for pt in candidates:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                try:
                    tiles.append((int(pt[0]), int(pt[1])))
                except (TypeError, ValueError):
                    continue
            elif isinstance(pt, dict) and "x" in pt and "y" in pt:
                try:
                    tiles.append((int(pt["x"]), int(pt["y"])))
                except (TypeError, ValueError):
                    continue
    return tiles


def _fmt_stale(stale_ms: Any) -> str:
    if stale_ms is None:
        return "n/a"
    try:
        ms = int(stale_ms)
    except (TypeError, ValueError):
        return str(stale_ms)
    if ms < 1000:
        return f"{ms}ms"
    return f"{ms / 1000.0:.1f}s"


def _fmt_bar(cur: Any, mx: Any, width: int = 8) -> str:
    try:
        c = max(0, int(cur))
        m = max(1, int(mx))
    except (TypeError, ValueError):
        return f"{cur}/{mx}"
    filled = min(width, round((c / m) * width))
    return f"{c}/{m} [{'#' * filled}{'-' * (width - filled)}]"


def _tile_glyph(flag: int, *, color: bool) -> str:
    if flag & COLLISION_BLOCK_ALL:
        return _c("~", BLUE, color=color)
    if (flag & COLLISION_FLOOR) and not (flag & COLLISION_LOC):
        return _c("~", BLUE, color=color)
    if flag & (COLLISION_LOC | COLLISION_GROUND_DECOR | COLLISION_FLOOR):
        return _c("#", GRAY, color=color)
    if flag & WALK_WALL_FLAGS:
        return _c("|", DIM, color=color)
    return _c(".", DIM, color=color)


def render_frame(
    backend: Any,
    *,
    radius_x: int = 14,
    radius_y: int = 7,
    color: bool = True,
    route_tiles: Iterable[tuple[int, int]] | None = None,
) -> str:
    """Render a compact ANSI minimap + right-hand status panel + event feed."""
    snap = snapshot_to_dict(backend.snapshot())
    player = snap.get("player") or {}
    px, py, plane = _extract_xy_plane(player)

    ox, oy, grid = px - radius_x, py - radius_y, []
    try:
        ox, oy, grid = backend.collision_grid(radius_x=radius_x, radius_y=radius_y)
    except Exception:
        grid = []
    if not grid:
        grid = [[0 for _ in range(radius_x * 2 + 1)] for _ in range(radius_y * 2 + 1)]
        ox = px - radius_x
        oy = py - radius_y

    grid_w = len(grid[0]) if grid and grid[0] else (radius_x * 2 + 1)

    npc_map: dict[tuple[int, int], dict[str, Any]] = {}
    live_npcs: list[dict[str, Any]] = []
    for n in snap.get("npcs") or []:
        if not isinstance(n, dict) or not n.get("alive", True):
            continue
        nx, ny, _ = _extract_xy_plane(n, plane)
        npc_map[(nx, ny)] = n
        live_npcs.append(n)

    drop_set: set[tuple[int, int]] = set()
    ground_items: list[dict[str, Any]] = []
    for g in snap.get("ground_items") or []:
        if not isinstance(g, dict):
            continue
        gx, gy, _ = _extract_xy_plane(g, plane)
        drop_set.add((gx, gy))
        ground_items.append(g)

    path_set: set[tuple[int, int]] = set()
    if route_tiles is not None:
        for pt in route_tiles:
            path_set.add((int(pt[0]), int(pt[1])))
    for pt in _extract_route_tiles(player.get("path_queue") or snap.get("route")):
        path_set.add(pt)

    source = snap.get("source", "unknown")
    connected = bool(snap.get("connected", False))
    logged_in = bool(snap.get("logged_in", False))
    tick = snap.get("tick", 0)
    world = snap.get("world")
    area_label = snap.get("area_label") or "Unknown"
    stale_str = _fmt_stale(snap.get("stale_ms"))

    conn_tag = "LIVE" if (connected and logged_in) else ("CONN" if connected else "OFFLINE")
    world_str = f"W{world}" if world is not None else "W-"
    header = (
        f"OSRS Terminal | src={source} ({conn_tag}) | {world_str} | tick={tick} | "
        f"stale={stale_str} | pos=({px},{py},P{plane}) [{area_label}]"
    )

    map_lines: list[str] = []
    map_lines.append("+" + "-" * grid_w + "+")
    # North is +y (top row)
    for row_idx in range(len(grid) - 1, -1, -1):
        wy = oy + row_idx
        row = grid[row_idx]
        row_chars: list[str] = []
        for col_idx in range(grid_w):
            wx = ox + col_idx
            flag = int(row[col_idx]) if col_idx < len(row) else 0
            coord = (wx, wy)
            if wx == px and wy == py:
                row_chars.append(_c("@", BOLD + GOLD, color=color))
            elif coord in npc_map:
                name = str(npc_map[coord].get("name") or "N")
                ch = name[0].upper() if name else "N"
                row_chars.append(_c(ch, BOLD + RED, color=color))
            elif coord in drop_set:
                row_chars.append(_c("*", BOLD + MAGENTA, color=color))
            elif coord in path_set:
                row_chars.append(_c("o", GOLD, color=color))
            else:
                row_chars.append(_tile_glyph(flag, color=color))
        map_lines.append("|" + "".join(row_chars) + "|")
    map_lines.append("+" + "-" * grid_w + "+")
    legend = "Legend: @ You  N NPC  * Drop  o Route  # Wall  ~ Water  | Edge"

    # Right-hand status panel
    side_lines: list[str] = []

    input_prompt = snap.get("input_prompt") or {}
    if isinstance(input_prompt, dict) and input_prompt.get("open"):
        p_title = str(input_prompt.get("title") or "Input")
        p_val = str(input_prompt.get("value") or "")
        side_lines.append(_c(f"[INPUT] {p_title}: {p_val}", BOLD + GOLD, color=color))

    combat = snap.get("combat") or {}
    if isinstance(combat, dict) and (combat.get("in_combat") or combat.get("attackers") or combat.get("recent_hitsplats")):
        attackers = combat.get("attackers") or []
        hitsplats = combat.get("recent_hitsplats") or []
        att_names = [
            str(a.get("name") or f"NPC#{a.get('id', '?')}") if isinstance(a, dict) else str(a)
            for a in attackers[:3]
        ]
        hit_parts = [
            f"{h.get('amount', h.get('damage', '?'))}" if isinstance(h, dict) else str(h)
            for h in hitsplats[-3:]
        ]
        summary_bits: list[str] = []
        if att_names:
            summary_bits.append(f"attackers={', '.join(att_names)}")
        if hit_parts:
            summary_bits.append(f"hits=[{', '.join(hit_parts)}]")
        detail = " | ".join(summary_bits) if summary_bits else "IN COMBAT"
        side_lines.append(_c(f"[COMBAT] {detail}", BOLD + RED, color=color))

    dismissibles = [d for d in (snap.get("dismissible_npcs") or []) if isinstance(d, dict)]
    if dismissibles:
        badges: list[str] = []
        for d in dismissibles[:2]:
            dname = d.get("name") or f"NPC#{d.get('id', '?')}"
            dx, dy, _ = _extract_xy_plane(d, plane)
            badges.append(f"{dname} @({dx},{dy}) [Dismiss]")
        side_lines.append(_c(f"[RANDOM EVENT] {'; '.join(badges)}", BOLD + MAGENTA, color=color))

    ui_modals = snap.get("ui_modals")
    if isinstance(ui_modals, dict) and ui_modals:
        modal_tags: list[str] = []
        if ui_modals.get("in_cutscene"):
            modal_tags.append("[CUTSCENE]")
        if ui_modals.get("quest_scroll_open"):
            modal_tags.append("[QUEST SCROLL]")
        if ui_modals.get("welcome_open"):
            modal_tags.append("[WELCOME]")
        poh_mode = ui_modals.get("poh_mode")
        if poh_mode and str(poh_mode).strip().lower() not in ("", "closed", "none"):
            modal_tags.append(f"[POH:{poh_mode}]")
        travel_mode = ui_modals.get("travel_ui") or ui_modals.get("active_travel_ui")
        if not travel_mode:
            t_ui = snap.get("travel_ui")
            if isinstance(t_ui, dict):
                travel_mode = t_ui.get("active_ui")
        if travel_mode and str(travel_mode).strip().lower() not in ("", "closed", "none"):
            modal_tags.append(f"[TRAVEL:{travel_mode}]")
        if modal_tags:
            side_lines.append(_c(" ".join(modal_tags), BOLD + GOLD, color=color))
    else:
        t_ui = snap.get("travel_ui")
        if isinstance(t_ui, dict):
            travel_mode = t_ui.get("active_ui")
            if travel_mode and str(travel_mode).strip().lower() not in ("", "closed", "none"):
                side_lines.append(_c(f"[TRAVEL:{travel_mode}]", BOLD + GOLD, color=color))

    side_lines.append(_c("[Player]", BOLD + CYAN, color=color))
    hp_val = player.get("hp", "-")
    hp_max = player.get("max_hp", "-")
    pr_val = player.get("prayer", "-")
    pr_max = player.get("max_prayer", "-")
    run_val = player.get("run_energy", "-")
    side_lines.append(f"  HP  {_fmt_bar(hp_val, hp_max)}  Pray {_fmt_bar(pr_val, pr_max, width=6)}")
    interacting = player.get("interacting")
    if isinstance(interacting, dict):
        interacting = interacting.get("name") or interacting.get("kind") or interacting.get("id")
    run_line = f"  Run {run_val}%"
    if interacting:
        run_line += f"  Target: {interacting}"
    side_lines.append(run_line)

    inv = snap.get("inventory") or []
    ge = snap.get("ge_offers") or []
    if inv or ge:
        active_ge = sum(1 for o in ge if isinstance(o, dict) and str(o.get("state", "")).upper() not in ("", "EMPTY"))
        side_lines.append(f"  Inv {len(inv)}/28  GE active {active_ge}")

    slayer = snap.get("slayer") if isinstance(snap.get("slayer"), dict) else (player.get("slayer") if isinstance(player.get("slayer"), dict) else None)
    if isinstance(slayer, dict) and int(slayer.get("remaining") or 0) > 0:
        rem = slayer.get("remaining")
        master = slayer.get("master_name") or f"Master#{slayer.get('master_id', '?')}"
        task_lbl = slayer.get("task_name") or f"task#{slayer.get('task_id', '?')}"
        side_lines.append(f"  Slayer: {rem} {task_lbl} ({master})")

    last_sel = snap.get("last_selection")
    if isinstance(last_sel, dict) and last_sel:
        opt = str(last_sel.get("option") or "").strip()
        tgt = str(last_sel.get("target") or "").strip()
        sel_tick = last_sel.get("tick")
        walk_tag = " [walk-only]" if last_sel.get("is_walk_only") else ""
        tick_tag = f" t={sel_tick}" if sel_tick is not None else ""
        label = f"{opt} {tgt}".strip() or str(last_sel.get("type") or "selection")
        side_lines.append(f"  Last: {label}{walk_tag}{tick_tag}")

    xp_drops = [d for d in (snap.get("recent_xp_drops") or []) if isinstance(d, dict)]
    if xp_drops:
        latest = xp_drops[-1]
        skill = latest.get("skill") or "XP"
        delta = latest.get("delta", latest.get("xp_delta", latest.get("amount")))
        delta_str = f"+{delta}" if delta is not None else ""
        total = latest.get("xp", latest.get("total_xp"))
        tot_str = f" (total {_fmt_gp(total)})" if total is not None else ""
        side_lines.append(f"  XP: {delta_str} {skill}{tot_str}".replace("  XP:  ", "  XP: "))

    vb_diffs = [d for d in (snap.get("recent_varbit_diffs") or []) if isinstance(d, dict)]
    if vb_diffs:
        lv = vb_diffs[-1]
        if lv.get("varbit_id") is not None:
            id_lbl = f"varbit #{lv['varbit_id']}"
        elif lv.get("varp_id") is not None:
            id_lbl = f"varp #{lv['varp_id']}"
        else:
            id_lbl = "varbit"
        t_lbl = f" t={lv['tick']}" if lv.get("tick") is not None else ""
        side_lines.append(f"  Varbit: {id_lbl} {lv.get('old_val', '?')}->{lv.get('new_val', '?')}{t_lbl}")

    menu = snap.get("menu") or {}
    if menu.get("open") or menu.get("first_action") or menu.get("entries"):
        side_lines.append(_c("[Menu]", BOLD + GOLD, color=color))
        first_action = menu.get("first_action")
        if first_action:
            side_lines.append(f"  1st: {first_action}")
        entries = menu.get("entries") or []
        for entry in entries[:3]:
            if isinstance(entry, dict):
                opt = entry.get("option", "")
                tgt = entry.get("target", "")
                side_lines.append(f"  - {opt} {tgt}".rstrip())
            else:
                side_lines.append(f"  - {entry}")

    dialogue = snap.get("dialogue") or {}
    if dialogue.get("open") or dialogue.get("text"):
        side_lines.append(_c("[Dialogue]", BOLD + MAGENTA, color=color))
        speaker = dialogue.get("speaker")
        text = str(dialogue.get("text") or "").replace("\n", " ")
        prefix = f"{speaker}: " if speaker else ""
        snippet = (prefix + text)[:68]
        if snippet:
            side_lines.append(f"  {snippet}")
        for idx, opt in enumerate(dialogue.get("options") or [], start=1):
            side_lines.append(f"  [{idx}] {opt}")

    if live_npcs:
        side_lines.append(_c("[Nearby NPCs]", BOLD + RED, color=color))
        sorted_npcs = sorted(
            live_npcs,
            key=lambda n: max(abs(_extract_xy_plane(n, plane)[0] - px), abs(_extract_xy_plane(n, plane)[1] - py)),
        )
        for n in sorted_npcs[:4]:
            nx, ny, _ = _extract_xy_plane(n, plane)
            dist = max(abs(nx - px), abs(ny - py))
            name = n.get("name") or f"NPC#{n.get('id', '?')}"
            cb = n.get("combat_level")
            cb_str = f" (lvl {cb})" if cb else ""
            side_lines.append(f"  {name}{cb_str} @({nx},{ny}) [{dist}t]")

    objects = [o for o in (snap.get("objects") or []) if isinstance(o, dict)]
    if objects:
        side_lines.append(_c("[Nearby Objects]", BOLD + GREEN, color=color))
        sorted_objs = sorted(
            objects,
            key=lambda o: max(abs(_extract_xy_plane(o, plane)[0] - px), abs(_extract_xy_plane(o, plane)[1] - py)),
        )
        for o in sorted_objs[:3]:
            ox_o, oy_o, _ = _extract_xy_plane(o, plane)
            dist = max(abs(ox_o - px), abs(oy_o - py))
            name = o.get("name") or f"Obj#{o.get('id', '?')}"
            acts = [a for a in (o.get("actions") or []) if a]
            act_str = f" [{', '.join(str(a) for a in acts[:2])}]" if acts else ""
            side_lines.append(f"  {name}{act_str} @({ox_o},{oy_o}) [{dist}t]")

    if ground_items:
        side_lines.append(_c("[Ground Items]", BOLD + MAGENTA, color=color))
        for g in ground_items[:2]:
            gx, gy, _ = _extract_xy_plane(g, plane)
            name = g.get("name") or f"Item#{g.get('id', '?')}"
            qty = g.get("qty", g.get("quantity", 1))
            side_lines.append(f"  {name} x{qty} @({gx},{gy})")

    sep_len = min(110, max(len(header), 60))
    out: list[str] = [
        _c("=" * sep_len, DIM, color=color),
        _c(header, BOLD + GOLD, color=color),
        _c("=" * sep_len, DIM, color=color),
    ]

    pad_left = " " * (grid_w + 2)
    total_rows = max(len(map_lines), len(side_lines))
    for i in range(total_rows):
        left = map_lines[i] if i < len(map_lines) else pad_left
        right = side_lines[i] if i < len(side_lines) else ""
        out.append(f"{left}  {right}".rstrip())
    out.append(_c(legend, DIM, color=color))

    raw_chat = snap.get("recent_chat") or []
    chat_lines: list[str] = []
    for c in raw_chat[-3:]:
        if not c:
            continue
        if isinstance(c, dict):
            ctext = str(c.get("text") or c.get("message") or "").strip()
            if not ctext:
                continue
            ctick = c.get("tick")
            ctype = c.get("type")
            prefix = f"[t{ctick}] " if ctick is not None else (f"[{ctype}] " if ctype else "")
            chat_lines.append(f"{prefix}{ctext}")
        else:
            chat_lines.append(str(c))
    if chat_lines:
        out.append(_c("Chat:", BOLD + CYAN, color=color))
        for cl in chat_lines:
            out.append(f"  {cl}")

    raw_events = snap.get("recent_events") or []
    events: list[str] = []
    for e in raw_events[-4:]:
        if not e:
            continue
        if isinstance(e, dict):
            events.append(str(e.get("message") or e.get("text") or e.get("event") or e))
        else:
            events.append(str(e))
    if events:
        out.append(_c("Events:", BOLD, color=color))
        for ev in events:
            out.append(f"  {ev}")

    return "\n".join(out)


# --- Human-readable formatters shared by REPL and CLI ---


def _summarize_substatus(name: str, val: Any) -> str:
    if not isinstance(val, dict):
        return str(val)
    parts: list[str] = []
    for k in ("available", "connected", "configured", "enabled"):
        if k in val and val[k] is not None:
            parts.append(f"{k}={val[k]}")
    for k in ("url", "port", "schema_version", "regions_decoded", "world_pois_stored", "path", "trace_file", "error"):
        if val.get(k) not in (None, ""):
            parts.append(f"{k}={val[k]}")
    if not parts:
        parts = [f"{k}={v}" for k, v in val.items() if v not in (None, "", [], {})]
    return ", ".join(parts) if parts else "n/a"


def format_health(health: dict[str, Any], snap: dict[str, Any] | None = None) -> str:
    lines: list[str] = []
    ok = health.get("ok", health.get("connected", False))
    src = health.get("source", snap.get("source") if snap else "unknown")
    lines.append(f"Status: {'OK' if ok else 'DEGRADED'} | source={src}")
    for key in ("mode", "connected", "logged_in", "tick", "world", "stale_ms", "rpc_url", "trace_file", "atlas_available"):
        if key in health and health[key] is not None:
            lines.append(f"  {key}: {health[key]}")
    for nested_key in ("rpc", "live_trace", "wikisync", "atlas"):
        if nested_key in health and health[nested_key] is not None:
            val = health[nested_key]
            if isinstance(val, dict):
                lines.append(f"  {nested_key}: {_summarize_substatus(nested_key, val)}")
            else:
                lines.append(f"  {nested_key}: {val}")
    if snap:
        player = snap.get("player") or {}
        px, py, plane = _extract_xy_plane(player)
        area = snap.get("area_label") or "Unknown"
        lines.append(f"  player: ({px}, {py}, P{plane}) [{area}] HP {player.get('hp', '-')}/{player.get('max_hp', '-')}")
    return "\n".join(lines)


def _fmt_entity_tags(item: dict[str, Any], *, fallback_dist: int | None = None) -> str:
    tags: list[str] = []
    if item.get("distance") is not None:
        tags.append(f"dist={item['distance']}t")
    elif fallback_dist is not None:
        tags.append(f"[{fallback_dist}t]")
    hull_pts = item.get("hull_points")
    if isinstance(hull_pts, list) and hull_pts:
        tags.append(f"pts={len(hull_pts)}")
    if item.get("is_moving"):
        tags.append("[MOVING]")
    if item.get("in_viewport") is False:
        tags.append("[OFFSCREEN]")
    return (" " + " ".join(tags)) if tags else ""


def format_entities(data: dict[str, Any], *, player_xy: tuple[int, int] | None = None) -> str:
    lines: list[str] = []
    perf_bits: list[str] = []
    if data.get("cache_hit") is not None:
        perf_bits.append(f"cache_hit={data['cache_hit']}")
    if data.get("build_us") is not None:
        perf_bits.append(f"build_us={data['build_us']}")
    if perf_bits:
        lines.append(f"Entities ({', '.join(perf_bits)}):")
    npcs = data.get("npcs") or []
    objs = data.get("objects") or []
    drops = data.get("ground_items") or []

    lines.append(f"NPCs ({len(npcs)}):")
    for n in npcs[:15]:
        nx, ny, _ = _extract_xy_plane(n)
        fallback_d = max(abs(nx - player_xy[0]), abs(ny - player_xy[1])) if player_xy else None
        tags = _fmt_entity_tags(n, fallback_dist=fallback_d)
        name = n.get("name") or f"NPC#{n.get('id', '?')}"
        cb = f" lvl {n['combat_level']}" if n.get("combat_level") else ""
        hp_tag = f" hp={n['health_pct']}%" if n.get("health_pct") is not None else ""
        lines.append(f"  - {name}{cb}{hp_tag} (id={n.get('id', '?')}) @({nx},{ny}){tags}")
    if not npcs:
        lines.append("  (none)")

    lines.append(f"Objects ({len(objs)}):")
    for o in objs[:15]:
        ox, oy, _ = _extract_xy_plane(o)
        fallback_d = max(abs(ox - player_xy[0]), abs(oy - player_xy[1])) if player_xy else None
        tags = _fmt_entity_tags(o, fallback_dist=fallback_d)
        name = o.get("name") or f"Obj#{o.get('id', '?')}"
        acts = ", ".join(str(a) for a in (o.get("actions") or []) if a)
        act_str = f" [{acts}]" if acts else ""
        lines.append(f"  - {name}{act_str} (id={o.get('id', '?')}) @({ox},{oy}){tags}")
    if not objs:
        lines.append("  (none)")

    lines.append(f"Ground Items ({len(drops)}):")
    for g in drops[:15]:
        gx, gy, _ = _extract_xy_plane(g)
        name = g.get("name") or f"Item#{g.get('id', '?')}"
        qty = g.get("qty", g.get("quantity", 1))
        lines.append(f"  - {name} x{qty} (id={g.get('id', '?')}) @({gx},{gy})")
    if not drops:
        lines.append("  (none)")
    return "\n".join(lines)


def format_inventory(snap: dict[str, Any]) -> str:
    inv = snap.get("inventory") or []
    equip = snap.get("equipment") or []
    lines = [f"Inventory ({len(inv)}/28):"]
    if not inv:
        lines.append("  (empty)")
    else:
        for item in inv:
            slot = item.get("slot", "?")
            name = item.get("name") or f"Item#{item.get('id', '?')}"
            qty = item.get("qty", item.get("quantity", 1))
            lines.append(f"  [{slot}] {name} x{qty}")
    if equip:
        lines.append(f"Equipment ({len(equip)}):")
        for item in equip:
            slot = item.get("slot", "?")
            name = item.get("name") or f"Item#{item.get('id', '?')}"
            qty = item.get("qty", item.get("quantity", 1))
            qty_str = f" x{qty}" if qty != 1 else ""
            lines.append(f"  [{slot}] {name}{qty_str}")
    return "\n".join(lines)


def _fmt_gp(val: Any) -> str:
    try:
        return f"{int(val):,}"
    except (TypeError, ValueError):
        return str(val)


def format_ge_offers(snap: dict[str, Any]) -> str:
    offers = snap.get("ge_offers") or []
    lines = [f"Grand Exchange Offers ({len(offers)}):"]
    if not offers:
        lines.append("  (none)")
        return "\n".join(lines)
    for o in offers:
        slot = o.get("slot", "?")
        state = str(o.get("state", "UNKNOWN"))
        name = o.get("name") or f"Item#{o.get('item_id', '?')}"
        sold = o.get("qty_sold", 0)
        total = o.get("total_qty", 0)
        price = _fmt_gp(o.get("price", 0))
        lines.append(f"  [{slot}] {state:<10} {name} {sold}/{total} @ {price} gp")
    return "\n".join(lines)


def format_pois(pois: list[dict[str, Any]]) -> str:
    if not pois:
        return "No matching POIs found."
    lines = [f"Nearest POIs ({len(pois)}):"]
    for idx, poi in enumerate(pois, start=1):
        kind_val = poi.get("kind") or poi.get("category")
        name = poi.get("name") or poi.get("label") or kind_val or "POI"
        px, py, plane = _extract_xy_plane(poi)
        dist = poi.get("distance", poi.get("dist", poi.get("chebyshev_tiles")))
        dist_str = f" ({dist} tiles)" if dist is not None else ""
        kind = f" [{kind_val}]" if kind_val else ""
        area = f" — {poi['area_label']}" if poi.get("area_label") else ""
        lines.append(f"  {idx}. {name}{kind} @({px},{py},P{plane}){dist_str}{area}")
    return "\n".join(lines)


def format_search_results(results: list[dict[str, Any]]) -> str:
    if not results:
        return "No Atlas matches found."
    lines = [f"Atlas Results ({len(results)}):"]
    for idx, r in enumerate(results, start=1):
        kind = r.get("kind") or r.get("type") or "entry"
        name = r.get("name") or r.get("title") or f"#{r.get('id', '?')}"
        rid = r.get("id")
        id_str = f" (id={rid})" if rid is not None else ""
        extra = ""
        if "x" in r and "y" in r:
            extra = f" @({r['x']},{r['y']},P{r.get('plane', 0)})"
        else:
            desc = r.get("summary") or r.get("subtitle") or r.get("snippet")
            if desc:
                extra = f" — {desc}"
                if r.get("subtitle") and r.get("snippet") and r["snippet"] != desc:
                    extra += f" ({r['snippet']})"
        lines.append(f"  {idx}. [{kind}] {name}{id_str}{extra}")
    return "\n".join(lines)


def _fmt_poi_brief(poi: Any) -> str:
    if not isinstance(poi, dict):
        return str(poi)
    name = poi.get("name") or poi.get("category") or poi.get("kind") or "POI"
    px, py, plane = _extract_xy_plane(poi)
    dist = poi.get("dist", poi.get("distance"))
    dist_str = f" ({dist}t)" if dist is not None else ""
    area = f" [{poi['area_label']}]" if poi.get("area_label") else ""
    return f"{name} @({px},{py},P{plane}){dist_str}{area}"


def format_tile(tile: dict[str, Any]) -> str:
    x = tile.get("x", "?")
    y = tile.get("y", "?")
    plane = tile.get("plane", 0)
    lines = [f"Tile ({x}, {y}, P{plane}):"]
    for key in ("area", "area_label", "region_id", "walkable", "blocks_projectile", "collision_flags_hex", "flags", "collision_flag"):
        if key in tile and tile[key] is not None:
            lines.append(f"  {key}: {tile[key]}")
    flag_names = tile.get("collision_flag_names")
    if flag_names:
        lines.append(f"  collision_flag_names: {', '.join(str(f) for f in flag_names)}")
    safespot = tile.get("safespot")
    if isinstance(safespot, dict) and safespot:
        active = [k for k, v in safespot.items() if v]
        lines.append(f"  safespot: {', '.join(active) if active else 'none'}")
    elif safespot is not None:
        lines.append(f"  safespot: {safespot}")
    nearby_pois = tile.get("nearby_pois")
    if isinstance(nearby_pois, list) and nearby_pois:
        summary = "; ".join(_fmt_poi_brief(p) for p in nearby_pois[:4])
        if len(nearby_pois) > 4:
            summary += f" (+{len(nearby_pois) - 4} more)"
        lines.append(f"  nearby_pois ({len(nearby_pois)}): {summary}")
    if tile.get("nearest_bank"):
        lines.append(f"  nearest_bank: {_fmt_poi_brief(tile['nearest_bank'])}")
    if tile.get("nearest_altar"):
        lines.append(f"  nearest_altar: {_fmt_poi_brief(tile['nearest_altar'])}")
    for key in ("objects", "npcs", "pois"):
        if tile.get(key):
            lines.append(f"  {key}: {tile[key]}")
    if len(lines) == 1:
        for k, v in tile.items():
            if k not in ("x", "y", "plane"):
                lines.append(f"  {k}: {v}")
    return "\n".join(lines)


def _fmt_coord(val: Any) -> str:
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        plane = f", P{val[2]}" if len(val) >= 3 else ""
        return f"({val[0]}, {val[1]}{plane})"
    return str(val)


def format_route(route: dict[str, Any]) -> str:
    ok = bool(route.get("ok", True))
    dest_label = route.get("dest_label") or route.get("destination")
    if not dest_label:
        raw_dest = route.get("dest")
        dest_label = _fmt_coord(raw_dest) if raw_dest is not None else "?"

    tiles = _extract_route_tiles(route)
    dist_val = route.get("distance_tiles")
    if dist_val is None:
        dist_val = route.get("distance")
    if dist_val is None and isinstance(route.get("steps"), int):
        dist_val = route["steps"]
    if dist_val is None:
        dist_val = max(0, len(tiles) - 1) if len(tiles) > 1 else len(tiles)

    method = f" via {route['method']}" if route.get("method") else ""
    eta_parts: list[str] = []
    if route.get("estimated_ticks") is not None:
        eta_parts.append(f"{route['estimated_ticks']}t")
    if route.get("estimated_seconds") is not None:
        eta_parts.append(f"~{route['estimated_seconds']}s")
    eta_str = f", {' / '.join(eta_parts)}" if eta_parts else ""

    status_str = f"OK ({dist_val} tiles{eta_str}{method})" if ok else "UNREACHABLE"
    lines = [f"Route -> {dest_label}: {status_str}"]

    start_val = route.get("start") if route.get("start") is not None else route.get("from")
    end_val = route.get("dest") if route.get("dest") is not None else route.get("to")
    if start_val is not None and end_val is not None:
        lines.append(f"  from: {_fmt_coord(start_val)} -> {_fmt_coord(end_val)}")
    elif start_val is not None:
        lines.append(f"  from: {_fmt_coord(start_val)}")
    elif end_val is not None:
        lines.append(f"  to: {_fmt_coord(end_val)}")

    if not ok and route.get("error"):
        lines.append(f"  error: {route['error']}")
    if not ok and route.get("known_landmarks"):
        lines.append(f"  landmarks: {', '.join(str(x) for x in route['known_landmarks'])}")
    if route.get("message"):
        lines.append(f"  note: {route['message']}")

    obstacles = [o for o in (route.get("obstacles") or []) if isinstance(o, dict)]
    if obstacles:
        lines.append(f"  obstacles ({len(obstacles)}):")
        for obs in obstacles[:8]:
            okind = obs.get("kind") or "obstacle"
            oact = obs.get("action") or "Interact"
            oname = obs.get("name") or f"Obj#{obs.get('id', '?')}"
            oid = f" (id={obs['id']})" if obs.get("id") is not None else ""
            otile = _fmt_coord(obs["tile"]) if obs.get("tile") is not None else ""
            tile_part = f" @{otile}" if otile else ""
            lines.append(f"    - [{okind}] {oact} {oname}{oid}{tile_part}")

    raw_steps = route.get("steps")
    if isinstance(raw_steps, list) and raw_steps and all(isinstance(s, str) for s in raw_steps):
        lines.append("  steps:")
        for idx, step in enumerate(raw_steps[:8], start=1):
            lines.append(f"    {idx}. {step}")
        if len(raw_steps) > 8:
            lines.append(f"    ... (+{len(raw_steps) - 8} more)")
    elif tiles:
        preview = " -> ".join(f"({x},{y})" for x, y in tiles[:6])
        if len(tiles) > 6:
            preview += f" ... ({tiles[-1][0]},{tiles[-1][1]})"
        lines.append(f"  path: {preview}")
    return "\n".join(lines)


def format_ge_price(price: dict[str, Any]) -> str:
    item_id = price.get("item_id", price.get("id"))
    id_suffix = f" (#{item_id})" if item_id is not None else ""
    name = price.get("name") or price.get("item") or price.get("query") or (f"Item#{item_id}" if item_id is not None else "Unknown item")
    high = price.get("high")
    low = price.get("low")
    src = price.get("source", "wiki")
    lines = [f"GE Price: {name}{id_suffix} (source={src})"]
    if high is not None:
        lines.append(f"  insta-buy (high):  {_fmt_gp(high)} gp")
    if low is not None:
        lines.append(f"  insta-sell (low):  {_fmt_gp(low)} gp")
    if price.get("ge_tax") is not None:
        lines.append(f"  ge_tax:            {_fmt_gp(price['ge_tax'])} gp")
    if price.get("net_margin_gp") is not None:
        try:
            lines.append(f"  net_margin:        {int(price['net_margin_gp']):+,} gp")
        except (TypeError, ValueError):
            lines.append(f"  net_margin:        {price['net_margin_gp']} gp")
    elif high is not None and low is not None:
        try:
            lines.append(f"  margin:            {int(high) - int(low):+,} gp")
        except (TypeError, ValueError):
            pass
    if price.get("high_alch"):
        lines.append(f"  high_alch:         {_fmt_gp(price['high_alch'])} gp")
    if price.get("warning"):
        lines.append(f"  warning: {price['warning']}")
    if price.get("note"):
        lines.append(f"  note: {price['note']}")
    if price.get("error"):
        lines.append(f"  error: {price['error']}")
    return "\n".join(lines)


def parse_tile_arg(raw: Any) -> tuple[int, int, int] | None:
    """Parse `'X,Y,P'`, `'X,Y'`, or `[x, y, p]` into `(x, y, plane)`."""
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        if len(raw) not in (2, 3):
            raise ValueError("tile must have 2 or 3 integer coordinates")
        return (int(raw[0]), int(raw[1]), int(raw[2]) if len(raw) == 3 else 0)
    text = str(raw).strip()
    if not text:
        return None
    parts = [p.strip() for p in text.replace(" ", ",").split(",") if p.strip()]
    if len(parts) not in (2, 3):
        raise ValueError(f"Invalid tile {raw!r}; expected X,Y or X,Y,P")
    return (int(parts[0]), int(parts[1]), int(parts[2]) if len(parts) == 3 else 0)


def parse_tiles_list(raw: Any, *, max_tiles: int = 32) -> list[tuple[int, int] | tuple[int, int, int]]:
    """Parse 1..`max_tiles` world tile specs (`x,y`, `x,y,p`, or `[x, y[, p]]`)."""
    items: list[Any]
    if isinstance(raw, str):
        items = [seg.strip() for seg in raw.split(";") if seg.strip()]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise ValueError("tiles must be a list of tile coordinates or semicolon-separated string")

    if not items:
        raise ValueError("At least 1 tile is required")
    if len(items) > max_tiles:
        raise ValueError(f"At most {max_tiles} tiles allowed (got {len(items)})")

    parsed: list[tuple[int, int] | tuple[int, int, int]] = []
    for item in items:
        if isinstance(item, (list, tuple)):
            if len(item) == 2:
                parsed.append((int(item[0]), int(item[1])))
            elif len(item) == 3:
                parsed.append((int(item[0]), int(item[1]), int(item[2])))
            else:
                raise ValueError(f"Invalid tile tuple {item!r}; expected [x, y] or [x, y, plane]")
        else:
            text = str(item).strip()
            parts = [p.strip() for p in text.split(",") if p.strip()]
            if len(parts) == 2:
                parsed.append((int(parts[0]), int(parts[1])))
            elif len(parts) == 3:
                parsed.append((int(parts[0]), int(parts[1]), int(parts[2])))
            else:
                raise ValueError(f"Invalid tile {item!r}; expected x,y or x,y,p")
    return parsed


def invoke_scorecard(
    backend: Any,
    *,
    duration_s: float = 10.0,
    poll_interval_ms: int = 500,
    out_jsonl: str | None = None,
    replay_dir: str | None = None,
    target_npc: str | None = None,
) -> dict[str, Any]:
    """Run Watcher anomaly scorecard against `backend`."""
    override = getattr(backend, "run_scorecard", None)
    if callable(override):
        return override(
            duration_s=duration_s,
            poll_interval_ms=poll_interval_ms,
            out_jsonl=out_jsonl,
            replay_dir=replay_dir,
            target_npc=target_npc,
        )
    from .scorecard import run_scorecard

    return run_scorecard(
        backend,
        duration_s=duration_s,
        poll_interval_ms=poll_interval_ms,
        out_jsonl=out_jsonl,
        replay_dir=replay_dir,
        target_npc=target_npc,
    )


def invoke_npc_replay(
    trace_path: str,
    target: str,
    *,
    radius: int = 12,
    max_lines: int = 200000,
    backend: Any | None = None,
) -> dict[str, Any]:
    """Validate `trace_path` as an existing regular file and run NPC targeting replay."""
    from pathlib import Path

    p = Path(trace_path).expanduser()
    if not p.is_file():
        raise ValueError(f"Trace path does not exist or is not a regular file: {trace_path!r}")
    tgt = str(target).strip()
    if not tgt:
        raise ValueError("Missing required target NPC name")

    override = getattr(backend, "replay_npc_targeting", None) if backend is not None else None
    if callable(override):
        return override(str(p), tgt, radius=int(radius), max_lines=int(max_lines))

    from .scorecard import load_trace_frames, replay_npc_targeting

    frames = load_trace_frames(p, max_lines=int(max_lines))
    return replay_npc_targeting(frames, tgt, radius=int(radius))


ALPHA_CATEGORIES = ("all", "flips", "high_alch", "decanting", "sets", "processing_and_clues")


def invoke_alpha_scan(
    *,
    budget_gp: int = 15_000_000,
    category: str = "all",
    offline: bool = False,
    limit: int = 10,
    backend: Any | None = None,
) -> dict[str, Any]:
    """Validate parameters and invoke `osrs_terminal.alpha_scout.run_alpha_scan`."""
    cat = str(category).strip().lower()
    if cat not in ALPHA_CATEGORIES:
        raise ValueError(f"Invalid alpha category {category!r}; expected one of {', '.join(ALPHA_CATEGORIES)}")
    budget = int(budget_gp)
    if budget < 0:
        raise ValueError("budget_gp must be non-negative")
    lim = int(limit)
    if lim < 1:
        raise ValueError("limit must be >= 1")

    override = getattr(backend, "run_alpha_scan", None) if backend is not None else None
    if callable(override):
        return override(budget_gp=budget, category=cat, offline=bool(offline), limit=lim)

    from .alpha_scout import run_alpha_scan

    return run_alpha_scan(budget_gp=budget, category=cat, offline=bool(offline), limit=lim)


def invoke_record_transcript(
    backend: Any,
    *,
    duration_s: float = 30.0,
    poll_interval_ms: int = 600,
    out_log: str | None = None,
    out_jsonl: str | None = None,
) -> dict[str, Any]:
    """Run RSProx-style diff-only per-tick transcript recorder against `backend`."""
    override = getattr(backend, "record_transcript", None)
    if callable(override):
        return override(
            duration_s=duration_s,
            poll_interval_ms=poll_interval_ms,
            out_log=out_log,
            out_jsonl=out_jsonl,
        )
    from .transcript import record_transcript

    return record_transcript(
        backend,
        duration_s=duration_s,
        poll_interval_ms=poll_interval_ms,
        out_log=out_log,
        out_jsonl=out_jsonl,
    )


def format_player_state(data: dict[str, Any]) -> str:
    player = data.get("player") if isinstance(data.get("player"), dict) else data
    px, py, plane = _extract_xy_plane(player)
    area = data.get("area_label") or player.get("area_label") or "Unknown"
    tick = data.get("tick", "-")
    src = data.get("source", "unknown")
    move_tags: list[str] = []
    if player.get("is_running") is not None:
        move_tags.append("RUN" if player.get("is_running") else "WALK")
    if player.get("dest_remaining") is not None:
        move_tags.append(f"dest_rem={player['dest_remaining']}")
    anim = player.get("animation")
    if anim not in (None, -1):
        move_tags.append(f"ANIM={anim}")
    elif player.get("is_idle") is True or player.get("idle_ticks") is not None:
        idle_t = player.get("idle_ticks", 0)
        move_tags.append(f"IDLE({idle_t}t)")
    tag_suffix = f" [{' '.join(move_tags)}]" if move_tags else ""
    lines = [f"Player ({src}, tick={tick}): ({px}, {py}, P{plane}) [{area}]{tag_suffix}"]
    lines.append(
        f"  HP {player.get('hp', '-')}/{player.get('max_hp', '-')} | "
        f"Pray {player.get('prayer', '-')}/{player.get('max_prayer', '-')} | "
        f"Run {player.get('run_energy', '-')}%"
    )
    interacting = player.get("interacting")
    if isinstance(interacting, dict):
        interacting = interacting.get("name") or interacting.get("kind") or interacting.get("id")
    if interacting:
        lines.append(f"  interacting: {interacting}")
    if player.get("animation") not in (None, -1):
        lines.append(f"  animation: {player['animation']}")
    if player.get("destination"):
        lines.append(f"  destination: {_fmt_coord(player['destination'])}")
    combat = data.get("combat")
    if isinstance(combat, dict) and combat.get("in_combat"):
        lines.append(f"  combat: in_combat=True attackers={len(combat.get('attackers') or [])}")
    slayer = data.get("slayer") if isinstance(data.get("slayer"), dict) else (player.get("slayer") if isinstance(player.get("slayer"), dict) else None)
    if isinstance(slayer, dict) and (int(slayer.get("remaining") or 0) > 0 or int(slayer.get("task_id") or 0) > 0):
        rem = slayer.get("remaining", 0)
        master = slayer.get("master_name") or f"Master#{slayer.get('master_id', '?')}"
        task_lbl = slayer.get("task_name") or f"task#{slayer.get('task_id', '?')}"
        lines.append(f"  slayer: {rem} remaining ({task_lbl}, master={master})")
    return "\n".join(lines)


def format_dialogue_state(data: dict[str, Any]) -> str:
    dlg = data.get("dialogue") if isinstance(data.get("dialogue"), dict) else data
    is_open = bool(dlg.get("open"))
    kind = dlg.get("kind")
    kind_tag = f" [{str(kind).upper()}]" if kind else ""
    meta_bits: list[str] = []
    if dlg.get("widget_group") is not None:
        meta_bits.append(f"group={dlg['widget_group']}")
    if dlg.get("dialogue_hash"):
        meta_bits.append(f"hash={dlg['dialogue_hash']}")
    if dlg.get("is_please_wait"):
        meta_bits.append("please_wait=True")
    meta_str = f" ({', '.join(meta_bits)})" if meta_bits else ""
    lines = [f"Dialogue: {'OPEN' if is_open else 'closed'}{kind_tag}{meta_str}"]
    if dlg.get("speaker"):
        lines.append(f"  speaker: {dlg['speaker']}")
    if dlg.get("text"):
        lines.append(f"  text: {str(dlg['text']).replace(chr(10), ' ')}")
    opt_items = dlg.get("option_items")
    if isinstance(opt_items, list) and opt_items:
        for idx, item in enumerate(opt_items, start=1):
            if isinstance(item, dict):
                key = item.get("key", item.get("index", idx))
                text = item.get("text", "")
                box = f" box={item['box']}" if item.get("box") else ""
                lines.append(f"  [{key}] {text}{box}")
            else:
                lines.append(f"  [{idx}] {item}")
    else:
        for idx, opt in enumerate(dlg.get("options") or [], start=1):
            lines.append(f"  [{idx}] {opt}")
    prompt = data.get("input_prompt")
    if isinstance(prompt, dict) and prompt.get("open"):
        lines.append(f"  [INPUT] {prompt.get('title', 'Prompt')}: {prompt.get('value', '')}")
    return "\n".join(lines)


def format_dialogue_next(result: dict[str, Any]) -> str:
    status = str(result.get("status") or "unknown")
    action = str(result.get("action") or "none")
    key = result.get("key")
    key_str = f" key={key}" if key is not None else ""
    box = result.get("click_box")
    box_str = f" box={box}" if box is not None else ""
    lines = [f"Dialogue Next: {status} | action={action}{key_str}{box_str}"]
    if result.get("matched_option"):
        lines.append(f"  matched_option: {result['matched_option']}")
    opts = result.get("options")
    if isinstance(opts, list) and opts:
        lines.append("  options:")
        for idx, opt in enumerate(opts, start=1):
            if isinstance(opt, dict):
                okey = opt.get("key", opt.get("index", idx))
                lines.append(f"    [{okey}] {opt.get('text', '')}")
            else:
                lines.append(f"    [{idx}] {opt}")
    rec_wait = result.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    pred = result.get("prediction")
    if isinstance(pred, dict) and pred:
        bits = [f"{k}={v}" for k, v in pred.items() if v not in (None, [], {})]
        if bits:
            lines.append(f"  prediction: {', '.join(bits)}")
    dlg = result.get("dialogue")
    if isinstance(dlg, dict) and (dlg.get("speaker") or dlg.get("text") or dlg.get("kind")):
        spk = f"{dlg['speaker']}: " if dlg.get("speaker") else ""
        ktag = f"[{str(dlg['kind']).upper()}] " if dlg.get("kind") else ""
        txt = str(dlg.get("text") or "").replace("\n", " ")[:80]
        lines.append(f"  dialogue: {ktag}{spk}{txt}".rstrip())
    return "\n".join(lines)


def format_menu_state(data: dict[str, Any]) -> str:
    menu = data.get("menu") if isinstance(data.get("menu"), dict) else data
    is_open = bool(menu.get("open"))
    entries = menu.get("entries") or []
    lines = [f"Menu: {'OPEN' if is_open else 'closed'} ({len(entries)} entries)"]
    if menu.get("first_action"):
        lines.append(f"  first_action: {menu['first_action']}")
    first_entry = menu.get("first_entry")
    if isinstance(first_entry, dict) and first_entry:
        lines.append(
            f"  first_entry: {first_entry.get('option', '')} {first_entry.get('target', '')}".rstrip()
            + (" [walk-only]" if first_entry.get("is_walk_only") else "")
        )
    for idx, entry in enumerate(entries[:12], start=1):
        if isinstance(entry, dict):
            opt = entry.get("option", "")
            tgt = entry.get("target", "")
            row_box = f" box={entry['row_box']}" if entry.get("row_box") else ""
            lines.append(f"  {idx}. {opt} {tgt}".rstrip() + row_box)
        else:
            lines.append(f"  {idx}. {entry}")
    return "\n".join(lines)


def format_varbits(data: dict[str, Any]) -> str:
    vb = data.get("varbits") if isinstance(data.get("varbits"), dict) else {}
    src = data.get("source", "unknown")
    lines = [f"Varbits ({len(vb)}, source={src}):"]
    if not vb:
        lines.append("  (none)")
    else:
        for k in sorted(vb, key=lambda x: int(x) if str(x).isdigit() else str(x)):
            lines.append(f"  {k}: {vb[k]}")
    return "\n".join(lines)


def format_vars_state(data: dict[str, Any]) -> str:
    vb = data.get("varbits") if isinstance(data.get("varbits"), dict) else {}
    vp = data.get("varps") if isinstance(data.get("varps"), dict) else {}
    src = data.get("source", "unknown")
    tick = data.get("tick", 0)
    logged_in = bool(data.get("logged_in", False))
    session_id = data.get("session_id")
    header = f"Vars (varbits={len(vb)}, varps={len(vp)}, tick={tick}, logged_in={logged_in}, source={src})"
    if session_id:
        header += f" [session={session_id}]"
    lines = [header, "  varbits:"]
    if not vb:
        lines.append("    (none)")
    else:
        for k in sorted(vb, key=lambda x: int(x) if str(x).isdigit() else str(x)):
            lines.append(f"    {k}: {vb[k]}")
    lines.append("  varps:")
    if not vp:
        lines.append("    (none)")
    else:
        for k in sorted(vp, key=lambda x: int(x) if str(x).isdigit() else str(x)):
            lines.append(f"    {k}: {vp[k]}")
    return "\n".join(lines)


def format_wait_result(data: dict[str, Any]) -> str:
    matched = bool(data.get("matched"))
    pred = data.get("predicate") or "none"
    elapsed = data.get("elapsed_ms", 0)
    st = data.get("start_tick", "-")
    et = data.get("end_tick", "-")
    lines = [f"Wait: {'MATCHED' if matched else 'TIMEOUT'} ({pred}) in {elapsed}ms | tick {st}->{et}"]
    if data.get("start_tile") is not None and data.get("end_tile") is not None:
        lines.append(f"  tile: {_fmt_coord(data['start_tile'])} -> {_fmt_coord(data['end_tile'])}")
    deltas = data.get("deltas")
    if isinstance(deltas, dict) and deltas:
        for k, v in deltas.items():
            if v not in (None, False, [], {}):
                lines.append(f"  {k}: {v}")
    return "\n".join(lines)


def format_scorecard(data: dict[str, Any]) -> str:
    anomalies = data.get("anomalies") or []
    lines = [
        f"Scorecard: {data.get('elapsed_s', 0)}s | samples={data.get('samples', 0)} | "
        f"ticks={data.get('ticks_observed', 0)} | anomalies={len(anomalies)}"
    ]
    for k in (
        "moving_ticks",
        "moving_ratio",
        "stationary_streak_s",
        "stops_gt5s",
        "inter_hop_gap_p50_s",
        "inter_hop_gap_max_s",
        "walk_instead_of_talk_count",
        "focus_loss_count",
        "stale_sample_count",
        "combat_hits_taken",
        "dismissible_events_seen",
        "rpc_p50_ms",
    ):
        if k in data and data[k] is not None:
            lines.append(f"  {k}: {data[k]}")
    enc = data.get("npc_encounter")
    if isinstance(enc, dict) and enc:
        tname = enc.get("target_name", "?")
        reached = bool(enc.get("reached_dialogue"))
        r2d = enc.get("room_to_dialogue_s")
        r2d_str = f"{r2d}s" if r2d is not None else "n/a"
        lines.append(
            f"  npc_encounter ({tname}): reached_dialogue={reached} | "
            f"room_to_dialogue_s={r2d_str} | cancel_count={enc.get('cancel_count', 0)} | "
            f"walk_instead_of_talk_count={enc.get('walk_instead_of_talk_count', 0)}"
        )
    if anomalies:
        lines.append("  anomalies:")
        for a in anomalies[:10]:
            if isinstance(a, dict):
                kind = a.get("kind") or a.get("type") or "anomaly"
                detail = a.get("detail") or a.get("message") or ""
                lines.append(f"    - {kind}: {detail}".rstrip(": "))
            else:
                lines.append(f"    - {a}")
    return "\n".join(lines)


def format_npc_replay(report: dict[str, Any]) -> str:
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else report
    target = summary.get("target_name") or report.get("target_name") or "?"
    reached = bool(summary.get("reached_dialogue", report.get("reached_dialogue", False)))
    entered = bool(summary.get("entered_room", report.get("entered_room", False)))
    r2d = report.get("room_to_dialogue_s", summary.get("room_to_dialogue_s"))
    r2d_str = f"{r2d}s" if r2d is not None else "n/a"
    cancels = report.get("cancel_count", summary.get("cancel_count", 0))
    walks = report.get("walk_instead_of_talk_count", summary.get("walk_instead_of_talk_count", 0))
    attempts = summary.get("total_attempts", report.get("total_attempts", 0))

    lines = [
        f"NPC Replay ({target}): entered_room={entered} | reached_dialogue={reached} | room_to_dialogue_s={r2d_str}",
        f"  attempts={attempts} | cancel_count={cancels} | walk_instead_of_talk_count={walks}",
    ]
    for key in ("wrong_target_count", "off_screen_samples", "moving_samples"):
        val = summary.get(key, report.get(key))
        if val is not None:
            lines.append(f"  {key}: {val}")

    causes = report.get("failure_causes")
    if isinstance(causes, dict) and causes:
        cause_str = ", ".join(f"{k}={v}" for k, v in sorted(causes.items()))
        lines.append(f"  failure_causes: {cause_str}")

    verified = report.get("verified_named_row_selection", summary.get("verified_named_row_selection"))
    if isinstance(verified, dict) and verified:
        opt = verified.get("option", "")
        tgt = verified.get("target", "")
        tick = verified.get("tick", "-")
        lines.append(f"  verified_selection: {opt} {tgt}".rstrip() + f" (tick={tick})")

    failed = report.get("failed_attempts") or []
    if failed:
        lines.append(f"  failed_attempts ({len(failed)}):")
        for f_item in failed[:5]:
            if isinstance(f_item, dict):
                lines.append(
                    f"    - tick={f_item.get('tick', '-')} cause={f_item.get('cause', '?')}"
                    + (f" ({f_item.get('option', '')} {f_item.get('target', '')})".rstrip() if (f_item.get("option") or f_item.get("target")) else "")
                )
            else:
                lines.append(f"    - {f_item}")
    return "\n".join(lines)


def format_projections(res: dict[str, Any]) -> str:
    items = res.get("projections") or res.get("tiles") or []
    exact = res.get("exact")
    src = res.get("source", "unknown")
    exact_str = f"exact={exact}" if exact is not None else "exact=unknown"
    lines = [f"Projections ({len(items)}, {exact_str}, source={src}):"]
    if not items:
        lines.append("  (none)")
        return "\n".join(lines)
    for idx, p in enumerate(items, start=1):
        if not isinstance(p, dict):
            lines.append(f"  {idx}. {p}")
            continue
        tile = _fmt_coord(p["tile"]) if p.get("tile") is not None else f"({p.get('x', '?')}, {p.get('y', '?')}, P{p.get('plane', 0)})"
        bits: list[str] = []
        if p.get("distance") is not None:
            bits.append(f"dist={p['distance']}t")
        if p.get("in_scene") is False:
            bits.append("[OUT_OF_SCENE]")
        if p.get("minimap_point") is not None:
            bits.append(f"minimap={p['minimap_point']}")
        elif p.get("on_minimap") is False:
            bits.append("minimap=off")
        if p.get("canvas_point") is not None:
            bits.append(f"canvas={p['canvas_point']}")
        elif p.get("in_viewport") is False:
            bits.append("[OFFSCREEN]")
        lines.append(f"  {idx}. {tile}" + (f" | {' '.join(bits)}" if bits else ""))
    return "\n".join(lines)


def format_next_hop(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    dest_label = res.get("dest_label") or res.get("destination") or (
        _fmt_coord(res["dest"]) if res.get("dest") is not None else "?"
    )
    lines = [f"Next Hop -> {dest_label}: {status}"]
    if res.get("remaining_tiles_to_goal") is not None:
        lines.append(f"  remaining_to_goal: {res['remaining_tiles_to_goal']} tiles")
    if res.get("dest_remaining") is not None:
        lead = f" (lead={res['lead_tiles']})" if res.get("lead_tiles") is not None else ""
        lines.append(f"  dest_remaining: {res['dest_remaining']} tiles{lead}")
    if res.get("waypoint") is not None:
        lines.append(f"  waypoint: {_fmt_coord(res['waypoint'])}")
    proj = res.get("projection")
    if isinstance(proj, dict) and proj:
        bits: list[str] = []
        if proj.get("minimap_point") is not None:
            bits.append(f"minimap={proj['minimap_point']}")
        if proj.get("canvas_point") is not None:
            bits.append(f"canvas={proj['canvas_point']}")
        if proj.get("on_minimap") is not None:
            bits.append(f"on_minimap={proj['on_minimap']}")
        if proj.get("in_viewport") is not None:
            bits.append(f"in_viewport={proj['in_viewport']}")
        if proj.get("exact") is not None:
            bits.append(f"exact={proj['exact']}")
        if bits:
            lines.append(f"  projection: {', '.join(bits)}")
    obs = res.get("obstacle")
    if isinstance(obs, dict) and obs:
        oact = obs.get("action") or "Interact"
        oname = obs.get("name") or f"Obj#{obs.get('id', '?')}"
        otile = _fmt_coord(obs["tile"]) if obs.get("tile") is not None else "?"
        lines.append(f"  obstacle: {oact} {oname} @{otile}")
    if res.get("reason"):
        lines.append(f"  reason: {res['reason']}")
    if res.get("error"):
        lines.append(f"  error: {res['error']}")
    if res.get("recommended_wait"):
        rec_wait = res.get("recommended_wait")
        if isinstance(rec_wait, list) and rec_wait:
            lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_inventory_state(res: dict[str, Any]) -> str:
    inv = res.get("inventory") or []
    meta = res.get("inventory_meta") if isinstance(res.get("inventory_meta"), dict) else {}
    used = meta.get("used_slots", len(inv))
    free = meta.get("free_slots", max(0, 28 - int(used)))
    tab = res.get("active_tab")
    src = res.get("source", "unknown")
    tab_str = f", tab={tab}" if tab is not None else ""
    lines = [f"Inventory ({used}/28, free={free}{tab_str}, source={src}):"]
    if not inv:
        lines.append("  (empty)")
        return "\n".join(lines)
    for item in inv:
        if not isinstance(item, dict):
            lines.append(f"  {item}")
            continue
        slot = item.get("slot", "?")
        name = item.get("name") or f"Item#{item.get('id', '?')}"
        qty = item.get("qty", item.get("quantity", 1))
        acts = [str(a) for a in (item.get("actions") or []) if a]
        act_str = f" [{', '.join(acts[:3])}]" if acts else ""
        box_str = f" box={item['box']}" if item.get("box") else ""
        lines.append(f"  [{slot}] {name} x{qty}{act_str}{box_str}")
    return "\n".join(lines)


def format_inv_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    op = str(res.get("op") or "?")
    lines = [f"Inv Next ({op}): {status}"]
    if res.get("item_name") or res.get("item_id") is not None:
        name = res.get("item_name") or f"Item#{res.get('item_id')}"
        qty = res.get("qty")
        qty_str = f" x{qty}" if qty is not None else ""
        slot = res.get("slot")
        slot_str = f" slot={slot}" if slot is not None else ""
        lines.append(f"  item: {name}{qty_str}{slot_str}")
    if res.get("action_verb"):
        shift = " [shift-click]" if res.get("shift_click") else ""
        lines.append(f"  action: {res['action_verb']}{shift}")
    if res.get("slot_box") is not None:
        lines.append(f"  slot_box: {res['slot_box']}")
    if res.get("target_slot") is not None or res.get("target_slot_box") is not None:
        lines.append(f"  target: slot={res.get('target_slot')} box={res.get('target_slot_box')}")
    if res.get("key") is not None or res.get("tab_box") is not None:
        lines.append(f"  switch_tab: key={res.get('key')} tab_box={res.get('tab_box')}")
    if res.get("source_already_selected"):
        lines.append("  source_already_selected: True")
    if res.get("warning"):
        lines.append(f"  warning: {res['warning']}")
    batch = res.get("batch_slots")
    if isinstance(batch, list) and batch:
        preview = ", ".join(str(b.get("slot", b) if isinstance(b, dict) else b) for b in batch[:10])
        if len(batch) > 10:
            preview += f", ... (+{len(batch) - 10})"
        lines.append(f"  batch_slots ({len(batch)}): [{preview}]")
    pairs = res.get("batch_pairs")
    if isinstance(pairs, list) and pairs:
        p_preview = ", ".join(f"{p.get('source_slot')}->{p.get('target_slot')}" for p in pairs[:8] if isinstance(p, dict))
        if len(pairs) > 8:
            p_preview += f", ... (+{len(pairs) - 8})"
        lines.append(f"  batch_pairs ({len(pairs)}): [{p_preview}]")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_object_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    lines = [f"Object Next: {status}"]
    obj = res.get("object")
    if isinstance(obj, dict) and obj:
        oname = obj.get("name") or f"Obj#{obj.get('id', '?')}"
        oid = f" (id={obj['id']})" if obj.get("id") is not None else ""
        otile = _fmt_coord(obj["tile"]) if obj.get("tile") is not None else f"({obj.get('x', '?')}, {obj.get('y', '?')})"
        dist = res.get("distance", obj.get("distance"))
        dist_str = f" dist={dist}t" if dist is not None else ""
        lines.append(f"  object: {oname}{oid} @{otile}{dist_str}")
    if res.get("action_verb"):
        lines.append(f"  action: {res['action_verb']}")
    aim_pts = res.get("aim_points")
    if isinstance(aim_pts, list) and aim_pts:
        lines.append(f"  aim_points ({len(aim_pts)}): first={aim_pts[0]}")
    if res.get("click_box") is not None:
        lines.append(f"  click_box: {res['click_box']}")
    if res.get("reason"):
        lines.append(f"  reason: {res['reason']}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def _format_alpha_rows(title: str, rows: Any, *, max_rows: int = 10) -> list[str]:
    if not isinstance(rows, list) or not rows:
        return []
    lines = [f"{title} ({len(rows)}):"]
    for idx, row in enumerate(rows[:max_rows], start=1):
        if not isinstance(row, dict):
            lines.append(f"  {idx}. {row}")
            continue
        name = row.get("name") or row.get("title") or row.get("set_name") or "?"
        bits: list[str] = []
        if row.get("profit_per_unit_gp") is not None:
            try:
                bits.append(f"{int(row['profit_per_unit_gp']):+,} gp/u")
            except (TypeError, ValueError):
                bits.append(f"{row['profit_per_unit_gp']} gp/u")
        if row.get("roi_pct") is not None:
            try:
                bits.append(f"ROI {float(row['roi_pct']):.1f}%")
            except (TypeError, ValueError):
                bits.append(f"ROI {row['roi_pct']}%")
        if row.get("est_gp_per_hr") is not None:
            bits.append(f"~{_fmt_gp(row['est_gp_per_hr'])} gp/hr")
        if row.get("est_gp_per_4h_limit") is not None:
            bits.append(f"4h={_fmt_gp(row['est_gp_per_4h_limit'])} gp")
        if row.get("volume_1h") is not None:
            bits.append(f"vol1h={_fmt_gp(row['volume_1h'])}")
        if row.get("capital_needed_gp") is not None:
            bits.append(f"cap={_fmt_gp(row['capital_needed_gp'])} gp")
        if row.get("liquidity_ok") is False:
            bits.append("[LOW_LIQ]")
        note = f" — {row['notes']}" if row.get("notes") else ""
        detail = f" | {' | '.join(bits)}" if bits else ""
        lines.append(f"  {idx}. {name}{detail}{note}")
    return lines


def format_alpha_scan(report: dict[str, Any]) -> str:
    budget = _fmt_gp(report.get("budget_gp", 0))
    offline = bool(report.get("offline", False))
    lines = [f"OSRS Alpha Scan (budget={budget} gp, mode={'offline' if offline else 'live-wiki'}):"]

    top_summary = report.get("top_summary")
    if isinstance(top_summary, list) and top_summary:
        lines.append("Top Highlights:")
        for item in top_summary[:8]:
            if isinstance(item, dict):
                cat = item.get("category") or item.get("kind") or ""
                name = item.get("name") or item.get("title") or ""
                gp_hr = item.get("est_gp_per_hr")
                gp_str = f" (~{_fmt_gp(gp_hr)} gp/hr)" if gp_hr is not None else ""
                note = f" — {item['notes']}" if item.get("notes") else ""
                prefix = f"[{cat}] " if cat else ""
                lines.append(f"  * {prefix}{name}{gp_str}{note}".rstrip())
            else:
                lines.append(f"  * {item}")

    for title, key in (
        ("GE Flips", "flips"),
        ("Decanting Arbitrage", "decanting"),
        ("Set Packing", "sets"),
        ("High Alch", "high_alch"),
    ):
        lines.extend(_format_alpha_rows(title, report.get(key)))

    pac = report.get("processing_and_clues")
    if isinstance(pac, dict):
        lines.extend(_format_alpha_rows("Processing Spreads", pac.get("processing")))
        lines.extend(_format_alpha_rows("Clue & Impling EV", pac.get("clues")))
        if pac.get("note"):
            lines.append(f"  note: {pac['note']}")
    elif isinstance(pac, list):
        lines.extend(_format_alpha_rows("Processing & Clues", pac))

    if len(lines) == 1:
        lines.append("  (no opportunities matched filters)")
    return "\n".join(lines)


def parse_ge_batch_item(spec: str) -> dict[str, Any]:
    """Parse 'Name:Qty[:Price]' or 'buy|sell:Name:Qty[:Price]' into a GE batch item dict."""
    raw = str(spec or "").strip()
    if not raw:
        raise ValueError("Empty GE batch item spec")
    parts = [p.strip() for p in raw.split(":")]
    action = "buy"
    if parts and parts[0].lower() in ("buy", "sell") and len(parts) in (3, 4):
        action = parts[0].lower()
        parts = parts[1:]
    if len(parts) not in (2, 3):
        raise ValueError(
            f"Invalid GE batch item spec {spec!r}; expected 'Name:Qty[:Price]' or 'buy|sell:Name:Qty[:Price]'"
        )
    item = parts[0]
    if not item:
        raise ValueError(f"Missing item name in GE batch spec: {spec!r}")
    try:
        qty = int(parts[1])
    except ValueError as exc:
        raise ValueError(f"Invalid qty in GE batch spec {spec!r}: {parts[1]!r}") from exc
    if qty < 1:
        raise ValueError(f"Quantity must be >= 1 in GE batch spec: {spec!r}")
    price: int | None = None
    if len(parts) == 3 and parts[2] != "":
        try:
            price = int(parts[2])
        except ValueError as exc:
            raise ValueError(f"Invalid price in GE batch spec {spec!r}: {parts[2]!r}") from exc
        if price < 1:
            raise ValueError(f"Price must be >= 1 in GE batch spec: {spec!r}")
    return {"item": item, "qty": qty, "price": price, "action": action}


def normalize_ge_batch_items(raw_items: Any) -> list[dict[str, Any]]:
    """Validate and normalize a list of GE batch item dicts or 'Name:Qty[:Price]' specs."""
    if not isinstance(raw_items, (list, tuple)) or not raw_items:
        raise ValueError("GE batch items must be a non-empty list")
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_items):
        if isinstance(entry, str):
            out.append(parse_ge_batch_item(entry))
            continue
        if not isinstance(entry, dict):
            raise ValueError(f"GE batch item #{idx} must be an object or 'Name:Qty[:Price]' string")
        item = str(entry.get("item") or entry.get("name") or "").strip()
        if not item:
            raise ValueError(f"GE batch item #{idx} missing 'item'")
        try:
            qty = int(entry.get("qty", entry.get("quantity", 1)))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"GE batch item #{idx} has invalid qty") from exc
        if qty < 1:
            raise ValueError(f"GE batch item #{idx} qty must be >= 1")
        raw_price = entry.get("price")
        price: int | None = None
        if raw_price is not None and str(raw_price).strip() != "":
            try:
                price = int(raw_price)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"GE batch item #{idx} has invalid price") from exc
            if price < 1:
                raise ValueError(f"GE batch item #{idx} price must be >= 1")
        action = str(entry.get("action") or "buy").strip().lower()
        if action not in ("buy", "sell"):
            raise ValueError(f"GE batch item #{idx} action must be 'buy' or 'sell', got {action!r}")
        out.append({"item": item, "qty": qty, "price": price, "action": action})
    return out


def format_ge_state(res: dict[str, Any]) -> str:
    is_open = bool(res.get("open"))
    mode = str(res.get("mode") or ("overview" if is_open else "closed"))
    coins = res.get("inventory_coins")
    coin_str = f", coins={_fmt_gp(coins)} gp" if coins is not None else ""
    lines = [f"Grand Exchange ({'OPEN' if is_open else 'closed'}, mode={mode}{coin_str}):"]
    if res.get("collect_box") is not None:
        lines.append(f"  collect_box: {res['collect_box']}")
    if res.get("collect_to_bank_box") is not None:
        lines.append(f"  collect_to_bank_box: {res['collect_to_bank_box']}")
    if res.get("collect_to_inv_box") is not None:
        lines.append(f"  collect_to_inv_box: {res['collect_to_inv_box']}")
    slots = res.get("slots") or []
    active_slots = [s for s in slots if isinstance(s, dict) and str(s.get("state", "EMPTY")).upper() not in ("", "EMPTY")]
    empty_count = sum(1 for s in slots if isinstance(s, dict) and str(s.get("state", "EMPTY")).upper() in ("", "EMPTY"))
    if active_slots:
        lines.append(f"  active_slots ({len(active_slots)}, empty={empty_count}):")
        for s in active_slots:
            name = s.get("item_name") or s.get("name") or f"Item#{s.get('item_id', '?')}"
            lines.append(
                f"    [{s.get('slot', '?')}] {str(s.get('state', '?')):<10} {name} "
                f"{s.get('qty_sold', 0)}/{s.get('total_qty', 0)} @ {_fmt_gp(s.get('price', 0))} gp"
            )
    elif slots:
        lines.append(f"  slots: all {len(slots)} empty")
    setup = res.get("setup")
    if isinstance(setup, dict) and setup.get("active"):
        sel_name = setup.get("selected_item_name")
        sel_id = setup.get("selected_item_id")
        o_qty = setup.get("offer_qty") if setup.get("offer_qty") is not None else setup.get("current_qty")
        o_price = setup.get("offer_price") if setup.get("offer_price") is not None else setup.get("current_price")
        g_price = setup.get("guide_price")
        t_cost = setup.get("total_cost")
        o_type = setup.get("offer_type")
        if any(v not in (None, "", 0, -1) for v in (sel_name, sel_id, o_qty, o_price, g_price, t_cost)):
            item_lbl = sel_name or (f"Item#{sel_id}" if sel_id and sel_id > 0 else "(none)")
            draft_bits = [f"{o_type} " if o_type and o_type != "unknown" else "", item_lbl]
            if o_qty is not None:
                draft_bits.append(f" x{_fmt_gp(o_qty)}")
            if o_price is not None:
                draft_bits.append(f" @ {_fmt_gp(o_price)} gp")
            if g_price is not None and g_price > 0:
                draft_bits.append(f" (guide={_fmt_gp(g_price)})")
            if t_cost is not None and t_cost > 0:
                draft_bits.append(f" = {_fmt_gp(t_cost)} gp")
            lines.append(f"  draft: {''.join(draft_bits)}")
        ctrls = [str(c.get("label") or c.get("action") or "?") for c in (setup.get("controls") or []) if isinstance(c, dict)]
        lines.append(f"  setup: confirm_box={setup.get('confirm_box')} controls={ctrls[:8]}")
    results = res.get("search_results") or []
    if results:
        lines.append(f"  search_results ({len(results)}):")
        for r in results[:6]:
            if isinstance(r, dict):
                lines.append(f"    [{r.get('index', '?')}] {r.get('name', '?')} (id={r.get('item_id', '?')}) box={r.get('box')}")
    prompt = res.get("input_prompt")
    if isinstance(prompt, dict) and prompt.get("open"):
        lines.append(f"  [INPUT] {prompt.get('title', 'Prompt')}: {prompt.get('value', '')}")
    return "\n".join(lines)


def format_ge_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    action = res.get("action")
    act_str = f" ({action})" if action else ""
    lines = [f"GE Next{act_str}: {status}"]
    if res.get("slot") is not None:
        lines.append(f"  slot: {res['slot']}")
    if res.get("verified_draft") is not None:
        lines.append(f"  verified_draft: {res['verified_draft']}")
    draft = res.get("draft")
    if isinstance(draft, dict) and draft:
        d_name = draft.get("item_name") or f"Item#{draft.get('item_id', '?')}"
        d_qty = draft.get("qty", 0)
        d_price = draft.get("price", 0)
        d_tot = draft.get("total_cost")
        tot_s = f" = {_fmt_gp(d_tot)} gp" if d_tot else ""
        lines.append(f"  draft: {d_name} x{_fmt_gp(d_qty)} @ {_fmt_gp(d_price)} gp{tot_s}")
    if res.get("click_box") is not None:
        lines.append(f"  click_box: {res['click_box']}")
    if res.get("text") is not None:
        lines.append(f"  text: {res['text']}")
    if res.get("ready_slots"):
        lines.append(f"  ready_slots: {res['ready_slots']}")
    if res.get("inventory_coins") is not None:
        lines.append(f"  inventory_coins: {_fmt_gp(res['inventory_coins'])} gp")
    for key in ("current_query", "needs_clear", "target_qty", "target_price", "active_slots", "empty_slots", "note", "error"):
        if res.get(key) not in (None, "", []):
            lines.append(f"  {key}: {res[key]}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_ge_batch(res: dict[str, Any]) -> str:
    b_status = str(res.get("batch_status") or res.get("status") or "unknown")
    prog = res.get("progress") if isinstance(res.get("progress"), dict) else {}
    prog_bits: list[str] = []
    if prog:
        if prog.get("total") is not None:
            prog_bits.append(f"total={prog['total']}")
        if prog.get("ready_to_collect") is not None:
            prog_bits.append(f"ready={prog['ready_to_collect']}")
        if prog.get("in_flight") is not None:
            prog_bits.append(f"in_flight={prog['in_flight']}")
        if prog.get("remaining") is not None:
            prog_bits.append(f"remaining={prog['remaining']}")
        if prog.get("empty_slots") is not None:
            prog_bits.append(f"empty_slots={prog['empty_slots']}")
    prog_str = f" ({', '.join(prog_bits)})" if prog_bits else ""
    lines = [f"GE Batch: {b_status}{prog_str}"]
    if res.get("active_item"):
        lines.append(f"  active_item: {res['active_item']}")
    if res.get("ready_slots"):
        lines.append(f"  ready_slots: {res['ready_slots']}")
    if res.get("in_flight"):
        lines.append(f"  in_flight: {res['in_flight']}")
    step = res.get("step")
    if isinstance(step, dict) and step:
        for ln in format_ge_next(step).splitlines():
            lines.append(f"  {ln}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_bank_state(res: dict[str, Any]) -> str:
    is_open = bool(res.get("open"))
    mode = res.get("withdraw_mode")
    noted = res.get("withdraw_as_note")
    items = res.get("visible_items") if isinstance(res.get("visible_items"), list) else (res.get("items") or [])
    meta_bits: list[str] = []
    if mode is not None:
        meta_bits.append(f"mode={mode}")
    if noted is not None:
        meta_bits.append(f"noted={noted}")
    meta_str = f" ({', '.join(meta_bits)})" if meta_bits else ""
    lines = [f"Bank: {'OPEN' if is_open else 'closed'}{meta_str} | visible_items={len(items)}"]
    for item in items[:15]:
        if isinstance(item, dict):
            name = item.get("name") or f"Item#{item.get('id', '?')}"
            qty = _fmt_gp(item.get("qty", item.get("quantity", 1)))
            box = f" box={item['box']}" if item.get("box") is not None else ""
            lines.append(f"  - {name} x{qty}{box}")
    if len(items) > 15:
        lines.append(f"  ... (+{len(items) - 15} more)")
    controls = res.get("controls")
    if isinstance(controls, dict) and controls:
        present = [k for k, v in controls.items() if v is not None]
        if present:
            lines.append(f"  controls: {', '.join(present)}")
    return "\n".join(lines)


def format_bank_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    action = res.get("action")
    act_str = f" ({action})" if action else ""
    lines = [f"Bank Next{act_str}: {status}"]
    for key in ("item", "item_name", "qty", "noted", "withdraw_mode", "key", "query", "click_box", "note", "error"):
        if res.get(key) not in (None, ""):
            lines.append(f"  {key}: {res[key]}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_makex_state(res: dict[str, Any]) -> str:
    is_open = bool(res.get("open"))
    iface = res.get("interface")
    iface_lbl = {"anvil": "Smithing Anvil", "jewellery_mould": "Jewellery Mould"}.get(str(iface or "").lower(), "Make-X")
    title = res.get("title") or ""
    meta_bits: list[str] = []
    if title:
        meta_bits.append(title)
    if res.get("bar_count") is not None:
        meta_bits.append(f"bars={res['bar_count']}")
    if res.get("qty_mode"):
        meta_bits.append(f"qty={res['qty_mode']}")
    meta_str = f" ({', '.join(meta_bits)})" if meta_bits else ""
    items = res.get("items") or []
    lines = [f"{iface_lbl}: {'OPEN' if is_open else 'closed'}{meta_str} | items={len(items)}"]
    for idx, item in enumerate(items[:10], start=1):
        if isinstance(item, dict):
            key = item.get("key", item.get("index", idx))
            name = item.get("name") or f"Item#{item.get('item_id', item.get('id', '?'))}"
            bars = f" ({item['bars_required']}b)" if item.get("bars_required") is not None else ""
            inelig = " [INELIGIBLE]" if item.get("eligible") is False else ""
            box = f" box={item['box']}" if item.get("box") is not None else ""
            lines.append(f"  [{key}] {name}{bars}{inelig}{box}")
        else:
            lines.append(f"  [{idx}] {item}")
    return "\n".join(lines)


def format_makex_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    key = res.get("key")
    key_str = f" key={key}" if key is not None else ""
    lines = [f"Make-X Next: {status}{key_str}"]
    if res.get("matched_item"):
        lines.append(f"  matched_item: {res['matched_item']}")
    if res.get("click_box") is not None:
        lines.append(f"  click_box: {res['click_box']}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_varbit_diffs(res: dict[str, Any]) -> str:
    diffs = res.get("diffs") or []
    src = res.get("source", "unknown")
    tick = res.get("tick", "-")
    lines = [f"Varbit Diffs ({len(diffs)}, tick={tick}, source={src}):"]
    if not diffs:
        lines.append("  (none)")
        return "\n".join(lines)
    for d in diffs[:25]:
        if not isinstance(d, dict):
            lines.append(f"  - {d}")
            continue
        dt = d.get("tick", "-")
        vbid = d.get("varbit_id")
        vpid = d.get("varp_id")
        if vbid is not None and vpid is not None:
            id_part = f"varbit={vbid} (varp={vpid})"
        elif vbid is not None:
            id_part = f"varbit={vbid}"
        else:
            id_part = f"varp={vpid}"
        lines.append(f"  - [t{dt}] {id_part}: {d.get('old_val', '?')} -> {d.get('new_val', '?')}")
    if len(diffs) > 25:
        lines.append(f"  ... (+{len(diffs) - 25} more)")
    return "\n".join(lines)


def format_transcript_summary(res: dict[str, Any]) -> str:
    dur = res.get("duration_s", 0)
    ticks = res.get("ticks_observed", 0)
    changed = res.get("changed_ticks", 0)
    unchanged = res.get("unchanged_ticks", 0)
    lines = [
        f"Transcript ({dur}s): ticks={ticks} (changed={changed}, unchanged={unchanged}) | "
        f"lines={res.get('lines_written', 0)} | bytes={res.get('bytes_written', 0)} | "
        f"est={res.get('estimated_kb_per_hr', 0)} KB/hr"
    ]
    if res.get("out_log"):
        lines.append(f"  out_log: {res['out_log']}")
    if res.get("out_jsonl"):
        lines.append(f"  out_jsonl: {res['out_jsonl']}")
    samples = res.get("sample_lines") or []
    if samples:
        lines.append("  sample_lines:")
        for s in samples[:5]:
            lines.append(f"    {s}")
    return "\n".join(lines)


def format_spells_state(res: dict[str, Any]) -> str:
    book = res.get("spellbook") or "standard"
    lvl = res.get("magic_level", "-")
    tab_open = bool(res.get("magic_tab_open"))
    cd = res.get("alch_cooldown_ticks", 0)
    spells = res.get("spells") or []
    lines = [f"Spells (book={book}, magic={lvl}, tab_open={tab_open}, alch_cd={cd}t, visible={len(spells)}):"]
    if res.get("magic_tab_box") is not None:
        lines.append(f"  magic_tab_box: {res['magic_tab_box']}")
    for s in spells[:15]:
        if isinstance(s, dict):
            name = s.get("name") or "?"
            box = f" box={s['box']}" if s.get("box") is not None else ""
            lines.append(f"  - {name}{box}")
    if len(spells) > 15:
        lines.append(f"  ... (+{len(spells) - 15} more)")
    return "\n".join(lines)


def format_spell_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    spell = res.get("spell") or "?"
    lines = [f"Spell Next ({spell}): {status}"]
    for key in ("spell_box", "target_slot", "target_item_name", "target_slot_box", "slot_aligned", "wait_ticks", "key", "tab_box", "reason", "error"):
        if res.get(key) not in (None, ""):
            lines.append(f"  {key}: {res[key]}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_prayer_state(res: dict[str, Any]) -> str:
    pts = res.get("prayer_points", "-")
    mx = res.get("max_prayer", "-")
    quick = bool(res.get("quick_prayer_active"))
    tab_open = bool(res.get("prayer_tab_open"))
    active = res.get("active_prayers") or []
    prayers = res.get("prayers") or []
    lines = [f"Prayer ({pts}/{mx}, quick={quick}, tab_open={tab_open}, active={len(active)}):"]
    if active:
        lines.append(f"  active: {', '.join(str(a) for a in active)}")
    if res.get("quick_prayer_orb_box") is not None:
        lines.append(f"  quick_prayer_orb_box: {res['quick_prayer_orb_box']}")
    for p in prayers[:12]:
        if isinstance(p, dict):
            on_tag = " [ON]" if p.get("active") else ""
            box = f" box={p['box']}" if p.get("box") is not None else ""
            lines.append(f"  - {p.get('name', '?')}{on_tag}{box}")
    return "\n".join(lines)


def format_prayer_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    pray = res.get("prayer") or res.get("pray") or ("quick" if res.get("quick") else "?")
    lines = [f"Prayer Next ({pray}): {status}"]
    for key in ("enable", "click_box", "key", "tab_box", "reason", "error"):
        if res.get(key) not in (None, ""):
            lines.append(f"  {key}: {res[key]}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_loot_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    lines = [f"Loot Next: {status}"]
    item = res.get("item")
    if isinstance(item, dict) and item:
        name = item.get("name") or f"Item#{item.get('id', '?')}"
        qty = item.get("qty", item.get("quantity", 1))
        tile = _fmt_coord(item["tile"]) if item.get("tile") is not None else f"({item.get('x', '?')}, {item.get('y', '?')})"
        pri = " [ALWAYS]" if res.get("always_priority") else ""
        lines.append(f"  item: {name} x{qty} @{tile}{pri}")
    if res.get("est_value_gp") is not None:
        lines.append(f"  est_value_gp: {_fmt_gp(res['est_value_gp'])} gp")
    for key in ("distance", "click_point", "reason"):
        if res.get(key) not in (None, ""):
            lines.append(f"  {key}: {res[key]}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_combat_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    lines = [f"Combat Next: {status}"]
    for key in ("target", "item_name", "prayer", "slot", "slot_box", "click_box", "aim_points", "distance", "reason"):
        if res.get(key) not in (None, "", []):
            lines.append(f"  {key}: {res[key]}")
    npc = res.get("npc")
    if isinstance(npc, dict) and npc:
        name = npc.get("name") or f"NPC#{npc.get('id', '?')}"
        tile = _fmt_coord(npc["tile"]) if npc.get("tile") is not None else f"({npc.get('x', '?')}, {npc.get('y', '?')})"
        lines.append(f"  npc: {name} @{tile}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_equipment_state(res: dict[str, Any]) -> str:
    items = res.get("equipment") or []
    tab_open = bool(res.get("equipment_tab_open"))
    src = res.get("source", "unknown")
    lines = [f"Equipment ({len(items)} worn, tab_open={tab_open}, source={src}):"]
    if res.get("equipment_tab_box") is not None:
        lines.append(f"  equipment_tab_box: {res['equipment_tab_box']}")
    if not items:
        lines.append("  (none equipped)")
        return "\n".join(lines)
    for item in items:
        if not isinstance(item, dict):
            lines.append(f"  - {item}")
            continue
        slot_lbl = item.get("slot_name") or f"slot#{item.get('slot', '?')}"
        name = item.get("name") or f"Item#{item.get('id', '?')}"
        qty = item.get("qty", item.get("quantity", 1))
        qty_str = f" x{_fmt_gp(qty)}" if isinstance(qty, int) and qty > 1 else ""
        actions = [str(a) for a in (item.get("actions") or []) if a]
        act_str = f" [{', '.join(actions[:4])}]" if actions else ""
        box_str = f" box={item['slot_box']}" if item.get("slot_box") is not None else ""
        lines.append(f"  [{slot_lbl}] {name}{qty_str}{act_str}{box_str}")
    return "\n".join(lines)


def format_teleport_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    dest = res.get("dest_label") or res.get("dest") or "?"
    total_s = res.get("total_s")
    walk_s = res.get("walk_only_s")
    saved_s = res.get("time_saved_s")
    q_ms = res.get("query_ms")
    timing_bits: list[str] = []
    if total_s is not None:
        timing_bits.append(f"total={total_s}s")
    if walk_s is not None:
        timing_bits.append(f"walk={walk_s}s")
    if saved_s is not None:
        timing_bits.append(f"saved={saved_s}s")
    if q_ms is not None:
        timing_bits.append(f"query={q_ms}ms")
    timing = f" ({', '.join(timing_bits)})" if timing_bits else ""
    lines = [f"Teleport Next -> {dest}: {status}{timing}"]
    nxt = res.get("next_action")
    if isinstance(nxt, dict) and nxt:
        kind = nxt.get("mode") or nxt.get("kind") or nxt.get("type") or nxt.get("method") or "action"
        label = nxt.get("label") or nxt.get("item_name") or nxt.get("spell") or nxt.get("option") or ""
        if not label and nxt.get("to"):
            frm = nxt.get("from")
            label = f"{frm} -> {nxt['to']}" if frm else f"-> {nxt['to']}"
            if nxt.get("tiles") is not None:
                label += f" ({nxt['tiles']}t)"
        src = f" [{nxt['item_source']}]" if nxt.get("item_source") else ""
        opt = f" opt={nxt['option']}" if nxt.get("option") and nxt.get("option") != label else ""
        slot_s = f" slot={nxt['slot']}" if nxt.get("slot") is not None else ""
        box = nxt.get("slot_box") if nxt.get("slot_box") is not None else (nxt.get("spell_box") if nxt.get("spell_box") is not None else nxt.get("click_box"))
        box_s = f" box={box}" if box is not None else ""
        lines.append(f"  next_action: {kind} {label}{src}{opt}{slot_s}{box_s}".rstrip())
    steps = res.get("steps") or []
    if steps:
        lines.append(f"  steps ({len(steps)}):")
        for idx, step in enumerate(steps[:10], start=1):
            if isinstance(step, dict):
                desc = step.get("label") or step.get("desc")
                if not desc:
                    s_mode = step.get("mode") or step.get("method") or "step"
                    s_item = step.get("item_name") or step.get("spell") or ""
                    s_to = step.get("to") or ""
                    s_from = step.get("from")
                    s_opt = f" ({step['option']})" if step.get("option") else ""
                    s_tiles = f", {step['tiles']}t" if step.get("tiles") is not None else ""
                    if s_item:
                        desc = f"[{s_mode}] {s_item}{s_opt} -> {s_to}".rstrip()
                    elif s_from and s_to:
                        desc = f"[{s_mode}] {s_from} -> {s_to}{s_opt}{s_tiles}"
                    else:
                        desc = f"[{s_mode}] {s_to or str(step)}"
                sec = step.get("cost_s") if step.get("cost_s") is not None else step.get("seconds")
                dur = f" ({sec}s)" if sec is not None else ""
                lines.append(f"    {idx}. {desc}{dur}")
            else:
                lines.append(f"    {idx}. {step}")
    missing = res.get("missing_high_roi_unlocks") or []
    if missing:
        lines.append("  missing_high_roi_unlocks:")
        for m in missing[:5]:
            if isinstance(m, dict):
                m_name = m.get("name") or m.get("unlock") or m.get("item") or str(m)
                m_save = f" (saves ~{m['time_saved_s']}s)" if m.get("time_saved_s") is not None else ""
                m_note = f" — {m['reason']}" if m.get("reason") else ""
                lines.append(f"    * {m_name}{m_save}{m_note}")
            else:
                lines.append(f"    * {m}")
    if res.get("reason"):
        lines.append(f"  reason: {res['reason']}")
    return "\n".join(lines)


def format_ge_reprice(res: dict[str, Any]) -> str:
    offers = (
        res.get("stale_offers")
        if isinstance(res.get("stale_offers"), list)
        else res.get("reprice_offers")
        if isinstance(res.get("reprice_offers"), list)
        else res.get("offers")
        if isinstance(res.get("offers"), list)
        else res.get("suggestions")
        if isinstance(res.get("suggestions"), list)
        else []
    )
    status = str(res.get("status") or ("reprice" if offers else "ok"))
    bump = res.get("bump_pct")
    offline = res.get("offline")
    meta_bits: list[str] = []
    if bump is not None:
        meta_bits.append(f"bump={bump}%")
    if offline is not None:
        meta_bits.append("offline" if offline else "live-wiki")
    meta_str = f" ({', '.join(meta_bits)})" if meta_bits else ""
    lines = [f"GE Reprice: {status}{meta_str} | flagged={len(offers)}"]
    if not offers:
        lines.append("  (all active GE offers competitive)")
    for o in offers[:10]:
        if not isinstance(o, dict):
            lines.append(f"  - {o}")
            continue
        slot = o.get("slot", "?")
        side = o.get("state") or o.get("side") or "?"
        name = o.get("item_name") or o.get("name") or f"Item#{o.get('item_id', '?')}"
        cur_p = _fmt_gp(o.get("current_price", o.get("price", 0)))
        sug_p = _fmt_gp(o.get("suggested_price", 0))
        delta = o.get("delta_gp")
        delta_s = f" (delta={delta:+d} gp)" if isinstance(delta, int) else ""
        reason = f" — {o['reason']}" if o.get("reason") else ""
        box = f" abort_box={o['abort_box']}" if o.get("abort_box") is not None else ""
        lines.append(f"  [{slot}] {side} {name}: {cur_p} -> {sug_p} gp{delta_s}{reason}{box}")
    if res.get("note"):
        lines.append(f"  note: {res['note']}")
    return "\n".join(lines)


def parse_bank_batch_item(spec: str) -> dict[str, Any]:
    """Parse 'Name:Qty[:noted]' or 'Name:all[:noted]' into a bank-batch item dict."""
    raw = str(spec or "").strip()
    if not raw:
        raise ValueError("Empty bank batch item spec")
    parts = [p.strip() for p in raw.split(":")]
    if len(parts) not in (2, 3):
        raise ValueError(
            f"Invalid bank batch item spec {spec!r}; expected 'Name:Qty[:noted]' or 'Name:all[:noted]'"
        )
    item = parts[0]
    if not item:
        raise ValueError(f"Missing item name in bank batch spec: {spec!r}")
    qty_raw = parts[1].lower()
    qty: int | str
    if qty_raw == "all":
        qty = "all"
    else:
        try:
            qty = int(parts[1])
        except ValueError as exc:
            raise ValueError(f"Invalid qty in bank batch spec {spec!r}: {parts[1]!r}") from exc
        if qty < 1:
            raise ValueError(f"Quantity must be >= 1 or 'all' in bank batch spec: {spec!r}")
    noted = False
    if len(parts) == 3 and parts[2] != "":
        flag = parts[2].lower()
        if flag in ("noted", "note", "true", "1", "yes"):
            noted = True
        elif flag in ("unnoted", "item", "false", "0", "no"):
            noted = False
        else:
            raise ValueError(f"Invalid noted flag in bank batch spec {spec!r}: {parts[2]!r}")
    return {"item": item, "qty": qty, "noted": noted}


def normalize_bank_batch_items(raw_items: Any) -> list[dict[str, Any]]:
    """Validate and normalize a list of bank-batch dicts or 'Name:Qty[:noted]' strings."""
    if not isinstance(raw_items, (list, tuple)) or not raw_items:
        raise ValueError("Bank batch items must be a non-empty list")
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_items):
        if isinstance(entry, str):
            out.append(parse_bank_batch_item(entry))
            continue
        if not isinstance(entry, dict):
            raise ValueError(f"Bank batch item #{idx} must be an object or 'Name:Qty[:noted]' string")
        item = str(entry.get("item") or entry.get("name") or "").strip()
        if not item:
            raise ValueError(f"Bank batch item #{idx} missing 'item'")
        raw_qty = entry.get("qty", entry.get("quantity", "all"))
        qty: int | str
        if isinstance(raw_qty, str) and raw_qty.strip().lower() == "all":
            qty = "all"
        else:
            try:
                qty = int(raw_qty)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Bank batch item #{idx} has invalid qty: {raw_qty!r}") from exc
            if qty < 1:
                raise ValueError(f"Bank batch item #{idx} qty must be >= 1 or 'all'")
        noted = bool(entry.get("noted", False))
        out.append({"item": item, "qty": qty, "noted": noted})
    return out


def format_bank_batch(res: dict[str, Any]) -> str:
    b_status = str(res.get("batch_status") or res.get("status") or "unknown")
    prog = res.get("progress") if isinstance(res.get("progress"), dict) else {}
    prog_bits: list[str] = []
    for k in ("done", "remaining", "total"):
        if prog.get(k) is not None:
            prog_bits.append(f"{k}={prog[k]}")
    prog_str = f" ({', '.join(prog_bits)})" if prog_bits else ""
    lines = [f"Bank Batch: {b_status}{prog_str}"]
    if res.get("current_item"):
        lines.append(f"  current_item: {res['current_item']}")
    if res.get("already_set_x"):
        lines.append("  already_set_x: True")
    step = res.get("step")
    if isinstance(step, dict) and step:
        for ln in format_bank_next(step).splitlines():
            lines.append(f"  {ln}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_poh_state(res: dict[str, Any]) -> str:
    mode = str(res.get("mode") or "closed")
    src = res.get("source", "unknown")
    lines = [f"PoH ({mode}, source={src}):"]
    board = res.get("house_board")
    if isinstance(board, dict) and board.get("open"):
        hosts = board.get("hosts") or []
        lines.append(f"  house_board: OPEN (visit_last_box={board.get('visit_last_box')}, hosts={len(hosts)})")
        for h in hosts[:8]:
            if isinstance(h, dict):
                feats = [k for k in ("gilded_altar", "nexus", "jewellery_box", "pool") if h.get(k)]
                feat_s = f" [{', '.join(feats)}]" if feats else ""
                lines.append(f"    [{h.get('index', '?')}] {h.get('host_name', '?')}{feat_s} box={h.get('enter_box')}")
    nexus = res.get("portal_nexus")
    if isinstance(nexus, dict) and nexus.get("open"):
        entries = nexus.get("entries") or []
        lines.append(f"  portal_nexus: OPEN ({len(entries)} entries)")
        for e in entries[:10]:
            if isinstance(e, dict):
                lines.append(f"    [{e.get('key', '?')}] {e.get('label', '?')} box={e.get('box')}")
    jbox = res.get("jewellery_box")
    if isinstance(jbox, dict) and jbox.get("open"):
        entries = jbox.get("entries") or []
        lines.append(f"  jewellery_box: OPEN ({len(entries)} entries)")
        for e in entries[:10]:
            if isinstance(e, dict):
                cat = f" ({e['category']})" if e.get("category") else ""
                lines.append(f"    [{e.get('key', '?')}] {e.get('label', '?')}{cat} box={e.get('box')}")
    if len(lines) == 1:
        lines.append("  (no PoH interface open)")
    return "\n".join(lines)


def format_poh_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    lines = [f"PoH Next: {status}"]
    for key in ("host", "key", "label", "click_box", "reason"):
        if res.get(key) not in (None, ""):
            lines.append(f"  {key}: {res[key]}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_ui_modals(res: dict[str, Any]) -> str:
    in_cs = bool(res.get("in_cutscene"))
    qs = res.get("quest_scroll") if isinstance(res.get("quest_scroll"), dict) else {}
    ws = res.get("welcome_screen") if isinstance(res.get("welcome_screen"), dict) else {}
    wsw = res.get("world_switcher") if isinstance(res.get("world_switcher"), dict) else {}
    lines = [
        f"UI Modals: cutscene={in_cs} | quest_scroll={bool(qs.get('open'))} | "
        f"welcome={bool(ws.get('open'))} | world_switcher={bool(wsw.get('open'))}"
    ]
    if qs.get("open"):
        lines.append(f"  quest_scroll: {qs.get('title') or '(untitled)'} close_box={qs.get('close_box')}")
        for _l in (qs.get("quest_scroll_lines") or [])[:10]:
            lines.append(f"  journal: {_l}")
    if res.get("modal_text"):
        lines.append(f"  modal: {res.get('modal_text')}")
    if ws.get("open"):
        lines.append(f"  welcome_screen: play_box={ws.get('play_box')}")
    if wsw.get("open"):
        worlds = wsw.get("worlds") or []
        lines.append(f"  world_switcher: current=W{wsw.get('current_world', '?')} ({len(worlds)} visible)")
        for w in worlds[:10]:
            if isinstance(w, dict):
                mem = "P2P" if w.get("members") else "F2P"
                act = f" — {w['activity']}" if w.get("activity") else ""
                lines.append(f"    W{w.get('world', '?')} [{mem}] players={w.get('players', '?')}{act} box={w.get('box')}")
    return "\n".join(lines)


def format_quests(res: dict[str, Any]) -> str:
    quests = res.get("quests") or []
    summary = res.get("summary") or {}
    lines = [
        f"Quests: {len(quests)} shown | total={summary.get('total', 0)} "
        f"not_started={summary.get('not_started', 0)} in_progress={summary.get('in_progress', 0)} "
        f"finished={summary.get('finished', 0)} journal={bool(res.get('quest_journal_open'))}"
    ]
    for q in quests[:50]:
        if isinstance(q, dict):
            lines.append(f"  {q.get('id', '?')}: {q.get('name') or ''} [{q.get('state') or ''}]")
    for line in (res.get("quest_scroll_lines") or [])[:20]:
        lines.append(f"  | {line}")
    return "\n".join(lines)


def format_combat(res: dict[str, Any]) -> str:
    combat = res.get("combat") if isinstance(res.get("combat"), dict) else {}
    attackers = combat.get("attackers") or []
    lines = [
        f"Combat: in_combat={bool(combat.get('in_combat'))} attackers={len(attackers)} "
        f"autocast={combat.get('autocast_spell', 0)} boxes={len(combat.get('autocast_boxes') or [])}"
    ]
    for a in attackers[:10]:
        if isinstance(a, dict):
            hp_tag = f" hp={a['health_pct']}%" if a.get("health_pct") is not None else ""
            lines.append(f"  attacker: {a.get('name') or ''} lvl={a.get('combat_level', '?')}{hp_tag}")
    return "\n".join(lines)


def format_ui_modal_next(res: dict[str, Any]) -> str:
    status = str(res.get("status") or "unknown")
    lines = [f"Modal Next: {status}"]
    for key in ("world", "target_world", "key", "click_box", "title", "reason"):
        if res.get(key) not in (None, ""):
            lines.append(f"  {key}: {res[key]}")
    rec_wait = res.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def _obj_to_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        res = to_dict()
        if isinstance(res, dict):
            return res
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    return dict(obj)


def invoke_travel_ui(backend: Any) -> dict[str, Any]:
    """Read live Quest Travel UI state (Fairy Ring / Spirit Tree / Glider / Charter)."""
    fn = getattr(backend, "travel_ui", None) or getattr(backend, "travel_ui_state", None)
    if callable(fn):
        return _obj_to_dict(fn())
    raise RuntimeError("Backend does not support travel_ui()")


def invoke_travel_ui_next(backend: Any, target: str) -> dict[str, Any]:
    """Plan next Quest Travel UI step via backend.travel_ui_next() or plan_travel_ui_step()."""
    fn = getattr(backend, "travel_ui_next", None)
    if callable(fn):
        return _obj_to_dict(fn(target))
    state = invoke_travel_ui(backend)
    from .travel_ui import plan_travel_ui_step

    return _obj_to_dict(plan_travel_ui_step(state, target))


def format_travel_ui(res: dict[str, Any]) -> str:
    data = _obj_to_dict(res)
    active = str(data.get("active_ui") or "none")
    src = data.get("source", "unknown")
    lines = [f"Travel UI (active={active}, source={src}):"]

    fr = data.get("fairy_ring")
    if isinstance(fr, dict) and fr.get("open"):
        code = fr.get("current_code") or "???"
        dials = fr.get("dials") if isinstance(fr.get("dials"), dict) else {}
        dial_bits: list[str] = []
        for pos in ("left", "middle", "right"):
            d = dials.get(pos)
            if isinstance(d, dict):
                dial_bits.append(f"{pos[0].upper()}={d.get('letter', '?')}(raw={d.get('raw', '?')})")
        dial_s = f" [{', '.join(dial_bits)}]" if dial_bits else ""
        lines.append(f"  fairy_ring: OPEN code={code}{dial_s} confirm_box={fr.get('confirm_box')}")
        entries = fr.get("travel_log_entries") or []
        if fr.get("travel_log_open") or entries:
            lines.append(f"  travel_log: open={bool(fr.get('travel_log_open'))} ({len(entries)} entries)")
            for e in entries[:10]:
                if isinstance(e, dict):
                    fav = " [FAV]" if e.get("favorite") else ""
                    lines.append(f"    [{e.get('code', '???')}] {e.get('label', '?')}{fav} box={e.get('box')}")

    st = data.get("spirit_tree")
    if isinstance(st, dict) and st.get("open"):
        title = f" ({st['title']})" if st.get("title") else ""
        opts = st.get("options") or []
        lines.append(f"  spirit_tree: OPEN{title} ({len(opts)} options)")
        for o in opts[:12]:
            if isinstance(o, dict):
                dis = " [DISABLED]" if o.get("enabled") is False else ""
                lines.append(f"    [{o.get('hotkey', '?')}] {o.get('label', '?')}{dis} box={o.get('box')}")

    gl = data.get("glider")
    if isinstance(gl, dict) and gl.get("open"):
        dests = gl.get("destinations") or []
        lines.append(f"  glider: OPEN ({len(dests)} destinations)")
        for d in dests[:10]:
            if isinstance(d, dict):
                loc = f" ({d['location']})" if d.get("location") else ""
                code_s = f" [{d['code']}]" if d.get("code") else ""
                lines.append(f"    - {d.get('name', '?')}{loc}{code_s} box={d.get('box')}")

    ch = data.get("charter")
    if isinstance(ch, dict) and ch.get("open"):
        dests = ch.get("destinations") or []
        lines.append(f"  charter: OPEN ({len(dests)} destinations)")
        for d in dests[:12]:
            if isinstance(d, dict):
                fare = f" — {_fmt_gp(d['fare_gp'])} gp" if d.get("fare_gp") is not None else ""
                dis = " [DISABLED]" if d.get("enabled") is False else ""
                lines.append(f"    - {d.get('name', '?')}{fare}{dis} box={d.get('box')}")

    mg = data.get("minigame_tab")
    if isinstance(mg, dict) and mg.get("open"):
        sel = mg.get("selected_activity") or "(none)"
        cd = mg.get("cooldown_s")
        cd_s = f", cooldown={cd}s" if cd is not None else ""
        acts = mg.get("activities") or []
        lines.append(f"  minigame_tab: OPEN selected={sel}{cd_s} ({len(acts)} activities)")
        if mg.get("teleport_box") is not None:
            lines.append(f"    teleport_box={mg['teleport_box']} dropdown_box={mg.get('dropdown_box')}")
        for a in acts[:10]:
            if isinstance(a, dict):
                lines.append(f"    - {a.get('name', '?')} box={a.get('box')}")

    if len(lines) == 1:
        lines.append("  (no quest travel UI open)")
    return "\n".join(lines)


def format_travel_ui_next(res: dict[str, Any]) -> str:
    data = _obj_to_dict(res)
    status = str(data.get("status") or data.get("action") or "unknown")
    ui_kind = data.get("active_ui") or data.get("ui")
    ui_s = f" ({ui_kind})" if ui_kind else ""
    lines = [f"Travel UI Next{ui_s}: {status}"]
    for key in (
        "action",
        "target",
        "current_code",
        "target_code",
        "dial",
        "direction",
        "clicks",
        "clicks_remaining",
        "hotkey",
        "key",
        "label",
        "destination",
        "fare_gp",
        "click_box",
        "box",
        "reason",
        "error",
    ):
        if key == "action" and data.get(key) == status:
            continue
        if data.get(key) not in (None, ""):
            lines.append(f"  {key}: {data[key]}")
    rec_wait = data.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def _call_with_supported_kwargs(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        return fn(*args, **kwargs)
    filtered = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return fn(*args, **filtered)


def invoke_farming_state(backend: Any) -> dict[str, Any]:
    fn = getattr(backend, "farming_state", None) or getattr(backend, "farming", None)
    if callable(fn):
        return _obj_to_dict(fn())
    raise RuntimeError("Backend does not support farming_state()")


def invoke_farm_next(backend: Any, *, birdhouses: bool = False, seed: str | None = None) -> dict[str, Any]:
    if birdhouses:
        bh_fn = getattr(backend, "birdhouse_next", None)
        if callable(bh_fn):
            bh_kw: dict[str, Any] = {}
            if seed is not None:
                bh_kw["log"] = seed
                bh_kw["seed"] = seed
            return _obj_to_dict(_call_with_supported_kwargs(bh_fn, **bh_kw))
    fn = getattr(backend, "farm_next", None) or getattr(backend, "farming_next", None)
    if callable(fn):
        return _obj_to_dict(_call_with_supported_kwargs(fn, birdhouses=birdhouses, seed=seed))
    state = invoke_farming_state(backend)
    from .farming import plan_birdhouse_next, plan_farm_next

    if birdhouses:
        bh_kw = {"log": seed, "seed": seed} if seed is not None else {}
        return _obj_to_dict(_call_with_supported_kwargs(plan_birdhouse_next, state, **bh_kw))
    return _obj_to_dict(_call_with_supported_kwargs(plan_farm_next, state, seed=seed))


def invoke_shop_state(backend: Any) -> dict[str, Any]:
    fn = getattr(backend, "shop_state", None) or getattr(backend, "shop", None)
    if callable(fn):
        return _obj_to_dict(fn())
    raise RuntimeError("Backend does not support shop_state()")


def invoke_shop_next(
    backend: Any,
    *,
    action: str = "buy",
    item: str | None = None,
    qty: int = 1,
) -> dict[str, Any]:
    fn = getattr(backend, "shop_next", None)
    if callable(fn):
        return _obj_to_dict(_call_with_supported_kwargs(fn, action=action, item=item or "", qty=qty))
    state = invoke_shop_state(backend)
    from .shop import plan_shop_step

    return _obj_to_dict(_call_with_supported_kwargs(plan_shop_step, state, action=action, item=item or "", qty=qty))


def invoke_clue_state(backend: Any) -> dict[str, Any]:
    fn = getattr(backend, "clue_state", None) or getattr(backend, "clue", None)
    if callable(fn):
        return _obj_to_dict(fn())
    raise RuntimeError("Backend does not support clue_state()")


def invoke_clue_next(backend: Any) -> dict[str, Any]:
    fn = getattr(backend, "clue_next", None)
    if callable(fn):
        return _obj_to_dict(fn())
    state = invoke_clue_state(backend)
    from .clue import plan_clue_step

    return _obj_to_dict(plan_clue_step(state))


def format_farming_state(res: dict[str, Any]) -> str:
    data = _obj_to_dict(res)
    region = data.get("region_id", "-")
    src = data.get("source", "unknown")
    patches = data.get("patches") or []
    birdhouses = data.get("birdhouses") or []
    lines = [f"Farming (region={region}, patches={len(patches)}, birdhouses={len(birdhouses)}, source={src}):"]
    if patches:
        lines.append("  patches:")
        for p in patches[:10]:
            if isinstance(p, dict):
                crop = f" ({p['crop']})" if p.get("crop") else ""
                stg = f" stage={p['stage']}" if p.get("stage") is not None else ""
                lines.append(f"    [{p.get('slot', '?')}] {p.get('state', 'unknown')}{crop}{stg} (vb={p.get('varbit', '?')} raw={p.get('raw', '?')})")
    if birdhouses:
        lines.append("  birdhouses:")
        for b in birdhouses[:6]:
            if isinstance(b, dict):
                tier = f" [{b['tier']}]" if b.get("tier") else ""
                lines.append(f"    - {b.get('location', '?')}: {b.get('state', 'unknown')}{tier} (varp={b.get('varp', '?')} raw={b.get('raw', '?')})")
    if not patches and not birdhouses:
        lines.append("  (no patch/birdhouse data)")
    return "\n".join(lines)


def format_farm_next(res: dict[str, Any]) -> str:
    data = _obj_to_dict(res)
    status = str(data.get("status") or data.get("action") or "unknown")
    lines = [f"Farm Next: {status}"]
    for key in ("kind", "slot", "location", "patch_state", "crop", "tier", "seed", "action", "reason"):
        if key == "action" and data.get(key) == status:
            continue
        if data.get(key) not in (None, ""):
            lines.append(f"  {key}: {data[key]}")
    rec_wait = data.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_shop_state(res: dict[str, Any]) -> str:
    data = _obj_to_dict(res)
    is_open = bool(data.get("open"))
    title = data.get("title") or ""
    title_s = f" ({title})" if title else ""
    mode = data.get("buy_mode")
    mode_s = f", mode={mode}" if mode else ""
    items = data.get("items") or []
    lines = [f"Shop: {'OPEN' if is_open else 'closed'}{title_s}{mode_s} | items={len(items)}"]
    for it in items[:15]:
        if isinstance(it, dict):
            name = it.get("name") or f"Item#{it.get('item_id', '?')}"
            qty = _fmt_gp(it.get("qty", 0))
            box = f" box={it['box']}" if it.get("box") is not None else ""
            lines.append(f"  [{it.get('slot', '?')}] {name} x{qty}{box}")
    if len(items) > 15:
        lines.append(f"  ... (+{len(items) - 15} more)")
    return "\n".join(lines)


def format_shop_next(res: dict[str, Any]) -> str:
    data = _obj_to_dict(res)
    status = str(data.get("status") or "unknown")
    action = data.get("action")
    act_s = f" ({action})" if action else ""
    lines = [f"Shop Next{act_s}: {status}"]
    for key in ("item", "item_name", "slot", "stock", "qty", "option", "buy_option", "clicks_needed", "click_box", "reason"):
        if data.get(key) not in (None, ""):
            lines.append(f"  {key}: {data[key]}")
    rec_wait = data.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def format_clue_state(res: dict[str, Any]) -> str:
    data = _obj_to_dict(res)
    is_open = bool(data.get("open"))
    kind = str(data.get("kind") or "none")
    lines = [f"Clue: {'OPEN' if is_open else 'closed'} (kind={kind})"]
    text_lines = data.get("text_lines") or []
    if text_lines:
        for ln in text_lines[:8]:
            lines.append(f"  {ln}")
    if data.get("map_widget_id") is not None:
        lines.append(f"  map_widget_id: {data['map_widget_id']}")
    puzzle = data.get("puzzle")
    if isinstance(puzzle, dict) and puzzle.get("tiles"):
        lines.append(f"  puzzle: 5x5 empty_index={puzzle.get('empty_index')} tiles={len(puzzle.get('tiles') or [])}")
    return "\n".join(lines)


def format_clue_next(res: dict[str, Any]) -> str:
    data = _obj_to_dict(res)
    status = str(data.get("status") or "unknown")
    kind = data.get("kind")
    kind_s = f" ({kind})" if kind else ""
    lines = [f"Clue Next{kind_s}: {status}"]
    for key in ("clue_type", "next_tile_index", "move_tile_index", "tile_index", "moves_remaining", "click_box", "text", "hint", "reason"):
        if data.get(key) not in (None, ""):
            lines.append(f"  {key}: {data[key]}")
    rec_wait = data.get("recommended_wait")
    if isinstance(rec_wait, list) and rec_wait:
        lines.append(f"  recommended_wait: {', '.join(str(x) for x in rec_wait)}")
    return "\n".join(lines)


def run_watch(
    backend: Any,
    *,
    interval_ms: int = 600,
    color: bool = True,
    radius_x: int = 14,
    radius_y: int = 7,
    max_frames: int | None = None,
    stream: TextIO | None = None,
) -> int:
    """Live-refreshing terminal HUD (ANSI clear/home, Ctrl-C clean exit)."""
    out = stream if stream is not None else sys.stdout
    delay = max(0.05, interval_ms / 1000.0)
    hide_cursor = color and getattr(out, "isatty", lambda: False)()
    frames = 0
    try:
        if hide_cursor:
            out.write("\033[?25l")
            out.flush()
        while True:
            try:
                frame = render_frame(backend, radius_x=radius_x, radius_y=radius_y, color=color)
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                frame = _c(f"[warn] Frame refresh error: {exc}", RED, color=color)
            footer = _c(
                f"Watching every {interval_ms}ms — Ctrl-C to exit",
                DIM,
                color=color,
            )
            prefix = "\033[2J\033[H" if frames == 0 else "\033[H\033[J"
            out.write(f"{prefix}{frame}\n{footer}\n")
            out.flush()
            frames += 1
            if max_frames is not None and frames >= max_frames:
                return 0
            time.sleep(delay)
    except KeyboardInterrupt:
        out.write("\n")
        out.flush()
        return 0
    finally:
        if hide_cursor:
            out.write("\033[?25h")
            out.flush()


REPL_HELP = """Commands:
  look                  Refresh minimap + status HUD
  watch [ms]            Live-refresh HUD (default 600ms, Ctrl-C returns to REPL)
  entities [radius] [--name Q] [--all]  List nearby actionable entities
  player                Show compact player state
  dialogue              Show active dialogue and input prompt
  dialogue-next [--choose Q ...] [--preset P] [--cache-path F]  Plan fast-skip dialogue step
  menu                  Show active right-click menu entries
  varbits <id...>       Query live varbit IDs
  varbit-diffs [--since-tick N] [--limit N]  Show recent live varbit/varp changes
  record [--duration S] [--poll-ms MS] [--out log] [--jsonl path]  Record diff-only tick transcript
  project <x,y[,p]...>  Project 1..32 world tiles to minimap/canvas points
  next-hop <dest> [--lead 5] [--hop 12] [--arrive 2]  Continuous-movement next hop
  wait <pred...> [--timeout S]  Wait for SSE/poll predicate (e.g. 'wait idle_ticks=2 xp_drop')
  scorecard [--duration S] [--target-npc N]  Run Watcher anomaly scorecard
  inventory             Fast scoped inventory with slot hitboxes & active tab
  equipment             Fast scoped worn equipment with teleport actions & hitboxes
  inv-next <op> [--item Q] [--target T] [--keep K ...]  Plan inventory op (drop_all/eat/equip/use_on/...)
  object-next <name> [--action V] [--max-dist 16] [--allow-full]  Plan world-object skilling interaction
  inv                   Show inventory and equipment
  ge                    Show live Grand Exchange interface and offers
  ge-next <action> [--item Q] [--qty N] [--price N] [--slot N] [--bump N] [--to-inv]  Plan GE step
  ge-batch [--item Name:Qty[:Price] ...] [--file path.json] [--bump 10] [--to-inv]  Plan 8-slot GE batch
  ge-reprice [--offline] [--bump 5]  Flag stale GE offers vs Wiki prices
  bank [--name Q]       Show live Bank interface and visible items
  bank-next <action> [--item Q] [--qty all] [--noted]  Plan Bank step
  bank-batch [--item Name:Qty[:noted] ...] [--file preset.json] [--no-deposit]  Plan multi-item bank loadout
  poh                   Show W330 PoH House Board / Portal Nexus / Jewellery Box state
  poh-next [--target D] [--altar] [--no-visit-last]  Plan next PoH travel/altar step
  travel-ui             Show Quest Travel UI state (Fairy Ring / Spirit Tree / Glider / Charter / Minigame)
  travel-ui-next --target D  Plan next Fairy Ring dial/log, Spirit Tree, Glider, Charter, or Minigame step
  farming               Show Farming patch varbits (4771..4775) & birdhouse varps (1626..1629)
  farm-next [--birdhouses] [--seed S]  Plan next Farming patch or Birdhouse step
  shop                  Show live NPC Shop (group 300) stock & boxes
  shop-next [--action buy|sell] [--item Q] [--qty N]  Plan NPC Shop step
  clue                  Show live Clue text (203), 5x5 Puzzle (306), or Map (205)
  clue-next             Plan next Clue Scroll or 5x5 sliding puzzle click
  modals [--world N]    Show Cutscene / Quest Scroll / Welcome / World Switcher modals
  modal-next [--world N]  Plan next modal dismissal or world-switch step
  makex                 Show Make-X (widget 270) state
  makex-next [--item Q] Plan Make-X selection step
  spells                Show live spellbook, magic level, and alch cooldown
  spell-next <spell> [--item Q] [--alch-slot 11]  Plan spell / Alch-Questing cast
  prayer                Show live prayer points, quick-prayer, and active prayers
  prayer-next [--pray N] [--quick] [--off]  Plan prayer toggle
  loot-next [--min-gp 500] [--always Q ...] [--max-dist 12] [--live-prices]  Plan GE-ranked loot pickup
  combat-next [--target N] [--eat-hp H] [--protect P] [--spec-at S]  Plan survival-first combat step
  poi <query>           Find nearest Atlas POIs (e.g. 'poi bank')
  route <dest>          Plan route and highlight on minimap (e.g. 'route varrock')
  teleport-next <dest> [--unlock U] [--no-home-tele]  Plan multi-modal teleport/walk route
  search <q> [--kind K] Search OSRS Atlas
  tile [x y [plane]]    Inspect tile (defaults to player tile)
  price <item>          Look up Grand Exchange price (add --offline to skip network)
  alpha [--category C] [--budget N] [--limit N] [--offline]  Scan flips/decanting/sets/alch/clues
  health                Show backend health and source status
  help                  Show this help
  quit                  Exit REPL"""


def _parse_dest(text: str) -> str | tuple[int, int, int]:
    parts = [p.strip() for p in text.replace(",", " ").split() if p.strip()]
    if len(parts) in (2, 3) and all(p.lstrip("-").isdigit() for p in parts):
        x, y = int(parts[0]), int(parts[1])
        plane = int(parts[2]) if len(parts) == 3 else 0
        return (x, y, plane)
    return text.strip()


def run_repl(
    backend: Any,
    *,
    color: bool = True,
    input_fn: Callable[[str], str] | None = None,
    output_fn: Callable[[str], None] | None = None,
) -> int:
    """Interactive `osrs>` terminal REPL."""
    read_line = input_fn if input_fn is not None else input
    emit = output_fn if output_fn is not None else print
    active_route: list[tuple[int, int]] = []

    emit(render_frame(backend, color=color))
    emit("Type 'help' for commands, 'quit' to exit.")

    while True:
        try:
            raw = read_line("\nosrs> ")
        except (EOFError, KeyboardInterrupt):
            emit("")
            return 0

        line = raw.strip()
        if not line:
            emit(render_frame(backend, color=color, route_tiles=active_route or None))
            continue

        try:
            tokens = shlex.split(line)
        except ValueError as exc:
            emit(f"[ERR] Parse error: {exc}")
            continue
        if not tokens:
            continue

        cmd = tokens[0].lower()
        rest = tokens[1:]

        if cmd in ("quit", "exit", "q"):
            return 0
        if cmd in ("help", "?"):
            emit(REPL_HELP)
            continue
        if cmd == "look":
            emit(render_frame(backend, color=color, route_tiles=active_route or None))
            continue
        if cmd == "watch":
            interval_ms = 600
            if rest:
                try:
                    interval_ms = max(50, int(rest[0]))
                except ValueError:
                    emit("[ERR] Usage: watch [interval_ms]")
                    continue
            run_watch(backend, interval_ms=interval_ms, color=color)
            continue
        if cmd == "health":
            snap = snapshot_to_dict(backend.snapshot())
            emit(format_health(backend.health(), snap))
            continue
        if cmd == "inv":
            emit(format_inventory(snapshot_to_dict(backend.snapshot())))
            continue
        if cmd == "inventory":
            emit(format_inventory_state(backend.inventory_state()))
            continue
        if cmd == "inv-next":
            if not rest:
                emit("[ERR] Usage: inv-next <op> [--item Q] [--target T] [--keep K ...]")
                continue
            op = rest[0]
            item_q: str | None = None
            target_q: str | None = None
            keep_list: list[str] = []
            i = 1
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--item" and i + 1 < len(rest):
                    item_q = rest[i + 1]
                    i += 2
                elif tok in ("--target", "--target-item") and i + 1 < len(rest):
                    target_q = rest[i + 1]
                    i += 2
                elif tok == "--keep" and i + 1 < len(rest):
                    keep_list.append(rest[i + 1])
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: inv-next <op> [--item Q] [--target T] [--keep K ...]")
                continue
            emit(
                format_inv_next(
                    backend.inv_next(
                        op=op,
                        item=item_q,
                        target_item=target_q,
                        keep=keep_list or None,
                    )
                )
            )
            continue
        if cmd == "object-next":
            if not rest:
                emit("[ERR] Usage: object-next <name> [--action V] [--max-dist 16] [--allow-full]")
                continue
            action_v: str | None = None
            max_dist = 16
            stop_full = True
            name_parts: list[str] = []
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--action" and i + 1 < len(rest):
                    action_v = rest[i + 1]
                    i += 2
                elif tok == "--max-dist" and i + 1 < len(rest):
                    try:
                        max_dist = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--allow-full":
                    stop_full = False
                    i += 1
                else:
                    name_parts.append(tok)
                    i += 1
            if bad or not name_parts:
                emit("[ERR] Usage: object-next <name> [--action V] [--max-dist 16] [--allow-full]")
                continue
            emit(
                format_object_next(
                    backend.object_next(
                        name=" ".join(name_parts),
                        action=action_v,
                        stop_when_full=stop_full,
                        max_distance=max_dist,
                    )
                )
            )
            continue
        if cmd == "ge":
            emit(format_ge_state(backend.ge_state()))
            continue
        if cmd == "ge-next":
            if not rest:
                emit("[ERR] Usage: ge-next <buy|sell|collect|abort|status> [--item Q] [--qty 1] [--price N] [--slot N] [--bump 5] [--to-inv]")
                continue
            action = rest[0]
            item_q = None
            qty_v = 1
            price_v: int | None = None
            slot_v: int | None = None
            bump_v = 5
            to_bank_v = True
            i = 1
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--item" and i + 1 < len(rest):
                    item_q = rest[i + 1]
                    i += 2
                elif tok == "--qty" and i + 1 < len(rest):
                    try:
                        qty_v = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--price" and i + 1 < len(rest):
                    try:
                        price_v = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--slot" and i + 1 < len(rest):
                    try:
                        slot_v = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok in ("--bump", "--bump-pct") and i + 1 < len(rest):
                    try:
                        bump_v = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--to-inv":
                    to_bank_v = False
                    i += 1
                elif tok == "--to-bank":
                    to_bank_v = True
                    i += 1
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: ge-next <buy|sell|collect|abort|status> [--item Q] [--qty 1] [--price N] [--slot N] [--bump 5] [--to-inv]")
                continue
            emit(
                format_ge_next(
                    backend.ge_next(
                        action=action,
                        item=item_q,
                        qty=qty_v,
                        price=price_v,
                        slot=slot_v,
                        bump_pct=bump_v,
                        to_bank=to_bank_v,
                    )
                )
            )
            continue
        if cmd == "ge-batch":
            if not rest:
                emit("[ERR] Usage: ge-batch [--item Name:Qty[:Price] ...] [--file path.json] [--bump 10] [--to-inv]")
                continue
            batch_specs: list[str] = []
            batch_file: str | None = None
            bump_v = 10
            to_bank_v = True
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--item" and i + 1 < len(rest):
                    batch_specs.append(rest[i + 1])
                    i += 2
                elif tok == "--file" and i + 1 < len(rest):
                    batch_file = rest[i + 1]
                    i += 2
                elif tok in ("--bump", "--bump-pct") and i + 1 < len(rest):
                    try:
                        bump_v = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--to-inv":
                    to_bank_v = False
                    i += 1
                elif tok == "--to-bank":
                    to_bank_v = True
                    i += 1
                else:
                    bad = True
                    break
            if bad or (not batch_specs and not batch_file):
                emit("[ERR] Usage: ge-batch [--item Name:Qty[:Price] ...] [--file path.json] [--bump 10] [--to-inv]")
                continue
            try:
                batch_items: list[dict[str, Any]] = []
                if batch_file:
                    with open(batch_file, "r", encoding="utf-8") as fh:
                        batch_items.extend(normalize_ge_batch_items(json.load(fh)))
                for spec in batch_specs:
                    batch_items.append(parse_ge_batch_item(spec))
                if not batch_items:
                    raise ValueError("No GE batch items provided")
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                emit(f"[ERR] {exc}")
                continue
            emit(
                format_ge_batch(
                    backend.ge_batch(batch_items, to_bank=to_bank_v, default_bump_pct=bump_v)
                )
            )
            continue
        if cmd == "bank":
            bank_name: str | None = None
            if len(rest) == 2 and rest[0] == "--name":
                bank_name = rest[1]
            elif len(rest) == 1 and not rest[0].startswith("--"):
                bank_name = rest[0]
            elif rest:
                emit("[ERR] Usage: bank [--name <substr>]")
                continue
            emit(format_bank_state(backend.bank_state(name=bank_name)))
            continue
        if cmd == "bank-next":
            if not rest:
                emit("[ERR] Usage: bank-next <deposit_all|deposit_gear|withdraw|close> [--item Q] [--qty all] [--noted]")
                continue
            action = rest[0]
            item_q = None
            qty_s = "all"
            noted_v = False
            i = 1
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--item" and i + 1 < len(rest):
                    item_q = rest[i + 1]
                    i += 2
                elif tok == "--qty" and i + 1 < len(rest):
                    qty_s = rest[i + 1]
                    i += 2
                elif tok == "--noted":
                    noted_v = True
                    i += 1
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: bank-next <deposit_all|deposit_gear|withdraw|close> [--item Q] [--qty all] [--noted]")
                continue
            emit(
                format_bank_next(
                    backend.bank_next(action=action, item=item_q, qty=qty_s, noted=noted_v)
                )
            )
            continue
        if cmd == "bank-batch":
            if not rest:
                emit("[ERR] Usage: bank-batch [--item Name:Qty[:noted] ...] [--file preset.json] [--no-deposit]")
                continue
            bb_specs: list[str] = []
            bb_file: str | None = None
            deposit_first = True
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--item" and i + 1 < len(rest):
                    bb_specs.append(rest[i + 1])
                    i += 2
                elif tok == "--file" and i + 1 < len(rest):
                    bb_file = rest[i + 1]
                    i += 2
                elif tok == "--no-deposit":
                    deposit_first = False
                    i += 1
                else:
                    bad = True
                    break
            if bad or (not bb_specs and not bb_file):
                emit("[ERR] Usage: bank-batch [--item Name:Qty[:noted] ...] [--file preset.json] [--no-deposit]")
                continue
            try:
                bb_items: list[dict[str, Any]] = []
                if bb_file:
                    with open(bb_file, "r", encoding="utf-8") as fh:
                        bb_items.extend(normalize_bank_batch_items(json.load(fh)))
                for spec in bb_specs:
                    bb_items.append(parse_bank_batch_item(spec))
                if not bb_items:
                    raise ValueError("No bank batch items provided")
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                emit(f"[ERR] {exc}")
                continue
            emit(format_bank_batch(backend.bank_batch(bb_items, deposit_first=deposit_first)))
            continue
        if cmd == "poh":
            emit(format_poh_state(backend.poh_state()))
            continue
        if cmd == "poh-next":
            target_q: str | None = None
            prefer_last = True
            req_altar = False
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--target" and i + 1 < len(rest):
                    target_q = rest[i + 1]
                    i += 2
                elif tok == "--altar":
                    req_altar = True
                    i += 1
                elif tok == "--no-visit-last":
                    prefer_last = False
                    i += 1
                elif not tok.startswith("--") and target_q is None:
                    target_q = tok
                    i += 1
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: poh-next [--target DEST] [--altar] [--no-visit-last]")
                continue
            emit(
                format_poh_next(
                    backend.poh_next(target=target_q, prefer_visit_last=prefer_last, require_altar=req_altar)
                )
            )
            continue
        if cmd == "travel-ui":
            emit(format_travel_ui(invoke_travel_ui(backend)))
            continue
        if cmd == "travel-ui-next":
            if not rest:
                emit("[ERR] Usage: travel-ui-next --target <dest>")
                continue
            target_parts: list[str] = []
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--target" and i + 1 < len(rest):
                    target_parts.append(rest[i + 1])
                    i += 2
                elif tok.startswith("--"):
                    bad = True
                    break
                else:
                    target_parts.append(tok)
                    i += 1
            target_s = " ".join(target_parts).strip()
            if bad or not target_s:
                emit("[ERR] Usage: travel-ui-next --target <dest>")
                continue
            emit(format_travel_ui_next(invoke_travel_ui_next(backend, target_s)))
            continue
        if cmd == "farming":
            emit(format_farming_state(invoke_farming_state(backend)))
            continue
        if cmd == "farm-next":
            bh = False
            seed_q: str | None = None
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--birdhouses":
                    bh = True
                    i += 1
                elif tok == "--seed" and i + 1 < len(rest):
                    seed_q = rest[i + 1]
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: farm-next [--birdhouses] [--seed NAME]")
                continue
            emit(format_farm_next(invoke_farm_next(backend, birdhouses=bh, seed=seed_q)))
            continue
        if cmd == "shop":
            emit(format_shop_state(invoke_shop_state(backend)))
            continue
        if cmd == "shop-next":
            s_act = "buy"
            s_item: str | None = None
            s_qty = 1
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--action" and i + 1 < len(rest):
                    s_act = rest[i + 1]
                    i += 2
                elif tok == "--item" and i + 1 < len(rest):
                    s_item = rest[i + 1]
                    i += 2
                elif tok == "--qty" and i + 1 < len(rest):
                    try:
                        s_qty = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: shop-next [--action buy|sell] [--item Q] [--qty 1]")
                continue
            emit(format_shop_next(invoke_shop_next(backend, action=s_act, item=s_item, qty=s_qty)))
            continue
        if cmd == "clue":
            emit(format_clue_state(invoke_clue_state(backend)))
            continue
        if cmd == "clue-next":
            emit(format_clue_next(invoke_clue_next(backend)))
            continue
        if cmd == "modals":
            world_v: int | None = None
            if len(rest) == 2 and rest[0] == "--world":
                try:
                    world_v = int(rest[1])
                except ValueError:
                    emit("[ERR] Usage: modals [--world N]")
                    continue
            elif len(rest) == 1 and rest[0].isdigit():
                world_v = int(rest[0])
            elif rest:
                emit("[ERR] Usage: modals [--world N]")
                continue
            emit(format_ui_modals(backend.ui_modals_state(world=world_v)))
            continue
        if cmd == "modal-next":
            world_v = None
            if len(rest) == 2 and rest[0] == "--world":
                try:
                    world_v = int(rest[1])
                except ValueError:
                    emit("[ERR] Usage: modal-next [--world N]")
                    continue
            elif len(rest) == 1 and rest[0].isdigit():
                world_v = int(rest[0])
            elif rest:
                emit("[ERR] Usage: modal-next [--world N]")
                continue
            emit(format_ui_modal_next(backend.ui_modal_next(target_world=world_v)))
            continue
        if cmd == "makex":
            emit(format_makex_state(backend.makex_state()))
            continue
        if cmd == "makex-next":
            mk_item: str | None = None
            if len(rest) == 2 and rest[0] == "--item":
                mk_item = rest[1]
            elif len(rest) == 1 and not rest[0].startswith("--"):
                mk_item = rest[0]
            elif rest:
                emit("[ERR] Usage: makex-next [--item <substr>]")
                continue
            emit(format_makex_next(backend.makex_next(item=mk_item)))
            continue
        if cmd == "spells":
            emit(format_spells_state(backend.spells_state()))
            continue
        if cmd == "spell-next":
            if not rest:
                emit("[ERR] Usage: spell-next <spell> [--item Q] [--alch-slot 11]")
                continue
            item_q = None
            alch_slot = 11
            spell_parts: list[str] = []
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--item" and i + 1 < len(rest):
                    item_q = rest[i + 1]
                    i += 2
                elif tok == "--alch-slot" and i + 1 < len(rest):
                    try:
                        alch_slot = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                else:
                    spell_parts.append(tok)
                    i += 1
            if bad or not spell_parts:
                emit("[ERR] Usage: spell-next <spell> [--item Q] [--alch-slot 11]")
                continue
            emit(format_spell_next(backend.spell_next(spell=" ".join(spell_parts), target_item=item_q, alch_slot=alch_slot)))
            continue
        if cmd == "prayer":
            emit(format_prayer_state(backend.prayer_state()))
            continue
        if cmd == "prayer-next":
            pray_q = None
            quick_v = False
            enable_v = True
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--pray" and i + 1 < len(rest):
                    pray_q = rest[i + 1]
                    i += 2
                elif tok == "--quick":
                    quick_v = True
                    i += 1
                elif tok == "--off":
                    enable_v = False
                    i += 1
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: prayer-next [--pray NAME] [--quick] [--off]")
                continue
            emit(format_prayer_next(backend.prayer_next(pray=pray_q, quick=quick_v, enable=enable_v)))
            continue
        if cmd == "loot-next":
            min_gp = 500
            always_list: list[str] = []
            max_dist = 12
            live_prices = False
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--min-gp" and i + 1 < len(rest):
                    try:
                        min_gp = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--always" and i + 1 < len(rest):
                    always_list.append(rest[i + 1])
                    i += 2
                elif tok == "--max-dist" and i + 1 < len(rest):
                    try:
                        max_dist = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--live-prices":
                    live_prices = True
                    i += 1
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: loot-next [--min-gp 500] [--always Q ...] [--max-dist 12] [--live-prices]")
                continue
            emit(
                format_loot_next(
                    backend.loot_next(
                        min_value_gp=min_gp,
                        always_loot=always_list or None,
                        max_distance=max_dist,
                        live_prices=live_prices,
                    )
                )
            )
            continue
        if cmd == "combat-next":
            target_npc = None
            eat_hp: int | None = None
            eat_pct = 0.55
            pray_below = 15
            protect_v: str | None = None
            spec_at: int | None = None
            max_dist = 12
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--target" and i + 1 < len(rest):
                    target_npc = rest[i + 1]
                    i += 2
                elif tok == "--eat-hp" and i + 1 < len(rest):
                    try:
                        eat_hp = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--eat-pct" and i + 1 < len(rest):
                    try:
                        eat_pct = float(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--pray-below" and i + 1 < len(rest):
                    try:
                        pray_below = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--protect" and i + 1 < len(rest):
                    protect_v = rest[i + 1]
                    i += 2
                elif tok == "--spec-at" and i + 1 < len(rest):
                    try:
                        spec_at = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--max-dist" and i + 1 < len(rest):
                    try:
                        max_dist = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: combat-next [--target NPC] [--eat-hp N] [--eat-pct 0.55] [--pray-below 15] [--protect melee|missiles|magic] [--spec-at N] [--max-dist 12]")
                continue
            emit(
                format_combat_next(
                    backend.combat_next(
                        target=target_npc,
                        eat_hp=eat_hp,
                        eat_pct=eat_pct,
                        pray_below=pray_below,
                        protect=protect_v,
                        spec_at=spec_at,
                        max_distance=max_dist,
                    )
                )
            )
            continue
        if cmd == "entities":
            radius = 20
            name_filter: str | None = None
            actionable = True
            limit = 64
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--name" and i + 1 < len(rest):
                    name_filter = rest[i + 1] or None
                    i += 2
                elif tok == "--all":
                    actionable = False
                    i += 1
                elif tok == "--limit" and i + 1 < len(rest):
                    try:
                        limit = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                else:
                    try:
                        radius = int(tok)
                    except ValueError:
                        bad = True
                        break
                    i += 1
            if bad:
                emit("[ERR] Usage: entities [radius] [--name Q] [--all] [--limit N]")
                continue
            snap = snapshot_to_dict(backend.snapshot())
            px, py, _ = _extract_xy_plane(snap.get("player") or {})
            emit(
                format_entities(
                    backend.entities(radius=radius, name=name_filter, actionable=actionable, limit=limit),
                    player_xy=(px, py),
                )
            )
            continue
        if cmd == "player":
            emit(format_player_state(backend.player_state()))
            continue
        if cmd == "dialogue":
            emit(format_dialogue_state(backend.dialogue_state()))
            continue
        if cmd == "dialogue-next":
            choices: list[str] = []
            preset: str | None = None
            cache_path: str | None = None
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--choose" and i + 1 < len(rest):
                    choices.append(rest[i + 1])
                    i += 2
                elif tok == "--preset" and i + 1 < len(rest):
                    preset = rest[i + 1]
                    i += 2
                elif tok == "--cache-path" and i + 1 < len(rest):
                    cache_path = rest[i + 1]
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: dialogue-next [--choose <substr> ...] [--preset <quest>] [--cache-path PATH]")
                continue
            emit(
                format_dialogue_next(
                    backend.dialogue_next(
                        choices=choices or None,
                        preset=preset,
                        cache_path=cache_path,
                    )
                )
            )
            continue
        if cmd == "menu":
            emit(format_menu_state(backend.menu_state()))
            continue
        if cmd == "varbits":
            if not rest:
                emit("[ERR] Usage: varbits <id> [id ...]")
                continue
            try:
                ids = [int(x) for x in rest]
            except ValueError:
                emit("[ERR] Usage: varbits <id> [id ...]")
                continue
            emit(format_varbits(backend.varbits(ids)))
            continue
        if cmd == "varbit-diffs":
            since_tick = 0
            limit_v = 50
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--since-tick" and i + 1 < len(rest):
                    try:
                        since_tick = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--limit" and i + 1 < len(rest):
                    try:
                        limit_v = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: varbit-diffs [--since-tick N] [--limit N]")
                continue
            emit(format_varbit_diffs(backend.varbit_diffs(since_tick=since_tick, limit=limit_v)))
            continue
        if cmd == "record":
            dur_s = 30.0
            poll_ms = 600
            out_log: str | None = None
            out_jsonl: str | None = None
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--duration" and i + 1 < len(rest):
                    try:
                        dur_s = float(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--poll-ms" and i + 1 < len(rest):
                    try:
                        poll_ms = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--out" and i + 1 < len(rest):
                    out_log = rest[i + 1]
                    i += 2
                elif tok == "--jsonl" and i + 1 < len(rest):
                    out_jsonl = rest[i + 1]
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: record [--duration S] [--poll-ms MS] [--out path.log] [--jsonl path.jsonl]")
                continue
            emit(
                format_transcript_summary(
                    invoke_record_transcript(
                        backend,
                        duration_s=dur_s,
                        poll_interval_ms=poll_ms,
                        out_log=out_log,
                        out_jsonl=out_jsonl,
                    )
                )
            )
            continue
        if cmd == "project":
            if not rest:
                emit("[ERR] Usage: project <x,y[,p]> [x2,y2[,p] ...]")
                continue
            try:
                tiles = parse_tiles_list(rest)
            except ValueError as exc:
                emit(f"[ERR] {exc}")
                continue
            emit(format_projections(backend.project_tiles(tiles)))
            continue
        if cmd == "next-hop":
            if not rest:
                emit("[ERR] Usage: next-hop <dest> [--lead 5] [--hop 12] [--arrive 2]")
                continue
            lead_tiles = 5
            hop_tiles = 12
            arrive_radius = 2
            dest_parts: list[str] = []
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--lead" and i + 1 < len(rest):
                    try:
                        lead_tiles = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--hop" and i + 1 < len(rest):
                    try:
                        hop_tiles = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--arrive" and i + 1 < len(rest):
                    try:
                        arrive_radius = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                else:
                    dest_parts.append(tok)
                    i += 1
            if bad or not dest_parts:
                emit("[ERR] Usage: next-hop <dest> [--lead 5] [--hop 12] [--arrive 2]")
                continue
            dest = _parse_dest(" ".join(dest_parts))
            emit(format_next_hop(backend.next_hop(dest, lead_tiles=lead_tiles, hop_tiles=hop_tiles, arrive_radius=arrive_radius)))
            continue
        if cmd == "wait":
            if not rest:
                emit("[ERR] Usage: wait <predicate> [predicate ...] [--timeout S]")
                continue
            preds: list[str] = []
            timeout_s = 15.0
            i = 0
            bad = False
            while i < len(rest):
                if rest[i] == "--timeout" and i + 1 < len(rest):
                    try:
                        timeout_s = float(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif rest[i] == "--until" and i + 1 < len(rest):
                    preds.append(rest[i + 1])
                    i += 2
                else:
                    preds.append(rest[i])
                    i += 1
            if bad or not preds:
                emit("[ERR] Usage: wait <predicate> [predicate ...] [--timeout S]")
                continue
            emit(format_wait_result(backend.wait_until(preds, timeout_s=timeout_s)))
            continue
        if cmd == "scorecard":
            duration_s = 10.0
            poll_ms = 500
            out_jsonl: str | None = None
            replay_dir: str | None = None
            target_npc: str | None = None
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--duration" and i + 1 < len(rest):
                    try:
                        duration_s = float(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--poll-ms" and i + 1 < len(rest):
                    try:
                        poll_ms = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--out" and i + 1 < len(rest):
                    out_jsonl = rest[i + 1]
                    i += 2
                elif tok == "--replay-dir" and i + 1 < len(rest):
                    replay_dir = rest[i + 1]
                    i += 2
                elif tok == "--target-npc" and i + 1 < len(rest):
                    target_npc = rest[i + 1]
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: scorecard [--duration S] [--poll-ms MS] [--target-npc NAME] [--out path] [--replay-dir dir]")
                continue
            emit(
                format_scorecard(
                    invoke_scorecard(
                        backend,
                        duration_s=duration_s,
                        poll_interval_ms=poll_ms,
                        out_jsonl=out_jsonl,
                        replay_dir=replay_dir,
                        target_npc=target_npc,
                    )
                )
            )
            continue
        if cmd == "poi":
            if not rest:
                emit("[ERR] Usage: poi <query>")
                continue
            emit(format_pois(backend.nearest_poi(" ".join(rest))))
            continue
        if cmd == "route":
            if not rest:
                emit("[ERR] Usage: route <dest>")
                continue
            dest = _parse_dest(" ".join(rest))
            res = backend.plan_route(dest)
            active_route = _extract_route_tiles(res)
            emit(format_route(res))
            if active_route:
                emit(render_frame(backend, color=color, route_tiles=active_route))
            continue
        if cmd == "search":
            if not rest:
                emit("[ERR] Usage: search <query> [--kind K]")
                continue
            kind: str | None = None
            q_parts: list[str] = []
            i = 0
            while i < len(rest):
                if rest[i] == "--kind" and i + 1 < len(rest):
                    kind = rest[i + 1]
                    i += 2
                else:
                    q_parts.append(rest[i])
                    i += 1
            query = " ".join(q_parts).strip()
            if not query:
                emit("[ERR] Usage: search <query> [--kind K]")
                continue
            emit(format_search_results(backend.search_atlas(query, kind=kind)))
            continue
        if cmd == "tile":
            if not rest:
                snap = snapshot_to_dict(backend.snapshot())
                tx, ty, tp = _extract_xy_plane(snap.get("player") or {})
            elif len(rest) in (2, 3):
                try:
                    tx, ty = int(rest[0]), int(rest[1])
                    tp = int(rest[2]) if len(rest) == 3 else None
                except ValueError:
                    emit("[ERR] Usage: tile [x y [plane]]")
                    continue
            else:
                emit("[ERR] Usage: tile [x y [plane]]")
                continue
            emit(format_tile(backend.inspect_tile(tx, ty, plane=tp)))
            continue
        if cmd == "price":
            if not rest:
                emit("[ERR] Usage: price <item> [--offline]")
                continue
            offline = False
            item_parts: list[str] = []
            for tok in rest:
                if tok == "--offline":
                    offline = True
                else:
                    item_parts.append(tok)
            item_q = " ".join(item_parts).strip()
            if not item_q:
                emit("[ERR] Usage: price <item> [--offline]")
                continue
            emit(format_ge_price(backend.ge_price(item_q, offline=offline)))
            continue
        if cmd == "alpha":
            category = "all"
            budget_gp = 15_000_000
            limit = 10
            offline = False
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--category" and i + 1 < len(rest):
                    category = rest[i + 1]
                    i += 2
                elif tok == "--budget" and i + 1 < len(rest):
                    try:
                        budget_gp = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--limit" and i + 1 < len(rest):
                    try:
                        limit = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                elif tok == "--offline":
                    offline = True
                    i += 1
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: alpha [--category C] [--budget N] [--limit N] [--offline]")
                continue
            try:
                res = invoke_alpha_scan(
                    budget_gp=budget_gp,
                    category=category,
                    offline=offline,
                    limit=limit,
                    backend=backend,
                )
            except ValueError as exc:
                emit(f"[ERR] {exc}")
                continue
            emit(format_alpha_scan(res))
            continue

        if cmd == "equipment":
            emit(format_equipment_state(backend.equipment_state()))
            continue
        if cmd == "teleport-next":
            if not rest:
                emit("[ERR] Usage: teleport-next <dest> [--unlock fairy_rings,spirit_trees,gliders] [--no-home-tele]")
                continue
            dest_parts: list[str] = []
            unlocks: list[str] = []
            allow_home = True
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--unlock" and i + 1 < len(rest):
                    unlocks.extend(u.strip() for u in rest[i + 1].split(",") if u.strip())
                    i += 2
                elif tok == "--no-home-tele":
                    allow_home = False
                    i += 1
                elif tok.startswith("--"):
                    bad = True
                    break
                else:
                    dest_parts.append(tok)
                    i += 1
            if bad or not dest_parts:
                emit("[ERR] Usage: teleport-next <dest> [--unlock fairy_rings,spirit_trees,gliders] [--no-home-tele]")
                continue
            dest = _parse_dest(" ".join(dest_parts))
            emit(
                format_teleport_next(
                    backend.teleport_next(
                        dest,
                        unlocked_networks=unlocks or None,
                        allow_home_tele=allow_home,
                    )
                )
            )
            continue
        if cmd == "ge-reprice":
            offline = False
            bump_pct = 5
            i = 0
            bad = False
            while i < len(rest):
                tok = rest[i]
                if tok == "--offline":
                    offline = True
                    i += 1
                elif tok == "--bump" and i + 1 < len(rest):
                    try:
                        bump_pct = int(rest[i + 1])
                    except ValueError:
                        bad = True
                        break
                    i += 2
                else:
                    bad = True
                    break
            if bad:
                emit("[ERR] Usage: ge-reprice [--offline] [--bump 5]")
                continue
            emit(format_ge_reprice(backend.ge_reprice(offline=offline, bump_pct=bump_pct)))
            continue

        emit(f"[ERR] Unknown command: {cmd!r}. Type 'help' for commands.")
