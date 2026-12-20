"""Read-only SQLite adapter for FreeRuneScape Atlas (/tmp/freerunescape-atlas/atlas.sqlite).

Provides fast cached region collision grids, area labels, POI search, FTS5 omnisearch,
tile inspection, entity name resolution, and BFS/waypoint routing with zero external deps.
"""

from __future__ import annotations

import heapq
import json
import math
import re
import sqlite3
import struct
import zlib
from collections import deque
from functools import lru_cache
from pathlib import Path
from typing import Any

from .models import (
    COL_SQ_BLOCKED,
    COL_VIS_LOC,
    COL_WALL_E,
    COL_WALL_N,
    COL_WALL_S,
    COL_WALL_W,
    LANDMARKS,
    decode_collision_flags,
    resolve_area_label,
)
from .shortcuts import SHORTCUTS, AgilityShortcut

DEFAULT_ATLAS_DB = Path("/tmp/freerunescape-atlas/atlas.sqlite")

_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_']+")

POI_CATEGORY_ALIASES: dict[str, str] = {
    "bank": "bank",
    "banks": "bank",
    "banker": "bank",
    "bank_booth": "bank",
    "altar": "altar",
    "altars": "altar",
    "prayer": "altar",
    "tree": "tree",
    "trees": "tree",
    "rock": "rock",
    "rocks": "rock",
    "ore": "rock",
    "mining": "rock",
    "furnace": "furnace",
    "smelt": "furnace",
    "anvil": "anvil",
    "smithing": "anvil",
    "range": "range",
    "cooking": "range",
    "stove": "range",
    "stairs": "stairs_ladder",
    "staircase": "stairs_ladder",
    "ladder": "stairs_ladder",
    "stairs_ladder": "stairs_ladder",
    "door": "door_gate",
    "gate": "door_gate",
    "door_gate": "door_gate",
    "dungeon": "dungeon",
    "cave": "dungeon",
    "shortcut": "shortcut",
    "agility": "shortcut",
    "teleport": "teleport",
    "portal": "teleport",
    "fairy": "fairy_ring",
    "fairy_ring": "fairy_ring",
    "shop": "shop_stall",
    "stall": "shop_stall",
    "shop_stall": "shop_stall",
    "crafting": "crafting",
    "farming": "farming",
    "spinning": "spinning_wheel",
    "spinning_wheel": "spinning_wheel",
}

# Cardinal movement checks: (dx, dy, exit_wall_bit, enter_wall_bit)
_CARDINAL_STEPS: tuple[tuple[int, int, int, int], ...] = (
    (0, 1, COL_WALL_N, COL_WALL_S),
    (1, 0, COL_WALL_E, COL_WALL_W),
    (0, -1, COL_WALL_S, COL_WALL_N),
    (-1, 0, COL_WALL_W, COL_WALL_E),
)


def _region_id(rx: int, rz: int) -> int:
    return ((int(rx) & 0xFF) << 8) | (int(rz) & 0xFF)


def _decode_safespot_byte(val: int) -> dict[str, Any]:
    iv = int(val)
    return {
        "raw": iv,
        "safe_1x1": bool(iv & 0x01),
        "safe_2x2": bool(iv & 0x02),
        "barrier_edge": bool(iv & 0x04),
        "target_score": (iv >> 3) & 0x1F,
    }


class AtlasAdapter:
    """Read-only SQLite wrapper over atlas.sqlite (safe when DB file is absent)."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            resolved = DEFAULT_ATLAS_DB
        elif str(db_path).strip() == "":
            resolved = Path("/nonexistent-atlas-disabled")
        else:
            resolved = Path(db_path).expanduser()

        self.db_path = resolved
        self._available = resolved.is_file()
        self._conn: sqlite3.Connection | None = None

        # Instance-scoped LRU caches so multiple instances don't leak across DB paths
        self._load_region_cached = lru_cache(maxsize=64)(self._load_region_uncached)
        self._item_name_cached = lru_cache(maxsize=1024)(self._lookup_item_name_uncached)
        self._npc_name_cached = lru_cache(maxsize=1024)(self._lookup_npc_name_uncached)
        self._loc_name_cached = lru_cache(maxsize=1024)(self._lookup_loc_name_uncached)

    @property
    def available(self) -> bool:
        return self._available

    def _get_conn(self) -> sqlite3.Connection:
        if not self._available:
            raise FileNotFoundError(f"Atlas DB not available: {self.db_path}")
        if self._conn is None:
            self._conn = sqlite3.connect(
                f"file:{self.db_path}?mode=ro",
                uri=True,
                check_same_thread=False,
            )
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def stats(self) -> dict[str, Any]:
        if not self._available:
            return {"available": False, "path": str(self.db_path)}
        conn = self._get_conn()
        meta: dict[str, Any] = {"available": True, "path": str(self.db_path)}
        try:
            for row in conn.execute("SELECT key, value FROM meta").fetchall():
                k = str(row["key"])
                v = row["value"]
                if k in ("schema_version", "regions_decoded", "world_pois_stored", "items", "npcs", "locs"):
                    try:
                        meta[k] = json.loads(v)
                    except (ValueError, TypeError):
                        meta[k] = v
        except sqlite3.Error:
            pass
        return meta

    # ------------------------------------------------------------------
    # Cached Region Collision + Tile Inspection
    # ------------------------------------------------------------------

    def _load_region_uncached(self, region_id: int, plane: int) -> tuple[str, bytes, bytes] | None:
        if not self._available:
            return None
        conn = self._get_conn()
        row = conn.execute(
            "SELECT area_label, col_flags_zlib, safespot_zlib FROM regions WHERE region_id = ? AND plane = ?",
            (int(region_id), int(plane)),
        ).fetchone()
        if row is None:
            return None
        flags_raw = zlib.decompress(row["col_flags_zlib"])
        safe_raw = zlib.decompress(row["safespot_zlib"]) if row["safespot_zlib"] else bytes(4096)
        return (str(row["area_label"] or ""), flags_raw, safe_raw)

    def get_tile_collision(self, x: int, y: int, plane: int = 0) -> int:
        if not self._available:
            return 0
        wx, wy, pl = int(x), int(y), int(plane)
        rid = _region_id(wx >> 6, wy >> 6)
        reg = self._load_region_cached(rid, pl)
        if reg is None:
            return 0
        _, flags_raw, _ = reg
        idx = (wx & 63) * 64 + (wy & 63)
        if idx * 4 + 4 > len(flags_raw):
            return 0
        return int(struct.unpack_from("<I", flags_raw, idx * 4)[0])

    def get_collision_grid(
        self,
        center_x: int,
        center_y: int,
        plane: int = 0,
        *,
        radius_x: int = 14,
        radius_y: int = 7,
    ) -> tuple[int, int, list[list[int]]]:
        """Return (origin_x, origin_y, rows) where rows[dy][dx] is tile (origin_x+dx, origin_y+dy)."""
        rx = max(0, int(radius_x))
        ry = max(0, int(radius_y))
        ox = int(center_x) - rx
        oy = int(center_y) - ry
        width = rx * 2 + 1
        height = ry * 2 + 1
        if not self._available:
            return ox, oy, [[0] * width for _ in range(height)]

        pl = int(plane)
        rows: list[list[int]] = []
        for dy in range(height):
            wy = oy + dy
            rz = wy >> 6
            ly = wy & 63
            row_vals: list[int] = []
            for dx in range(width):
                wx = ox + dx
                reg_x = wx >> 6
                lx = wx & 63
                reg = self._load_region_cached(_region_id(reg_x, rz), pl)
                if reg is None:
                    row_vals.append(0)
                else:
                    idx = lx * 64 + ly
                    row_vals.append(int(struct.unpack_from("<I", reg[1], idx * 4)[0]))
            rows.append(row_vals)
        return ox, oy, rows

    def area_label(self, x: int, y: int, plane: int = 0) -> str:
        atlas_lbl = ""
        if self._available:
            rid = _region_id(int(x) >> 6, int(y) >> 6)
            reg = self._load_region_cached(rid, int(plane))
            if reg is not None:
                atlas_lbl = reg[0]
        return resolve_area_label(int(x), int(y), int(plane), atlas_label=atlas_lbl)

    def inspect_tile(self, x: int, y: int, plane: int = 0) -> dict[str, Any]:
        wx, wy, pl = int(x), int(y), int(plane)
        rx, rz = wx >> 6, wy >> 6
        lx, ly = wx & 63, wy & 63
        rid = _region_id(rx, rz)

        if not self._available:
            return {
                "found": False,
                "x": wx,
                "y": wy,
                "plane": pl,
                "coord": {"x": wx, "y": wy, "plane": pl},
                "region_id": rid,
                "region_key": f"{rx}_{rz}",
                "area_label": resolve_area_label(wx, wy, pl),
                "collision_flags": 0,
                "collision_flags_hex": "0x00000000",
                "collision_flag_names": [],
                "walkable": True,
                "blocks_projectile": False,
                "safespot": _decode_safespot_byte(0),
                "nearby_pois": [],
            }

        reg = self._load_region_cached(rid, pl)
        if reg is None:
            return {
                "found": False,
                "x": wx,
                "y": wy,
                "plane": pl,
                "coord": {"x": wx, "y": wy, "plane": pl},
                "region_id": rid,
                "region_key": f"{rx}_{rz}",
                "area_label": resolve_area_label(wx, wy, pl),
                "collision_flags": 0,
                "collision_flags_hex": "0x00000000",
                "collision_flag_names": [],
                "walkable": True,
                "blocks_projectile": False,
                "safespot": _decode_safespot_byte(0),
                "nearby_pois": [],
            }

        atlas_lbl, flags_raw, safe_raw = reg
        idx = lx * 64 + ly
        col_flags = int(struct.unpack_from("<I", flags_raw, idx * 4)[0])
        safe_byte = safe_raw[idx] if idx < len(safe_raw) else 0

        conn = self._get_conn()
        nearby_rows = conn.execute(
            """SELECT loc_id, name, category, world_x, world_y, actions_json
               FROM world_pois
               WHERE plane = ? AND world_x BETWEEN ? AND ? AND world_y BETWEEN ? AND ?
               ORDER BY ((world_x - ?) * (world_x - ?) + (world_y - ?) * (world_y - ?))
               LIMIT 15""",
            (pl, wx - 4, wx + 4, wy - 4, wy + 4, wx, wx, wy, wy),
        ).fetchall()
        nearby_pois = [
            {
                "loc_id": int(p["loc_id"]),
                "name": str(p["name"]),
                "category": str(p["category"]),
                "x": int(p["world_x"]),
                "y": int(p["world_y"]),
                "dist": max(abs(int(p["world_x"]) - wx), abs(int(p["world_y"]) - wy)),
                "actions": json.loads(p["actions_json"]) if p["actions_json"] else [],
            }
            for p in nearby_rows
        ]

        banks = self.nearest_poi(wx, wy, "bank", plane=pl, limit=1)
        altars = self.nearest_poi(wx, wy, "altar", plane=pl, limit=1)

        return {
            "found": True,
            "x": wx,
            "y": wy,
            "plane": pl,
            "coord": {"x": wx, "y": wy, "plane": pl},
            "local": {"x": lx, "y": ly},
            "region_id": rid,
            "region_key": f"{rx}_{rz}",
            "area_label": resolve_area_label(wx, wy, pl, atlas_label=atlas_lbl),
            "collision_flags": col_flags,
            "collision_flags_hex": f"0x{col_flags:08X}",
            "collision_flag_names": decode_collision_flags(col_flags),
            "walkable": (col_flags & COL_SQ_BLOCKED) == 0,
            "blocks_projectile": (col_flags & COL_VIS_LOC) != 0,
            "safespot": _decode_safespot_byte(safe_byte),
            "nearby_pois": nearby_pois,
            "nearest_bank": banks[0] if banks else None,
            "nearest_altar": altars[0] if altars else None,
        }

    # ------------------------------------------------------------------
    # Entity Name Lookups (for enriching live trace / WikiSync IDs)
    # ------------------------------------------------------------------

    def _lookup_item_name_uncached(self, item_id: int) -> str | None:
        if not self._available:
            return None
        row = self._get_conn().execute("SELECT name FROM items WHERE id = ?", (int(item_id),)).fetchone()
        return str(row["name"]) if row and row["name"] else None

    def _lookup_npc_name_uncached(self, npc_id: int) -> str | None:
        if not self._available:
            return None
        row = self._get_conn().execute("SELECT name FROM npcs WHERE id = ?", (int(npc_id),)).fetchone()
        return str(row["name"]) if row and row["name"] else None

    def _lookup_loc_name_uncached(self, loc_id: int) -> str | None:
        if not self._available:
            return None
        row = self._get_conn().execute("SELECT name FROM locs WHERE id = ?", (int(loc_id),)).fetchone()
        return str(row["name"]) if row and row["name"] and row["name"] != "null" else None

    def lookup_item_name(self, item_id: int) -> str | None:
        return self._item_name_cached(int(item_id))

    def lookup_npc_name(self, npc_id: int) -> str | None:
        return self._npc_name_cached(int(npc_id))

    def lookup_loc_name(self, loc_id: int) -> str | None:
        return self._loc_name_cached(int(loc_id))

    def resolve_item_for_ge(self, query: str) -> dict[str, Any] | None:
        """Resolve an item ID or name to an Atlas item record (preferring GE-tradeable items)."""
        if not self._available:
            return None
        cleaned = query.strip()
        if not cleaned:
            return None
        conn = self._get_conn()
        if cleaned.isdigit():
            row = conn.execute(
                "SELECT id, name, high_alch, ge_tradeable, members FROM items WHERE id = ?",
                (int(cleaned),),
            ).fetchone()
            return dict(row) if row else None

        # Exact case-insensitive match, preferring GE-tradeable & lowest ID
        row = conn.execute(
            """SELECT id, name, high_alch, ge_tradeable, members
               FROM items
               WHERE LOWER(name) = LOWER(?)
               ORDER BY ge_tradeable DESC, id ASC
               LIMIT 1""",
            (cleaned,),
        ).fetchone()
        if row:
            return dict(row)

        # Prefix / substring match, preferring GE-tradeable
        row = conn.execute(
            """SELECT id, name, high_alch, ge_tradeable, members
               FROM items
               WHERE name LIKE ?
               ORDER BY ge_tradeable DESC, LENGTH(name) ASC, id ASC
               LIMIT 1""",
            (f"%{cleaned}%",),
        ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Spatial POI Search & FTS5 Entity Omnisearch
    # ------------------------------------------------------------------

    def nearest_poi(
        self,
        world_x: int,
        world_y: int,
        query: str,
        *,
        plane: int | None = 0,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        if not self._available:
            return []
        wx, wy = int(world_x), int(world_y)
        lim = max(1, min(int(limit), 50))
        q = query.strip()
        q_norm = q.lower().replace(" ", "_")
        category = POI_CATEGORY_ALIASES.get(q_norm)

        clauses: list[str] = []
        params: list[Any] = []
        if plane is not None:
            clauses.append("p.plane = ?")
            params.append(int(plane))

        if category:
            clauses.append("(p.category = ? OR p.name LIKE ?)")
            params.extend([category, f"%{q}%"])
        elif q:
            clauses.append("(p.name LIKE ? OR p.category LIKE ? OR p.actions_json LIKE ?)")
            params.extend([f"%{q}%", f"%{q_norm}%", f"%{q}%"])

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT p.region_id, p.plane, p.world_x, p.world_y, p.loc_id, p.name, p.category,
                   p.actions_json, r.area_label,
                   ((p.world_x - ?) * (p.world_x - ?) + (p.world_y - ?) * (p.world_y - ?)) AS d2
            FROM world_pois p
            LEFT JOIN regions r ON r.region_id = p.region_id AND r.plane = p.plane
            {where}
            ORDER BY d2 ASC
            LIMIT ?
        """
        rows = self._get_conn().execute(sql, [wx, wx, wy, wy, *params, lim * 6]).fetchall()
        out: list[dict[str, Any]] = []
        seen_clusters: list[tuple[int, int, str]] = []
        for row in rows:
            px, py, nm = int(row["world_x"]), int(row["world_y"]), str(row["name"])
            if any(abs(px - sx) <= 4 and abs(py - sy) <= 4 and nm == sn for sx, sy, sn in seen_clusters):
                continue
            seen_clusters.append((px, py, nm))
            cheb = max(abs(px - wx), abs(py - wy))
            out.append(
                {
                    "name": nm,
                    "category": str(row["category"]),
                    "loc_id": int(row["loc_id"]),
                    "x": px,
                    "y": py,
                    "plane": int(row["plane"]),
                    "region_id": int(row["region_id"]),
                    "area_label": resolve_area_label(px, py, int(row["plane"]), atlas_label=str(row["area_label"] or "")),
                    "dist": cheb,
                    "chebyshev_tiles": cheb,
                    "euclidean_tiles": round(math.sqrt(float(row["d2"])), 1),
                    "actions": json.loads(row["actions_json"]) if row["actions_json"] else [],
                }
            )
            if len(out) >= lim:
                break
        return out

    def search(
        self,
        query: str,
        *,
        kind: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        if not self._available:
            return []
        cleaned = query.strip()
        if not cleaned:
            return []
        lim = max(1, min(int(limit), 100))
        kind_norm = kind.strip().lower() if kind else None

        conn = self._get_conn()
        results: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()

        # Exact numeric ID lookup
        if cleaned.isdigit():
            eid = int(cleaned)
            id_queries = (
                ("item", "SELECT id, name FROM items WHERE id = ?"),
                ("npc", "SELECT id, name FROM npcs WHERE id = ?"),
                ("loc", "SELECT id, name FROM locs WHERE id = ?"),
                ("quest", "SELECT row_id, name FROM quests WHERE row_id = ? OR quest_id = ?"),
                ("area", "SELECT id, clean_name FROM areas WHERE id = ?"),
                ("region", "SELECT region_id, area_label FROM regions WHERE region_id = ? AND plane = 0"),
            )
            for tbl_kind, sql in id_queries:
                if kind_norm and kind_norm != tbl_kind:
                    continue
                params = (eid, eid) if sql.count("?") == 2 else (eid,)
                try:
                    r = conn.execute(sql, params).fetchone()
                except sqlite3.Error:
                    continue
                if r is not None:
                    rid = int(r[0])
                    title = str(r[1]) if r[1] else f"{tbl_kind.upper()} #{rid}"
                    results.append(
                        {
                            "kind": tbl_kind,
                            "id": rid,
                            "title": title,
                            "subtitle": f"Exact ID ({tbl_kind} #{rid})",
                            "snippet": "",
                        }
                    )
                    seen.add((tbl_kind, rid))

        # FTS5 prefix/phrase search
        tokens = _FTS_TOKEN_RE.findall(cleaned)
        if tokens:
            fts_expr = " ".join(f'"{t}"*' for t in tokens[:8])
            sql = """
                SELECT kind, entity_id, title, subtitle,
                       snippet(search_fts, 4, '[', ']', '...', 12) AS snip
                FROM search_fts
                WHERE search_fts MATCH ?
            """
            params_list: list[Any] = [fts_expr]
            if kind_norm:
                sql += " AND kind = ?"
                params_list.append(kind_norm)
            sql += " ORDER BY bm25(search_fts, 10.0, 4.0, 1.0) LIMIT ?"
            params_list.append(lim)
            try:
                for row in conn.execute(sql, params_list).fetchall():
                    key = (str(row["kind"]), int(row["entity_id"]))
                    if key in seen:
                        continue
                    seen.add(key)
                    results.append(
                        {
                            "kind": str(row["kind"]),
                            "id": int(row["entity_id"]),
                            "title": str(row["title"]),
                            "subtitle": str(row["subtitle"] or ""),
                            "snippet": str(row["snip"] or ""),
                        }
                    )
            except sqlite3.Error:
                pass

        return results[:lim]

    # ------------------------------------------------------------------
    # Route Planner (BFS over Atlas collision + Landmark Waypoints)
    # ------------------------------------------------------------------

    def resolve_destination(
        self,
        dest: str | tuple[int, int, int] | tuple[int, int],
        *,
        origin: tuple[int, int, int] = (3222, 3218, 0),
    ) -> tuple[tuple[int, int, int], str] | None:
        if isinstance(dest, (tuple, list)):
            if len(dest) == 2:
                coord = (int(dest[0]), int(dest[1]), int(origin[2]))
                return coord, self.area_label(*coord)
            if len(dest) >= 3:
                coord = (int(dest[0]), int(dest[1]), int(dest[2]))
                return coord, self.area_label(*coord)
            return None

        raw = str(dest).strip()
        if not raw:
            return None
        key = re.sub(r"[\s\-']+", "_", raw.lower()).strip("_")
        if key in LANDMARKS:
            coord = LANDMARKS[key]
            return coord, raw.replace("_", " ").title()

        # Coordinate string "x,y" or "x,y,plane"
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) in (2, 3) and all(p.lstrip("-").isdigit() for p in parts):
            coord = (int(parts[0]), int(parts[1]), int(parts[2]) if len(parts) == 3 else int(origin[2]))
            return coord, self.area_label(*coord)

        # Fallback: nearest matching POI in Atlas
        if self._available:
            pois = self.nearest_poi(origin[0], origin[1], raw, plane=origin[2], limit=1)
            if not pois:
                pois = self.nearest_poi(origin[0], origin[1], raw, plane=None, limit=1)
            if pois:
                p = pois[0]
                return (int(p["x"]), int(p["y"]), int(p["plane"])), f"{p['name']} ({p['area_label']})"

        return None

    def _effective_tile_collision(
        self,
        x: int,
        y: int,
        plane: int,
        live_collision: tuple[int, int, int, list[list[int]]] | None = None,
    ) -> int:
        """Return live collision flag if within live_collision overlay, else Atlas collision flag."""
        if live_collision is not None:
            lox, loy, lplane, lrows = live_collision
            if plane == lplane:
                dy = y - loy
                dx = x - lox
                if 0 <= dy < len(lrows) and 0 <= dx < len(lrows[dy]):
                    return int(lrows[dy][dx])
        return self.get_tile_collision(x, y, plane)

    def _can_step(
        self,
        x: int,
        y: int,
        plane: int,
        dx: int,
        dy: int,
        exit_bit: int,
        enter_bit: int,
        live_collision: tuple[int, int, int, list[list[int]]] | None = None,
    ) -> bool:
        cur_flags = self._effective_tile_collision(x, y, plane, live_collision)
        if cur_flags & exit_bit:
            return False
        nx, ny = x + dx, y + dy
        nxt_flags = self._effective_tile_collision(nx, ny, plane, live_collision)
        if nxt_flags & (COL_SQ_BLOCKED | enter_bit):
            return False
        return True

    def _bfs_local(
        self,
        start: tuple[int, int, int],
        goal: tuple[int, int, int],
        *,
        max_nodes: int = 8000,
        margin: int = 24,
        live_collision: tuple[int, int, int, list[list[int]]] | None = None,
    ) -> list[tuple[int, int, int]] | None:
        if (not self._available and live_collision is None) or start[2] != goal[2]:
            return None
        sx, sy, pl = start
        gx, gy, _ = goal
        if (sx, sy) == (gx, gy):
            return [start]

        min_x = min(sx, gx) - margin
        max_x = max(sx, gx) + margin
        min_y = min(sy, gy) - margin
        max_y = max(sy, gy) + margin

        queue: deque[tuple[int, int]] = deque([(sx, sy)])
        parents: dict[tuple[int, int], tuple[int, int] | None] = {(sx, sy): None}
        best_node: tuple[int, int] | None = None
        best_dist = abs(gx - sx) + abs(gy - sy)

        visited_count = 0
        while queue and visited_count < max_nodes:
            cx, cy = queue.popleft()
            visited_count += 1
            if (cx, cy) == (gx, gy):
                best_node = (cx, cy)
                break
            for dx, dy, exit_bit, enter_bit in _CARDINAL_STEPS:
                nx, ny = cx + dx, cy + dy
                if nx < min_x or nx > max_x or ny < min_y or ny > max_y:
                    continue
                if (nx, ny) in parents:
                    continue
                if not self._can_step(cx, cy, pl, dx, dy, exit_bit, enter_bit, live_collision):
                    continue
                parents[(nx, ny)] = (cx, cy)
                d = abs(gx - nx) + abs(gy - ny)
                if d < best_dist:
                    best_dist = d
                    best_node = (nx, ny)
                if d == 0:
                    best_node = (nx, ny)
                    queue.clear()
                    break
                queue.append((nx, ny))

        # Accept exact goal or within 1 tile (e.g. destination is a bank booth / tree)
        if best_node is None or abs(gx - best_node[0]) + abs(gy - best_node[1]) > 1:
            return None

        path: list[tuple[int, int, int]] = []
        cur: tuple[int, int] | None = best_node
        while cur is not None:
            path.append((cur[0], cur[1], pl))
            cur = parents[cur]
        path.reverse()
        return path

    def reachable_zero_doors(
        self,
        start: tuple[int, int, int],
        *,
        max_nodes: int = 3500,
        margin: int = 20,
        live_collision: tuple[int, int, int, list[list[int]]] | None = None,
    ) -> set[tuple[int, int]]:
        """Flood-fill all tiles reachable from `start` on `start[2]` without opening any closed doors."""
        if not self._available and live_collision is None:
            return set()
        sx, sy, pl = start
        min_x, max_x = sx - margin, sx + margin
        min_y, max_y = sy - margin, sy + margin
        visited: set[tuple[int, int]] = {(sx, sy)}
        queue: deque[tuple[int, int]] = deque([(sx, sy)])
        while queue and len(visited) < max_nodes:
            cx, cy = queue.popleft()
            for dx, dy, exit_bit, enter_bit in _CARDINAL_STEPS:
                nx, ny = cx + dx, cy + dy
                if nx < min_x or nx > max_x or ny < min_y or ny > max_y:
                    continue
                if (nx, ny) in visited:
                    continue
                if self._can_step(cx, cy, pl, dx, dy, exit_bit, enter_bit, live_collision):
                    visited.add((nx, ny))
                    queue.append((nx, ny))
        return visited

    def _bfs_through_doors(
        self,
        start: tuple[int, int, int],
        goal: tuple[int, int, int],
        *,
        max_nodes: int = 8000,
        margin: int = 24,
        live_collision: tuple[int, int, int, list[list[int]]] | None = None,
        live_objects: list[dict[str, Any]] | None = None,
        excluded_door_tiles: set[tuple[int, int]] | None = None,
    ) -> tuple[list[tuple[int, int, int]] | None, list[dict[str, Any]], set[tuple[int, int]]]:
        """0-1 Dijkstra through live closed doors (normal step=1, crossing a closed door=25).

        Guarantees exterior reachable doors are crossed BEFORE unreachable interior doors,
        never phasing through solid walls that have no door object, and treats any
        ``excluded_door_tiles`` (e.g. recently rejected locked doors) as solid walls.
        """
        if (not self._available and live_collision is None) or start[2] != goal[2] or not live_objects:
            return None, [], set()
        sx, sy, pl = start
        gx, gy, _ = goal
        excluded = excluded_door_tiles or set()

        door_tokens = ("door", "gate", "grille", "portcullis", "barrier", "archway")
        non_door = _NON_DOOR_OPENABLES
        open_acts = ("open", "unlock", "pick-lock")
        door_by_tile: dict[tuple[int, int], dict[str, Any]] = {}
        for obj in live_objects:
            if not isinstance(obj, dict):
                continue
            tile = obj.get("tile")
            if isinstance(tile, (list, tuple)) and len(tile) >= 2:
                ox, oy = int(tile[0]), int(tile[1])
                op = int(tile[2]) if len(tile) >= 3 else pl
            elif "x" in obj and "y" in obj:
                ox, oy, op = int(obj["x"]), int(obj["y"]), int(obj.get("plane", pl))
            else:
                continue
            if op != pl or (ox, oy) in excluded:
                continue
            name = str(obj.get("name") or "").strip()
            nlow = name.lower()
            if any(b in nlow for b in non_door):
                continue
            acts = [str(a).strip() for a in (obj.get("actions") or []) if a and str(a).strip()]
            alow = [a.lower() for a in acts]
            matched_act = next((a for a, al in zip(acts, alow) if al in open_acts), None)
            if matched_act is None:
                continue
            if not any(tok in nlow for tok in door_tokens):
                continue
            door_by_tile[(ox, oy)] = {
                "kind": "door",
                "action": matched_act,
                "id": int(obj.get("id", 0) or 0),
                "name": name or f"Door #{obj.get('id', 0)}",
                "tile": [ox, oy, pl],
                "distance": max(abs(ox - sx), abs(oy - sy)),
            }

        if not door_by_tile:
            return None, [], set()

        min_x, max_x = min(sx, gx) - margin, max(sx, gx) + margin
        min_y, max_y = min(sy, gy) - margin, max(sy, gy) + margin

        dist_cost: dict[tuple[int, int], int] = {(sx, sy): 0}
        parents: dict[tuple[int, int], tuple[int, int] | None] = {(sx, sy): None}
        crossed_at: dict[tuple[int, int], dict[str, Any] | None] = {(sx, sy): None}
        pq: list[tuple[int, int, int]] = [(0, sx, sy)]
        best_node: tuple[int, int] | None = None
        best_man = abs(gx - sx) + abs(gy - sy)
        visited = 0

        while pq and visited < max_nodes:
            cost, cx, cy = heapq.heappop(pq)
            if cost > dist_cost.get((cx, cy), 10**9):
                continue
            visited += 1
            if (cx, cy) == (gx, gy):
                best_node = (cx, cy)
                break
            for dx, dy, exit_bit, enter_bit in _CARDINAL_STEPS:
                nx, ny = cx + dx, cy + dy
                if nx < min_x or nx > max_x or ny < min_y or ny > max_y:
                    continue
                if self._can_step(cx, cy, pl, dx, dy, exit_bit, enter_bit, live_collision):
                    nc = cost + 1
                    used_door = None
                else:
                    # Only allow wall-crossing through an explicit live closed door tile
                    d_nxt = door_by_tile.get((nx, ny))
                    d_cur = door_by_tile.get((cx, cy))
                    if d_nxt is None and d_cur is None:
                        continue
                    # Never phase into a solid non-door tile (e.g. rock/pillar adjacent to a door)
                    if d_nxt is None and (self._effective_tile_collision(nx, ny, pl, live_collision) & COL_SQ_BLOCKED):
                        continue
                    used_door = d_nxt or d_cur
                    nc = cost + 25
                if nc < dist_cost.get((nx, ny), 10**9):
                    dist_cost[(nx, ny)] = nc
                    parents[(nx, ny)] = (cx, cy)
                    crossed_at[(nx, ny)] = used_door
                    d_man = abs(gx - nx) + abs(gy - ny)
                    if d_man < best_man or (d_man == best_man and best_node is not None and nc < dist_cost.get(best_node, 10**9)):
                        best_man = d_man
                        best_node = (nx, ny)
                    heapq.heappush(pq, (nc, nx, ny))

        zero_reach = {pt for pt, c in dist_cost.items() if c < 25}
        if best_node is None or abs(gx - best_node[0]) + abs(gy - best_node[1]) > 1:
            return None, [], zero_reach

        path: list[tuple[int, int, int]] = []
        raw_doors: list[dict[str, Any]] = []
        cur: tuple[int, int] | None = best_node
        while cur is not None:
            path.append((cur[0], cur[1], pl))
            if crossed_at.get(cur) is not None:
                raw_doors.append(crossed_at[cur])  # type: ignore[arg-type]
            cur = parents[cur]
        path.reverse()
        raw_doors.reverse()

        ordered_doors: list[dict[str, Any]] = []
        seen_ids: set[tuple[int, int, int]] = set()
        for d in raw_doors:
            dt = (int(d["id"]), int(d["tile"][0]), int(d["tile"][1]))
            if dt in seen_ids:
                continue
            seen_ids.add(dt)
            ox, oy = int(d["tile"][0]), int(d["tile"][1])
            is_reach = any(
                (ox + rx, oy + ry) in zero_reach
                for rx, ry in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))
            )
            ordered_doors.append({**d, "reachable": is_reach})
        return path, ordered_doors, zero_reach

    def plan_route(
        self,
        start: tuple[int, int, int],
        dest: str | tuple[int, int, int] | tuple[int, int],
        *,
        max_bfs_nodes: int = 8000,
        live_collision: tuple[int, int, int, list[list[int]]] | None = None,
        live_objects: list[dict[str, Any]] | None = None,
        agility_level: int = 1,
        excluded_door_tiles: set[tuple[int, int]] | None = None,
    ) -> dict[str, Any]:
        resolved = self.resolve_destination(dest, origin=start)
        if resolved is None:
            known = sorted({"lumbridge", "varrock", "grand_exchange", "falador", "draynor", "alkharid", "edgeville", "wizards_tower"})
            return {
                "ok": False,
                "found": False,
                "error": f"Unknown destination: {dest!r}",
                "known_landmarks": known,
                "start": list(start),
                "dest": None,
                "waypoints": [],
                "obstacles": [],
                "steps": [],
            }

        goal, dest_label = resolved
        sx, sy, sp = start
        gx, gy, gp = goal
        cheb = max(abs(gx - sx), abs(gy - sy))
        if excluded_door_tiles and live_objects:
            routable_objects = [
                obj for obj in live_objects
                if not (
                    isinstance(obj, dict)
                    and isinstance(obj.get("tile"), (list, tuple))
                    and len(obj["tile"]) >= 2
                    and (int(obj["tile"][0]), int(obj["tile"][1])) in excluded_door_tiles
                )
            ]
        else:
            routable_objects = live_objects

        # 1. Exact collision-aware BFS for same-plane local/medium routes (with live collision overlay)
        bfs_path: list[tuple[int, int, int]] | None = None
        if (self._available or live_collision is not None) and sp == gp and cheb <= 80:
            bfs_path = self._bfs_local(start, goal, max_nodes=max_bfs_nodes, live_collision=live_collision)

        if bfs_path is not None:
            waypoints = _compress_waypoints(bfs_path, stride=6)
            tile_dist = max(0, len(bfs_path) - 1)
            ticks = max(1, (tile_dist + 1) // 2) if tile_dist > 0 else 0
            # Verified BFS already routes around roadside closed doors; only flag a
            # closed door if it lies directly ON a traversed path tile (dist == 0).
            obstacles = _detect_route_obstacles(
                start=start,
                goal=goal,
                path_points=bfs_path,
                live_objects=routable_objects,
                agility_level=agility_level,
                door_on_path_only=True,
            )
            steps = _describe_steps(waypoints, dest_label)
            steps = _prepend_obstacle_steps(steps, obstacles)
            return {
                "ok": True,
                "found": True,
                "method": "live_bfs" if live_collision is not None else "atlas_bfs",
                "start": [sx, sy, sp],
                "dest": [gx, gy, gp],
                "dest_label": dest_label,
                "distance_tiles": tile_dist,
                "estimated_ticks": ticks,
                "estimated_seconds": round(ticks * 0.6, 1),
                "waypoints": [[x, y, p] for x, y, p in waypoints],
                "obstacles": obstacles,
                "steps": steps,
            }

        # 1b. Door-aware 0-1 Dijkstra when strict BFS is blocked by closed building door(s)
        if (self._available or live_collision is not None) and sp == gp and cheb <= 64 and routable_objects:
            door_path, crossed_doors, _zero_reach = self._bfs_through_doors(
                start,
                goal,
                max_nodes=max_bfs_nodes,
                live_collision=live_collision,
                live_objects=routable_objects,
                excluded_door_tiles=excluded_door_tiles,
            )
            if door_path is not None and crossed_doors:
                waypoints = _compress_waypoints(door_path, stride=6)
                tile_dist = max(0, len(door_path) - 1)
                ticks = max(1, (tile_dist + 1) // 2) if tile_dist > 0 else 0
                steps = _describe_steps(waypoints, dest_label)
                steps = _prepend_obstacle_steps(steps, crossed_doors)
                return {
                    "ok": True,
                    "found": True,
                    "method": "live_door_bfs",
                    "start": [sx, sy, sp],
                    "dest": [gx, gy, gp],
                    "dest_label": dest_label,
                    "distance_tiles": tile_dist,
                    "estimated_ticks": ticks,
                    "estimated_seconds": round(ticks * 0.6, 1),
                    "waypoints": [[x, y, p] for x, y, p in waypoints],
                    "obstacles": crossed_doors,
                    "steps": steps,
                }

        # 2. Waypoint plan across long distance / blocked closed door / different planes / no Atlas DB
        waypoints = _interpolate_waypoints(start, goal, step_tiles=24)
        ticks = max(1, (cheb + 1) // 2) if cheb > 0 else 0
        obstacles = _detect_route_obstacles(
            start=start,
            goal=goal,
            path_points=_interpolate_waypoints(start, goal, step_tiles=2),
            live_objects=routable_objects,
            agility_level=agility_level,
        )
        steps = _describe_steps(waypoints, dest_label)
        steps = _prepend_obstacle_steps(steps, obstacles)
        if sp != gp and not any(o["kind"] == "stairs" for o in obstacles):
            steps.insert(0, f"Change plane from P{sp} to P{gp} using nearby stairs/ladder")
        return {
            "ok": True,
            "found": True,
            "method": "waypoints",
            "start": [sx, sy, sp],
            "dest": [gx, gy, gp],
            "dest_label": dest_label,
            "distance_tiles": cheb,
            "estimated_ticks": ticks,
            "estimated_seconds": round(ticks * 0.6, 1),
            "waypoints": [[x, y, p] for x, y, p in waypoints],
            "obstacles": obstacles,
            "steps": steps,
        }


_NON_DOOR_OPENABLES: tuple[str, ...] = (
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


def _detect_route_obstacles(
    *,
    start: tuple[int, int, int],
    goal: tuple[int, int, int],
    path_points: list[tuple[int, int, int]],
    live_objects: list[dict[str, Any]] | None,
    agility_level: int = 1,
    door_on_path_only: bool = False,
) -> list[dict[str, Any]]:
    """Detect closed doors/gates (`Open`) and stairs/ladders (`Climb*`) near the route corridor."""
    if not live_objects:
        return []
    sx, sy, sp = start
    gx, gy, gp = goal
    need_plane_change = sp != gp

    min_x = min(sx, gx) - 4
    max_x = max(sx, gx) + 4
    min_y = min(sy, gy) - 4
    max_y = max(sy, gy) + 4

    obstacles: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int, int]] = set()
    for obj in live_objects:
        if not isinstance(obj, dict):
            continue
        raw_actions = [str(a).strip() for a in (obj.get("actions") or []) if a and str(a).strip()]
        if not raw_actions:
            continue
        tile = obj.get("tile")
        if isinstance(tile, (list, tuple)) and len(tile) >= 2:
            ox, oy = int(tile[0]), int(tile[1])
            op = int(tile[2]) if len(tile) >= 3 else sp
        elif "x" in obj and "y" in obj:
            ox, oy, op = int(obj["x"]), int(obj["y"]), int(obj.get("plane", sp))
        else:
            continue
        if op != sp:
            continue

        obj_name = str(obj.get("name") or f"Object #{obj.get('id', 0)}")
        name_low = obj_name.lower()

        kind: str | None = None
        action: str | None = None
        if not any(bad in name_low for bad in _NON_DOOR_OPENABLES):
            for act in raw_actions:
                act_low = act.lower()
                if (
                    act_low in ("open", "unlock", "pick-lock")
                    and (
                        "door" in name_low
                        or "gate" in name_low
                        or "arch" in name_low
                        or "grille" in name_low
                        or "portcullis" in name_low
                        or "barrier" in name_low
                        or act_low == "open"
                    )
                ):
                    kind = "door"
                    action = act
                    break
        if kind is None:
            preferred = "climb-up" if gp > sp else ("climb-down" if gp < sp else "climb")
            for act in raw_actions:
                act_low = act.lower()
                if act_low == preferred or act_low in ("climb-up", "climb-down", "climb"):
                    kind = "stairs"
                    action = act
                    break
        if kind is None or action is None:
            continue

        # Check proximity to corridor / path / destination
        if kind == "door" and door_on_path_only:
            on_exact_path = any(ox == px and oy == py for px, py, _ in path_points)
            # Also match a single-tile blocked door sitting strictly on the straight
            # start->goal line that BFS stepped 1 tile around (never roadside doors >=1t off-axis).
            on_axis_detour = False
            if not on_exact_path and any(max(abs(ox - px), abs(oy - py)) <= 1 for px, py, _ in path_points):
                lx, ly = gx - sx, gy - sy
                seg_len2 = lx * lx + ly * ly
                if seg_len2 > 0:
                    proj_t = ((ox - sx) * lx + (oy - sy) * ly) / seg_len2
                    if 0.0 < proj_t < 1.0:
                        perp = abs((ox - sx) * ly - (oy - sy) * lx) / math.sqrt(seg_len2)
                        if perp < 0.5:
                            on_axis_detour = True
            if not (on_exact_path or on_axis_detour):
                continue
        else:
            near_path = any(max(abs(ox - px), abs(oy - py)) <= 3 for px, py, _ in path_points)
            in_box = min_x <= ox <= max_x and min_y <= oy <= max_y
            near_start_for_stairs = kind == "stairs" and need_plane_change and max(abs(ox - sx), abs(oy - sy)) <= 12
            if kind == "door" and not (near_path or in_box):
                continue
            if kind == "stairs" and not (near_start_for_stairs or (need_plane_change and near_path) or max(abs(ox - gx), abs(oy - gy)) <= 2):
                continue

        oid = int(obj.get("id", 0) or 0)
        key = (kind, oid, ox, oy)
        if key in seen:
            continue
        seen.add(key)
        obstacles.append(
            {
                "kind": kind,
                "action": action,
                "id": oid,
                "name": obj_name,
                "tile": [ox, oy, op],
            }
        )

    # Shortcuts are only actionable when the live player meets the Agility
    # requirement.  The object is still required: Atlas coordinates describe
    # the transition, while live objects provide the current click geometry.
    for shortcut in SHORTCUTS:
        if not shortcut.unlocked(agility_level):
            continue
        matched: dict[str, Any] | None = None
        for obj in live_objects:
            if not isinstance(obj, dict):
                continue
            tile = obj.get("tile")
            if isinstance(tile, (list, tuple)) and len(tile) >= 2:
                ox, oy = int(tile[0]), int(tile[1])
                op = int(tile[2]) if len(tile) >= 3 else shortcut.start[2]
            elif "x" in obj and "y" in obj:
                ox, oy, op = int(obj["x"]), int(obj["y"]), int(obj.get("plane", shortcut.start[2]))
            else:
                continue
            obj_name = str(obj.get("name") or "")
            actions = [str(a).strip().lower() for a in (obj.get("actions") or []) if a]
            name_match = shortcut.object_name.lower() in obj_name.lower()
            action_match = shortcut.action.lower() in actions or any(
                shortcut.action.lower() == action.replace(" ", "-") for action in actions
            )
            endpoint_match = any(
                op == endpoint[2] and max(abs(ox - endpoint[0]), abs(oy - endpoint[1])) <= 2
                for endpoint in shortcut.tiles
            )
            if endpoint_match and (name_match or action_match):
                matched = obj
                break
        if matched is None:
            continue
        obj_tile = matched.get("tile")
        if isinstance(obj_tile, (list, tuple)) and len(obj_tile) >= 2:
            ox, oy = int(obj_tile[0]), int(obj_tile[1])
            op = int(obj_tile[2]) if len(obj_tile) >= 3 else shortcut.start[2]
        else:
            ox, oy, op = int(matched["x"]), int(matched["y"]), int(matched.get("plane", shortcut.start[2]))
        near_path = any(max(abs(ox - px), abs(oy - py)) <= 3 and op == pp for px, py, pp in path_points)
        if not near_path:
            continue
        obstacles.append(
            {
                "kind": "shortcut",
                "action": shortcut.action,
                "id": int(matched.get("id", 0) or 0),
                "name": shortcut.name,
                "object_name": shortcut.object_name,
                "tile": [ox, oy, op],
                "agility_level_req": shortcut.level,
                "seconds_saved": shortcut.seconds_saved,
            }
        )

    obstacles.sort(key=lambda o: max(abs(o["tile"][0] - sx), abs(o["tile"][1] - sy)))
    return obstacles[:8]


def _prepend_obstacle_steps(steps: list[str], obstacles: list[dict[str, Any]]) -> list[str]:
    if not obstacles:
        return steps
    hints: list[str] = []
    for obs in obstacles:
        tx, ty, tp = obs["tile"]
        hints.append(f"{obs['action']} {obs['name']} (#{obs['id']}) at ({tx}, {ty}, P{tp})")
    return hints + steps


def _compress_waypoints(path: list[tuple[int, int, int]], *, stride: int = 6) -> list[tuple[int, int, int]]:
    if len(path) <= 2:
        return list(path)
    out = [path[0]]
    last_dir = (path[1][0] - path[0][0], path[1][1] - path[0][1])
    since_emit = 0
    for i in range(1, len(path) - 1):
        cur_dir = (path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1])
        since_emit += 1
        if cur_dir != last_dir or since_emit >= stride:
            out.append(path[i])
            since_emit = 0
            last_dir = cur_dir
    out.append(path[-1])
    return out


def _interpolate_waypoints(
    start: tuple[int, int, int],
    goal: tuple[int, int, int],
    *,
    step_tiles: int = 24,
) -> list[tuple[int, int, int]]:
    sx, sy, sp = start
    gx, gy, gp = goal
    dist = max(abs(gx - sx), abs(gy - sy))
    if dist == 0:
        return [goal]
    segments = max(1, math.ceil(dist / max(1, step_tiles)))
    pts: list[tuple[int, int, int]] = []
    for i in range(segments + 1):
        t = i / segments
        wx = int(round(sx + (gx - sx) * t))
        wy = int(round(sy + (gy - sy) * t))
        wp = gp if i == segments else sp
        pt = (wx, wy, wp)
        if not pts or pts[-1] != pt:
            pts.append(pt)
    return pts


def _cardinal_dir(dx: int, dy: int) -> str:
    ns = "N" if dy > 0 else ("S" if dy < 0 else "")
    ew = "E" if dx > 0 else ("W" if dx < 0 else "")
    return (ns + ew) or "here"


def _describe_steps(waypoints: list[tuple[int, int, int]], dest_label: str) -> list[str]:
    if len(waypoints) <= 1:
        return [f"Already at {dest_label}"]
    steps: list[str] = []
    for a, b in zip(waypoints, waypoints[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = max(abs(dx), abs(dy))
        if d == 0:
            continue
        direction = _cardinal_dir(dx, dy)
        steps.append(f"Head {direction} {d}t -> ({b[0]}, {b[1]}, P{b[2]})")
    if steps:
        steps[-1] += f" [{dest_label}]"
    return steps
