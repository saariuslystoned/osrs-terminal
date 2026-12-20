"""Unified read-only LiveBackend implementing the osrs-terminal v0.2 shared public contract.

Supports:
- mode="auto": prefers RuneLiteRpcPlugin -> live RuneLite Development trace (+ WikiSync) -> mock
- mode="rpc": RuneLiteRpcPlugin loopback HTTP/SSE only
- mode="live-trace": RuneLite Development probe trace (+ optional WikiSync)
- mode="mock": deterministic zero-file offline mock mode
"""

from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from .alpha_scout import fetch_wiki_market
from .atlas_adapter import AtlasAdapter
from .clue import plan_clue_step
from .combat import plan_combat_step, plan_loot_step, plan_prayer_step, plan_spell_step
from .diaries import collect_diary_var_ids, evaluate_diaries, normalize_diary_region, normalize_diary_tier
from .dialogue import DialogueCache, normalize_dialogue, plan_dialogue_step
from .farming import plan_birdhouse_next, plan_farm_next
from .live_bridge import TraceTailer, WikiSyncClient, classify_locked_door_chat
from .models import (
    COL_SQ_BLOCKED,
    LANDMARKS,
    TravelUiState,
    WorldSnapshot,
    compute_inventory_meta,
    resolve_area_label,
)
from .poh import plan_poh_step, plan_ui_modal_step
from .portal_nexus import portal_nexus_next
from .quest_guide import resolve_quest_guide
from .rpc_client import MAX_VARS_PER_QUERY, RuneLiteRpcClient, rpc_snapshot_to_world
from .shop import plan_shop_step
from .skilling import plan_inventory_op, plan_object_interact
from .teleport import plan_ge_reprice, plan_teleport_route
from .trading import (
    GeBuyLimitTracker,
    plan_bank_batch,
    plan_bank_step,
    plan_ge_batch,
    plan_ge_step,
    plan_makex_step,
    suggest_ge_reprice_bump,
)
from .travel_ui import plan_travel_ui_step

VALID_MODES: frozenset[str] = frozenset({"auto", "rpc", "live-trace", "mock"})

WIKI_PRICES_LATEST_URL = "https://prices.runescape.wiki/api/v1/osrs/latest"
WIKI_PRICES_MAPPING_URL = "https://prices.runescape.wiki/api/v1/osrs/mapping"
WIKI_USER_AGENT = "osrs-terminal/0.3 (local read-only CLI; https://github.com/saariuslystoned/osrs-terminal)"


def _is_tile_blocked_in_collision(
    x: int,
    y: int,
    plane: int,
    live_collision: tuple[int, int, int, list[list[int]]] | None,
) -> bool:
    """Return whether a tile is square-blocked in the live collision overlay."""
    if live_collision is None:
        return False
    origin_x, origin_y, overlay_plane, rows = live_collision
    if int(plane) != int(overlay_plane):
        return False
    row_index = int(y) - int(origin_y)
    column_index = int(x) - int(origin_x)
    if row_index < 0 or row_index >= len(rows):
        return False
    row = rows[row_index]
    if column_index < 0 or column_index >= len(row):
        return False
    return bool(int(row[column_index]) & COL_SQ_BLOCKED)


def _nearest_walkable_tile(
    x: int,
    y: int,
    plane: int,
    live_collision: tuple[int, int, int, list[list[int]]] | None,
    max_radius: int = 8,
) -> tuple[int, int, int] | None:
    """Find the nearest non-square-blocked tile in the live overlay."""
    radius = max(0, int(max_radius))
    for distance in range(1, radius + 1):
        candidates: list[tuple[int, int, int]] = []
        for dx in range(-distance, distance + 1):
            for dy in range(-distance, distance + 1):
                if max(abs(dx), abs(dy)) != distance:
                    continue
                candidates.append((int(x) + dx, int(y) + dy, int(plane)))
        candidates.sort(key=lambda tile: (abs(tile[0] - x) + abs(tile[1] - y), tile[1], tile[0]))
        for candidate in candidates:
            if not _is_tile_blocked_in_collision(*candidate, live_collision):
                return candidate
    return None

# Built-in offline/mock GE catalog: item_id -> {name, high, low, high_alch}
OFFLINE_GE_CATALOG: dict[int, dict[str, Any]] = {
    4151: {"id": 4151, "name": "Abyssal whip", "high": 1_520_000, "low": 1_495_000, "high_alch": 72_000},
    4587: {"id": 4587, "name": "Dragon scimitar", "high": 60_500, "low": 59_800, "high_alch": 60_000},
    1333: {"id": 1333, "name": "Rune scimitar", "high": 15_400, "low": 15_100, "high_alch": 15_360},
    385: {"id": 385, "name": "Shark", "high": 820, "low": 795, "high_alch": 60},
    379: {"id": 379, "name": "Lobster", "high": 245, "low": 230, "high_alch": 90},
    561: {"id": 561, "name": "Nature rune", "high": 118, "low": 112, "high_alch": 108},
    563: {"id": 563, "name": "Law rune", "high": 132, "low": 126, "high_alch": 144},
    2: {"id": 2, "name": "Cannonball", "high": 182, "low": 176, "high_alch": 3},
    2434: {"id": 2434, "name": "Prayer potion(4)", "high": 9_400, "low": 9_150, "high_alch": 114},
    12625: {"id": 12625, "name": "Stamina potion(4)", "high": 6_900, "low": 6_700, "high_alch": 120},
    1521: {"id": 1521, "name": "Oak logs", "high": 58, "low": 54, "high_alch": 12},
    314: {"id": 314, "name": "Feather", "high": 3, "low": 2, "high_alch": 1},
    1265: {"id": 1265, "name": "Bronze pickaxe", "high": 145, "low": 110, "high_alch": 1},
    13190: {"id": 13190, "name": "Old school bond", "high": 13_800_000, "low": 13_500_000, "high_alch": 0},
}

# Built-in fallback POIs for zero-file offline mock mode
FALLBACK_POIS: tuple[dict[str, Any], ...] = (
    {"name": "Bank booth", "category": "bank", "loc_id": 18491, "x": 3208, "y": 3220, "plane": 2, "area_label": "Lumbridge Castle Bank (3rd Floor)", "actions": ["Bank", "Collect"]},
    {"name": "Bank booth", "category": "bank", "loc_id": 10355, "x": 3092, "y": 3245, "plane": 0, "area_label": "Draynor Village", "actions": ["Bank", "Collect"]},
    {"name": "Bank booth", "category": "bank", "loc_id": 10355, "x": 3269, "y": 3167, "plane": 0, "area_label": "Al Kharid", "actions": ["Bank", "Collect"]},
    {"name": "Grand Exchange booth", "category": "bank", "loc_id": 10061, "x": 3165, "y": 3487, "plane": 0, "area_label": "Grand Exchange", "actions": ["Bank", "Exchange"]},
    {"name": "Altar", "category": "altar", "loc_id": 409, "x": 3243, "y": 3207, "plane": 0, "area_label": "Lumbridge", "actions": ["Pray-at"]},
    {"name": "Cooking range", "category": "range", "loc_id": 114, "x": 3212, "y": 3215, "plane": 0, "area_label": "Lumbridge Castle", "actions": ["Cook"]},
    {"name": "Furnace", "category": "furnace", "loc_id": 24009, "x": 3226, "y": 3254, "plane": 0, "area_label": "Lumbridge", "actions": ["Smelt"]},
    {"name": "Anvil", "category": "anvil", "loc_id": 2097, "x": 3188, "y": 3426, "plane": 0, "area_label": "Varrock", "actions": ["Smith"]},
    {"name": "Oak", "category": "tree", "loc_id": 10820, "x": 3204, "y": 3244, "plane": 0, "area_label": "Lumbridge", "actions": ["Chop down"]},
    {"name": "Staircase", "category": "stairs_ladder", "loc_id": 16671, "x": 3205, "y": 3209, "plane": 0, "area_label": "Lumbridge Castle", "actions": ["Climb-up"]},
)


def compute_ge_tax(price: int, *, item_id: int | None = None) -> int:
    """Compute OSRS 2% GE convenience tax (exempt < 50gp and Old school bonds, capped at 5M gp)."""
    if item_id == 13190 or price < 50:
        return 0
    return min(5_000_000, int(price * 0.02))


def _has_real_actions(entity: dict[str, Any]) -> bool:
    actions = entity.get("actions")
    if not isinstance(actions, list):
        return False
    return any(isinstance(a, str) and a.strip() and a.strip().lower() != "null" for a in actions)


def _is_generic_or_blank_name(name: Any) -> bool:
    if not isinstance(name, str):
        return True
    s = name.strip()
    if not s or s.lower() == "null":
        return True
    for prefix in ("NPC #", "Object #", "Item #"):
        if s.startswith(prefix) and s[len(prefix) :].isdigit():
            return True
    return False


def _entity_coords(item: dict[str, Any]) -> tuple[int | None, int | None, int | None]:
    tile = item.get("tile") or item.get("world_tile")
    if isinstance(tile, (list, tuple)) and len(tile) >= 2:
        return int(tile[0]), int(tile[1]), (int(tile[2]) if len(tile) >= 3 else 0)
    if item.get("x") is not None and item.get("y") is not None:
        return int(item["x"]), int(item["y"]), int(item.get("plane", 0) or 0)
    return None, None, None


def _mock_snapshot(tick: int) -> WorldSnapshot:
    return WorldSnapshot(
        source="mock",
        connected=True,
        logged_in=True,
        stale_ms=0,
        tick=tick,
        world=301,
        area_label="Lumbridge Castle",
        player={
            "x": 3222,
            "y": 3218,
            "plane": 0,
            "hp": 10,
            "max_hp": 10,
            "prayer": 1,
            "max_prayer": 1,
            "run_energy": 100,
            "interacting": None,
        },
        skills={
            "Attack": {"level": 10, "boosted": 10, "xp": 1154},
            "Strength": {"level": 10, "boosted": 10, "xp": 1154},
            "Defence": {"level": 10, "boosted": 10, "xp": 1154},
            "Hitpoints": {"level": 10, "boosted": 10, "xp": 1154},
            "Ranged": {"level": 1, "boosted": 1, "xp": 0},
            "Prayer": {"level": 1, "boosted": 1, "xp": 0},
            "Magic": {"level": 5, "boosted": 5, "xp": 388},
            "Mining": {"level": 7, "boosted": 7, "xp": 650},
            "Woodcutting": {"level": 15, "boosted": 15, "xp": 2411},
        },
        inventory=[
            {"slot": 0, "id": 995, "name": "Coins", "qty": 2500, "actions": ["Drop"], "slot_box": [563, 213, 36, 32]},
            {"slot": 1, "id": 379, "name": "Lobster", "qty": 4, "actions": ["Eat", "Drop"], "slot_box": [605, 213, 36, 32]},
            {"slot": 2, "id": 1351, "name": "Bronze axe", "qty": 1, "actions": ["Wield", "Drop"], "slot_box": [647, 213, 36, 32]},
        ],
        inventory_meta={"used_slots": 3, "free_slots": 25, "is_full": False, "is_empty": False},
        active_tab=3,
        tabs={"inventory": [626, 168, 33, 36]},
        recent_xp_drops=[],
        equipment=[
            {"slot": "weapon", "id": 1323, "name": "Iron scimitar", "qty": 1},
            {"slot": "shield", "id": 1173, "name": "Bronze sq shield", "qty": 1},
        ],
        ge_offers=[],
        npcs=[
            {"id": 3077, "index": 101, "name": "Hans", "combat_level": 0, "x": 3221, "y": 3219, "plane": 0, "tile": [3221, 3219, 0], "actions": ["Talk-to", "Age"]},
            {"id": 3028, "index": 102, "name": "Goblin", "combat_level": 2, "x": 3227, "y": 3220, "plane": 0, "tile": [3227, 3220, 0], "actions": ["Attack"]},
        ],
        objects=[
            {"id": 16671, "name": "Staircase", "x": 3205, "y": 3209, "plane": 0, "tile": [3205, 3209, 0], "actions": ["Climb-up"]},
            {"id": 114, "name": "Cooking range", "x": 3212, "y": 3215, "plane": 0, "tile": [3212, 3215, 0], "actions": ["Cook"]},
        ],
        ground_items=[
            {"id": 526, "name": "Bones", "qty": 1, "x": 3225, "y": 3219, "plane": 0, "tile": [3225, 3219, 0]},
        ],
        menu={"open": False, "box": None, "first_action": "WALK", "entries": []},
        dialogue={"open": False, "speaker": None, "text": None, "options": []},
        window={
            "canvas_size": [765, 503],
            "viewport": [4, 4, 512, 334],
            "origin": [0, 0],
            "focus_owner": True,
            "camera_yaw_pitch": [0, 256],
        },
        recent_events=["[mock] Connected to offline Lumbridge Castle fixture"],
        client_pointer=[256, 168],
        last_selection=None,
        input_prompt={"open": False, "input_type": 0, "title": "", "value": ""},
        recent_chat=[],
        dismissible_npcs=[],
        combat={"in_combat": False, "attackers": [], "recent_hitsplats": []},
    )


def _inventory_signature(inv: list[dict[str, Any]]) -> list[tuple[int, int, int]]:
    out: list[tuple[int, int, int]] = []
    for item in inv:
        if isinstance(item, dict):
            out.append(
                (
                    int(item.get("slot", -1) if item.get("slot") is not None else -1),
                    int(item.get("id", 0) or 0),
                    int(item.get("qty", 0) or 0),
                )
            )
    return out


def _selection_signature(sel: dict[str, Any] | None) -> tuple[Any, ...] | None:
    if not isinstance(sel, dict):
        return None
    return (sel.get("ts_ms"), sel.get("tick"), sel.get("option"), sel.get("target"), sel.get("type"))


def _chat_signature(msg: dict[str, Any]) -> tuple[Any, ...]:
    return (msg.get("ts_ms"), msg.get("tick"), str(msg.get("text") or ""))


def _dialogue_signature(dlg: dict[str, Any]) -> tuple[Any, ...]:
    return (
        bool(dlg.get("open", False)),
        str(dlg.get("speaker") or ""),
        str(dlg.get("text") or ""),
        tuple(str(o) for o in (dlg.get("options") or [])),
    )


def _collect_nearby_doors(
    live_objects: list[dict[str, Any]],
    px: int,
    py: int,
    pp: int,
    *,
    max_radius: int = 12,
    dest: tuple[int, int, int] | None = None,
    reachable_tiles: set[tuple[int, int]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract nearby doors/gates/barriers (with hitboxes) and classify closed/locked blockers."""
    door_tokens = ("door", "gate", "grille", "portcullis", "barrier", "archway")
    non_door_openables = (
        "chest",
        "crate",
        "box",
        "sack",
        "drawer",
        "cupboard",
        "coffin",
        "wardrobe",
        "bookcase",
        "bank",
        "barrel",
        "armour case",
        "armor case",
        "cape rack",
        "toy box",
        "fancy dress",
        "larder",
        "shelves",
        "shelf",
        "costume",
        "display",
        "tool store",
    )
    open_actions = ("open", "unlock", "pick-lock")

    nearby: list[dict[str, Any]] = []
    seen: set[tuple[int, int, int, int]] = set()
    for obj in live_objects or []:
        if not isinstance(obj, dict):
            continue
        ox, oy, op = _entity_coords(obj)
        if ox is None or oy is None:
            continue
        plane = int(op) if op is not None else pp
        if plane != pp:
            continue
        dist = max(abs(ox - px), abs(oy - py))
        if dist > max_radius:
            continue

        obj_name = str(obj.get("name") or f"Object #{obj.get('id', 0)}")
        name_low = obj_name.lower()
        raw_actions = [str(a).strip() for a in (obj.get("actions") or []) if a and str(a).strip()]
        acts_low = [a.lower() for a in raw_actions]
        raw_oc = str(obj.get("open_closed") or "").strip()

        is_named_door = any(tok in name_low for tok in door_tokens)
        is_openable_door = any(a in open_actions for a in acts_low) and not any(
            bad in name_low for bad in non_door_openables
        )
        if not (is_named_door or is_openable_door or raw_oc.lower() in ("open", "close")):
            continue

        oid = int(obj.get("id", 0) or 0)
        key = (oid, ox, oy, plane)
        if key in seen:
            continue
        seen.add(key)

        open_closed: str | None = raw_oc or None
        if open_closed is None:
            if any(a in open_actions for a in acts_low):
                open_closed = "Open"
            elif "close" in acts_low:
                open_closed = "Close"

        if "in_viewport" in obj:
            in_vp = bool(obj["in_viewport"])
        else:
            in_vp = obj.get("canvas_point") is not None or obj.get("clickbox") is not None

        entry: dict[str, Any] = {
            "id": oid,
            "name": obj_name,
            "tile": [ox, oy, plane],
            "distance": dist,
            "actions": raw_actions,
            "open_closed": open_closed,
            "canvas_point": obj.get("canvas_point"),
            "clickbox": obj.get("clickbox"),
            "hull_points": obj.get("hull_points"),
            "in_viewport": in_vp,
        }
        if reachable_tiles is not None:
            entry["reachable"] = any(
                (ox + rx, oy + ry) in reachable_tiles
                for rx, ry in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))
            )
        nearby.append(entry)

    nearby.sort(key=lambda d: (0 if d.get("reachable", True) else 1, d["distance"], d["id"]))
    nearby = nearby[:8]

    blocking: list[dict[str, Any]] = []
    if dest is not None:
        gx, gy, _ = dest
        min_x, max_x = min(px, gx) - 4, max(px, gx) + 4
        min_y, max_y = min(py, gy) - 4, max(py, gy) + 4
    else:
        min_x = max_x = min_y = max_y = 0

    for d in nearby:
        acts_low = [str(a).lower() for a in (d.get("actions") or [])]
        name_low = str(d.get("name") or "").lower()
        oc_low = str(d.get("open_closed") or "").lower()
        is_closed_or_locked = (
            oc_low == "open"
            or any(a in open_actions for a in acts_low)
            or (any(tok in name_low for tok in door_tokens) and "close" not in acts_low)
        )
        if not is_closed_or_locked:
            continue
        if dest is None:
            blocking.append(d)
        else:
            ox, oy = int(d["tile"][0]), int(d["tile"][1])
            if int(d["distance"]) <= 6 or (min_x <= ox <= max_x and min_y <= oy <= max_y):
                blocking.append(d)

    return nearby, blocking


def _is_safe_fixed_minimap_point(
    mp: Any,
    canvas_size: Any = None,
) -> bool:
    """Return True iff minimap_point [mx, my] lies inside the orb-free inner minimap disc.

    On OSRS fixed-mode (765x503), minimap center is (643, 83) with ~72px outer rim.
    HP/Prayer/Run orbs sit at x <= 577, Spec orb at (x <= 600, y >= 134),
    Compass at (x <= 582, y <= 38), and World Map / Wiki at (x >= 696, y >= 124).
    """
    if not (isinstance(mp, (list, tuple)) and len(mp) >= 2):
        return False
    try:
        mx, my = float(mp[0]), float(mp[1])
    except (TypeError, ValueError):
        return False
    # Only enforce fixed-mode geometry when canvas is fixed-mode (or unspecified).
    if isinstance(canvas_size, (list, tuple)) and len(canvas_size) >= 2:
        try:
            cw, ch = int(canvas_size[0]), int(canvas_size[1])
            if (cw, ch) != (765, 503):
                return True
        except (TypeError, ValueError):
            pass
    if math.hypot(mx - 643.0, my - 83.0) > 64.0:
        return False
    if mx < 578.0:
        return False
    if mx <= 600.0 and my >= 134.0:
        return False
    if mx <= 582.0 and my <= 38.0:
        return False
    if mx >= 696.0 and my >= 124.0:
        return False
    return True


def _select_hop_waypoint(
    *,
    start: tuple[int, int, int],
    goal: tuple[int, int, int],
    waypoints: list[Any],
    hop_tiles: int,
) -> tuple[int, int, int]:
    """Select the farthest waypoint along the planned path within min(hop_tiles, 14) Chebyshev tiles."""
    sx, sy, sp = start
    cap = max(1, min(int(hop_tiles), 14))
    pts: list[tuple[int, int, int]] = []
    for raw in waypoints:
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            pts.append((int(raw[0]), int(raw[1]), int(raw[2]) if len(raw) >= 3 else sp))
    if not pts:
        pts = [start, goal]
    elif pts[0] != start:
        pts.insert(0, start)

    best: tuple[int, int, int] | None = None
    saw_plane_transition = False
    path_steps = 0
    for a, b in zip(pts, pts[1:]):
        if a[2] != sp:
            saw_plane_transition = True
            break
        if b[2] != sp:
            saw_plane_transition = True
        dx = b[0] - a[0]
        dy = b[1] - a[1]
        steps = max(abs(dx), abs(dy))
        if steps == 0:
            if b[2] != sp:
                break
            continue
        for i in range(1, steps + 1):
            t = i / steps
            wx = int(round(a[0] + dx * t))
            wy = int(round(a[1] + dy * t))
            path_steps += 1
            d_cheb = max(abs(wx - sx), abs(wy - sy))
            # Enforce BOTH cumulative path length <= cap (prevents skipping past a wall-detour
            # corner onto the far side of a U-shaped wall/mansion!) AND circular Euclidean radius
            # <= cap (keeps diagonal hops inside RuneLite's circular minimap rim).
            d_euclid = math.hypot(wx - sx, wy - sy)
            if d_cheb >= 1 and d_euclid <= cap + 0.25 and path_steps <= cap:
                best = (wx, wy, sp)
            elif (d_euclid > cap + 0.25 or path_steps > cap) and best is not None:
                return best
        if b[2] != sp:
            break
    if best is not None:
        return best
    if saw_plane_transition:
        return start
    # Fallback: step directly toward same-plane goal clamped to circular cap
    if goal[2] != sp:
        return start
    dx, dy = goal[0] - sx, goal[1] - sy
    dist_euclid = math.hypot(dx, dy)
    if dist_euclid == 0:
        return goal
    scale = min(1.0, cap / dist_euclid)
    return (int(round(sx + dx * scale)), int(round(sy + dy * scale)), sp)


def _select_waypoint_before_obstacle(
    *,
    start: tuple[int, int, int],
    goal: tuple[int, int, int],
    waypoints: list[Any],
    hop_tiles: int,
    obstacle_tile: tuple[int, int, int],
) -> tuple[int, int, int]:
    """Select the last walkable waypoint strictly before a blocking obstacle tile.

    The returned tile is always on the player's side of ``obstacle_tile``:
    its Chebyshev distance from ``start`` is ``< obs_dist`` (and it never
    equals the obstacle tile). When the player is adjacent to the obstacle
    (``obs_dist <= 1``) no tile exists strictly before it, so the player's
    own tile is returned.
    """
    sx, sy, sp = start
    ox, oy, op = obstacle_tile
    if op != sp:
        return _select_hop_waypoint(
            start=start, goal=goal, waypoints=waypoints, hop_tiles=hop_tiles
        )
    obs_dist = max(abs(ox - sx), abs(oy - sy))
    if obs_dist <= 1:
        return start
    effective_hop = min(int(hop_tiles), obs_dist - 1)
    wp = _select_hop_waypoint(
        start=start, goal=goal, waypoints=waypoints, hop_tiles=effective_hop
    )
    wp_dist = max(abs(wp[0] - sx), abs(wp[1] - sy))
    if (wp[0], wp[1]) == (ox, oy) or wp_dist >= obs_dist:
        return start
    return wp


class LiveBackend:
    """Unified read-only OSRS terminal backend (RPC -> live trace + WikiSync -> mock)."""

    def __init__(
        self,
        *,
        mode: str = "auto",
        rpc_url: str | None = None,
        trace_dir: str | None = None,
        atlas_db: str | None = None,
        wikisync: bool = True,
    ) -> None:
        if mode not in VALID_MODES:
            raise ValueError(f"Invalid mode {mode!r}; expected one of {sorted(VALID_MODES)}")
        self.mode = mode
        self._wikisync_enabled = bool(wikisync) and mode != "mock"
        self._mock_tick = 1000
        self._last_snapshot: WorldSnapshot | None = None

        self._rpc = RuneLiteRpcClient(rpc_url=rpc_url) if mode in ("auto", "rpc") else None
        self._trace = TraceTailer(trace_dir=trace_dir) if mode in ("auto", "live-trace") else None
        self._wikisync = WikiSyncClient() if self._wikisync_enabled else None

        # In mock mode with no explicit atlas_db, stay zero-file offline unless user explicitly passes atlas_db
        if mode == "mock" and atlas_db is None:
            self._atlas = AtlasAdapter(db_path="")
        else:
            self._atlas = AtlasAdapter(db_path=atlas_db)

        # GE price cache (in-memory TTL) + rolling 4h buy-limit tracker
        self._ge_latest_cache: dict[str, Any] = {}
        self._ge_latest_ts: float = 0.0
        self._ge_mapping_cache: list[dict[str, Any]] = []
        self._ge_mapping_ts: float = 0.0
        self._ge_ttl_sec: float = 90.0
        self._ge_limits = GeBuyLimitTracker()
        self._agility_cache_level = 1
        self._agility_cache_ts = 0.0

    def __enter__(self) -> "LiveBackend":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _area_label_for(self, x: int, y: int, plane: int) -> str:
        return self._atlas.area_label(x, y, plane)

    def _enrich_entity_live_first(self, item: dict[str, Any], kind: str) -> dict[str, Any]:
        """Live-first entity enrichment: NEVER overwrite non-empty live name or actions with Atlas."""
        out = dict(item)
        if self._atlas.available and _is_generic_or_blank_name(out.get("name")):
            eid = out.get("id")
            if eid is not None:
                try:
                    iid = int(eid)
                except (TypeError, ValueError):
                    iid = 0
                if iid > 0:
                    resolved: str | None = None
                    if kind == "npc":
                        resolved = self._atlas.lookup_npc_name(iid)
                    elif kind == "object":
                        resolved = self._atlas.lookup_loc_name(iid)
                    elif kind == "ground_item":
                        resolved = self._atlas.lookup_item_name(iid)
                    if resolved:
                        out["name"] = resolved
        return out

    def _filter_entity_bucket(
        self,
        items: list[dict[str, Any]],
        *,
        kind: str,
        px: int,
        py: int,
        radius: int,
        actionable: bool,
        name: str | None,
        tile: tuple[int, int, int] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        name_low = name.strip().lower() if (name is not None and name.strip()) else None
        filtered: list[tuple[int, dict[str, Any]]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            item = self._enrich_entity_live_first(raw, kind)
            # Drop zero-action scenery objects when actionable=True
            if actionable and kind == "object" and not _has_real_actions(item):
                continue
            ix, iy, ip = _entity_coords(item)
            if tile is not None:
                if ix != int(tile[0]) or iy != int(tile[1]) or (ip is not None and ip != int(tile[2])):
                    continue
                dist = 0
            elif px != 0 or py != 0:
                if ix is not None and iy is not None:
                    dist = max(abs(ix - px), abs(iy - py))
                    if dist > radius:
                        continue
                else:
                    dist = 0
            else:
                try:
                    dist = int(item.get("distance", 0) or 0)
                except (TypeError, ValueError):
                    dist = 0
            if name_low is not None:
                nm = str(item.get("name") or "").lower()
                if name_low not in nm:
                    continue
            if (px != 0 or py != 0) and ix is not None and iy is not None:
                item.setdefault("distance", max(abs(ix - px), abs(iy - py)))
            filtered.append((dist, item))

        filtered.sort(key=lambda pair: pair[0])
        return [pair[1] for pair in filtered[: max(1, int(limit))]]

    def _fetch_rpc_snapshot(
        self,
        *,
        compact: bool = True,
        actionable_only: bool = True,
        entity_radius: int = 16,
        entity_limit: int = 16,
    ) -> WorldSnapshot | None:
        if self._rpc is None:
            return None
        try:
            self._rpc.discover()
            if self._rpc.endpoint is None:
                return None
            raw_snap = self._rpc.snapshot()
            eff_actionable = bool(actionable_only) if compact else False
            eff_radius = int(entity_radius) if compact else max(int(entity_radius), 20)
            eff_limit = int(entity_limit) if compact else max(int(entity_limit), 128)
            try:
                raw_entities = self._rpc.entities(
                    radius=eff_radius,
                    actionable=eff_actionable,
                    limit=eff_limit,
                )
            except Exception:
                raw_entities = None
            # Keep player snapshot coherent with entities if a teleport/tick occurred between the two GETs.
            if (
                isinstance(raw_entities, dict)
                and raw_entities.get("tick") is not None
                and raw_snap.get("tick") is not None
                and int(raw_entities["tick"]) > int(raw_snap["tick"])
            ):
                try:
                    raw_snap = self._rpc.snapshot()
                except Exception:
                    pass
            snap = rpc_snapshot_to_world(
                raw_snap,
                raw_entities=raw_entities,
                area_resolver=self._area_label_for,
            )
            # When live /v1/entities supplied the entity buckets, RuneLite's ClientThread already
            # filtered by live player tile, plane, and radius; avoid dropping post-teleport entities
            # against an older snapshot player tile.
            if isinstance(raw_entities, dict):
                filter_px, filter_py = 0, 0
            else:
                filter_px = int(snap.player.get("x", 0) or 0)
                filter_py = int(snap.player.get("y", 0) or 0)
            # Enforce local actionable/limit/live-first guard even against v0.1 RPC servers
            snap.npcs = self._filter_entity_bucket(
                snap.npcs,
                kind="npc",
                px=filter_px,
                py=filter_py,
                radius=eff_radius,
                actionable=eff_actionable,
                name=None,
                tile=None,
                limit=eff_limit,
            )
            snap.objects = self._filter_entity_bucket(
                snap.objects,
                kind="object",
                px=filter_px,
                py=filter_py,
                radius=eff_radius,
                actionable=eff_actionable,
                name=None,
                tile=None,
                limit=eff_limit,
            )
            snap.ground_items = self._filter_entity_bucket(
                snap.ground_items,
                kind="ground_item",
                px=filter_px,
                py=filter_py,
                radius=eff_radius,
                actionable=eff_actionable,
                name=None,
                tile=None,
                limit=eff_limit,
            )
            return snap
        except Exception:
            return None

    def _fetch_trace_snapshot(
        self,
        *,
        compact: bool = True,
        actionable_only: bool = True,
        entity_radius: int = 16,
        entity_limit: int = 16,
    ) -> WorldSnapshot | None:
        if self._trace is None:
            return None
        ws_skills: dict[str, dict[str, Any]] = {}
        ws_equipment: list[dict[str, Any]] = []
        if self._wikisync is not None:
            try:
                ws_skills, ws_equipment = self._wikisync.extract_skills_and_equipment(
                    item_name_lookup=self._atlas.lookup_item_name if self._atlas.available else None
                )
            except Exception:
                ws_skills, ws_equipment = {}, []

        snap = self._trace.read_snapshot(
            area_resolver=self._area_label_for,
            npc_name_lookup=self._atlas.lookup_npc_name if self._atlas.available else None,
            loc_name_lookup=self._atlas.lookup_loc_name if self._atlas.available else None,
            item_name_lookup=self._atlas.lookup_item_name if self._atlas.available else None,
            wikisync_skills=ws_skills,
            wikisync_equipment=ws_equipment,
        )
        if snap is not None and compact:
            px = int(snap.player.get("x", 0) or 0)
            py = int(snap.player.get("y", 0) or 0)
            snap.npcs = self._filter_entity_bucket(
                snap.npcs, kind="npc", px=px, py=py, radius=entity_radius,
                actionable=actionable_only, name=None, tile=None, limit=entity_limit,
            )
            snap.objects = self._filter_entity_bucket(
                snap.objects, kind="object", px=px, py=py, radius=entity_radius,
                actionable=actionable_only, name=None, tile=None, limit=entity_limit,
            )
            snap.ground_items = self._filter_entity_bucket(
                snap.ground_items, kind="ground_item", px=px, py=py, radius=entity_radius,
                actionable=actionable_only, name=None, tile=None, limit=entity_limit,
            )
        return snap

    def snapshot(
        self,
        *,
        compact: bool = True,
        actionable_only: bool = True,
        entity_radius: int = 16,
        entity_limit: int = 16,
    ) -> WorldSnapshot:
        """Return the current WorldSnapshot (compact & actionable-only by default)."""
        snap: WorldSnapshot | None = None
        if self.mode == "mock":
            self._mock_tick += 1
            snap = _mock_snapshot(self._mock_tick)
            if compact:
                px, py = snap.player["x"], snap.player["y"]
                snap.npcs = self._filter_entity_bucket(
                    snap.npcs, kind="npc", px=px, py=py, radius=entity_radius,
                    actionable=actionable_only, name=None, tile=None, limit=entity_limit,
                )
                snap.objects = self._filter_entity_bucket(
                    snap.objects, kind="object", px=px, py=py, radius=entity_radius,
                    actionable=actionable_only, name=None, tile=None, limit=entity_limit,
                )
                snap.ground_items = self._filter_entity_bucket(
                    snap.ground_items, kind="ground_item", px=px, py=py, radius=entity_radius,
                    actionable=actionable_only, name=None, tile=None, limit=entity_limit,
                )
        elif self.mode == "rpc":
            snap = self._fetch_rpc_snapshot(
                compact=compact,
                actionable_only=actionable_only,
                entity_radius=entity_radius,
                entity_limit=entity_limit,
            )
            if snap is None:
                snap = WorldSnapshot(source="rpc", connected=False, logged_in=False)
        elif self.mode == "live-trace":
            snap = self._fetch_trace_snapshot(
                compact=compact,
                actionable_only=actionable_only,
                entity_radius=entity_radius,
                entity_limit=entity_limit,
            )
            if snap is None:
                snap = WorldSnapshot(source="live-trace", connected=False, logged_in=False)
        else:  # auto
            snap = self._fetch_rpc_snapshot(
                compact=compact,
                actionable_only=actionable_only,
                entity_radius=entity_radius,
                entity_limit=entity_limit,
            )
            if snap is None:
                snap = self._fetch_trace_snapshot(
                    compact=compact,
                    actionable_only=actionable_only,
                    entity_radius=entity_radius,
                    entity_limit=entity_limit,
                )
            if snap is None:
                self._mock_tick += 1
                snap = _mock_snapshot(self._mock_tick)

        self._last_snapshot = snap
        return snap

    def snapshot_fields(
        self,
        fields: list[str] | None = None,
        *,
        compact: bool = True,
    ) -> dict[str, Any]:
        """Return full or field-filtered snapshot dictionary."""
        full = self.snapshot(compact=compact).to_dict()
        if not fields:
            return full
        return {k: full[k] for k in fields if k in full}

    def health(self) -> dict[str, Any]:
        """Return diagnostic health and source availability (zero secrets/tokens)."""
        snap = self.snapshot(compact=True)
        return {
            "ok": bool(snap.connected),
            "mode": self.mode,
            "source": snap.source,
            "connected": snap.connected,
            "logged_in": snap.logged_in,
            "stale_ms": snap.stale_ms,
            "tick": snap.tick,
            "world": snap.world,
            "area_label": snap.area_label,
            "player_tile": [snap.player.get("x", 0), snap.player.get("y", 0), snap.player.get("plane", 0)],
            "rpc": self._rpc.status_summary() if self._rpc else {"configured": False},
            "live_trace": self._trace.status_summary() if self._trace else {"available": False},
            "wikisync": self._wikisync.status_summary() if self._wikisync else {"available": False, "enabled": False},
            "atlas": self._atlas.stats(),
        }

    def entities(
        self,
        radius: int = 20,
        *,
        name: str | None = None,
        actionable: bool = True,
        tile: tuple[int, int, int] | None = None,
        limit: int = 64,
    ) -> dict[str, Any]:
        """Return nearby NPCs, objects, and ground items with actionable/name/tile/limit filtering."""
        r = max(1, int(radius))
        lim = max(1, min(int(limit), 256))
        px, py, _ = self._current_player_tile() if self._last_snapshot else (0, 0, 0)

        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.entities(
                        radius=r,
                        actionable=actionable,
                        name=name,
                        tile=tile,
                        limit=lim,
                    )
                    # Live /v1/entities already filters by current player tile, plane, and radius on ClientThread.
                    # Never re-filter against a potentially stale self._last_snapshot player tile!
                    snap = rpc_snapshot_to_world({}, raw_entities=raw)
                    out: dict[str, Any] = {
                        "npcs": self._filter_entity_bucket(
                            snap.npcs, kind="npc", px=0, py=0, radius=r,
                            actionable=actionable, name=name, tile=tile, limit=lim,
                        ),
                        "objects": self._filter_entity_bucket(
                            snap.objects, kind="object", px=0, py=0, radius=r,
                            actionable=actionable, name=name, tile=tile, limit=lim,
                        ),
                        "ground_items": self._filter_entity_bucket(
                            snap.ground_items, kind="ground_item", px=0, py=0, radius=r,
                            actionable=actionable, name=name, tile=tile, limit=lim,
                        ),
                    }
                    if "cache_hit" in raw and raw["cache_hit"] is not None:
                        out["cache_hit"] = bool(raw["cache_hit"])
                    if "build_us" in raw and raw["build_us"] is not None:
                        out["build_us"] = int(raw["build_us"])
                    return out
            except Exception:
                if self.mode == "rpc":
                    return {"npcs": [], "objects": [], "ground_items": []}

        snap = self.snapshot(compact=False)
        px = int(snap.player.get("x", 0) or 0)
        py = int(snap.player.get("y", 0) or 0)
        return {
            "npcs": self._filter_entity_bucket(
                snap.npcs, kind="npc", px=px, py=py, radius=r,
                actionable=actionable, name=name, tile=tile, limit=lim,
            ),
            "objects": self._filter_entity_bucket(
                snap.objects, kind="object", px=px, py=py, radius=r,
                actionable=actionable, name=name, tile=tile, limit=lim,
            ),
            "ground_items": self._filter_entity_bucket(
                snap.ground_items, kind="ground_item", px=px, py=py, radius=r,
                actionable=actionable, name=name, tile=tile, limit=lim,
            ),
        }

    # ------------------------------------------------------------------
    # Fast Scoped Micro-Endpoints (v0.2)
    # ------------------------------------------------------------------

    def player_state(self) -> dict[str, Any]:
        """Fast player-only state slice using GET /v1/player on RPC with snapshot fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.player()
                    raw_p = raw.get("player") if isinstance(raw.get("player"), dict) else {}
                    tile = raw_p.get("tile")
                    if isinstance(tile, (list, tuple)) and len(tile) >= 2:
                        px, py = int(tile[0]), int(tile[1])
                        plane = int(tile[2]) if len(tile) >= 3 else 0
                    else:
                        px = int(raw_p.get("x", 0) or 0)
                        py = int(raw_p.get("y", 0) or 0)
                        plane = int(raw_p.get("plane", 0) or 0)
                    player = {
                        "x": px,
                        "y": py,
                        "plane": plane,
                        "hp": int(raw_p.get("hp", 0) or 0),
                        "max_hp": int(raw_p.get("max_hp", 0) or 0),
                        "prayer": int(raw_p.get("prayer", 0) or 0),
                        "max_prayer": int(raw_p.get("max_prayer", 0) or 0),
                        "run_energy": int(round(float(raw_p.get("run_energy", 0) or 0))),
                        "interacting": raw_p.get("interacting"),
                    }
                    if "animation" in raw_p:
                        player["animation"] = raw_p["animation"]
                    if "destination" in raw_p:
                        player["destination"] = raw_p["destination"]
                    if "dest_remaining" in raw_p:
                        dr = raw_p["dest_remaining"]
                        player["dest_remaining"] = int(dr) if dr is not None else None
                    else:
                        dest_pt = raw_p.get("destination")
                        if isinstance(dest_pt, (list, tuple)) and len(dest_pt) >= 2 and (px != 0 or py != 0):
                            player["dest_remaining"] = max(abs(int(dest_pt[0]) - px), abs(int(dest_pt[1]) - py))
                        elif "destination" in raw_p:
                            player["dest_remaining"] = None
                    if "is_running" in raw_p and raw_p["is_running"] is not None:
                        player["is_running"] = bool(raw_p["is_running"])
                    if "is_idle" in raw_p and raw_p["is_idle"] is not None:
                        player["is_idle"] = bool(raw_p["is_idle"])
                    if "idle_ticks" in raw_p and raw_p["idle_ticks"] is not None:
                        player["idle_ticks"] = int(raw_p["idle_ticks"])
                    ts_ms = raw.get("ts_ms")
                    stale_ms = max(0, int(time.time() * 1000) - int(ts_ms)) if isinstance(ts_ms, (int, float)) else 0
                    res_p: dict[str, Any] = {
                        "source": "rpc",
                        "connected": True,
                        "logged_in": bool(raw.get("logged_in", False)),
                        "tick": int(raw.get("tick", 0) or 0),
                        "world": raw.get("world"),
                        "stale_ms": stale_ms,
                        "area_label": self._area_label_for(px, py, plane),
                        "player": player,
                        "recent_chat": list(raw.get("recent_chat") or [])[-8:],
                    }
                    if isinstance(raw.get("slayer"), dict):
                        res_p["slayer"] = dict(raw["slayer"])
                    return res_p
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        return {
            "source": snap.source,
            "connected": snap.connected,
            "logged_in": snap.logged_in,
            "tick": snap.tick,
            "world": snap.world,
            "stale_ms": snap.stale_ms,
            "area_label": snap.area_label,
            "player": dict(snap.player),
        }

    def dialogue_state(self) -> dict[str, Any]:
        """Fast dialogue + chatbox input prompt slice using GET /v1/dialogue on RPC."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.dialogue()
                    raw_d = raw.get("dialogue") if isinstance(raw.get("dialogue"), dict) else {}
                    raw_p = raw.get("input_prompt") if isinstance(raw.get("input_prompt"), dict) else {}
                    return {
                        "source": "rpc",
                        "tick": int(raw.get("tick", 0) or 0),
                        "dialogue": normalize_dialogue(raw_d),
                        "recent_chat": list(raw.get("recent_chat") or [])[-8:],
                        "input_prompt": {
                            "open": bool(raw_p.get("open", False)),
                            "input_type": int(raw_p.get("input_type", 0) or 0),
                            "title": str(raw_p.get("title") or ""),
                            "value": str(raw_p.get("value") or ""),
                        },
                    }
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        return {
            "source": snap.source,
            "tick": snap.tick,
            "dialogue": normalize_dialogue(snap.dialogue),
            "recent_chat": list(snap.recent_chat or [])[-8:],
            "input_prompt": dict(snap.input_prompt),
        }

    def dialogue_next(
        self,
        *,
        choices: list[str] | None = None,
        preset: str | None = None,
        cache_path: str | None = None,
    ) -> dict[str, Any]:
        """Read fast dialogue_state() and plan the next read-only fast-skip dialogue step."""
        d_state = self.dialogue_state()
        dlg = normalize_dialogue(d_state.get("dialogue"))
        prediction: dict[str, Any] | None = None
        if cache_path and Path(cache_path).expanduser().is_file() and dlg.get("speaker"):
            prediction = DialogueCache(cache_path).predict(str(dlg["speaker"]), preset or "default")
        return plan_dialogue_step(dlg, choices=choices, preset=preset, prediction=prediction)

    def _enrich_inventory_live_first(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            item = dict(raw)
            if self._atlas.available and _is_generic_or_blank_name(item.get("name")):
                iid = int(item.get("id", 0) or 0)
                if iid > 0:
                    resolved = self._atlas.lookup_item_name(iid)
                    if resolved:
                        item["name"] = resolved
            out.append(item)
        return out

    def inventory_state(self) -> dict[str, Any]:
        """Fast rich inventory + tab hitbox slice via GET /v1/inventory with graceful fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.inventory()
                    inv = self._enrich_inventory_live_first(list(raw.get("inventory") or []))
                    raw_meta = raw.get("inventory_meta")
                    meta = dict(raw_meta) if isinstance(raw_meta, dict) else compute_inventory_meta(inv)
                    res_inv: dict[str, Any] = {
                        "schema": str(raw.get("schema") or "osrs-terminal.rpc.v1"),
                        "source": "rpc",
                        "tick": int(raw.get("tick", 0) or 0),
                        "inventory": inv,
                        "inventory_meta": meta,
                        "active_tab": int(raw["active_tab"]) if raw.get("active_tab") is not None else None,
                        "tabs": dict(raw["tabs"]) if isinstance(raw.get("tabs"), dict) else {},
                    }
                    if "shift_drop_enabled" in raw and raw["shift_drop_enabled"] is not None:
                        res_inv["shift_drop_enabled"] = bool(raw["shift_drop_enabled"])
                    if isinstance(raw.get("selected_widget"), dict):
                        res_inv["selected_widget"] = dict(raw["selected_widget"])
                    return res_inv
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        inv = self._enrich_inventory_live_first(list(snap.inventory or []))
        meta = dict(snap.inventory_meta) if (isinstance(snap.inventory_meta, dict) and snap.inventory_meta.get("used_slots", 0) == len(inv)) else compute_inventory_meta(inv)
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "inventory": inv,
            "inventory_meta": meta,
            "active_tab": snap.active_tab,
            "tabs": dict(snap.tabs or {}),
        }

    def inv_next(
        self,
        *,
        op: str,
        item: str | None = None,
        target_item: str | None = None,
        keep: list[str] | None = None,
    ) -> dict[str, Any]:
        """Strictly read-only inventory operation planner (drop/drop_all/eat/drink/equip/use/use_on/open/bury/find)."""
        return plan_inventory_op(
            self.inventory_state(),
            op=op,
            item=item,
            target_item=target_item,
            keep=keep,
        )

    def object_next(
        self,
        *,
        name: str,
        action: str | None = None,
        stop_when_full: bool = True,
        max_distance: int = 16,
    ) -> dict[str, Any]:
        """Strictly read-only world-object skilling/interaction planner."""
        snap = self.snapshot(compact=True)
        ents = self.entities(
            radius=max(1, int(max_distance)),
            name=name,
            actionable=True,
            limit=32,
        )
        return plan_object_interact(
            snap.to_dict(),
            ents,
            name=name,
            action=action,
            stop_when_full=stop_when_full,
            max_distance=max_distance,
        )

    # ------------------------------------------------------------------
    # GE, Bank & Make-X State + Step Planners (v0.3.1)
    # ------------------------------------------------------------------

    def ge_state(self) -> dict[str, Any]:
        """Read GE interface & 8-slot state via GET /v1/ge with graceful fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.ge()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("open", False)
                    out.setdefault("mode", "closed")
                    out.setdefault("slots", [])
                    out.setdefault("setup", {"active": False, "confirm_box": None, "back_box": None, "controls": []})
                    out.setdefault("search_results", [])
                    out.setdefault("input_prompt", {"open": False, "input_type": 0, "title": "", "value": ""})
                    out.setdefault("inventory_coins", 0)
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        coins = sum(
            int(it.get("qty", 0) or 0)
            for it in (snap.inventory or [])
            if isinstance(it, dict) and int(it.get("id", 0) or 0) == 995
        )
        offers_by_slot = {int(o.get("slot", -1)): o for o in (snap.ge_offers or []) if isinstance(o, dict)}
        slots = []
        for idx in range(8):
            o = offers_by_slot.get(idx)
            if o:
                slots.append(
                    {
                        "slot": idx,
                        "state": str(o.get("state") or "EMPTY"),
                        "item_id": int(o.get("item_id", 0) or 0),
                        "item_name": str(o.get("name") or o.get("item_name") or ""),
                        "total_qty": int(o.get("total_qty", 0) or 0),
                        "qty_sold": int(o.get("qty_sold", 0) or 0),
                        "price": int(o.get("price", 0) or 0),
                        "spent": int(o.get("spent", 0) or 0),
                        "slot_box": None,
                        "buy_box": None,
                        "sell_box": None,
                    }
                )
            else:
                slots.append(
                    {
                        "slot": idx,
                        "state": "EMPTY",
                        "item_id": 0,
                        "item_name": "",
                        "total_qty": 0,
                        "qty_sold": 0,
                        "price": 0,
                        "spent": 0,
                        "slot_box": None,
                        "buy_box": None,
                        "sell_box": None,
                    }
                )
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "logged_in": snap.logged_in,
            "open": False,
            "mode": "closed",
            "collect_box": None,
            "slots": slots,
            "setup": {"active": False, "confirm_box": None, "back_box": None, "controls": []},
            "search_results": [],
            "input_prompt": dict(snap.input_prompt),
            "inventory_coins": coins,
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
        """Strictly read-only Grand Exchange step planner."""
        return plan_ge_step(
            self.ge_state(),
            action=action,
            item=item,
            qty=qty,
            price=price,
            slot=slot,
            bump_pct=bump_pct,
            to_bank=to_bank,
        )

    def ge_batch(
        self,
        items: list[dict[str, Any]],
        *,
        to_bank: bool = True,
        default_bump_pct: int = 10,
    ) -> dict[str, Any]:
        """Strictly read-only 8-slot parallel GE shopping/selling batch planner."""
        return plan_ge_batch(
            self.ge_state(),
            items,
            to_bank=to_bank,
            default_bump_pct=default_bump_pct,
        )

    def bank_state(self, *, name: str | None = None) -> dict[str, Any]:
        """Read bank controls & visible items via GET /v1/bank with graceful fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.bank(name=name)
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("open", False)
                    out.setdefault("withdraw_mode", "1")
                    out.setdefault("withdraw_as_note", False)
                    out.setdefault("controls", {})
                    out.setdefault("visible_items", [])
                    out.setdefault("total_items", len(out["visible_items"]))
                    out.setdefault("input_prompt", {"open": False, "input_type": 0, "title": "", "value": ""})
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "logged_in": snap.logged_in,
            "open": False,
            "withdraw_mode": "1",
            "withdraw_as_note": False,
            "controls": {},
            "visible_items": [],
            "total_items": 0,
            "input_prompt": dict(snap.input_prompt),
        }

    def bank_next(
        self,
        *,
        action: str,
        item: str | None = None,
        qty: str = "all",
        noted: bool = False,
    ) -> dict[str, Any]:
        """Strictly read-only Bank step planner."""
        b_state = self.bank_state(name=item if action == "withdraw" else None)
        i_state = self.inventory_state()
        b_src = str(b_state.get("source") or "")
        i_src = str(i_state.get("source") or "")
        if b_src and i_src and b_src != i_src and "mock" in (b_src, i_src):
            return {
                "status": "unavailable",
                "action": str(action).strip().lower(),
                "reason": f"source_mismatch: bank={b_src}, inventory={i_src}",
                "bank_source": b_src,
                "inventory_source": i_src,
                "click_box": None,
                "recommended_wait": [],
            }
        return plan_bank_step(
            b_state,
            i_state,
            action=action,
            item=item,
            qty=qty,
            noted=noted,
        )

    def bank_batch(
        self,
        items: list[dict[str, Any]],
        *,
        deposit_first: bool = True,
    ) -> dict[str, Any]:
        """Strictly read-only multi-item bank loadout planner (reusing varbit 3960 Withdraw-X)."""
        b_state = self.bank_state()
        i_state = self.inventory_state()
        b_src = str(b_state.get("source") or "")
        i_src = str(i_state.get("source") or "")
        if b_src and i_src and b_src != i_src and "mock" in (b_src, i_src):
            return {
                "schema": "osrs-terminal.bank_batch.v1",
                "batch_status": "source_changed",
                "status": "unavailable",
                "reason": f"source_mismatch: bank={b_src}, inventory={i_src}",
                "bank_source": b_src,
                "inventory_source": i_src,
                "deposit_first": bool(deposit_first),
                "step": None,
                "progress": {"done": 0, "remaining": len(items or []), "total": len(items or [])},
                "recommended_wait": [],
            }
        return plan_bank_batch(
            b_state,
            i_state,
            items,
            deposit_first=deposit_first,
        )

    def poh_state(self) -> dict[str, Any]:
        """Read W330 PoH UI state (52 house board / 17 portal nexus / 590 jewellery box) via GET /v1/poh."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.poh()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("mode", "closed")
                    out.setdefault("house_board", {"open": False, "visit_last_box": None, "hosts": []})
                    out.setdefault("portal_nexus", {"open": False, "entries": []})
                    out.setdefault("jewellery_box", {"open": False, "entries": []})
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        poh_mode = str((snap.ui_modals or {}).get("poh_mode") or "closed")
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "mode": poh_mode,
            "house_board": {"open": poh_mode == "house_board", "visit_last_box": None, "hosts": []},
            "portal_nexus": {"open": poh_mode == "portal_nexus", "entries": []},
            "jewellery_box": {"open": poh_mode == "jewellery_box", "entries": []},
        }

    def poh_next(
        self,
        *,
        target: str | None = None,
        prefer_visit_last: bool = True,
        require_altar: bool = False,
        min_pool_tier: int = 0,
        min_jewellery_tier: int = 0,
    ) -> dict[str, Any]:
        """Strictly read-only W330 PoH step planner."""
        return plan_poh_step(
            self.poh_state(),
            target=target,
            prefer_visit_last=prefer_visit_last,
            require_altar=require_altar,
            min_pool_tier=min_pool_tier,
            min_jewellery_tier=min_jewellery_tier,
        )

    def portal_nexus_next(self, dest: Any) -> dict[str, Any]:
        """Read-only Portal Nexus destination/hotkey/object planner."""
        snap = self.snapshot(compact=True)
        poh = self.poh_state()
        menu = self.menu_state()
        entities = self.entities(radius=32, name="Portal Nexus", actionable=False, limit=8)
        return portal_nexus_next(
            dest,
            snapshot=snap.to_dict(),
            poh_state=poh,
            entities=entities,
            menu_state=menu,
        )

    def ui_modals_state(self, *, world: int | None = None) -> dict[str, Any]:
        """Read cutscene / quest scroll / welcome screen / world switcher state via GET /v1/ui-modals."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.ui_modals(world=world)
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("in_cutscene", False)
                    out.setdefault("quest_scroll", {"open": False, "title": "", "close_box": None, "quest_scroll_lines": []})
                    out.setdefault("modal_text", "")
                    out.setdefault("modal_lines", [])
                    out.setdefault("confirmation_modal", {"open": False, "modal_text": "", "modal_lines": []})
                    out.setdefault("welcome_screen", {"open": False, "play_box": None})
                    out.setdefault("world_switcher", {"open": False, "current_world": None, "worlds": []})
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        um = snap.ui_modals if isinstance(snap.ui_modals, dict) else {}
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "in_cutscene": bool(um.get("in_cutscene", False)),
            "quest_scroll": {"open": bool(um.get("quest_scroll_open", False)), "title": "", "close_box": None, "quest_scroll_lines": []},
            "modal_text": "",
            "modal_lines": [],
            "confirmation_modal": {"open": False, "modal_text": "", "modal_lines": []},
            "welcome_screen": {"open": bool(um.get("welcome_open", False)), "play_box": None},
            "world_switcher": {"open": bool(um.get("world_switcher_open", False)), "current_world": snap.world, "worlds": []},
        }

    def ui_modal_next(
        self,
        *,
        target_world: int | None = None,
        allow_unsafe_worlds: bool = False,
    ) -> dict[str, Any]:
        """Strictly read-only UI modal step planner."""
        return plan_ui_modal_step(
            self.ui_modals_state(world=target_world),
            target_world=target_world,
            allow_unsafe_worlds=allow_unsafe_worlds,
        )

    def travel_ui(self) -> dict[str, Any]:
        """Read Quest Travel UIs (Fairy Ring 398/381, Spirit Tree 187, Glider 138, Charter 72) via GET /v1/travel-ui."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.travel_ui()
                    return TravelUiState.from_dict(raw, source="rpc").to_dict()
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        return TravelUiState(
            source=snap.source,
            tick=snap.tick,
            logged_in=snap.logged_in,
            active_ui="none",
        ).to_dict()

    def travel_ui_next(self, target: str) -> dict[str, Any]:
        """Strictly read-only deterministic Quest Travel UI step planner."""
        state = self.travel_ui()
        coins: int | None = None
        if state.get("active_ui") == "charter":
            try:
                inv = self.inventory_state().get("inventory") or []
                coins = sum(
                    int(it.get("qty", 0) or 0)
                    for it in inv
                    if isinstance(it, dict) and int(it.get("id", 0) or 0) == 995
                )
            except Exception:
                coins = None
        return plan_travel_ui_step(state, target, inventory_coins=coins)

    # ------------------------------------------------------------------
    # Farming / Birdhouses, NPC Shops, Clue/Puzzle Solver & GE 4h Limit (v0.3.9)
    # ------------------------------------------------------------------

    def farming_state(self) -> dict[str, Any]:
        """Read Farming Patch varbits (4771..4775) & Birdhouse varps (1626..1629) via GET /v1/farming-state."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.farming_state()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("region_id", 0)
                    out.setdefault("patches", [])
                    out.setdefault("birdhouses", [])
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        px = int(snap.player.get("x", 0) or 0)
        py = int(snap.player.get("y", 0) or 0)
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "region_id": ((px >> 6) << 8) | (py >> 6) if (px or py) else 0,
            "patches": [],
            "birdhouses": [],
        }

    def farm_next(self, *, seed: str | None = None, compost: str = "Ultracompost") -> dict[str, Any]:
        """Strictly read-only farming patch planner."""
        return plan_farm_next(self.farming_state(), self.inventory_state(), seed=seed, compost=compost)

    def birdhouse_next(self, *, log: str | None = None, seed: str = "Barley seed") -> dict[str, Any]:
        """Strictly read-only Fossil Island birdhouse run planner."""
        return plan_birdhouse_next(self.farming_state(), self.inventory_state(), log=log, seed=seed)

    def shop_state(self) -> dict[str, Any]:
        """Read NPC Shop (Group 300 / 300:16) state via GET /v1/shop with graceful fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.shop()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("open", False)
                    out.setdefault("title", "")
                    out.setdefault("items", [])
                    out.setdefault("buy_mode", None)
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "open": False,
            "title": "",
            "items": [],
            "buy_mode": None,
        }

    def shop_next(
        self,
        *,
        action: str = "buy",
        item: str,
        qty: int = 1,
        buy_mode: int | None = None,
    ) -> dict[str, Any]:
        """Strictly read-only NPC shop Buy/Sell-1/5/10/50 planner."""
        return plan_shop_step(
            self.shop_state(),
            action=action,
            item=item,
            qty=qty,
            buy_mode=buy_mode,
        )

    def clue_state(self) -> dict[str, Any]:
        """Read Clue Scroll (203/205) & Sliding Puzzle Box (306) state via GET /v1/clue."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.clue()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("open", False)
                    out.setdefault("kind", "none")
                    out.setdefault("text_lines", [])
                    out.setdefault("map_widget_id", None)
                    out.setdefault("puzzle", None)
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "open": False,
            "kind": "none",
            "text_lines": [],
            "map_widget_id": None,
            "puzzle": None,
        }

    def clue_next(self) -> dict[str, Any]:
        """Strictly read-only Clue Scroll / 5x5 Sliding Puzzle step planner."""
        return plan_clue_step(self.clue_state())

    def quests_state(
        self,
        *,
        name: str | None = None,
        state: str | None = None,
    ) -> dict[str, Any]:
        """Read quest progress + journal lines via GET /v1/quests with fallback."""
        state_norm = state.strip().upper() if (state and state.strip()) else None
        name_norm = name.strip() if (name and name.strip()) else None
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.quests(name=name_norm, state=state_norm)
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("quests", [])
                    out.setdefault("summary", {"total": 0, "not_started": 0, "in_progress": 0, "finished": 0})
                    out.setdefault("quest_journal_open", False)
                    out.setdefault("quest_scroll_lines", [])
                    out.setdefault("quest_journal_title", "")
                    # Defensive client-side filtering for stale stubs.
                    quests = [q for q in out["quests"] if isinstance(q, dict)]
                    if name_norm:
                        quests = [q for q in quests if name_norm.lower() in str(q.get("name") or "").lower()]
                    if state_norm:
                        quests = [q for q in quests if str(q.get("state") or "").upper() == state_norm]
                    out["quests"] = quests
                    return out
            except Exception:
                pass
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": "mock" if self.mode == "mock" else "unavailable",
            "tick": 0,
            "logged_in": False,
            "quests": [],
            "summary": {"total": 0, "not_started": 0, "in_progress": 0, "finished": 0},
            "quest_journal_open": False,
            "quest_scroll_lines": [],
            "quest_journal_title": "",
        }

    def diaries_state(
        self,
        *,
        region: str | None = None,
        tier: str | None = None,
        include_done_tasks: bool = False,
        include_scroll: bool = True,
    ) -> dict[str, Any]:
        """Read Achievement Diary tier/task completion via 1 batch /v1/vars RPC + optional open scroll text."""
        region_key = normalize_diary_region(region)
        tier_key = normalize_diary_tier(tier)
        varbit_ids, varp_ids = collect_diary_var_ids(region=region_key, tier=tier_key)
        vars_res = self.vars_state(varbits=varbit_ids, varps=varp_ids)
        decoded = evaluate_diaries(
            vars_res.get("varbits"),
            vars_res.get("varps"),
            region=region_key,
            tier=tier_key,
            include_done_tasks=include_done_tasks,
            include_not_started_tasks=bool(region_key or tier_key),
        )
        out: dict[str, Any] = {
            "schema": "osrs-terminal.diaries.v1",
            "source": str(vars_res.get("source") or "unavailable"),
            "ts_ms": int(vars_res.get("ts_ms", int(time.time() * 1000)) or 0),
            "tick": int(vars_res.get("tick", 0) or 0),
            "logged_in": bool(vars_res.get("logged_in", False)),
            "filter": {"region": region_key, "tier": tier_key},
            "summary": decoded["summary"],
            "diaries": decoded["diaries"],
        }
        if include_scroll:
            qstate = self.quests_state()
            scroll_open = bool(qstate.get("quest_journal_open", False))
            scroll_title = str(qstate.get("quest_journal_title") or "")
            scroll_lines = list(qstate.get("quest_scroll_lines") or [])
            out["scroll"] = {
                "open": scroll_open,
                "title": scroll_title,
                "lines": scroll_lines,
            }
        return out

    def quest_guide(self, quest_name: str, *, all_steps: bool = False) -> dict[str, Any]:
        """Resolve a strictly read-only varp/varbit quest pointer."""
        live_state: dict[str, Any] = {
            "quests": self.quests_state(),
            "inventory": self.inventory_state(),
        }
        # This also supports mock/live-trace backends, whose snapshot has no
        # arbitrary varp table but may expose recent values in test fixtures.
        entry = resolve_quest_guide(
            quest_name,
            rpc_client=self._rpc if self.mode in ("auto", "rpc") else None,
            live_state=live_state,
            all_steps=all_steps,
        )
        return entry

    def combat_state(self) -> dict[str, Any]:
        """Read combat + autocast telemetry via GET /v1/combat with snapshot fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.combat()
                    out = dict(raw)
                    out["source"] = "rpc"
                    combat = out.get("combat") if isinstance(out.get("combat"), dict) else {}
                    combat.setdefault("in_combat", False)
                    combat.setdefault("attackers", [])
                    combat.setdefault("recent_hitsplats", [])
                    combat.setdefault("autocast_spell", 0)
                    combat.setdefault("autocast_boxes", [])
                    combat.setdefault("autocast_picker_spells", [])
                    out["combat"] = combat
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        combat = dict(snap.combat) if isinstance(snap.combat, dict) else {}
        combat.setdefault("in_combat", False)
        combat.setdefault("attackers", [])
        combat.setdefault("recent_hitsplats", [])
        combat.setdefault("autocast_spell", 0)
        combat.setdefault("autocast_boxes", [])
        combat.setdefault("autocast_picker_spells", [])
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "logged_in": snap.logged_in,
            "combat": combat,
        }

    def ge_buy_limit(self, item: str, *, limit: int | None = None) -> dict[str, Any]:
        """Query local rolling 4-hour GE buy-limit tracker for an item."""
        return self._ge_limits.remaining_limit(item, limit=limit)

    def record_ge_purchase(self, item: str, qty: int) -> dict[str, Any]:
        """Record a filled GE purchase in the local rolling 4-hour buy-limit tracker."""
        return self._ge_limits.record_purchase(item, qty)

    def makex_state(self) -> dict[str, Any]:
        """Read Skill-Multi / Make-X (widget 270) state via GET /v1/makex with graceful fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.makex()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("open", False)
                    out.setdefault("title", "")
                    out.setdefault("items", [])
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        mx = snap.makex if isinstance(snap.makex, dict) else {"open": False, "title": "", "items": []}
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "open": bool(mx.get("open", False)),
            "title": str(mx.get("title") or ""),
            "items": list(mx.get("items") or []),
        }

    def makex_next(self, *, item: str | None = None) -> dict[str, Any]:
        """Strictly read-only Make-X step planner."""
        return plan_makex_step(self.makex_state(), item=item)

    # ------------------------------------------------------------------
    # Spellbook, Prayer, Loot & Combat State + Planners (v0.3.3)
    # ------------------------------------------------------------------

    def spells_state(self) -> dict[str, Any]:
        """Read spellbook, alch cooldown, and visible spell widgets via GET /v1/spells with fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.spells()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("spellbook", "standard")
                    out.setdefault("magic_level", 1)
                    out.setdefault("magic_boosted", out.get("magic_level", 1))
                    out.setdefault("magic_tab_open", False)
                    out.setdefault("magic_tab_box", None)
                    out.setdefault("alch_cooldown_ticks", 0)
                    out.setdefault("spells", [])
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        magic = snap.skills.get("Magic") if isinstance(snap.skills, dict) else None
        m_lvl = int(magic.get("level", 1) or 1) if isinstance(magic, dict) else 1
        m_boost = int(magic.get("boosted", m_lvl) or m_lvl) if isinstance(magic, dict) else m_lvl
        tabs = snap.tabs if isinstance(snap.tabs, dict) else {}
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "logged_in": snap.logged_in,
            "spellbook": "standard",
            "magic_level": m_lvl,
            "magic_boosted": m_boost,
            "magic_tab_open": (snap.active_tab == 6),
            "magic_tab_box": tabs.get("magic"),
            "alch_cooldown_ticks": 0,
            "spells": [],
        }

    def spell_next(
        self,
        *,
        spell: str,
        target_item: str | None = None,
        alch_slot: int = 11,
    ) -> dict[str, Any]:
        """Strictly read-only spell / High-Alch step planner."""
        return plan_spell_step(
            self.spells_state(),
            self.inventory_state(),
            spell=spell,
            target_item=target_item,
            alch_slot=alch_slot,
        )

    def prayer_state(self) -> dict[str, Any]:
        """Read prayer points, quick-prayer orb, and prayer widgets via GET /v1/prayer with fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.prayer()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("prayer_points", 0)
                    out.setdefault("prayer_max", 1)
                    out.setdefault("prayer_tab_open", False)
                    out.setdefault("prayer_tab_box", None)
                    out.setdefault("quick_prayer_active", False)
                    out.setdefault("quick_prayer_mask", 0)
                    out.setdefault("quick_prayers", [])
                    out.setdefault("quick_prayer_orb_box", None)
                    out.setdefault("active_prayers", [])
                    out.setdefault("prayers", [])
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        tabs = snap.tabs if isinstance(snap.tabs, dict) else {}
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "logged_in": snap.logged_in,
            "prayer_points": int(snap.player.get("prayer", 0) or 0),
            "prayer_max": int(snap.player.get("max_prayer", 1) or 1),
            "prayer_tab_open": (snap.active_tab == 5),
            "prayer_tab_box": tabs.get("prayer"),
            "quick_prayer_active": False,
            "quick_prayer_mask": 0,
            "quick_prayers": [],
            "quick_prayer_orb_box": None,
            "active_prayers": [],
            "prayers": [],
        }

    def prayer_next(
        self,
        *,
        pray: str | None = None,
        quick: bool = False,
        enable: bool = True,
    ) -> dict[str, Any]:
        """Strictly read-only prayer toggle planner (quick-prayer orb or named prayer)."""
        return plan_prayer_step(
            self.prayer_state(),
            pray=pray,
            quick=quick,
            enable=enable,
        )

    def loot_next(
        self,
        *,
        min_value_gp: int = 500,
        always_loot: list[str] | None = None,
        max_distance: int = 12,
        live_prices: bool = False,
    ) -> dict[str, Any]:
        """Strictly read-only ground-item loot planner (Mark of Grace priority + GE/HA value)."""
        snap = self.snapshot(compact=True)
        ents = self.entities(radius=max(1, int(max_distance)), actionable=False, limit=64)
        inv = self.inventory_state()
        price_lookup: dict[int, int] = {
            iid: int(rec.get("low") or rec.get("high") or 0)
            for iid, rec in OFFLINE_GE_CATALOG.items()
        }
        try:
            market = fetch_wiki_market(offline=not live_prices)
            latest = market.get("latest") if isinstance(market, dict) else None
            if isinstance(latest, dict):
                for iid, quote in latest.items():
                    if isinstance(quote, dict):
                        val = quote.get("low") or quote.get("high")
                        if isinstance(val, (int, float)) and val > 0:
                            price_lookup[int(iid)] = int(val)
        except Exception:
            pass
        return plan_loot_step(
            snap.to_dict(),
            ents,
            inv,
            min_value_gp=min_value_gp,
            always_loot=always_loot,
            max_distance=max_distance,
            price_lookup=price_lookup,
        )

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
        """Strictly read-only survival-first combat step planner."""
        snap = self.snapshot(compact=True)
        inv = self.inventory_state()
        p_state = self.prayer_state()
        ents = self.entities(
            radius=max(1, int(max_distance)),
            name=target,
            actionable=True,
            limit=32,
        )
        return plan_combat_step(
            snap.to_dict(),
            inv,
            p_state,
            ents,
            target=target,
            eat_hp=eat_hp,
            eat_pct=eat_pct,
            pray_below=pray_below,
            protect=protect,
            spec_at=spec_at,
            max_distance=max_distance,
        )

    # ------------------------------------------------------------------
    # Equipment, Multi-Modal Teleport Dijkstra & GE Repricer (v0.3.4)
    # ------------------------------------------------------------------

    def equipment_state(self) -> dict[str, Any]:
        """Read worn equipment slots, teleport actions, and hitboxes via GET /v1/equipment with fallback."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.equipment()
                    out = dict(raw)
                    out["source"] = "rpc"
                    out.setdefault("schema", "osrs-terminal.rpc.v1")
                    out.setdefault("equipment_tab_open", False)
                    out.setdefault("equipment_tab_box", None)
                    out["equipment"] = self._enrich_inventory_live_first(list(out.get("equipment") or []))
                    return out
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        tabs = snap.tabs if isinstance(snap.tabs, dict) else {}
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "logged_in": snap.logged_in,
            "equipment_tab_open": (snap.active_tab == 4),
            "equipment_tab_box": tabs.get("equipment"),
            "equipment": self._enrich_inventory_live_first(list(snap.equipment or [])),
        }

    def teleport_next(
        self,
        dest: str | tuple[int, int, int],
        *,
        unlocked_networks: list[str] | None = None,
        allow_home_tele: bool = True,
    ) -> dict[str, Any]:
        """Strictly read-only sub-ms multi-modal Dijkstra teleport & travel planner."""
        snap = self.snapshot(compact=True)
        inv = self.inventory_state()
        equip = self.equipment_state()
        spells = self.spells_state()
        return plan_teleport_route(
            snap.to_dict(),
            inv,
            equip,
            spells,
            dest=dest,
            unlocked_networks=unlocked_networks,
            allow_home_tele=allow_home_tele,
        )

    def ge_reprice(
        self,
        *,
        offline: bool = False,
        bump_pct: int = 5,
    ) -> dict[str, Any]:
        """Strictly read-only GE repricer comparing active offers against Wiki market quotes."""
        ge = self.ge_state()
        market = fetch_wiki_market(offline=offline)
        latest = dict(market.get("latest") or {}) if isinstance(market, dict) else {}
        for iid, rec in OFFLINE_GE_CATALOG.items():
            if iid not in latest and str(iid) not in latest:
                latest[iid] = {"high": rec.get("high", 0), "low": rec.get("low", 0)}
        enriched_market = dict(market) if isinstance(market, dict) else {}
        enriched_market["latest"] = latest
        return plan_ge_reprice(ge, enriched_market, bump_pct=bump_pct)

    def menu_state(self) -> dict[str, Any]:
        """Fast hover/menu/selection receipt slice using GET /v1/menu on RPC."""
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.menu()
                    raw_m = raw.get("menu") if isinstance(raw.get("menu"), dict) else {}
                    entries = raw_m.get("entries") if isinstance(raw_m.get("entries"), list) else []
                    first_entry = raw_m.get("first_entry") if isinstance(raw_m.get("first_entry"), dict) else None
                    first_action = raw_m.get("first_action")
                    if not first_action and first_entry:
                        first_action = first_entry.get("type") or first_entry.get("option")
                    if not first_action and entries and isinstance(entries[0], dict):
                        first_action = entries[0].get("type") or entries[0].get("option")
                    menu: dict[str, Any] = {
                        "open": bool(raw_m.get("open", False)),
                        "box": raw_m.get("box"),
                        "first_action": first_action,
                        "entries": entries,
                    }
                    if first_entry is not None:
                        menu["first_entry"] = dict(first_entry)
                    return {
                        "source": "rpc",
                        "tick": int(raw.get("tick", 0) or 0),
                        "client_pointer": raw.get("client_pointer"),
                        "menu": menu,
                        "last_selection": raw.get("last_selection"),
                    }
            except Exception:
                pass
        snap = self.snapshot(compact=True)
        return {
            "source": snap.source,
            "tick": snap.tick,
            "client_pointer": snap.client_pointer,
            "menu": dict(snap.menu),
            "last_selection": dict(snap.last_selection) if snap.last_selection else None,
        }

    def varbits(self, ids: list[int]) -> dict[str, Any]:
        """Read up to 64 integer varbit IDs via GET /v1/varbits on RPC (graceful fallback)."""
        clean_ids = [int(v) for v in ids][:64]
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.varbits(clean_ids)
                    return {
                        "source": "rpc",
                        "tick": int(raw.get("tick", 0) or 0),
                        "varbits": dict(raw.get("varbits") or {}),
                    }
            except Exception:
                pass
        snap = self._last_snapshot or self.snapshot(compact=True)
        return {
            "source": snap.source,
            "tick": snap.tick,
            "varbits": {},
        }

    def vars_state(
        self,
        varbits: Iterable[int] | None = None,
        varps: Iterable[int] | None = None,
    ) -> dict[str, Any]:
        """Batch-read up to 256 combined varbit/varp IDs via GET /v1/vars (graceful fallback)."""
        clean_varbits: list[int] = []
        seen_vb: set[int] = set()
        for raw_id in (varbits or ()):
            if isinstance(raw_id, bool):
                raise ValueError(f"Varbit ID must be an integer, got {raw_id!r}")
            vid = int(raw_id)
            if vid < 0:
                raise ValueError(f"Varbit ID must be non-negative, got {vid}")
            if vid not in seen_vb:
                seen_vb.add(vid)
                clean_varbits.append(vid)

        clean_varps: list[int] = []
        seen_vp: set[int] = set()
        for raw_id in (varps or ()):
            if isinstance(raw_id, bool):
                raise ValueError(f"Varp ID must be an integer, got {raw_id!r}")
            vid = int(raw_id)
            if vid < 0:
                raise ValueError(f"Varp ID must be non-negative, got {vid}")
            if vid not in seen_vp:
                seen_vp.add(vid)
                clean_varps.append(vid)

        total = len(clean_varbits) + len(clean_varps)
        if total > MAX_VARS_PER_QUERY:
            raise ValueError(
                f"Expected at most {MAX_VARS_PER_QUERY} combined varbit+varp IDs, got {total}"
            )

        if total > 0 and self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.vars(varbits=clean_varbits, varps=clean_varps)
                    return {
                        "schema": str(raw.get("schema") or "osrs-terminal.rpc.v1"),
                        "source": "rpc",
                        "ts_ms": int(raw.get("ts_ms", int(time.time() * 1000)) or 0),
                        "tick": int(raw.get("tick", 0) or 0),
                        "logged_in": bool(raw.get("logged_in", False)),
                        "session_id": raw.get("session_id"),
                        "varbits": dict(raw.get("varbits") or {}),
                        "varps": dict(raw.get("varps") or {}),
                    }
            except Exception:
                pass

        snap = self._last_snapshot or self.snapshot(compact=True)
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "ts_ms": int(time.time() * 1000),
            "tick": snap.tick,
            "logged_in": bool(snap.logged_in),
            "session_id": None,
            "varbits": {},
            "varps": {},
        }

    def varbit_diffs(self, since_tick: int = 0, limit: int = 50) -> dict[str, Any]:
        """Read recent varbit/varp diff ring buffer via GET /v1/varbit-diffs with graceful fallback."""
        st = max(0, int(since_tick))
        lim = max(1, min(int(limit), 200))
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.varbit_diffs(since_tick=st, limit=lim)
                    diffs = [dict(d) for d in (raw.get("diffs") or []) if isinstance(d, dict)]
                    return {
                        "schema": str(raw.get("schema") or "osrs-terminal.rpc.v1"),
                        "source": "rpc",
                        "tick": int(raw.get("tick", 0) or 0),
                        "diffs": diffs[:lim],
                    }
            except Exception:
                pass
        snap = self._last_snapshot or self.snapshot(compact=True)
        fallback_diffs = [
            dict(d)
            for d in (snap.recent_varbit_diffs or [])
            if isinstance(d, dict) and int(d.get("tick", 0) or 0) >= st
        ][:lim]
        return {
            "schema": "osrs-terminal.rpc.v1",
            "source": snap.source,
            "tick": snap.tick,
            "diffs": fallback_diffs,
        }

    def project_tiles(
        self,
        tiles: list[tuple[int, int] | tuple[int, int, int]],
    ) -> dict[str, Any]:
        """Project 1..32 world tiles to minimap & canvas pixels via RPC /v1/project with safe fallback."""
        if not tiles or len(tiles) > 32:
            raise ValueError(f"Expected 1..32 tiles to project, got {len(tiles)}")
        norm_tiles: list[tuple[int, int] | tuple[int, int, int]] = []
        for t in tiles:
            if not isinstance(t, (tuple, list)) or len(t) not in (2, 3):
                raise ValueError(f"Invalid tile coordinate: {t!r}")
            if len(t) == 2:
                norm_tiles.append((int(t[0]), int(t[1])))
            else:
                norm_tiles.append((int(t[0]), int(t[1]), int(t[2])))

        live_collision = self._fetch_live_rpc_collision_overlay(radius=20)

        def _with_walkability(projection: dict[str, Any]) -> dict[str, Any]:
            result = dict(projection)
            tile = result.get("tile")
            if isinstance(tile, (list, tuple)) and len(tile) >= 3:
                result["walkable"] = not _is_tile_blocked_in_collision(
                    int(tile[0]), int(tile[1]), int(tile[2]), live_collision
                )
            else:
                result["walkable"] = True
            return result

        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                if self._rpc.endpoint is not None or self._rpc.discover() is not None:
                    raw = self._rpc.project(norm_tiles)
                    return {
                        "source": "rpc",
                        "tick": int(raw.get("tick", 0) or 0),
                        "exact": bool(raw.get("exact", True)),
                        "player_tile": list(raw.get("player_tile") or list(self._current_player_tile())),
                        "camera_yaw_pitch": raw.get("camera_yaw_pitch"),
                        "projections": [
                            _with_walkability(projection)
                            for projection in (raw.get("projections") or [])
                            if isinstance(projection, dict)
                        ],
                    }
            except Exception:
                pass

        snap = self._last_snapshot or self.snapshot(compact=True)
        px, py, pp = self._current_player_tile()
        projections: list[dict[str, Any]] = []
        for t in norm_tiles:
            tx, ty = int(t[0]), int(t[1])
            tp = int(t[2]) if len(t) == 3 else pp
            dist = max(abs(tx - px), abs(ty - py))
            projections.append(
                _with_walkability(
                    {
                        "tile": [tx, ty, tp],
                        "in_scene": (tp == pp and dist <= 52),
                        "distance": dist,
                        "minimap_point": None,
                        "on_minimap": False,
                        "canvas_point": None,
                        "in_viewport": False,
                    }
                )
            )
        return {
            "source": snap.source,
            "tick": snap.tick,
            "exact": False,
            "player_tile": [px, py, pp],
            "camera_yaw_pitch": snap.window.get("camera_yaw_pitch"),
            "projections": projections,
        }

    # ------------------------------------------------------------------
    # SSE-backed wait_until (v0.2)
    # ------------------------------------------------------------------

    def wait_until(
        self,
        predicates: list[str],
        *,
        timeout_s: float = 15.0,
        poll_interval_ms: int = 200,
    ) -> dict[str, Any]:
        """Wait until any tolerant predicate matches (SSE-backed on RPC, fast poll fallback)."""
        preds = [str(p).strip() for p in predicates if str(p).strip()]
        t0 = time.monotonic()
        deadline = t0 + max(0.0, float(timeout_s))
        poll_s = max(0.02, float(poll_interval_ms) / 1000.0)

        start_snap = self.snapshot(compact=True)
        start_tick = int(start_snap.tick or 0)
        start_tile = (
            int(start_snap.player.get("x", 0) or 0),
            int(start_snap.player.get("y", 0) or 0),
            int(start_snap.player.get("plane", 0) or 0),
        )
        start_dlg = _dialogue_signature(start_snap.dialogue)
        start_dlg_norm = normalize_dialogue(start_snap.dialogue)
        start_dlg_adv = (bool(start_dlg_norm["open"]), start_dlg_norm["kind"], start_dlg_norm["dialogue_hash"])
        start_inv = _inventory_signature(start_snap.inventory)
        start_sel = _selection_signature(start_snap.last_selection)
        seen_chat_sigs: set[tuple[Any, ...]] = {_chat_signature(c) for c in start_snap.recent_chat}
        seen_hitsplat_sigs: set[tuple[Any, ...]] = {
            (h.get("ts_ms"), h.get("tick"), h.get("amount"), h.get("type"))
            for h in (start_snap.combat.get("recent_hitsplats") or [])
            if isinstance(h, dict)
        }
        seen_xp_sigs: set[tuple[Any, ...]] = {
            (x.get("ts_ms"), x.get("tick"), str(x.get("skill") or "").lower(), x.get("xp_delta"), x.get("xp_total"))
            for x in (start_snap.recent_xp_drops or [])
            if isinstance(x, dict)
        }
        start_ge_sold: dict[int, tuple[str, int]] = {
            int(o.get("slot", i)): (str(o.get("state") or "").upper(), int(o.get("qty_sold", 0) or 0))
            for i, o in enumerate(start_snap.ge_offers or [])
            if isinstance(o, dict)
        }
        want_bank_pred = any(p.lower() in ("bank_open", "bank_closed") for p in preds)
        want_ge_open_pred = any(p.lower() == "ge_open" for p in preds)
        want_makex_pred = any(p.lower() in ("makex_open", "makex_closed") for p in preds)
        want_varbit_pred = any(p.lower() == "varbit_change" or p.lower().startswith("varbit_change=") for p in preds)
        want_cutscene_pred = any(p.lower() == "cutscene_end" for p in preds)
        want_poh_pred = any(p.lower() == "poh_open" for p in preds)
        want_quest_scroll_pred = any(p.lower() == "quest_scroll_open" for p in preds)

        def _varbit_diff_sig(vd: dict[str, Any]) -> tuple[Any, ...]:
            return (
                vd.get("ts_ms"),
                vd.get("tick"),
                vd.get("varbit_id"),
                vd.get("varp_id"),
                vd.get("old_val"),
                vd.get("new_val"),
            )

        seen_varbit_sigs: set[tuple[Any, ...]] = {
            _varbit_diff_sig(vd)
            for vd in (start_snap.recent_varbit_diffs or [])
            if isinstance(vd, dict)
        }
        if want_varbit_pred:
            try:
                for vd in self.varbit_diffs(since_tick=0, limit=50).get("diffs") or []:
                    if isinstance(vd, dict):
                        seen_varbit_sigs.add(_varbit_diff_sig(vd))
            except Exception:
                pass

        cur_snap = start_snap
        cur_bank_open = bool(self.bank_state().get("open", False)) if want_bank_pred else False
        cur_ge_open = bool(self.ge_state().get("open", False)) if want_ge_open_pred else False
        cur_makex_open = bool(start_snap.makex.get("open", False)) if isinstance(start_snap.makex, dict) else False
        if want_makex_pred and not cur_makex_open:
            cur_makex_open = bool(self.makex_state().get("open", False))
        start_modals = start_snap.ui_modals if isinstance(start_snap.ui_modals, dict) else {}
        cur_in_cutscene = bool(start_modals.get("in_cutscene", False))
        if want_cutscene_pred and "in_cutscene" not in start_modals:
            cur_in_cutscene = bool(self.ui_modals_state().get("in_cutscene", False))
        cur_poh_open = str(start_modals.get("poh_mode") or "closed").lower() not in ("", "closed")
        if want_poh_pred and not cur_poh_open:
            cur_poh_open = str(self.poh_state().get("mode") or "closed").lower() not in ("", "closed")
        cur_quest_scroll_open = bool(start_modals.get("quest_scroll_open", False))
        if want_quest_scroll_pred and not cur_quest_scroll_open:
            cur_quest_scroll_open = bool((self.ui_modals_state().get("quest_scroll") or {}).get("open", False))
        new_chat_texts: list[str] = []
        new_xp_drops: list[dict[str, Any]] = []
        new_varbit_diffs: list[dict[str, Any]] = []
        new_hitsplat_seen = False
        last_seen_tick = start_tick
        last_seen_tile = start_tile
        stationary_ticks = 0

        def _player_dest_remaining(p: dict[str, Any]) -> int | None:
            if p.get("dest_remaining") is not None:
                return int(p["dest_remaining"])
            dest_pt = p.get("destination")
            if isinstance(dest_pt, (list, tuple)) and len(dest_pt) >= 2:
                px_ = int(p.get("x", 0) or 0)
                py_ = int(p.get("y", 0) or 0)
                if px_ != 0 or py_ != 0:
                    return max(abs(int(dest_pt[0]) - px_), abs(int(dest_pt[1]) - py_))
            return None

        def _ingest_snapshot(
            s: WorldSnapshot,
            extra_chats: list[str] | None = None,
            extra_xp_drops: list[dict[str, Any]] | None = None,
            extra_varbit_diffs: list[dict[str, Any]] | None = None,
            *,
            combat_event: bool = False,
            makex_event_open: bool | None = None,
            cutscene_event_active: bool | None = None,
        ) -> None:
            nonlocal cur_snap, last_seen_tick, last_seen_tile, stationary_ticks, new_hitsplat_seen
            nonlocal cur_bank_open, cur_ge_open, cur_makex_open
            nonlocal cur_in_cutscene, cur_poh_open, cur_quest_scroll_open
            cur_snap = s
            if want_bank_pred:
                cur_bank_open = bool(self.bank_state().get("open", False))
            if want_ge_open_pred:
                cur_ge_open = bool(self.ge_state().get("open", False))
            if makex_event_open is not None:
                cur_makex_open = bool(makex_event_open)
            elif want_makex_pred:
                cur_makex_open = bool((s.makex or {}).get("open", False)) or bool(self.makex_state().get("open", False))
            s_modals = s.ui_modals if isinstance(s.ui_modals, dict) else {}
            if cutscene_event_active is not None:
                cur_in_cutscene = bool(cutscene_event_active)
            elif want_cutscene_pred:
                if "in_cutscene" in s_modals:
                    cur_in_cutscene = bool(s_modals["in_cutscene"])
                else:
                    cur_in_cutscene = bool(self.ui_modals_state().get("in_cutscene", False))
            if want_poh_pred:
                if "poh_mode" in s_modals:
                    cur_poh_open = str(s_modals.get("poh_mode") or "closed").lower() not in ("", "closed")
                else:
                    cur_poh_open = str(self.poh_state().get("mode") or "closed").lower() not in ("", "closed")
            if want_quest_scroll_pred:
                if "quest_scroll_open" in s_modals:
                    cur_quest_scroll_open = bool(s_modals["quest_scroll_open"])
                else:
                    cur_quest_scroll_open = bool((self.ui_modals_state().get("quest_scroll") or {}).get("open", False))
            cur_tick = int(s.tick or 0)
            cur_tile = (
                int(s.player.get("x", 0) or 0),
                int(s.player.get("y", 0) or 0),
                int(s.player.get("plane", 0) or 0),
            )
            if cur_tile != last_seen_tile:
                stationary_ticks = 0
                last_seen_tile = cur_tile
                last_seen_tick = cur_tick
            elif cur_tick > last_seen_tick:
                stationary_ticks += cur_tick - last_seen_tick
                last_seen_tick = cur_tick
            for c in s.recent_chat:
                sig = _chat_signature(c)
                if sig not in seen_chat_sigs:
                    seen_chat_sigs.add(sig)
                    txt = str(c.get("text") or "").strip()
                    if txt:
                        new_chat_texts.append(txt)
            if extra_chats:
                for txt in extra_chats:
                    if txt and txt not in new_chat_texts:
                        new_chat_texts.append(txt)
            if combat_event:
                new_hitsplat_seen = True
            for h in (s.combat.get("recent_hitsplats") or []) if isinstance(s.combat, dict) else []:
                if not isinstance(h, dict):
                    continue
                hsig = (h.get("ts_ms"), h.get("tick"), h.get("amount"), h.get("type"))
                if hsig not in seen_hitsplat_sigs:
                    seen_hitsplat_sigs.add(hsig)
                    new_hitsplat_seen = True
            for x in list(s.recent_xp_drops or []) + list(extra_xp_drops or []):
                if not isinstance(x, dict):
                    continue
                xsig = (x.get("ts_ms"), x.get("tick"), str(x.get("skill") or "").lower(), x.get("xp_delta"), x.get("xp_total"))
                if xsig not in seen_xp_sigs:
                    seen_xp_sigs.add(xsig)
                    new_xp_drops.append(dict(x))
            polled_vdiffs: list[dict[str, Any]] = []
            if want_varbit_pred and not extra_varbit_diffs:
                try:
                    polled_vdiffs = list(self.varbit_diffs(since_tick=start_tick, limit=50).get("diffs") or [])
                except Exception:
                    polled_vdiffs = []
            for vd in list(s.recent_varbit_diffs or []) + list(extra_varbit_diffs or []) + polled_vdiffs:
                if not isinstance(vd, dict):
                    continue
                vsig = _varbit_diff_sig(vd)
                if vsig not in seen_varbit_sigs:
                    seen_varbit_sigs.add(vsig)
                    new_varbit_diffs.append(dict(vd))

        def _has_close_open_door(s: WorldSnapshot, cur_tile: tuple[int, int, int]) -> bool:
            cx, cy, cp = cur_tile
            for obj in s.objects or []:
                if not isinstance(obj, dict):
                    continue
                acts = [str(a).strip().lower() for a in (obj.get("actions") or []) if a]
                if "open" not in acts:
                    continue
                ox, oy, op = _entity_coords(obj)
                if ox is None or oy is None:
                    continue
                if op is not None and op != cp:
                    continue
                if max(abs(ox - cx), abs(oy - cy)) <= 2:
                    return True
            return False

        def _eval_predicates() -> str | None:
            cur_tick = int(cur_snap.tick or 0)
            cur_tile = (
                int(cur_snap.player.get("x", 0) or 0),
                int(cur_snap.player.get("y", 0) or 0),
                int(cur_snap.player.get("plane", 0) or 0),
            )
            dest_rem = _player_dest_remaining(cur_snap.player)
            for pred in preds:
                low = pred.lower()
                if low.startswith("tile_within="):
                    parts = [p.strip() for p in pred.split("=", 1)[1].split(",")]
                    if len(parts) == 4:
                        tx, ty, tp, tr = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
                        if cur_tile[2] == tp and max(abs(cur_tile[0] - tx), abs(cur_tile[1] - ty)) <= tr:
                            return pred
                elif low.startswith("dest_remaining<=") or low.startswith("dest_remaining="):
                    raw_k = pred.split("<=", 1)[1] if "<=" in pred else pred.split("=", 1)[1]
                    k = max(0, int(raw_k.strip()))
                    # Never vacuously match on tick 0 / baseline before the client has had
                    # at least one game tick (or observed movement) to process a freshly-clicked hop.
                    if cur_tick <= start_tick and cur_tile == start_tile:
                        continue
                    if dest_rem is None or dest_rem <= k:
                        return pred
                elif low == "combat":
                    if bool(cur_snap.combat.get("in_combat", False)) or new_hitsplat_seen:
                        return pred
                elif low == "dismissible":
                    if bool(cur_snap.dismissible_npcs):
                        return pred
                elif low == "obstacle":
                    if (dest_rem is None or dest_rem == 0) and _has_close_open_door(cur_snap, cur_tile):
                        return pred
                elif low == "plane_changed":
                    if cur_tile[2] != start_tile[2]:
                        return pred
                elif low.startswith("plane="):
                    try:
                        want_plane = int(pred.split("=", 1)[1].strip())
                    except ValueError:
                        want_plane = None
                    if want_plane is not None and cur_tile[2] == want_plane:
                        return pred
                elif low == "dialogue":
                    cur_dlg = _dialogue_signature(cur_snap.dialogue)
                    if cur_dlg[0] and (not start_dlg[0] or cur_dlg != start_dlg):
                        return pred
                elif low == "dialogue_advance":
                    cur_dlg_norm = normalize_dialogue(cur_snap.dialogue)
                    cur_dlg_adv = (bool(cur_dlg_norm["open"]), cur_dlg_norm["kind"], cur_dlg_norm["dialogue_hash"])
                    if cur_dlg_adv != start_dlg_adv:
                        return pred
                elif low == "menu":
                    if bool(cur_snap.menu.get("open", False)):
                        return pred
                elif low.startswith("chat="):
                    needle = pred.split("=", 1)[1].strip().lower()
                    if needle and any(needle in msg.lower() for msg in new_chat_texts):
                        return pred
                elif low == "inv_delta":
                    if _inventory_signature(cur_snap.inventory) != start_inv:
                        return pred
                elif low == "inv_full":
                    im = cur_snap.inventory_meta if isinstance(cur_snap.inventory_meta, dict) else compute_inventory_meta(cur_snap.inventory)
                    if bool(im.get("is_full", False)) or im.get("free_slots") == 0 or len(cur_snap.inventory) >= 28:
                        return pred
                elif low == "inv_empty":
                    im = cur_snap.inventory_meta if isinstance(cur_snap.inventory_meta, dict) else compute_inventory_meta(cur_snap.inventory)
                    if int(im.get("used_slots", len(cur_snap.inventory)) or 0) == 0:
                        return pred
                elif low.startswith("idle_ticks="):
                    needed_idle = max(1, int(pred.split("=", 1)[1].strip()))
                    raw_idle = cur_snap.player.get("idle_ticks")
                    if raw_idle is not None:
                        if int(raw_idle) >= needed_idle:
                            return pred
                    else:
                        anim = cur_snap.player.get("animation", -1)
                        if stationary_ticks >= needed_idle and (anim is None or int(anim) == -1):
                            return pred
                elif low == "xp_drop" or low.startswith("xp_drop="):
                    want_skill = pred.split("=", 1)[1].strip().lower() if "=" in pred else ""
                    if want_skill:
                        if any(str(x.get("skill") or "").strip().lower() == want_skill for x in new_xp_drops):
                            return pred
                    elif new_xp_drops:
                        return pred
                elif low == "bank_open":
                    if cur_bank_open:
                        return pred
                elif low == "bank_closed":
                    if not cur_bank_open:
                        return pred
                elif low == "ge_open":
                    if cur_ge_open:
                        return pred
                elif low == "ge_filled":
                    for i, o in enumerate(cur_snap.ge_offers or []):
                        if not isinstance(o, dict):
                            continue
                        sl = int(o.get("slot", i))
                        st = str(o.get("state") or "").upper()
                        sold = int(o.get("qty_sold", 0) or 0)
                        prev_st, prev_sold = start_ge_sold.get(sl, ("EMPTY", 0))
                        if (st in ("BOUGHT", "SOLD") and prev_st != st) or (sold > prev_sold):
                            return pred
                elif low == "makex_open":
                    if cur_makex_open:
                        return pred
                elif low == "makex_closed":
                    if not cur_makex_open:
                        return pred
                elif low == "cutscene_end":
                    if not cur_in_cutscene:
                        return pred
                elif low == "poh_open":
                    if cur_poh_open:
                        return pred
                elif low == "quest_scroll_open":
                    if cur_quest_scroll_open:
                        return pred
                elif low == "varbit_change" or low.startswith("varbit_change="):
                    if "=" in pred:
                        raw_vid = pred.split("=", 1)[1].strip()
                        try:
                            want_id = int(raw_vid)
                        except ValueError:
                            want_id = None
                        if want_id is not None:
                            for vd in new_varbit_diffs:
                                vbid = vd.get("varbit_id")
                                vpid = vd.get("varp_id")
                                if (vbid is not None and int(vbid) == want_id) or (vpid is not None and int(vpid) == want_id):
                                    return pred
                    elif new_varbit_diffs:
                        return pred
                elif low == "selection":
                    cur_sel = _selection_signature(cur_snap.last_selection)
                    if cur_sel is not None and cur_sel != start_sel:
                        return pred
                elif low.startswith("stationary_ticks="):
                    needed = max(1, int(pred.split("=", 1)[1].strip()))
                    if stationary_ticks >= needed:
                        return pred
                elif low.startswith("tick="):
                    raw_val = pred.split("=", 1)[1].strip()
                    if raw_val.startswith("+"):
                        delta = int(raw_val[1:])
                        if cur_tick - start_tick >= delta:
                            return pred
                    else:
                        if cur_tick >= int(raw_val):
                            return pred
            return None

        def _build_result(matched_pred: str | None) -> dict[str, Any]:
            end_tick = int(cur_snap.tick or 0)
            end_tile = [
                int(cur_snap.player.get("x", 0) or 0),
                int(cur_snap.player.get("y", 0) or 0),
                int(cur_snap.player.get("plane", 0) or 0),
            ]
            cur_sel = _selection_signature(cur_snap.last_selection)
            cur_dlg_norm = normalize_dialogue(cur_snap.dialogue)
            return {
                "matched": matched_pred is not None,
                "predicate": matched_pred,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "start_tick": start_tick,
                "end_tick": end_tick,
                "start_tile": list(start_tile),
                "end_tile": end_tile,
                "deltas": {
                    "ticks": end_tick - start_tick,
                    "moved": end_tile != list(start_tile),
                    "plane_changed": end_tile[2] != start_tile[2],
                    "dest_remaining": _player_dest_remaining(cur_snap.player),
                    "in_combat": bool(cur_snap.combat.get("in_combat", False)) or new_hitsplat_seen,
                    "dismissible_count": len(cur_snap.dismissible_npcs or []),
                    "dialogue_open": bool(cur_dlg_norm["open"]),
                    "dialogue_kind": cur_dlg_norm["kind"],
                    "dialogue_hash": cur_dlg_norm["dialogue_hash"],
                    "menu_open": bool(cur_snap.menu.get("open", False)),
                    "new_chat": new_chat_texts[-3:],
                    "locked_door": classify_locked_door_chat(new_chat_texts or list(cur_snap.recent_chat or []))["locked_door"],
                    "new_xp_drops": new_xp_drops[-3:],
                    "new_varbit_diffs": new_varbit_diffs[-10:],
                    "idle_ticks": cur_snap.player.get("idle_ticks"),
                    "inv_changed": _inventory_signature(cur_snap.inventory) != start_inv,
                    "last_selection": cur_snap.last_selection if (cur_sel is not None and cur_sel != start_sel) else None,
                },
            }

        # Immediate check on baseline (e.g., already tile_within or combat/dismissible;
        # dest_remaining<=K requires at least 1 tick or movement to avoid stale tick-0 matches)
        matched = _eval_predicates()
        if matched is not None or not preds:
            return _build_result(matched)

        # SSE-backed path when RPC is active
        use_sse = start_snap.source == "rpc" and self._rpc is not None and self._rpc.endpoint is not None
        if use_sse and self._rpc is not None:
            while time.monotonic() < deadline:
                remaining = max(0.05, deadline - time.monotonic())
                got_event = False
                try:
                    for ev in self._rpc.iter_events(timeout=min(remaining, 2.0)):
                        got_event = True
                        ev_name = str(ev.get("event") or "")
                        ev_data = ev.get("data")
                        extra_chats: list[str] = []
                        extra_xp: list[dict[str, Any]] = []
                        extra_vdiffs: list[dict[str, Any]] = []
                        if ev_name == "chat" and isinstance(ev_data, dict):
                            txt = str(ev_data.get("text") or ev_data.get("message") or "").strip()
                            if txt:
                                extra_chats.append(txt)
                        elif ev_name == "chat" and isinstance(ev_data, str) and ev_data.strip():
                            extra_chats.append(ev_data.strip())
                        elif ev_name == "xp_drop" and isinstance(ev_data, dict):
                            extra_xp.append(ev_data)
                        elif ev_name == "varbit_diff" and isinstance(ev_data, dict):
                            extra_vdiffs.append(ev_data)
                        mx_ev_open = (
                            bool(ev_data.get("open"))
                            if (ev_name == "makex" and isinstance(ev_data, dict) and "open" in ev_data)
                            else None
                        )
                        cs_ev_active = (
                            bool(ev_data.get("in_cutscene"))
                            if (ev_name == "cutscene" and isinstance(ev_data, dict) and "in_cutscene" in ev_data)
                            else None
                        )
                        snap = self.snapshot(compact=True)
                        _ingest_snapshot(
                            snap,
                            extra_chats=extra_chats,
                            extra_xp_drops=extra_xp,
                            extra_varbit_diffs=extra_vdiffs,
                            combat_event=(ev_name == "combat"),
                            makex_event_open=mx_ev_open,
                            cutscene_event_active=cs_ev_active,
                        )
                        matched = _eval_predicates()
                        if matched is not None:
                            return _build_result(matched)
                        if time.monotonic() >= deadline:
                            break
                except Exception:
                    use_sse = False
                    break
                # If SSE stream ended cleanly (EOF) before deadline, check snapshot once then sleep briefly
                if time.monotonic() < deadline:
                    if not got_event:
                        use_sse = False
                        break
                    snap = self.snapshot(compact=True)
                    _ingest_snapshot(snap)
                    matched = _eval_predicates()
                    if matched is not None:
                        return _build_result(matched)
                    time.sleep(min(poll_s, max(0.0, deadline - time.monotonic())))

        # Fast poll fallback (live-trace, mock, or SSE unavailable)
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(poll_s, remaining))
            snap = self.snapshot(compact=True)
            _ingest_snapshot(snap)
            matched = _eval_predicates()
            if matched is not None:
                return _build_result(matched)

        return _build_result(None)

    # ------------------------------------------------------------------
    # Spatial / Atlas / Routing
    # ------------------------------------------------------------------

    def _current_player_tile(self) -> tuple[int, int, int]:
        snap = self._last_snapshot or self.snapshot(compact=True)
        px = int(snap.player.get("x", 0) or 0)
        py = int(snap.player.get("y", 0) or 0)
        plane = int(snap.player.get("plane", 0) or 0)
        if px == 0 and py == 0:
            return (3222, 3218, 0)
        return (px, py, plane)

    def _fetch_live_rpc_collision_overlay(self, radius: int = 16) -> tuple[int, int, int, list[list[int]]] | None:
        if self._rpc is None or self.mode not in ("auto", "rpc"):
            return None
        try:
            if self._rpc.endpoint is None and self._rpc.discover() is None:
                return None
            raw = self._rpc.collision(radius=radius)
            rpc_origin = raw.get("origin")
            rpc_flags = raw.get("flags")
            if (
                isinstance(rpc_origin, list)
                and len(rpc_origin) >= 2
                and isinstance(rpc_flags, list)
                and rpc_flags
            ):
                return (
                    int(rpc_origin[0]),
                    int(rpc_origin[1]),
                    int(raw.get("plane", 0) or 0),
                    [[int(v) for v in row] for row in rpc_flags],
                )
        except Exception:
            return None
        return None

    def collision_grid(
        self,
        radius_x: int = 14,
        radius_y: int = 7,
    ) -> tuple[int, int, list[list[int]]]:
        """Return (origin_x, origin_y, rows) collision grid centered on the player."""
        rx = max(0, int(radius_x))
        ry = max(0, int(radius_y))
        px, py, plane = self._current_player_tile()
        ox = px - rx
        oy = py - ry
        width = rx * 2 + 1
        height = ry * 2 + 1

        # 1. Prefer live RuneLiteRpcPlugin collision if available
        overlay = self._fetch_live_rpc_collision_overlay(radius=max(rx, ry))
        if overlay is not None:
            rox, roy, _, rpc_flags = overlay
            rpc_h = len(rpc_flags)
            rows: list[list[int]] = []
            for dy in range(height):
                wy = oy + dy
                ry_idx = wy - roy
                row: list[int] = []
                for dx in range(width):
                    wx = ox + dx
                    rx_idx = wx - rox
                    if 0 <= ry_idx < rpc_h and 0 <= rx_idx < len(rpc_flags[ry_idx]):
                        row.append(int(rpc_flags[ry_idx][rx_idx]))
                    else:
                        row.append(0)
                rows.append(row)
            return ox, oy, rows

        # 2. Fallback to Atlas SQLite collision grid
        if self._atlas.available:
            return self._atlas.get_collision_grid(px, py, plane, radius_x=rx, radius_y=ry)

        # 3. Empty zero grid
        return ox, oy, [[0] * width for _ in range(height)]

    def nearest_poi(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Find nearest POIs matching `query` from the player's current position."""
        px, py, plane = self._current_player_tile()
        lim = max(1, int(limit))
        if self._atlas.available:
            res = self._atlas.nearest_poi(px, py, query, plane=plane, limit=lim)
            if not res and plane != 0:
                res = self._atlas.nearest_poi(px, py, query, plane=None, limit=lim)
            return res

        # Zero-file offline fallback
        q = query.strip().lower()
        scored: list[tuple[int, dict[str, Any]]] = []
        for poi in FALLBACK_POIS:
            if not q or q in poi["name"].lower() or q in poi["category"].lower():
                cheb = max(abs(poi["x"] - px), abs(poi["y"] - py))
                eucl = round(math.hypot(poi["x"] - px, poi["y"] - py), 1)
                entry = dict(poi)
                entry["dist"] = cheb
                entry["chebyshev_tiles"] = cheb
                entry["euclidean_tiles"] = eucl
                scored.append((cheb, entry))
        scored.sort(key=lambda item: item[0])
        return [item[1] for item in scored[:lim]]

    def search_atlas(self, query: str, kind: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        """Search OSRS entities via Atlas FTS5 (or built-in offline catalog in mock mode)."""
        lim = max(1, int(limit))
        if self._atlas.available:
            return self._atlas.search(query, kind=kind, limit=lim)

        q = query.strip().lower()
        if not q:
            return []
        kind_norm = kind.strip().lower() if kind else None
        results: list[dict[str, Any]] = []

        if kind_norm in (None, "item"):
            for iid, rec in OFFLINE_GE_CATALOG.items():
                if q == str(iid) or q in rec["name"].lower():
                    results.append(
                        {
                            "kind": "item",
                            "id": iid,
                            "title": rec["name"],
                            "subtitle": f"Item #{iid} (offline catalog)",
                            "snippet": f"High alch: {rec['high_alch']} gp",
                        }
                    )
        if kind_norm in (None, "area", "landmark"):
            for name, (lx, ly, lp) in LANDMARKS.items():
                if q in name:
                    results.append(
                        {
                            "kind": "area",
                            "id": (lx >> 6) << 8 | (ly >> 6),
                            "title": name.replace("_", " ").title(),
                            "subtitle": f"Landmark ({lx}, {ly}, P{lp})",
                            "snippet": "",
                        }
                    )
        return results[:lim]

    def inspect_tile(self, x: int, y: int, plane: int | None = None) -> dict[str, Any]:
        """Inspect collision flags, area label, safespot data, and nearby POIs on a tile."""
        if plane is None:
            _, _, cur_plane = self._current_player_tile()
            pl = cur_plane
        else:
            pl = int(plane)
        return self._atlas.inspect_tile(int(x), int(y), pl)

    def plan_route(self, dest: str | tuple[int, int, int]) -> dict[str, Any]:
        """Plan a BFS / waypoint route overlaying live collision + closed doors / stairs."""
        start = self._current_player_tile()
        live_collision = self._fetch_live_rpc_collision_overlay(radius=20)
        try:
            live_objects = self.entities(radius=24, actionable=True, limit=64).get("objects") or []
        except Exception:
            live_objects = []
        agility_level = self._agility_level(snap=None)
        return self._atlas.plan_route(
            start,
            dest,
            live_collision=live_collision,
            live_objects=live_objects,
            agility_level=agility_level,
        )

    def _agility_level(self, snap: WorldSnapshot | None = None) -> int:
        """Read live Agility, preferring /v1/skills and falling back to snapshot data."""
        now = time.monotonic()
        if self._rpc is not None and now - self._agility_cache_ts < 2.0:
            return self._agility_cache_level
        if self._rpc is not None and self.mode in ("auto", "rpc"):
            try:
                raw = self._rpc.skills()
                skills = raw.get("skills", raw)
                if isinstance(skills, dict):
                    info = skills.get("Agility") or skills.get("agility") or {}
                    value = info.get("level", info) if isinstance(info, dict) else info
                    self._agility_cache_level = max(1, int(value or 1))
                    self._agility_cache_ts = now
                    return self._agility_cache_level
            except Exception:
                pass
        current = snap or self._last_snapshot
        info = current.skills.get("Agility") if current and isinstance(current.skills, dict) else None
        if isinstance(info, dict):
            return max(1, int(info.get("level", 1) or 1))
        if info is not None:
            try:
                return max(1, int(info))
            except (TypeError, ValueError):
                pass
        return 1

    def next_hop(
        self,
        dest: str | tuple[int, int, int],
        *,
        lead_tiles: int = 5,
        hop_tiles: int = 12,
        arrive_radius: int = 2,
    ) -> dict[str, Any]:
        """Strictly read-only continuous-movement planner (interrupt -> arrived -> obstacle -> keep_moving -> queue_next_hop)."""
        lead = max(0, int(lead_tiles))
        hop = max(1, min(int(hop_tiles), 14))
        arrive = max(0, int(arrive_radius))

        snap = self.snapshot(compact=True)
        px, py, pp = self._current_player_tile()
        agility_level = self._agility_level(snap)
        recommended_wait = [f"dest_remaining<={lead}", "combat", "dismissible", "stationary_ticks=2"]

        # 1. Safety / random-event interrupts first
        if isinstance(snap.combat, dict) and bool(snap.combat.get("in_combat", False)):
            return {
                "status": "interrupt",
                "reason": "combat",
                "tick": snap.tick,
                "player_tile": [px, py, pp],
                "combat": dict(snap.combat),
            }
        if snap.dismissible_npcs:
            return {
                "status": "interrupt",
                "reason": "dismissible",
                "tick": snap.tick,
                "player_tile": [px, py, pp],
                "dismissible_npcs": list(snap.dismissible_npcs),
            }

        # 2. Plan route (overlays live collision + live actionable doors/stairs)
        live_collision = self._fetch_live_rpc_collision_overlay(radius=20)
        resolved_dest = self._atlas.resolve_destination(dest, origin=(px, py, pp))
        if resolved_dest is not None and live_collision is not None:
            (gx, gy, gp), _ = resolved_dest
            if _is_tile_blocked_in_collision(gx, gy, gp, live_collision):
                nearest = _nearest_walkable_tile(gx, gy, gp, live_collision, max_radius=8)
                blocked_res: dict[str, Any] = {
                    "status": "dest_tile_unwalkable",
                    "error": "dest_tile_unwalkable",
                    "tick": snap.tick,
                    "player_tile": [px, py, pp],
                    "dest": [gx, gy, gp],
                }
                if nearest is not None:
                    blocked_res["nearest_walkable_tile"] = list(nearest)
                return blocked_res
        try:
            live_objects = self.entities(radius=24, actionable=True, limit=96).get("objects") or []
        except Exception:
            live_objects = list(snap.objects or [])

        locked_info = classify_locked_door_chat(list(snap.recent_chat or []))
        locked_door_chat = bool(locked_info["locked_door"])
        locked_tick = locked_info.get("tick")
        locked_is_recent = locked_door_chat and (
            locked_tick is None
            or not isinstance(snap.tick, int)
            or (snap.tick - int(locked_tick)) <= 30
        )
        excluded_door_tiles: set[tuple[int, int]] = set()
        if locked_is_recent:
            for obj in live_objects:
                if not isinstance(obj, dict):
                    continue
                ot = obj.get("tile")
                if not (isinstance(ot, (list, tuple)) and len(ot) >= 2):
                    continue
                ox, oy = int(ot[0]), int(ot[1])
                op = int(ot[2]) if len(ot) >= 3 else pp
                if op != pp or max(abs(ox - px), abs(oy - py)) > 2:
                    continue
                nlow = str(obj.get("name") or "").lower()
                alow = [str(a).strip().lower() for a in (obj.get("actions") or []) if a]
                if any(tok in nlow for tok in ("door", "gate", "grille", "portcullis", "barrier")) and any(
                    a in ("open", "unlock", "pick-lock") for a in alow
                ):
                    excluded_door_tiles.add((ox, oy))

        zero_door_reach: set[tuple[int, int]] | None = None
        if live_collision is not None:
            zero_door_reach = self._atlas.reachable_zero_doors(
                (px, py, pp),
                live_collision=live_collision,
            )

        route = self._atlas.plan_route(
            (px, py, pp),
            dest,
            live_collision=live_collision,
            live_objects=live_objects,
            agility_level=agility_level,
            excluded_door_tiles=excluded_door_tiles or None,
        )
        if not route.get("ok") or not route.get("dest"):
            nearby_doors, blocking_doors = _collect_nearby_doors(
                live_objects, px, py, pp, max_radius=12, dest=None, reachable_tiles=zero_door_reach
            )
            no_route_res: dict[str, Any] = {
                "status": "no_route",
                "tick": snap.tick,
                "player_tile": [px, py, pp],
                "error": route.get("error") or f"Unknown destination: {dest!r}",
                "blocking_doors": blocking_doors,
                "nearby_doors": nearby_doors,
            }
            if locked_door_chat:
                no_route_res["locked_door_chat"] = True
            return no_route_res

        gx, gy, gp = int(route["dest"][0]), int(route["dest"][1]), int(route["dest"][2])
        dest_label = str(route.get("dest_label") or "")
        rem_to_goal = max(abs(gx - px), abs(gy - py))

        # 3. Arrived check (guard against false arrival across a solid wall / closed door)
        goal_zero_door_reachable = (
            rem_to_goal == 0
            or zero_door_reach is None
            or (gx, gy) in zero_door_reach
            or route.get("method") in ("live_bfs", "atlas_bfs")
        )
        if pp == gp and rem_to_goal <= arrive and goal_zero_door_reachable:
            return {
                "status": "arrived",
                "tick": snap.tick,
                "player_tile": [px, py, pp],
                "dest": [gx, gy, gp],
                "dest_label": dest_label,
                "remaining_tiles_to_goal": rem_to_goal,
            }

        nearby_doors, blocking_doors = _collect_nearby_doors(
            live_objects, px, py, pp, max_radius=12, dest=(gx, gy, gp), reachable_tiles=zero_door_reach
        )
        if excluded_door_tiles:
            blocking_doors = [
                d for d in blocking_doors
                if not (
                    isinstance(d.get("tile"), (list, tuple))
                    and len(d["tile"]) >= 2
                    and (int(d["tile"][0]), int(d["tile"][1])) in excluded_door_tiles
                )
            ]

        # 4. Immediate obstacle check (closed door or stairs within hop_tiles; reachable doors first!)
        obstacles = list(route.get("obstacles") or [])
        if zero_door_reach is not None and len(obstacles) > 1:
            def _obs_reach_key(o: dict[str, Any]) -> int:
                ot = o.get("tile")
                if not isinstance(ot, (list, tuple)) or len(ot) < 2:
                    return 0
                if "reachable" in o:
                    return 0 if o["reachable"] else 1
                ox_i, oy_i = int(ot[0]), int(ot[1])
                return 0 if any((ox_i + rx, oy_i + ry) in zero_door_reach for rx, ry in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))) else 1
            obstacles.sort(key=_obs_reach_key)
        obj_index: dict[tuple[int, int, int, int], dict[str, Any]] = {}
        for lo in live_objects:
            if not isinstance(lo, dict):
                continue
            ox, oy, op = _entity_coords(lo)
            if ox is not None and oy is not None:
                obj_index[(int(lo.get("id", 0) or 0), ox, oy, int(op if op is not None else pp))] = lo

        for obs in obstacles:
            ot = obs.get("tile")
            if not isinstance(ot, (list, tuple)) or len(ot) < 3:
                continue
            ox, oy, op = int(ot[0]), int(ot[1]), int(ot[2])
            if op != pp:
                continue
            obs_dist = max(abs(ox - px), abs(oy - py))
            if obs_dist <= hop:
                live_match = obj_index.get((int(obs.get("id", 0) or 0), ox, oy, op), {})
                enriched_obs = {
                    "kind": obs.get("kind"),
                    "action": obs.get("action"),
                    "id": int(obs.get("id", 0) or 0),
                    "name": obs.get("name"),
                    "agility_level_req": obs.get("agility_level_req"),
                    "seconds_saved": obs.get("seconds_saved"),
                    "tile": [ox, oy, op],
                    "distance": obs_dist,
                    "reachable": obs.get(
                        "reachable",
                        (
                            True
                            if zero_door_reach is None
                            else any(
                                (ox + rx, oy + ry) in zero_door_reach
                                for rx, ry in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))
                            )
                        ),
                    ),
                    "actions": list(live_match.get("actions") or ([obs.get("action")] if obs.get("action") else [])),
                    "open_closed": live_match.get("open_closed"),
                    "canvas_point": live_match.get("canvas_point"),
                    "clickbox": live_match.get("clickbox"),
                    "hull_points": live_match.get("hull_points"),
                    "in_viewport": bool(
                        live_match.get(
                            "in_viewport",
                            live_match.get("canvas_point") is not None or live_match.get("clickbox") is not None,
                        )
                    ),
                }
                obs_wait = (
                    ["plane_changed", "chat=can't reach", "stationary_ticks=2"]
                    if obs.get("kind") == "stairs"
                    else [f"tile_within={ox},{oy},{op},2", "chat=can't reach", "stationary_ticks=2"]
                )
                obs_wp = _select_waypoint_before_obstacle(
                    start=(px, py, pp),
                    goal=(gx, gy, gp),
                    waypoints=route.get("waypoints") or [],
                    hop_tiles=hop,
                    obstacle_tile=(ox, oy, op),
                )
                obs_projection: dict[str, Any] | None = None
                try:
                    obs_proj_res = self.project_tiles([obs_wp])
                    obs_raw_proj = (obs_proj_res.get("projections") or [{}])[0]
                    obs_projection = {
                        "minimap_point": obs_raw_proj.get("minimap_point"),
                        "on_minimap": bool(obs_raw_proj.get("on_minimap", False)),
                        "canvas_point": obs_raw_proj.get("canvas_point"),
                        "in_viewport": bool(obs_raw_proj.get("in_viewport", False)),
                        "exact": bool(obs_proj_res.get("exact", False)),
                    }
                except Exception:
                    obs_projection = None
                obs_res: dict[str, Any] = {
                    "status": "obstacle",
                    "tick": snap.tick,
                    "player_tile": [px, py, pp],
                    "dest": [gx, gy, gp],
                    "dest_label": dest_label,
                    "waypoint": [obs_wp[0], obs_wp[1], obs_wp[2]],
                    "projection": obs_projection,
                    "remaining_tiles_to_goal": rem_to_goal,
                    "obstacle": enriched_obs,
                    "blocking_doors": blocking_doors,
                    "nearby_doors": nearby_doors,
                    "recommended_wait": obs_wait,
                }
                if locked_door_chat:
                    obs_res["locked_door_chat"] = True
                return obs_res

        # Pick next waypoint ~hop tiles ahead along the route (capped <= 14 Euclidean tiles
        # to stay safely inside RuneLite's circular minimap rim on both cardinals and diagonals).
        # On unverified straight-line `waypoints` fallback (no collision BFS), clamp strictly
        # before any closed blocking door lying directly ON the segment (<= 1 tile) so we never
        # click across a closed doorway. Verified door-free `live_bfs`/`atlas_bfs` paths already
        # avoid closed doors — never clamp them against roadside shop doors or PoH furniture.
        next_wp = _select_hop_waypoint(
            start=(px, py, pp),
            goal=(gx, gy, gp),
            waypoints=route.get("waypoints") or [],
            hop_tiles=hop,
        )
        route_method = str(route.get("method") or "")
        _nearest_seg_door: tuple[int, int, int] | None = None
        _nearest_seg_dist: int | None = None
        if blocking_doors and route_method not in ("live_bfs", "atlas_bfs", "live_door_bfs"):
            _seg_tiles: list[tuple[int, int]] = []
            _raw_wps = route.get("waypoints") or []
            _pts: list[tuple[int, int, int]] = []
            for _raw in _raw_wps:
                if isinstance(_raw, (list, tuple)) and len(_raw) >= 2:
                    _pts.append(
                        (int(_raw[0]), int(_raw[1]), int(_raw[2]) if len(_raw) >= 3 else pp)
                    )
            if not _pts:
                _pts = [(px, py, pp), (gx, gy, gp)]
            elif _pts[0] != (px, py, pp):
                _pts.insert(0, (px, py, pp))
            for _a, _b in zip(_pts, _pts[1:]):
                if _a[2] != pp or _b[2] != pp:
                    continue
                _dx = _b[0] - _a[0]
                _dy = _b[1] - _a[1]
                _steps = max(abs(_dx), abs(_dy))
                for _i in range(1, _steps + 1):
                    _t = _i / _steps
                    _seg_tiles.append(
                        (int(round(_a[0] + _dx * _t)), int(round(_a[1] + _dy * _t)))
                    )
            for _bd in blocking_doors:
                if not isinstance(_bd, dict):
                    continue
                _bt = _bd.get("tile")
                if not isinstance(_bt, (list, tuple)) or len(_bt) < 3:
                    continue
                _bx, _by, _bp = int(_bt[0]), int(_bt[1]), int(_bt[2])
                if _bp != pp:
                    continue
                _bd_dist = int(_bd.get("distance", max(abs(_bx - px), abs(_by - py))))
                if _bd_dist > hop:
                    continue
                if _seg_tiles and min(
                    max(abs(_bx - _tx), abs(_by - _ty)) for _tx, _ty in _seg_tiles
                ) > 1:
                    continue
                if _nearest_seg_dist is None or _bd_dist < _nearest_seg_dist:
                    _nearest_seg_dist = _bd_dist
                    _nearest_seg_door = (_bx, _by, _bp)
        if _nearest_seg_door is not None:
            next_wp = _select_waypoint_before_obstacle(
                start=(px, py, pp),
                goal=(gx, gy, gp),
                waypoints=route.get("waypoints") or [],
                hop_tiles=hop,
                obstacle_tile=_nearest_seg_door,
            )

        # 5. Active-movement lookahead: keep_moving if dest_remaining > lead_tiles & making progress
        dest_rem: int | None = None
        if snap.player.get("dest_remaining") is not None:
            dest_rem = int(snap.player["dest_remaining"])
        else:
            cur_dest = snap.player.get("destination")
            if isinstance(cur_dest, (list, tuple)) and len(cur_dest) >= 2:
                dest_rem = max(abs(int(cur_dest[0]) - px), abs(int(cur_dest[1]) - py))

        if dest_rem is not None and dest_rem > lead:
            cur_dest = snap.player.get("destination")
            making_progress = True
            if isinstance(cur_dest, (list, tuple)) and len(cur_dest) >= 2:
                cdx, cdy = int(cur_dest[0]), int(cur_dest[1])
                cur_to_goal = max(abs(cdx - gx), abs(cdy - gy))
                cur_to_wp = max(abs(cdx - next_wp[0]), abs(cdy - next_wp[1]))
                player_to_wp = max(abs(px - next_wp[0]), abs(py - next_wp[1]))
                making_progress = (cur_to_goal < rem_to_goal) or (cur_to_wp < player_to_wp)
            if making_progress:
                km_res: dict[str, Any] = {
                    "status": "keep_moving",
                    "tick": snap.tick,
                    "player_tile": [px, py, pp],
                    "dest": [gx, gy, gp],
                    "dest_label": dest_label,
                    "dest_remaining": dest_rem,
                    "lead_tiles": lead,
                    "remaining_tiles_to_goal": rem_to_goal,
                    "blocking_doors": blocking_doors,
                    "nearby_doors": nearby_doors,
                    "recommended_wait": recommended_wait,
                }
                if locked_door_chat:
                    km_res["locked_door_chat"] = True
                return km_res

        # 6. Project next hop waypoint via /v1/project (or fallback) and return queue_next_hop.
        # Guard against both off-minimap hops (on_minimap=False) and western/corner minimap clicks
        # clipping Prayer/HP/Run/Spec/Compass orbs: shrink inward along the route until orb-safe.
        canvas_size = snap.window.get("canvas_size") if isinstance(snap.window, dict) else None
        proj_res = self.project_tiles([next_wp])
        raw_proj = (proj_res.get("projections") or [{}])[0]
        initial_safe = bool(raw_proj.get("on_minimap")) and _is_safe_fixed_minimap_point(
            raw_proj.get("minimap_point"), canvas_size
        )
        if next_wp != (px, py, pp) and next_wp[2] == pp and not initial_safe:
            cur_dist = max(abs(next_wp[0] - px), abs(next_wp[1] - py))
            cur_cap = max(4, min(int(hop_tiles), cur_dist, 12))
            for shrink_cap in range(cur_cap - 2, 1, -2):
                cand_wp = _select_hop_waypoint(
                    start=(px, py, pp),
                    goal=(gx, gy, gp),
                    waypoints=route.get("waypoints") or [],
                    hop_tiles=shrink_cap,
                )
                if cand_wp == (px, py, pp) or cand_wp == next_wp:
                    continue
                cand_proj_res = self.project_tiles([cand_wp])
                cand_raw = (cand_proj_res.get("projections") or [{}])[0]
                if cand_raw.get("on_minimap") and _is_safe_fixed_minimap_point(
                    cand_raw.get("minimap_point"), canvas_size
                ):
                    next_wp = cand_wp
                    proj_res = cand_proj_res
                    raw_proj = cand_raw
                    break
            else:
                if raw_proj.get("on_minimap") and not _is_safe_fixed_minimap_point(
                    raw_proj.get("minimap_point"), canvas_size
                ):
                    # Still clipping an orb after shrinking -> suppress minimap_point so callers never clip an orb.
                    raw_proj = {**raw_proj, "minimap_point": None, "on_minimap": False}
        projection = {
            "minimap_point": raw_proj.get("minimap_point"),
            "on_minimap": bool(raw_proj.get("on_minimap", False)),
            "canvas_point": raw_proj.get("canvas_point"),
            "in_viewport": bool(raw_proj.get("in_viewport", False)),
            "exact": bool(proj_res.get("exact", False)),
        }
        q_res: dict[str, Any] = {
            "status": "queue_next_hop",
            "tick": snap.tick,
            "player_tile": [px, py, pp],
            "dest": [gx, gy, gp],
            "dest_label": dest_label,
            "route_method": route.get("method"),
            "waypoint": [next_wp[0], next_wp[1], next_wp[2]],
            "projection": projection,
            "dest_remaining": dest_rem,
            "remaining_tiles_to_goal": rem_to_goal,
            "lead_tiles": lead,
            "blocking_doors": blocking_doors,
            "nearby_doors": nearby_doors,
            "recommended_wait": recommended_wait,
        }
        if locked_door_chat:
            q_res["locked_door_chat"] = True
        return q_res

    # ------------------------------------------------------------------
    # Grand Exchange Prices (cookie-free Wiki API + cache + offline fallback)
    # ------------------------------------------------------------------

    def _http_get_wiki_json(self, url: str, *, timeout: float = 6.0) -> Any:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": WIKI_USER_AGENT,
                "Accept": "application/json",
            },
            method="GET",
        )
        opener = urllib.request.build_opener()
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _resolve_ge_item(self, item_query: str, *, offline: bool) -> dict[str, Any] | None:
        cleaned = item_query.strip()
        if not cleaned:
            return None

        if self._atlas.available:
            rec = self._atlas.resolve_item_for_ge(cleaned)
            if rec is not None:
                return rec

        if cleaned.isdigit():
            iid = int(cleaned)
            if iid in OFFLINE_GE_CATALOG:
                return dict(OFFLINE_GE_CATALOG[iid])
            return {"id": iid, "name": f"Item #{iid}", "high_alch": 0, "ge_tradeable": 1}

        q_low = cleaned.lower()
        for rec in OFFLINE_GE_CATALOG.values():
            if rec["name"].lower() == q_low:
                return dict(rec)
        for rec in OFFLINE_GE_CATALOG.values():
            if q_low in rec["name"].lower():
                return dict(rec)

        if not offline:
            now = time.monotonic()
            if not self._ge_mapping_cache or (now - self._ge_mapping_ts) > 3600.0:
                try:
                    data = self._http_get_wiki_json(WIKI_PRICES_MAPPING_URL, timeout=6.0)
                    if isinstance(data, list):
                        self._ge_mapping_cache = data
                        self._ge_mapping_ts = now
                except Exception:
                    pass
            for entry in self._ge_mapping_cache:
                if str(entry.get("name", "")).lower() == q_low:
                    return {
                        "id": int(entry["id"]),
                        "name": str(entry["name"]),
                        "high_alch": int(entry.get("highalch", 0) or 0),
                        "ge_tradeable": 1,
                    }
            for entry in self._ge_mapping_cache:
                if q_low in str(entry.get("name", "")).lower():
                    return {
                        "id": int(entry["id"]),
                        "name": str(entry["name"]),
                        "high_alch": int(entry.get("highalch", 0) or 0),
                        "ge_tradeable": 1,
                    }
        return None

    def ge_price(self, item_query: str, *, offline: bool = False) -> dict[str, Any]:
        """Look up live or offline/mock Grand Exchange price for an item name or ID."""
        use_offline = bool(offline) or self.mode == "mock"
        item = self._resolve_ge_item(item_query, offline=use_offline)
        if item is None:
            return {
                "ok": False,
                "query": item_query,
                "error": f"Item not found: {item_query!r}",
                "source": "offline" if use_offline else "wiki",
            }

        item_id = int(item["id"])
        item_name = str(item.get("name") or f"Item #{item_id}")
        high_alch = int(item.get("high_alch", 0) or 0)

        if use_offline:
            mock_rec = OFFLINE_GE_CATALOG.get(item_id)
            if mock_rec is not None:
                high = int(mock_rec["high"])
                low = int(mock_rec["low"])
                tax = compute_ge_tax(high, item_id=item_id)
                return {
                    "ok": True,
                    "source": "offline_mock",
                    "item_id": item_id,
                    "name": item_name,
                    "high": high,
                    "low": low,
                    "ge_tax": tax,
                    "net_margin_gp": high - low - tax,
                    "high_alch": high_alch or int(mock_rec.get("high_alch", 0)),
                    "high_time": None,
                    "low_time": None,
                }
            return {
                "ok": True,
                "source": "offline_catalog",
                "item_id": item_id,
                "name": item_name,
                "high": None,
                "low": None,
                "ge_tax": 0,
                "net_margin_gp": None,
                "high_alch": high_alch,
                "note": "No offline price fixture for this item; omit --offline to query prices.runescape.wiki",
            }

        now = time.monotonic()
        if not self._ge_latest_cache or (now - self._ge_latest_ts) > self._ge_ttl_sec:
            try:
                payload = self._http_get_wiki_json(WIKI_PRICES_LATEST_URL, timeout=6.0)
                if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
                    self._ge_latest_cache = payload["data"]
                    self._ge_latest_ts = now
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                fallback = OFFLINE_GE_CATALOG.get(item_id)
                if fallback is not None:
                    high, low = int(fallback["high"]), int(fallback["low"])
                    tax = compute_ge_tax(high, item_id=item_id)
                    return {
                        "ok": True,
                        "source": "offline_fallback",
                        "item_id": item_id,
                        "name": item_name,
                        "high": high,
                        "low": low,
                        "ge_tax": tax,
                        "net_margin_gp": high - low - tax,
                        "high_alch": high_alch,
                        "warning": f"Live Wiki fetch failed ({exc}); returned offline estimate",
                    }
                return {
                    "ok": False,
                    "source": "wiki",
                    "item_id": item_id,
                    "name": item_name,
                    "error": f"Wiki price fetch failed: {exc}",
                }

        rec = self._ge_latest_cache.get(str(item_id))
        if not isinstance(rec, dict):
            return {
                "ok": False,
                "source": WIKI_PRICES_LATEST_URL,
                "item_id": item_id,
                "name": item_name,
                "high_alch": high_alch,
                "error": f"No live GE price entry for {item_name} (#{item_id})",
            }

        high = rec.get("high")
        low = rec.get("low")
        tax = compute_ge_tax(int(high), item_id=item_id) if isinstance(high, int) else 0
        margin = (int(high) - int(low) - tax) if (isinstance(high, int) and isinstance(low, int)) else None
        return {
            "ok": True,
            "source": WIKI_PRICES_LATEST_URL,
            "item_id": item_id,
            "name": item_name,
            "high": high,
            "low": low,
            "ge_tax": tax,
            "net_margin_gp": margin,
            "high_alch": high_alch,
            "high_time": rec.get("highTime"),
            "low_time": rec.get("lowTime"),
        }

    def close(self) -> None:
        if self._rpc is not None:
            self._rpc.close()
        self._atlas.close()
