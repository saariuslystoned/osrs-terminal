from __future__ import annotations

import unittest

from osrs_terminal.backend import LiveBackend
from osrs_terminal.models import COL_BLOCK_ALL, WorldSnapshot


class _CollisionBackend(LiveBackend):
    def __init__(self, collision: tuple[int, int, int, list[list[int]]]) -> None:
        super().__init__(mode="mock")
        self._snap = WorldSnapshot(
            source="mock",
            connected=True,
            logged_in=True,
            stale_ms=0,
            tick=42,
            world=301,
            area_label="Test",
            player={
                "x": 100,
                "y": 100,
                "plane": 0,
                "dest_remaining": 0,
            },
            objects=[],
            recent_chat=[],
            combat={"in_combat": False, "attackers": [], "recent_hitsplats": []},
        )
        self._last_snapshot = self._snap
        self._collision = collision

    def snapshot(self, compact: bool = True) -> WorldSnapshot:
        return self._snap

    def _fetch_live_rpc_collision_overlay(
        self, radius: int = 20
    ) -> tuple[int, int, int, list[list[int]]] | None:
        return self._collision

    def entities(self, radius: int = 20, *, name=None, actionable=True, tile=None, limit=64):
        return {"npcs": [], "objects": [], "ground_items": []}


class TestUnwalkableDestination(unittest.TestCase):
    def setUp(self) -> None:
        # Overlay origin is (98, 98); the destination at (100, 100) is ocean.
        flags = [[0 for _ in range(5)] for _ in range(5)]
        flags[2][2] = COL_BLOCK_ALL
        self.backend = _CollisionBackend((98, 98, 0, flags))

    def test_blocked_destination_returns_nearest_walkable_tile(self) -> None:
        result = self.backend.next_hop((100, 100, 0))

        self.assertEqual(result["status"], "dest_tile_unwalkable")
        self.assertEqual(result["dest"], [100, 100, 0])
        self.assertEqual(result["nearest_walkable_tile"], [100, 99, 0])

    def test_walkable_destination_routes_normally(self) -> None:
        result = self.backend.next_hop((101, 100, 0))

        self.assertNotEqual(result["status"], "dest_tile_unwalkable")

    def test_project_tiles_marks_live_collision_walkability(self) -> None:
        result = self.backend.project_tiles([(100, 100, 0), (101, 100, 0), (200, 200, 0)])
        projections = result["projections"]

        self.assertFalse(projections[0]["walkable"])
        self.assertTrue(projections[1]["walkable"])
        self.assertTrue(projections[2]["walkable"])


if __name__ == "__main__":
    unittest.main()
