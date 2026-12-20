from __future__ import annotations

import unittest

from osrs_terminal.backend import LiveBackend
from osrs_terminal.models import WorldSnapshot
from osrs_terminal.shortcuts import SHORTCUTS, unlocked_shortcuts


class _ShortcutBackend(LiveBackend):
    def __init__(self, agility: int, objects: list[dict]) -> None:
        super().__init__(mode="mock")
        shortcut = SHORTCUTS[2]
        self._snap = WorldSnapshot(
            source="rpc",
            connected=True,
            logged_in=True,
            tick=1,
            player={"x": shortcut.start[0], "y": shortcut.start[1], "plane": shortcut.start[2]},
            skills={"Agility": {"level": agility, "boosted": agility}},
            objects=objects,
            combat={"in_combat": False},
        )
        self._objects = objects

    def snapshot(self, compact: bool = True) -> WorldSnapshot:
        self._last_snapshot = self._snap
        return self._snap

    def _fetch_live_rpc_collision_overlay(self, radius: int = 20):
        return None

    def entities(self, radius=20, *, name=None, actionable=True, tile=None, limit=64):
        return {"npcs": [], "objects": self._objects, "ground_items": []}

    def project_tiles(self, tiles):
        return {"exact": True, "projections": [{"tile": list(tile), "on_minimap": True} for tile in tiles]}


class TestAgilityShortcuts(unittest.TestCase):
    def test_varrock_tunnel_is_gated_and_emits_obstacle_when_unlocked(self) -> None:
        shortcut = SHORTCUTS[2]
        obj = {
            "id": 21,
            "name": shortcut.object_name,
            "tile": list(shortcut.start),
            "actions": [shortcut.action],
            "clickbox": [1, 2, 3, 4],
            "canvas_point": [20, 30],
        }
        locked = _ShortcutBackend(20, [obj]).next_hop(shortcut.end, hop_tiles=12)
        self.assertNotEqual(locked["status"], "obstacle")

        unlocked = _ShortcutBackend(21, [obj]).next_hop(shortcut.end, hop_tiles=12)
        self.assertEqual(unlocked["status"], "obstacle")
        self.assertEqual(unlocked["obstacle"]["kind"], "shortcut")
        self.assertEqual(unlocked["obstacle"]["clickbox"], [1, 2, 3, 4])
        self.assertLessEqual(max(
            abs(unlocked["waypoint"][0] - shortcut.start[0]),
            abs(unlocked["waypoint"][1] - shortcut.start[1]),
        ), 0)

    def test_stage_zero_unlocks_only_first_five_at_agility_32(self) -> None:
        unlocked = unlocked_shortcuts(32)
        self.assertEqual([shortcut.level for shortcut in unlocked], [5, 11, 21, 26, 32])
        self.assertEqual([shortcut.level for shortcut in SHORTCUTS if not shortcut.unlocked(32)], [51, 70, 71, 80, 81])


if __name__ == "__main__":
    unittest.main()
