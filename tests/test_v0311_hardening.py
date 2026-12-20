"""Regression & hardening tests for osrs-terminal v0.3.12:

1. `wait_until` `dest_remaining<=K` must never vacuously match on tick 0 / baseline
   (with stale residual `dest_remaining<=K` or `None` before a freshly-clicked hop registers).
2. `next_hop` surfaces `blocking_doors` and `nearby_doors` (with exact hitboxes:
   `canvas_point`, `clickbox`, `hull_points`, `open_closed`, `actions`, `in_viewport`)
   across `no_route`, `obstacle`, `keep_moving`, and `queue_next_hop`.
"""

from __future__ import annotations

import unittest
from typing import Any

from osrs_terminal import __version__
from osrs_terminal.backend import LiveBackend, _collect_nearby_doors
from osrs_terminal.models import WorldSnapshot


def _make_snap(
    *,
    tick: int,
    tile: tuple[int, int, int],
    dest_remaining: int | None = None,
    destination: list[int] | None = None,
    objects: list[dict[str, Any]] | None = None,
    recent_chat: list[dict[str, Any]] | None = None,
    source: str = "rpc",
) -> WorldSnapshot:
    x, y, p = tile
    player: dict[str, Any] = {
        "x": x,
        "y": y,
        "plane": p,
        "hp": 50,
        "max_hp": 50,
        "prayer": 30,
        "max_prayer": 30,
        "run_energy": 80,
        "dest_remaining": dest_remaining,
    }
    if destination is not None:
        player["destination"] = destination
    return WorldSnapshot(
        source=source,
        connected=True,
        logged_in=True,
        stale_ms=0,
        tick=tick,
        world=301,
        area_label="Waterfall Dungeon",
        player=player,
        objects=list(objects or []),
        recent_chat=list(recent_chat or []),
        combat={"in_combat": False, "attackers": [], "recent_hitsplats": []},
    )


class _ScriptedRpc:
    """Minimal scripted RPC stub emitting SSE events and advancing snapshots."""

    endpoint = object()

    def __init__(self, events: list[tuple[str, dict[str, Any], Any]]) -> None:
        self._events = list(events)

    def iter_events(self, timeout: float = 2.0):
        while self._events:
            ev_name, ev_data, hook = self._events.pop(0)
            if callable(hook):
                hook()
            yield {"event": ev_name, "data": ev_data}


class _ScriptedBackend(LiveBackend):
    """Test double overriding snapshot/entities/project/collision without network I/O."""

    def __init__(
        self,
        initial_snap: WorldSnapshot,
        rpc_stub: _ScriptedRpc | None = None,
        *,
        live_objects: list[dict[str, Any]] | None = None,
        route_override: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(mode="mock")
        self._current_snap = initial_snap
        self._last_snapshot = initial_snap
        self._rpc = rpc_stub  # type: ignore[assignment]
        self._scripted_objects = list(live_objects or [])
        self._route_override = route_override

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


class TestV0311Hardening(unittest.TestCase):
    def test_version_is_0_3_11(self) -> None:
        self.assertEqual(__version__, "0.3.12")

    def test_wait_dest_remaining_no_vacuous_match_on_tick0_none_then_walks(self) -> None:
        """Click just happened at tick 500 with dest_remaining=None; must NOT match at tick 0."""
        snap_holder = [_make_snap(tick=500, tile=(2572, 9894, 0), dest_remaining=None)]

        def _same_tick_menu() -> None:
            # Mid-tick SSE event still at tick 500 with dest_remaining=None must NOT match either
            snap_holder[0] = _make_snap(tick=500, tile=(2572, 9894, 0), dest_remaining=None)

        def _tick_501_walk_starts() -> None:
            snap_holder[0] = _make_snap(
                tick=501,
                tile=(2571, 9894, 0),
                destination=[2562, 9894, 0],
                dest_remaining=9,
            )

        def _tick_502_approaching() -> None:
            snap_holder[0] = _make_snap(
                tick=502,
                tile=(2566, 9894, 0),
                destination=[2562, 9894, 0],
                dest_remaining=4,
            )

        rpc = _ScriptedRpc(
            [
                ("menu", {"open": False}, _same_tick_menu),
                ("tick", {"tick": 501}, _tick_501_walk_starts),
                ("tick", {"tick": 502}, _tick_502_approaching),
            ]
        )
        backend = _ScriptedBackend(snap_holder[0], rpc)
        backend.snapshot = lambda compact=True: snap_holder[0]  # type: ignore[method-assign]

        res = backend.wait_until(["dest_remaining<=5", "combat", "stationary_ticks=2"], timeout_s=2.0)
        self.assertTrue(res["matched"])
        self.assertEqual(res["predicate"], "dest_remaining<=5")
        self.assertEqual(res["deltas"]["ticks"], 2)
        self.assertTrue(res["deltas"]["moved"])
        self.assertEqual(res["deltas"]["dest_remaining"], 4)

    def test_wait_dest_remaining_no_vacuous_match_on_tick0_stale_low_dest(self) -> None:
        """Stale dest_remaining=2 from previous hop at tick 600 must NOT match before new hop registers."""
        snap_holder = [
            _make_snap(tick=600, tile=(3222, 3220, 0), destination=[3222, 3222, 0], dest_remaining=2)
        ]

        def _tick_601_new_hop() -> None:
            snap_holder[0] = _make_snap(
                tick=601,
                tile=(3222, 3222, 0),
                destination=[3222, 3233, 0],
                dest_remaining=11,
            )

        def _tick_603_lead_reached() -> None:
            snap_holder[0] = _make_snap(
                tick=603,
                tile=(3222, 3228, 0),
                destination=[3222, 3233, 0],
                dest_remaining=5,
            )

        rpc = _ScriptedRpc(
            [
                ("tick", {"tick": 601}, _tick_601_new_hop),
                ("tick", {"tick": 603}, _tick_603_lead_reached),
            ]
        )
        backend = _ScriptedBackend(snap_holder[0], rpc)
        backend.snapshot = lambda compact=True: snap_holder[0]  # type: ignore[method-assign]

        res = backend.wait_until(["dest_remaining<=5"], timeout_s=2.0)
        self.assertTrue(res["matched"])
        self.assertEqual(res["predicate"], "dest_remaining<=5")
        self.assertEqual(res["deltas"]["ticks"], 3)
        self.assertTrue(res["deltas"]["moved"])
        self.assertEqual(res["deltas"]["dest_remaining"], 5)

    def test_wait_dest_remaining_none_wakes_cleanly_after_one_tick_if_dropped(self) -> None:
        """If click was dropped and dest_remaining stays None on tick+1, wake cleanly after 1 tick."""
        snap_holder = [_make_snap(tick=700, tile=(2572, 9894, 0), dest_remaining=None)]

        def _tick_701_still_idle() -> None:
            snap_holder[0] = _make_snap(tick=701, tile=(2572, 9894, 0), dest_remaining=None)

        rpc = _ScriptedRpc([("tick", {"tick": 701}, _tick_701_still_idle)])
        backend = _ScriptedBackend(snap_holder[0], rpc)
        backend.snapshot = lambda compact=True: snap_holder[0]  # type: ignore[method-assign]

        res = backend.wait_until(["dest_remaining<=5"], timeout_s=2.0)
        self.assertTrue(res["matched"])
        self.assertEqual(res["predicate"], "dest_remaining<=5")
        self.assertEqual(res["deltas"]["ticks"], 1)
        self.assertFalse(res["deltas"]["moved"])

    def test_collect_nearby_doors_filters_chests_and_classifies_blockers(self) -> None:
        objs = [
            {
                "id": 1991,
                "name": "Large door",
                "tile": [2568, 9894, 0],
                "actions": ["Open"],
                "open_closed": "Open",
                "canvas_point": [120, 180],
                "clickbox": [100, 150, 40, 60],
                "hull_points": [[110, 160], [130, 190]],
                "in_viewport": True,
            },
            {
                "id": 1992,
                "name": "Door",
                "tile": [2575, 9894, 0],
                "actions": ["Close"],
                "open_closed": "Close",
                "canvas_point": [340, 180],
                "clickbox": [330, 160, 20, 40],
                "hull_points": [[335, 170]],
                "in_viewport": True,
            },
            {
                "id": 1994,
                "name": "Closed chest",
                "tile": [2571, 9895, 0],
                "actions": ["Open"],
                "canvas_point": [240, 160],
                "clickbox": [230, 150, 20, 20],
            },
        ]
        nearby, blocking = _collect_nearby_doors(objs, 2572, 9894, 0, max_radius=12, dest=None)
        self.assertEqual([d["id"] for d in nearby], [1992, 1991])
        self.assertEqual([d["id"] for d in blocking], [1991])
        door = blocking[0]
        self.assertEqual(door["name"], "Large door")
        self.assertEqual(door["clickbox"], [100, 150, 40, 60])
        self.assertEqual(door["hull_points"], [[110, 160], [130, 190]])
        self.assertEqual(door["open_closed"], "Open")
        self.assertTrue(door["in_viewport"])

    def test_next_hop_surfaces_blocking_doors_on_no_route_obstacle_and_queue(self) -> None:
        large_door = {
            "id": 1991,
            "name": "Large door",
            "tile": [2568, 9894, 0],
            "actions": ["Open"],
            "open_closed": "Open",
            "canvas_point": [120, 180],
            "clickbox": [100, 150, 40, 60],
            "hull_points": [[110, 160], [130, 190]],
            "in_viewport": True,
        }
        snap = _make_snap(
            tick=800,
            tile=(2572, 9894, 0),
            dest_remaining=None,
            objects=[large_door],
            recent_chat=[{"tick": 799, "text": "The door is locked."}],
        )
        backend = _ScriptedBackend(snap, live_objects=[large_door])

        # 1. no_route (unknown/unroutable target) still surfaces nearby locked Large door + clickbox!
        res_no_route = backend.next_hop("nonexistent_dungeon_room")
        self.assertEqual(res_no_route["status"], "no_route")
        self.assertEqual(len(res_no_route["blocking_doors"]), 1)
        self.assertEqual(res_no_route["blocking_doors"][0]["id"], 1991)
        self.assertEqual(res_no_route["blocking_doors"][0]["clickbox"], [100, 150, 40, 60])
        self.assertTrue(res_no_route.get("locked_door_chat"))

        # 2. obstacle (door directly on path west to 2564,9894,0) includes clickbox + blocking_doors
        res_obs = backend.next_hop((2564, 9894, 0), hop_tiles=12)
        self.assertEqual(res_obs["status"], "obstacle")
        self.assertEqual(res_obs["obstacle"]["id"], 1991)
        self.assertEqual(res_obs["obstacle"]["clickbox"], [100, 150, 40, 60])
        self.assertEqual(res_obs["obstacle"]["open_closed"], "Open")
        self.assertEqual(len(res_obs["blocking_doors"]), 1)

        # 3. queue_next_hop heading east (door 5 tiles west, outside eastbound obstacle corridor,
        #    yet within distance<=6) still surfaces the closed Large door in blocking_doors/nearby_doors!
        farther_west_door = dict(large_door, tile=[2567, 9894, 0])
        backend._scripted_objects = [farther_west_door]
        res_q = backend.next_hop((2590, 9894, 0), hop_tiles=12)
        self.assertEqual(res_q["status"], "queue_next_hop")
        self.assertEqual(len(res_q["blocking_doors"]), 1)
        self.assertEqual(res_q["blocking_doors"][0]["id"], 1991)
        self.assertIn("route_method", res_q)

        # 4. keep_moving also carries blocking_doors & nearby_doors
        backend._current_snap = _make_snap(
            tick=801,
            tile=(2572, 9894, 0),
            destination=[2584, 9894, 0],
            dest_remaining=12,
            objects=[farther_west_door],
        )
        res_km = backend.next_hop((2590, 9894, 0), lead_tiles=5, hop_tiles=12)
        self.assertEqual(res_km["status"], "keep_moving")
        self.assertEqual(len(res_km["blocking_doors"]), 1)
        self.assertEqual(res_km["blocking_doors"][0]["id"], 1991)


if __name__ == "__main__":
    unittest.main()
