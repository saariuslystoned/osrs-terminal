"""Closed-door minimap waypoint clamp tests.

When a closed door/gate blocks the route within hop tiles, `next_hop` must
never project a minimap click past the door into an unreachable building
interior (the OSRS client pathfinder refuses such clicks). The waypoint
must stay strictly before the obstacle tile.
"""

from __future__ import annotations

import unittest
from typing import Any

from osrs_terminal.backend import (
    LiveBackend,
    _select_waypoint_before_obstacle,
)
from osrs_terminal.models import WorldSnapshot


def _make_snap(
    *,
    tick: int,
    tile: tuple[int, int, int],
    dest_remaining: int | None = None,
    objects: list[dict[str, Any]] | None = None,
) -> WorldSnapshot:
    x, y, p = tile
    return WorldSnapshot(
        source="rpc",
        connected=True,
        logged_in=True,
        stale_ms=0,
        tick=tick,
        world=301,
        area_label="Test",
        player={
            "x": x,
            "y": y,
            "plane": p,
            "hp": 50,
            "max_hp": 50,
            "prayer": 30,
            "max_prayer": 30,
            "run_energy": 80,
            "dest_remaining": dest_remaining,
        },
        objects=list(objects or []),
        recent_chat=[],
        combat={"in_combat": False, "attackers": [], "recent_hitsplats": []},
    )


class _ScriptedBackend(LiveBackend):
    def __init__(
        self,
        initial_snap: WorldSnapshot,
        *,
        live_objects: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(mode="mock")
        self._current_snap = initial_snap
        self._last_snapshot = initial_snap
        self._scripted_objects = list(live_objects or [])

    def snapshot(self, compact: bool = True) -> WorldSnapshot:
        self._last_snapshot = self._current_snap
        return self._current_snap

    def _fetch_live_rpc_collision_overlay(self, radius: int = 20) -> dict[str, Any] | None:
        return None

    def entities(
        self,
        radius: int = 20,
        *,
        name: str | None = None,
        actionable: bool = True,
        tile: tuple[int, int, int] | None = None,
        limit: int = 64,
    ) -> dict[str, Any]:
        return {"npcs": [], "objects": list(self._scripted_objects), "ground_items": []}

    def project_tiles(self, tiles: list[tuple[int, int] | tuple[int, int, int]]) -> dict[str, Any]:
        return {
            "source": "rpc",
            "tick": self._current_snap.tick,
            "exact": True,
            "player_tile": [
                self._current_snap.player["x"],
                self._current_snap.player["y"],
                self._current_snap.player["plane"],
            ],
            "projections": [
                {
                    "tile": [int(t[0]), int(t[1]), int(t[2]) if len(t) > 2 else 0],
                    "minimap_point": [640, 82],
                    "on_minimap": True,
                    "canvas_point": [260, 170],
                    "in_viewport": True,
                }
                for t in tiles
            ],
        }


def _door(x: int, y: int, *, actions: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": 1991,
        "name": "Large door",
        "tile": [x, y, 0],
        "x": x,
        "y": y,
        "plane": 0,
        "actions": list(actions if actions is not None else ["Open"]),
        "open_closed": "Open",
        "canvas_point": [120, 180],
        "clickbox": [100, 150, 40, 60],
        "hull_points": [[110, 160], [130, 190]],
        "in_viewport": True,
    }


class TestClosedDoorWaypointClamp(unittest.TestCase):
    def test_helper_clamps_before_door_at_8_hop_14(self) -> None:
        wp = _select_waypoint_before_obstacle(
            start=(100, 100, 0),
            goal=(120, 100, 0),
            waypoints=[(100, 100, 0), (120, 100, 0)],
            hop_tiles=14,
            obstacle_tile=(108, 100, 0),
        )
        dist = max(abs(wp[0] - 100), abs(wp[1] - 100))
        self.assertLess(dist, 8)
        self.assertNotEqual((wp[0], wp[1]), (108, 100))

    def test_helper_adjacent_door_returns_own_tile(self) -> None:
        wp = _select_waypoint_before_obstacle(
            start=(100, 100, 0),
            goal=(120, 100, 0),
            waypoints=[(100, 100, 0), (120, 100, 0)],
            hop_tiles=14,
            obstacle_tile=(101, 100, 0),
        )
        self.assertEqual(wp, (100, 100, 0))

    def test_next_hop_door_at_8_hop_14_goal_inside_building(self) -> None:
        door = _door(2580, 9894)
        snap = _make_snap(tick=10, tile=(2572, 9894, 0), objects=[door])
        backend = _ScriptedBackend(snap, live_objects=[door])
        res = backend.next_hop((2592, 9894, 0), hop_tiles=14)
        self.assertEqual(res["status"], "obstacle")
        wp = res["waypoint"]
        dist = max(abs(wp[0] - 2572), abs(wp[1] - 9894))
        self.assertLess(dist, 8)
        self.assertNotEqual(list(wp[:2]), [2580, 9894])
        self.assertLess(wp[0], 2580)

    def test_next_hop_adjacent_door_does_not_overshoot(self) -> None:
        door = _door(2573, 9894)
        snap = _make_snap(tick=11, tile=(2572, 9894, 0), objects=[door])
        backend = _ScriptedBackend(snap, live_objects=[door])
        res = backend.next_hop((2592, 9894, 0), hop_tiles=14)
        self.assertEqual(res["status"], "obstacle")
        wp = res["waypoint"]
        self.assertLess(wp[0], 2573)
        self.assertEqual(list(wp), [2572, 9894, 0])

    def test_next_hop_queue_branch_never_crosses_blocking_door(self) -> None:
        """Door visible as a blocking door (no actions) must not be clicked across."""
        door = _door(2580, 9894, actions=[])
        snap = _make_snap(tick=12, tile=(2572, 9894, 0), objects=[door])
        backend = _ScriptedBackend(snap, live_objects=[door])
        res = backend.next_hop((2592, 9894, 0), hop_tiles=14)
        self.assertEqual(res["status"], "queue_next_hop")
        wp = res["waypoint"]
        self.assertLess(wp[0], 2580)
        dist = max(abs(wp[0] - 2572), abs(wp[1] - 9894))
        self.assertLess(dist, 8)


if __name__ == "__main__":
    unittest.main()
