from __future__ import annotations

import unittest

from osrs_terminal import (
    LiveBackend,
    PORTAL_NEXUS_DESTINATIONS,
    plan_teleport_route,
    portal_nexus_next,
    resolve_portal_nexus_destination,
)


class TestPortalNexusPlanner(unittest.TestCase):
    def test_registry_and_name_alias_matching(self) -> None:
        self.assertGreaterEqual(len(PORTAL_NEXUS_DESTINATIONS), 30)
        key, tile, distance = resolve_portal_nexus_destination("Kharyrll / Canifis")
        self.assertEqual(key, "kharyrll")
        self.assertEqual(tile, (3495, 3477, 0))
        self.assertEqual(distance, 0.0)

    def test_closest_landing_tile_matching(self) -> None:
        key, tile, distance = resolve_portal_nexus_destination([3431, 3460, 0])
        self.assertEqual(key, "salve_graveyard")
        self.assertEqual(tile, (3430, 3460, 0))
        self.assertEqual(distance, 1.0)

    def test_live_ui_hotkey_and_row_box(self) -> None:
        result = portal_nexus_next(
            "Arceuus Library",
            poh_state={
                "mode": "portal_nexus",
                "portal_nexus": {
                    "open": True,
                    "rows": [{"text": "q: Arceuus Library", "box": [10, 20, 100, 18]}],
                },
            },
        )
        self.assertEqual(result["status"], "select_destination")
        self.assertEqual(result["hotkey"], "q")
        self.assertEqual(result["row_box"], [10, 20, 100, 18])

    def test_in_poh_open_nexus(self) -> None:
        result = portal_nexus_next(
            "Barrows",
            snapshot={"player": {"x": 7000, "y": 5000, "plane": 0}},
            entities={"objects": [{"id": 1234, "name": "Portal Nexus", "tile": [7005, 5005, 0], "click_box": [1, 2, 3, 4]}]},
        )
        self.assertEqual(result["status"], "open_nexus")
        self.assertEqual(result["object_id"], 1234)
        self.assertEqual(result["verb"], "Teleport Menu")
        self.assertEqual(result["tile"], [7005, 5005, 0])

    def test_outside_poh_enter(self) -> None:
        result = portal_nexus_next("Waterbirth", snapshot={"player": {"x": 3222, "y": 3218, "plane": 0}})
        self.assertEqual(result["status"], "enter_poh")
        self.assertIn("Portal Nexus", result["recommended_steps"])

    def test_teleport_next_uses_portal_nexus_with_house_tab(self) -> None:
        result = plan_teleport_route(
            {"player": {"x": 3200, "y": 3200, "plane": 0, "run_energy": 80}},
            {"inventory": [{"id": 8013, "name": "Teleport to house", "qty": 1}]},
            {"equipment": []},
            {"spellbook": "standard", "magic_level": 1, "spells": []},
            dest="Salve Graveyard",
        )
        self.assertEqual(result["status"], "teleport")
        self.assertEqual(result["next_action"]["mode"], "poh_portal_nexus")
        self.assertEqual(result["next_action"]["portal_nexus_destination"], "Salve Graveyard")

    def test_backend_mock_remains_read_only(self) -> None:
        backend = LiveBackend(mode="mock", wikisync=False)
        result = backend.portal_nexus_next("Varrock")
        self.assertEqual(result["status"], "enter_poh")
        backend.close()


if __name__ == "__main__":
    unittest.main()
