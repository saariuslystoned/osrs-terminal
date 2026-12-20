"""Charter v13.10 unit tests for osrs-terminal Python planners & snapshot schema.

Covers:
- Bug 1: safe_poh default False & RPC passthrough on WorldSnapshot
- Bug 3A: plan_poh_step tier ranking, min_pool_tier/min_jewellery_tier, legacy fixture compatibility,
          scroll_house_board / ambiguous_house_board / no_matching_host
- Bug 3B: plan_ui_modal_step strict metadata validation (never throws), unknown_world_metadata even
          with allow_unsafe_worlds=True, default allowlist (MEMBERS/F2P only), unsafe_world gating
- Bug 3C: normalize_dialogue & plan_dialogue_step has_hotkeys=False / key=None preservation,
          unique normalized exact match -> click_box, ambiguity / substring / missing-box -> need_choice
"""

from __future__ import annotations

import unittest

from osrs_terminal.dialogue import normalize_dialogue, plan_dialogue_step
from osrs_terminal.models import WorldSnapshot
from osrs_terminal.poh import plan_poh_step, plan_ui_modal_step
from osrs_terminal.rpc_client import rpc_snapshot_to_world


class TestCharterV1310SafePoh(unittest.TestCase):
    def test_world_snapshot_defaults_safe_poh_false_and_rpc_passthrough(self) -> None:
        default_snap = WorldSnapshot()
        self.assertFalse(default_snap.safe_poh)
        self.assertIs(default_snap.to_dict()["safe_poh"], False)

        # RPC payload omitting safe_poh or supplying truthy non-bool fails closed to False
        s_missing = rpc_snapshot_to_world({"logged_in": True, "tick": 10})
        self.assertIs(s_missing.safe_poh, False)
        s_str = rpc_snapshot_to_world({"logged_in": True, "tick": 11, "safe_poh": "true"})
        self.assertIs(s_str.safe_poh, False)
        s_int = rpc_snapshot_to_world({"logged_in": True, "tick": 12, "safe_poh": 1})
        self.assertIs(s_int.safe_poh, False)

        # Only genuine boolean True sets safe_poh=True
        s_true = rpc_snapshot_to_world({"logged_in": True, "tick": 13, "safe_poh": True})
        self.assertIs(s_true.safe_poh, True)
        self.assertIs(s_true.to_dict()["safe_poh"], True)


class TestCharterV1310PohPlanner(unittest.TestCase):
    def test_explicit_tier_ranking_and_deterministic_tiebreakers(self) -> None:
        state = {
            "mode": "house_board",
            "house_board": {
                "open": True,
                "visit_last_box": [350, 280, 90, 24],
                "scroll_offset": 0,
                "board_instance_id": "abc123def456",
                "hosts": [
                    {
                        "index": 0,
                        "host_name": "FancyPoolHost",
                        "gilded_altar": True,
                        "pool": True,
                        "pool_tier": 4,
                        "jewellery_box": True,
                        "jewellery_box_tier": 3,
                        "nexus": True,
                        "enter_box": [410, 110, 45, 20],
                        "enter_box_reason": "ok",
                        "needs_scroll": False,
                    },
                    {
                        "index": 2,
                        "host_name": "ZedOrnate",
                        "gilded_altar": True,
                        "pool": True,
                        "pool_tier": 5,
                        "jewellery_box": True,
                        "jewellery_box_tier": 3,
                        "nexus": True,
                        "enter_box": [410, 150, 45, 20],
                        "enter_box_reason": "ok",
                        "needs_scroll": False,
                    },
                    {
                        "index": 1,
                        "host_name": "AlphaOrnate",
                        "gilded_altar": True,
                        "pool": True,
                        "pool_tier": 5,
                        "jewellery_box": True,
                        "jewellery_box_tier": 3,
                        "nexus": True,
                        "enter_box": [410, 130, 45, 20],
                        "enter_box_reason": "ok",
                        "needs_scroll": False,
                    },
                ],
            },
        }
        # Ornate (5) beats Fancy (4), lower row index (1) beats higher index (2)
        res = plan_poh_step(state, prefer_visit_last=False)
        self.assertEqual(res["status"], "enter_host")
        self.assertEqual(res["host_name"], "AlphaOrnate")
        self.assertEqual(res["click_box"], [410, 130, 45, 20])

        # min_pool_tier bypasses visit_last shortcut and enforces threshold
        res_min = plan_poh_step(state, prefer_visit_last=True, min_pool_tier=5, min_jewellery_tier=3)
        self.assertEqual(res_min["status"], "enter_host")
        self.assertEqual(res_min["host_name"], "AlphaOrnate")

        # Impossible tier -> no_matching_host (must not fall back to visit_last)
        res_none = plan_poh_step(state, prefer_visit_last=True, min_pool_tier=6)
        self.assertEqual(res_none["status"], "no_matching_host")
        self.assertIsNone(res_none["click_box"])

    def test_scroll_and_ambiguous_house_board_statuses(self) -> None:
        scrolled_state = {
            "mode": "house_board",
            "house_board": {
                "open": True,
                "hosts": [
                    {
                        "index": 0,
                        "host_name": "ScrolledOrnate",
                        "gilded_altar": True,
                        "pool": True,
                        "pool_tier": 5,
                        "jewellery_box": True,
                        "jewellery_box_tier": 3,
                        "nexus": True,
                        "enter_box": None,
                        "enter_box_reason": "scrolled",
                        "needs_scroll": True,
                    }
                ],
            },
        }
        res_scroll = plan_poh_step(scrolled_state, prefer_visit_last=False, min_pool_tier=5)
        self.assertEqual(res_scroll["status"], "scroll_house_board")
        self.assertIsNone(res_scroll["click_box"])

        ambig_state = {
            "mode": "house_board",
            "house_board": {
                "open": True,
                "hosts": [
                    {
                        "index": 0,
                        "host_name": "AmbigHost",
                        "gilded_altar": True,
                        "pool": True,
                        "pool_tier": 5,
                        "jewellery_box": True,
                        "jewellery_box_tier": 3,
                        "nexus": True,
                        "enter_box": None,
                        "enter_box_reason": "ambiguous",
                        "needs_scroll": False,
                    }
                ],
            },
        }
        res_ambig = plan_poh_step(ambig_state, prefer_visit_last=False, min_pool_tier=5)
        self.assertEqual(res_ambig["status"], "ambiguous_house_board")
        self.assertIsNone(res_ambig["click_box"])

    def test_legacy_fixture_without_explicit_tiers_still_works(self) -> None:
        legacy = {
            "mode": "house_board",
            "house_board": {
                "open": True,
                "hosts": [
                    {"index": 0, "host_name": "NoPool", "gilded_altar": True, "pool": False, "jewellery_box": False, "nexus": True, "enter_box": [410, 110, 45, 20]},
                    {"index": 1, "host_name": "HasPool", "gilded_altar": True, "pool": True, "jewellery_box": True, "nexus": True, "enter_box": [410, 130, 45, 20]},
                ],
            },
        }
        res = plan_poh_step(legacy, prefer_visit_last=False, min_pool_tier=1)
        self.assertEqual(res["status"], "enter_host")
        self.assertEqual(res["host_name"], "HasPool")


class TestCharterV1310WorldSwitcherPlanner(unittest.TestCase):
    @staticmethod
    def _wrap_ws(worlds: list[dict], current_world: int = 301) -> dict:
        return {
            "in_cutscene": False,
            "quest_scroll": {"open": False},
            "welcome_screen": {"open": False},
            "world_switcher": {
                "open": True,
                "current_world": current_world,
                "worlds": worlds,
            },
        }

    def test_valid_safe_members_and_f2p_worlds_allowed(self) -> None:
        # Standard P2P W330
        ws_p2p = self._wrap_ws([{
            "world": 330, "members": True, "players": 1800, "activity": "House Party",
            "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [560, 240, 150, 16],
        }])
        r_p2p = plan_ui_modal_step(ws_p2p, target_world=330)
        self.assertEqual(r_p2p["status"], "select_world")
        self.assertEqual(r_p2p["click_box"], [560, 240, 150, 16])

        # Standard F2P W301 (world_types=[], members=False)
        ws_f2p = self._wrap_ws([{
            "world": 308, "members": False, "players": 650, "activity": "Trade - Free",
            "world_types": [], "metadata_source": "world_list", "box": [560, 220, 150, 16],
        }])
        r_f2p = plan_ui_modal_step(ws_f2p, target_world=308)
        self.assertEqual(r_f2p["status"], "select_world")
        self.assertIs(r_f2p["members"], False)

    def test_unsafe_worlds_blocked_by_default_and_allowed_when_opted_in(self) -> None:
        for wt_list in (
            ["MEMBERS", "PVP"],
            ["MEMBERS", "HIGH_RISK"],
            ["MEMBERS", "DEADMAN"],
            ["MEMBERS", "BOUNTY"],
            ["MEMBERS", "SKILL_TOTAL"],
            ["MEMBERS", "UNKNOWN_FUTURE_TYPE"],
        ):
            ws = self._wrap_ws([{
                "world": 325, "members": True, "players": 310, "activity": "Risky",
                "world_types": wt_list, "metadata_source": "world_list", "box": [560, 240, 150, 16],
            }])
            r_blocked = plan_ui_modal_step(ws, target_world=325)
            self.assertEqual(r_blocked["status"], "unsafe_world")
            self.assertEqual(r_blocked["world"], 325)
            self.assertEqual(r_blocked["world_types"], wt_list)
            self.assertIsNone(r_blocked["click_box"])

            r_opt_in = plan_ui_modal_step(ws, target_world=325, allow_unsafe_worlds=True)
            self.assertEqual(r_opt_in["status"], "select_world")
            self.assertEqual(r_opt_in["click_box"], [560, 240, 150, 16])

    def test_invalid_or_unknown_metadata_always_fails_closed_even_with_allow_unsafe_worlds(self) -> None:
        bad_rows = [
            # metadata_source != "world_list"
            {"world": 330, "members": True, "players": 1000, "world_types": ["MEMBERS"], "metadata_source": "unknown", "box": [560, 240, 150, 16]},
            {"world": 330, "members": True, "players": 1000, "world_types": ["MEMBERS"], "box": [560, 240, 150, 16]},
            # members not bool
            {"world": 330, "members": None, "players": 1000, "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            {"world": 330, "members": 1, "players": 1000, "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            # players None / negative / bool / str
            {"world": 330, "members": True, "players": None, "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            {"world": 330, "members": True, "players": -1, "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            {"world": 330, "members": True, "players": True, "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            {"world": 330, "members": True, "players": "1000", "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            # world_types not list of strings
            {"world": 330, "members": True, "players": 1000, "world_types": "MEMBERS", "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            {"world": 330, "members": True, "players": 1000, "world_types": [123], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            # members inconsistent with ("MEMBERS" in world_types)
            {"world": 330, "members": True, "players": 1000, "world_types": [], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
            {"world": 330, "members": False, "players": 1000, "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [560, 240, 150, 16]},
        ]
        for row in bad_rows:
            ws = self._wrap_ws([row])
            for allow_unsafe in (False, True):
                res = plan_ui_modal_step(ws, target_world=330, allow_unsafe_worlds=allow_unsafe)
                self.assertEqual(res["status"], "unknown_world_metadata", f"Failed for row={row}, allow_unsafe={allow_unsafe}")
                self.assertEqual(res["world"], 330)
                self.assertIsNone(res["click_box"])

        # Malformed world field ("abc" or bool True) must NEVER throw
        ws_malformed = self._wrap_ws([
            {"world": "abc", "members": True, "players": 10, "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [1, 2, 3, 4]},
            {"world": True, "members": True, "players": 10, "world_types": ["MEMBERS"], "metadata_source": "world_list", "box": [1, 2, 3, 4]},
        ])
        self.assertEqual(plan_ui_modal_step(ws_malformed, target_world=1)["status"], "scroll_world_switcher")


class TestCharterV1310DialogueGroup193(unittest.TestCase):
    def test_normalize_preserves_has_hotkeys_false_and_null_keys(self) -> None:
        raw = {
            "open": True,
            "kind": "options",
            "widget_group": 193,
            "has_hotkeys": False,
            "text": "Switch to World 330?",
            "option_items": [
                {"key": None, "index": 1, "text": "Switch world", "box": [100, 420, 120, 24]},
                {"key": None, "index": 2, "text": "Cancel", "box": [260, 420, 100, 24]},
            ],
        }
        norm = normalize_dialogue(raw)
        self.assertIs(norm["has_hotkeys"], False)
        self.assertIsNone(norm["option_items"][0]["key"])
        self.assertIsNone(norm["option_items"][1]["key"])

        # Even if has_hotkeys is omitted, explicit key=None sets has_hotkeys=False and never synthesizes "1"
        raw_inferred = {
            "open": True,
            "kind": "options",
            "widget_group": 193,
            "option_items": [{"key": None, "index": 1, "text": "Switch world", "box": [100, 420, 120, 24]}],
        }
        norm_inf = normalize_dialogue(raw_inferred)
        self.assertIs(norm_inf["has_hotkeys"], False)
        self.assertIsNone(norm_inf["option_items"][0]["key"])

    def test_plan_dialogue_step_hotkeyless_requires_unique_exact_match_and_valid_box(self) -> None:
        dlg = {
            "open": True,
            "kind": "options",
            "widget_group": 193,
            "has_hotkeys": False,
            "text": "Switch to World 330?",
            "option_items": [
                {"key": None, "index": 1, "text": "Switch world", "box": [100, 420, 120, 24]},
                {"key": None, "index": 2, "text": "Cancel", "box": [260, 420, 100, 24]},
            ],
        }
        # Exact normalized match -> click_box, key=None
        res = plan_dialogue_step(dlg, choices=["  switch WORLD  "])
        self.assertEqual(res["status"], "choose")
        self.assertEqual(res["action"], "click_box")
        self.assertIsNone(res["key"])
        self.assertEqual(res["matched_option"], "Switch world")
        self.assertEqual(res["click_box"], [100, 420, 120, 24])

        # Substring match rejected -> need_choice
        self.assertEqual(plan_dialogue_step(dlg, choices=["switch"])["status"], "need_choice")
        # Numeric hotkey "1" rejected -> need_choice
        self.assertEqual(plan_dialogue_step(dlg, choices=["1"])["status"], "need_choice")

        # Ambiguous (>= 2 exact matches) -> need_choice
        dlg_ambig = {
            "open": True,
            "kind": "options",
            "widget_group": 193,
            "has_hotkeys": False,
            "option_items": [
                {"key": None, "index": 1, "text": "Switch world", "box": [100, 420, 120, 24]},
                {"key": None, "index": 2, "text": "switch world", "box": [260, 420, 120, 24]},
            ],
        }
        self.assertEqual(plan_dialogue_step(dlg_ambig, choices=["Switch world"])["status"], "need_choice")

        # Missing or empty box -> need_choice
        dlg_nobox = {
            "open": True,
            "kind": "options",
            "widget_group": 193,
            "has_hotkeys": False,
            "option_items": [
                {"key": None, "index": 1, "text": "Switch world", "box": None},
            ],
        }
        self.assertEqual(plan_dialogue_step(dlg_nobox, choices=["Switch world"])["status"], "need_choice")

        dlg_empty_box = {
            "open": True,
            "kind": "options",
            "widget_group": 193,
            "has_hotkeys": False,
            "option_items": [
                {"key": None, "index": 1, "text": "Switch world", "box": [100, 420, 0, 24]},
            ],
        }
        self.assertEqual(plan_dialogue_step(dlg_empty_box, choices=["Switch world"])["status"], "need_choice")

        # Unpopulated Group 193 fallback (kind="options", option_items=[]) -> need_choice, NEVER press_space
        dlg_empty_opts = {
            "open": True,
            "kind": "options",
            "widget_group": 193,
            "has_hotkeys": False,
            "continue_box": None,
            "option_items": [],
        }
        r_empty = plan_dialogue_step(dlg_empty_opts, choices=["Switch world"])
        self.assertEqual(r_empty["status"], "need_choice")
        self.assertNotEqual(r_empty["action"], "press_space")


if __name__ == "__main__":
    unittest.main()
