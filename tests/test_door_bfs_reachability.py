"""Regression tests for multi-door building reachability (0-1 door BFS & wall-safe arrived)."""
from __future__ import annotations

import unittest
from typing import Any

from osrs_terminal.atlas_adapter import AtlasAdapter
from osrs_terminal.backend import LiveBackend, _collect_nearby_doors
from osrs_terminal.models import (
    COL_WALL_E,
    COL_WALL_N,
    COL_WALL_S,
    COL_WALL_W,
    WorldSnapshot,
)


def _make_grid(w: int = 20, h: int = 20) -> list[list[int]]:
    return [[0] * w for _ in range(h)]


def _add_wall(grid: list[list[int]], ox: int, oy: int, x: int, y: int, side: str) -> None:
    m = {
        "N": (0, 1, COL_WALL_N, COL_WALL_S),
        "S": (0, -1, COL_WALL_S, COL_WALL_N),
        "E": (1, 0, COL_WALL_E, COL_WALL_W),
        "W": (-1, 0, COL_WALL_W, COL_WALL_E),
    }
    dx, dy, bo, bi = m[side]
    h, w = len(grid), len(grid[0])
    gx, gy = x - ox, y - oy
    if 0 <= gx < w and 0 <= gy < h:
        grid[gy][gx] |= bo
    nx, ny = gx + dx, gy + dy
    if 0 <= nx < w and 0 <= ny < h:
        grid[ny][nx] |= bi


def _add_room(grid: list[list[int]], ox: int, oy: int, x0: int, y0: int, x1: int, y1: int) -> None:
    for x in range(x0, x1 + 1):
        _add_wall(grid, ox, oy, x, y0, "S")
        _add_wall(grid, ox, oy, x, y1, "N")
    for y in range(y0, y1 + 1):
        _add_wall(grid, ox, oy, x0, y, "W")
        _add_wall(grid, ox, oy, x1, y, "E")


class TestDoorBfsReachability(unittest.TestCase):
    def test_keldagrim_2door_picks_reachable_exterior_door_before_closer_interior_door(self) -> None:
        ox, oy = 2905, 10212
        grid = _make_grid(20, 20)
        # House: x=2910..2916, y=10219..10225; interior partition wall on x=2915 east edge
        _add_room(grid, ox, oy, 2910, 10219, 2916, 10225)
        for y in range(10219, 10226):
            _add_wall(grid, ox, oy, 2914, y, "E")
        live_col = (ox, oy, 0, grid)
        objs = [
            # Interior door 6102: closer Euclidean (dist=2) from player [2917,10223], UNREACHABLE behind solid east wall!
            {"id": 6102, "name": "Door", "tile": [2915, 10223, 0], "actions": ["Open"], "open_closed": "Open"},
            # Exterior front door 6108: farther Euclidean (dist=4), 100% REACHABLE from outside!
            {"id": 6108, "name": "Door", "tile": [2913, 10219, 0], "actions": ["Open"], "open_closed": "Open"},
        ]

        atlas = AtlasAdapter(db_path="/nonexistent/atlas.sqlite")
        route = atlas.plan_route((2917, 10223, 0), (2912, 10220, 0), live_collision=live_col, live_objects=objs)
        self.assertTrue(route["ok"])
        self.assertEqual(route["method"], "live_door_bfs")
        self.assertGreaterEqual(len(route["obstacles"]), 1)
        # Exterior reachable front door 6108 MUST come first!
        self.assertEqual(route["obstacles"][0]["id"], 6108)
        self.assertTrue(route["obstacles"][0]["reachable"])

        zero_reach = atlas.reachable_zero_doors((2917, 10223, 0), live_collision=live_col)
        nearby, blocking = _collect_nearby_doors(objs, 2917, 10223, 0, dest=(2912, 10220, 0), reachable_tiles=zero_reach)
        self.assertEqual(blocking[0]["id"], 6108)
        self.assertTrue(blocking[0]["reachable"])
        interior = next(d for d in nearby if d["id"] == 6102)
        self.assertFalse(interior["reachable"])

    def test_next_hop_does_not_falsely_arrive_across_solid_wall(self) -> None:
        ox, oy = 2905, 10212
        grid = _make_grid(20, 20)
        _add_room(grid, ox, oy, 2910, 10219, 2916, 10225)
        objs = [
            {"id": 6108, "name": "Door", "tile": [2913, 10219, 0], "actions": ["Open"], "open_closed": "Open", "clickbox": [120, 120, 20, 30]},
        ]
        snap = WorldSnapshot(
            source="rpc",
            tick=100,
            logged_in=True,
            player={"x": 2917, "y": 10223, "plane": 0, "tile": [2917, 10223, 0]},
            objects=objs,
        )

        class _StubBackend(LiveBackend):
            def snapshot(self, *a: Any, **kw: Any) -> WorldSnapshot:
                return snap

            def _fetch_live_rpc_collision_overlay(self, *a: Any, **kw: Any):
                return (ox, oy, 0, grid)

            def entities(self, *a: Any, **kw: Any) -> dict[str, Any]:
                return {"objects": objs, "npcs": []}

            def _agility_level(self, *a: Any, **kw: Any) -> int:
                return 1

        b = _StubBackend(mode="mock", wikisync=False)
        b._atlas = AtlasAdapter(db_path="/nonexistent/atlas.sqlite")
        # Dest [2915, 10223, 0] is Euclidean dist=2 (== default arrive=2), BUT behind solid east wall!
        res = b.next_hop((2915, 10223, 0), arrive_radius=2)
        self.assertNotEqual(res["status"], "arrived")
        self.assertEqual(res["status"], "obstacle")
        self.assertEqual(res["obstacle"]["id"], 6108)
        self.assertTrue(res["obstacle"]["reachable"])

    def test_roadside_doors_and_poh_wardrobes_do_not_clamp_live_bfs_stride(self) -> None:
        ox, oy = 13410, 10250
        grid = _make_grid(20, 40)
        objs = [
            {"id": 18792, "name": "Magic wardrobe", "tile": [13417, 10283, 1], "actions": ["Open", "Upgrade", "Remove"], "clickbox": [120, 120, 20, 30]},
            {"id": 18778, "name": "Armour case", "tile": [13417, 10281, 1], "actions": ["Open", "Upgrade", "Remove"], "clickbox": [120, 120, 20, 30]},
            {"id": 6108, "name": "Door", "tile": [13421, 10283, 1], "actions": ["Open"], "open_closed": "Open", "clickbox": [120, 120, 20, 30]},
        ]
        snap = WorldSnapshot(
            source="rpc",
            tick=101,
            logged_in=True,
            player={"x": 13419, "y": 10285, "plane": 1, "tile": [13419, 10285, 1]},
            objects=objs,
        )

        class _StubBackend(LiveBackend):
            def snapshot(self, *a: Any, **kw: Any) -> WorldSnapshot:
                return snap

            def _fetch_live_rpc_collision_overlay(self, *a: Any, **kw: Any):
                return (ox, oy, 1, grid)

            def entities(self, *a: Any, **kw: Any) -> dict[str, Any]:
                return {"objects": objs, "npcs": []}

            def _agility_level(self, *a: Any, **kw: Any) -> int:
                return 1

        b = _StubBackend(mode="mock", wikisync=False)
        b._atlas = AtlasAdapter(db_path="/nonexistent/atlas.sqlite")
        res = b.next_hop((13419, 10261, 1), hop_tiles=14, arrive_radius=2)
        self.assertEqual(res["status"], "queue_next_hop")
        wp = res["waypoint"]
        # Must take a full ~14-tile stride south, NEVER clamped to 1-2 tiles by roadside door / wardrobe!
        stride = max(abs(wp[0] - 13419), abs(wp[1] - 10285))
        self.assertGreaterEqual(stride, 12)

    def test_diagonal_hop_respects_circular_minimap_radius(self) -> None:
        import math
        from osrs_terminal.backend import _select_hop_waypoint

        wp = _select_hop_waypoint(
            start=(3200, 3200, 0),
            goal=(3250, 3250, 0),
            waypoints=[(3200, 3200, 0), (3250, 3250, 0)],
            hop_tiles=14,
        )
        euclid = math.hypot(wp[0] - 3200, wp[1] - 3200)
        self.assertLessEqual(euclid, 14.3)
        self.assertGreaterEqual(euclid, 12.5)

    def test_brimhaven_locked_mansion_door_routes_around_after_securely_closed_chat(self) -> None:
        from osrs_terminal.live_bridge import classify_locked_door_chat

        cls = classify_locked_door_chat([{"tick": 81056, "text": "This door is securely closed."}])
        self.assertTrue(cls["locked_door"])
        self.assertEqual(cls["matched_phrase"], "securely closed")

        # Simulate Brimhaven mansion barrier at y=3189 (x=2784..2795 walled N), open coastal lane at x=2782..2783.
        # Locked door 2628 sits right in front of the player at [2788, 3189, 0].
        ox, oy = 2780, 3180
        grid = _make_grid(20, 20)
        for wx in range(2784, 2796):
            _add_wall(grid, ox, oy, wx, 3189, "N")
        # Also block east side so the ONLY valid detour is west around the mansion
        for wy in range(3180, 3200):
            _add_wall(grid, ox, oy, 2795, wy, "E")
        live_collision = (ox, oy, 0, grid)
        objs = [
            {
                "id": 2628,
                "name": "Door",
                "tile": [2788, 3189, 0],
                "actions": ["Open"],
                "in_viewport": True,
                "clickbox": [290, 120, 16, 28],
            }
        ]

        # 1. With locked door excluded in plan_route, BFS MUST NOT cross [2788, 3189] and MUST route west around x=2783.
        atlas = AtlasAdapter(db_path="/nonexistent/atlas.sqlite")
        route = atlas.plan_route(
            (2788, 3189, 0),
            (2788, 3194, 0),
            live_collision=live_collision,
            live_objects=objs,
            excluded_door_tiles={(2788, 3189)},
        )
        self.assertTrue(route["ok"])
        self.assertEqual(route["method"], "live_bfs")
        self.assertEqual(route["obstacles"], [])
        self.assertTrue(any(wp[0] <= 2783 for wp in route["waypoints"]))

        # 2. End-to-end LiveBackend.next_hop with recent "This door is securely closed." chat
        # excludes door 2628 from blocking_doors and routes around instead of retrying the locked door!
        class _BrimhavenBackend(LiveBackend):
            def snapshot(self, *a: Any, **kw: Any) -> WorldSnapshot:
                return WorldSnapshot(
                    source="rpc",
                    logged_in=True,
                    tick=81060,
                    world=330,
                    player={"x": 2788, "y": 3189, "plane": 0, "hp": 32, "max_hp": 32, "is_idle": True},
                    objects=objs,
                    recent_chat=[{"tick": 81056, "type": "GAMEMESSAGE", "text": "This door is securely closed."}],
                    window={"canvas_size": [765, 503]},
                )

            def _fetch_live_rpc_collision_overlay(self, radius: int = 20) -> Any:
                return live_collision

            def entities(self, *a: Any, **kw: Any) -> dict[str, Any]:
                return {"objects": objs, "npcs": []}

            def _agility_level(self, *a: Any, **kw: Any) -> int:
                return 1

            def project_tiles(self, tiles: list[tuple[int, int, int]]) -> dict[str, Any]:
                tx, ty, _ = tiles[0]
                return {
                    "exact": True,
                    "projections": [{"minimap_point": [643 + (tx - 2788) * 4, 83 - (ty - 3189) * 4], "on_minimap": True, "in_viewport": True}],
                }

        b = _BrimhavenBackend(mode="mock", wikisync=False)
        b._atlas = atlas
        res = b.next_hop((2788, 3194, 0), hop_tiles=8, arrive_radius=1)
        self.assertEqual(res["status"], "queue_next_hop")
        self.assertTrue(res.get("locked_door_chat"))
        self.assertEqual(res.get("blocking_doors"), [])
        self.assertLess(res["waypoint"][0], 2788)

    def test_next_hop_shrinks_inward_when_long_hop_returns_off_minimap(self) -> None:
        # Repro L3904: 12-tile west hop returns on_minimap=False, while <=8-tile hop projects safely on minimap.
        ox, oy = 2770, 3170
        grid = _make_grid(40, 40)
        live_collision = (ox, oy, 0, grid)

        class _OffMinimapBackend(LiveBackend):
            def snapshot(self, *a: Any, **kw: Any) -> WorldSnapshot:
                return WorldSnapshot(
                    source="rpc",
                    logged_in=True,
                    tick=81031,
                    world=330,
                    player={"x": 2798, "y": 3179, "plane": 0, "hp": 32, "max_hp": 32, "is_idle": True},
                    objects=[],
                    window={"canvas_size": [765, 503]},
                )

            def _fetch_live_rpc_collision_overlay(self, radius: int = 20) -> Any:
                return live_collision

            def entities(self, *a: Any, **kw: Any) -> dict[str, Any]:
                return {"objects": [], "npcs": []}

            def _agility_level(self, *a: Any, **kw: Any) -> int:
                return 1

            def project_tiles(self, tiles: list[tuple[int, int, int]]) -> dict[str, Any]:
                tx, ty, _ = tiles[0]
                dist = max(abs(tx - 2798), abs(ty - 3179))
                if dist > 8:
                    return {"exact": True, "projections": [{"minimap_point": None, "on_minimap": False, "in_viewport": False}]}
                return {
                    "exact": True,
                    "projections": [{"minimap_point": [643 + (tx - 2798) * 4, 83 - (ty - 3179) * 4], "on_minimap": True, "in_viewport": True}],
                }

        b = _OffMinimapBackend(mode="mock", wikisync=False)
        b._atlas = AtlasAdapter(db_path="/nonexistent/atlas.sqlite")
        res = b.next_hop((2778, 3181, 0), hop_tiles=12, arrive_radius=1)
        self.assertEqual(res["status"], "queue_next_hop")
        self.assertTrue(res["projection"]["on_minimap"])
        self.assertIsNotNone(res["projection"]["minimap_point"])
        self.assertLessEqual(max(abs(res["waypoint"][0] - 2798), abs(res["waypoint"][1] - 3179)), 8)


if __name__ == "__main__":
    unittest.main()
