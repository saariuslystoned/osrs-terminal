"""Unit tests for strictly read-only Achievement Diary decoder and CLI (`osrs-term diaries`)."""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock

from osrs_terminal.backend import LiveBackend
from osrs_terminal.cli import main as cli_main
from osrs_terminal.diaries import (
    TIER_ORDER,
    collect_diary_var_ids,
    evaluate_diaries,
    format_diaries,
    load_diary_catalog,
    normalize_diary_region,
    normalize_diary_tier,
)
from osrs_terminal.rpc_client import MAX_VARS_PER_QUERY


class TestDiariesCatalogAndDecoder(unittest.TestCase):
    def test_catalog_completeness_and_single_rpc_budget(self) -> None:
        cat = load_diary_catalog()
        self.assertEqual(len(cat), 12)
        total_tiers = 0
        total_tasks = 0
        for region_key, region_data in cat.items():
            self.assertIn("name", region_data)
            tiers = region_data["tiers"]
            self.assertEqual(tuple(tiers.keys()), TIER_ORDER, f"Bad tiers for {region_key}")
            for tier_key in TIER_ORDER:
                td = tiers[tier_key]
                total_tiers += 1
                self.assertIsInstance(td["complete_varbit"], int)
                self.assertIsInstance(td["reward_varbit"], int)
                self.assertGreater(len(td["tasks"]), 0)
                total_tasks += len(td["tasks"])
        self.assertEqual(total_tiers, 48)
        self.assertEqual(total_tasks, 492)

        varbits, varps = collect_diary_var_ids()
        self.assertLessEqual(
            len(varbits) + len(varps),
            MAX_VARS_PER_QUERY,
            "All 12 regions x 4 tiers must fit in a single /v1/vars RPC call",
        )

    def test_region_and_tier_aliases(self) -> None:
        self.assertEqual(normalize_diary_region("lumb"), "lumbridge")
        self.assertEqual(normalize_diary_region("Lumbridge & Draynor"), "lumbridge")
        self.assertEqual(normalize_diary_region("Ardy"), "ardougne")
        self.assertEqual(normalize_diary_region("wildy"), "wilderness")
        self.assertEqual(normalize_diary_region("Kebos"), "kourend")
        self.assertEqual(normalize_diary_tier("med"), "medium")
        self.assertEqual(normalize_diary_tier("ELITE"), "elite")
        with self.assertRaises(ValueError):
            normalize_diary_region("atlantis")
        with self.assertRaises(ValueError):
            normalize_diary_tier("grandmaster")

    def test_live_fixture_lumbridge_medium_decoding(self) -> None:
        # Live varp 1194 = 29310974: Lumbridge Easy 12/12 + Lumbridge Medium 9/12
        varbits = {4495: 1, 4535: 1, 4496: 0, 4536: 0}
        varps = {1194: 29310974, 1195: 0}
        res = evaluate_diaries(varbits, varps, region="lumbridge", include_done_tasks=True)
        lumb = res["diaries"]["lumbridge"]["tiers"]
        self.assertEqual(lumb["easy"]["status"], "claimed")
        self.assertEqual(lumb["easy"]["tasks_done"], 12)
        self.assertEqual(lumb["easy"]["tasks_total"], 12)

        med = lumb["medium"]
        self.assertEqual(med["status"], "in_progress")
        self.assertFalse(med["complete"])
        self.assertEqual(med["tasks_done"], 9)
        self.assertEqual(med["tasks_total"], 12)
        self.assertEqual(
            med["remaining_tasks"],
            ["Grapple River Lum", "Ava's Accumulator", "Slayer Task from Chaeldar"],
        )
        self.assertEqual(len(med["done_tasks"]), 9)

    def test_karamja_legacy_complete_varbit_and_count_thresholds(self) -> None:
        # ATJUN_EASY_DONE=3578: 1 = in_progress, 2 = complete; ATJUN_EASY_BANANA=3566 needs >= 5
        res_in_prog = evaluate_diaries(
            {3578: 1, 3577: 0, 3566: 4, 3567: 1},
            {},
            region="karamja",
            tier="easy",
        )
        easy_prog = res_in_prog["diaries"]["karamja"]["tiers"]["easy"]
        self.assertEqual(easy_prog["status"], "in_progress")
        self.assertFalse(easy_prog["complete"])
        self.assertEqual(easy_prog["tasks_done"], 1)  # banana=4 is NOT done yet (<5)

        res_claimable = evaluate_diaries(
            {3578: 2, 3577: 0},
            {},
            region="karamja",
            tier="easy",
        )
        easy_claim = res_claimable["diaries"]["karamja"]["tiers"]["easy"]
        self.assertEqual(easy_claim["status"], "claim_reward")
        self.assertTrue(easy_claim["complete"])
        self.assertFalse(easy_claim["reward_claimed"])
        self.assertEqual(res_claimable["summary"]["claim_reward_tiers"], ["karamja:easy"])

    def test_backend_diaries_state_with_open_scroll(self) -> None:
        backend = LiveBackend(mode="mock")
        backend.vars_state = MagicMock(
            return_value={
                "source": "rpc",
                "ts_ms": 1700000000000,
                "tick": 12345,
                "logged_in": True,
                "varbits": {"4495": 1, "4535": 1, "4496": 0, "4536": 0},
                "varps": {"1194": 29310974, "1195": 0},
            }
        )
        backend.quests_state = MagicMock(
            return_value={
                "quest_journal_open": True,
                "quest_journal_title": "Lumbridge & Draynor Diary",
                "quest_scroll_lines": ["Medium tasks:", "Grapple across the River Lum"],
            }
        )
        res = backend.diaries_state(region="lumbridge", tier="medium")
        self.assertEqual(res["schema"], "osrs-terminal.diaries.v1")
        self.assertEqual(res["tick"], 12345)
        self.assertTrue(res["scroll"]["open"])
        self.assertEqual(res["scroll"]["title"], "Lumbridge & Draynor Diary")
        self.assertEqual(len(res["scroll"]["lines"]), 2)
        self.assertEqual(res["diaries"]["lumbridge"]["tiers"]["medium"]["tasks_done"], 9)

        rendered = format_diaries(res)
        self.assertIn("Lumbridge & Draynor", rendered)
        self.assertIn("Grapple River Lum", rendered)
        self.assertIn("Open Scroll: Lumbridge & Draynor Diary", rendered)

    def test_cli_diaries_mock_and_invalid_region(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["diaries", "--mode", "mock", "--region", "lumbridge", "--tier", "medium", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["schema"], "osrs-terminal.diaries.v1")
        self.assertEqual(payload["filter"], {"region": "lumbridge", "tier": "medium"})
        self.assertEqual(payload["diaries"]["lumbridge"]["tiers"]["medium"]["tasks_total"], 12)

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli_main(["diaries", "varrock", "--mode", "mock", "--no-scroll", "--json"])
        self.assertEqual(rc2, 0)
        payload2 = json.loads(buf2.getvalue())
        self.assertNotIn("scroll", payload2)
        self.assertIn("varrock", payload2["diaries"])

        rc_bad = cli_main(["diaries", "--mode", "mock", "--region", "not_a_region"])
        self.assertEqual(rc_bad, 2)


if __name__ == "__main__":
    unittest.main()
