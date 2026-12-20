"""Deterministic offline unit tests for osrs_terminal.alpha_scout (stdlib only)."""

from __future__ import annotations

import unittest

from osrs_terminal import run_alpha_scan
from osrs_terminal.alpha_scout import (
    fetch_wiki_market,
    ge_tax,
    scan_decanting,
    scan_flips,
    scan_high_alch,
    scan_processing_and_clues,
    scan_set_packing,
)


class TestAlphaScout(unittest.TestCase):
    def setUp(self) -> None:
        self.market = fetch_wiki_market(offline=True)

    def test_ge_tax_exact_rules(self) -> None:
        # < 50 GP exempt
        self.assertEqual(ge_tax(0), 0)
        self.assertEqual(ge_tax(49), 0)
        # 50 GP -> 2% = 1 GP
        self.assertEqual(ge_tax(50), 1)
        self.assertEqual(ge_tax(100), 2)
        self.assertEqual(ge_tax(1_000_000), 20_000)
        # Cap at 5M GP (250M * 2% = 5M, 500M still capped at 5M)
        self.assertEqual(ge_tax(250_000_000), 5_000_000)
        self.assertEqual(ge_tax(500_000_000), 5_000_000)
        # Old school bond exempt
        self.assertEqual(ge_tax(14_000_000, item_id=13190), 0)

    def test_scan_flips_net_of_tax_and_budget(self) -> None:
        flips = scan_flips(self.market, budget_gp=15_000_000, min_vol_1h=200, max_results=10)
        self.assertGreaterEqual(len(flips), 3)
        required_keys = {
            "name",
            "profit_per_unit_gp",
            "roi_pct",
            "est_gp_per_hr",
            "capital_needed_gp",
            "volume_1h",
            "buy_limit_4h",
            "liquidity_ok",
            "notes",
        }
        for row in flips:
            self.assertTrue(required_keys.issubset(row.keys()))
            self.assertGreater(row["profit_per_unit_gp"], 0)
            self.assertLessEqual(row["capital_needed_gp"], 15_000_000)
            expected_tax = ge_tax(row["sell_price"], item_id=row["item_id"])
            self.assertEqual(row["ge_tax"], expected_tax)
            self.assertEqual(row["profit_per_unit_gp"], row["sell_price"] - row["buy_price"] - expected_tax)

    def test_scan_high_alch(self) -> None:
        alchs = scan_high_alch(self.market, min_vol_1h=100, max_results=10)
        self.assertGreaterEqual(len(alchs), 3)
        names = [a["name"] for a in alchs]
        self.assertIn("Rune platebody", names)
        top = next(a for a in alchs if a["name"] == "Rune platebody")
        self.assertEqual(top["profit_per_unit_gp"], 39000 - (38100 + 114))
        self.assertEqual(top["est_gp_per_hr"], top["profit_per_unit_gp"] * 1200)

    def test_scan_decanting_math(self) -> None:
        decants = scan_decanting(self.market, min_vol_1h=50, max_results=10)
        self.assertGreaterEqual(len(decants), 3)
        stam3 = next(d for d in decants if d["name"] == "Stamina potion(3) -> (4)")
        # 4/3 * 5100 = 6800; sell 7680 - tax(7680)=153 = 7527; profit = 727
        expected_tax = ge_tax(7680, item_id=12625)
        expected_profit = int(round(7680 - expected_tax - (4.0 / 3.0) * 5100))
        self.assertEqual(stam3["profit_per_unit_gp"], expected_profit)
        self.assertGreater(stam3["est_gp_per_hr"], 0)
        self.assertTrue(stam3["liquidity_ok"])

    def test_scan_set_packing_both_directions(self) -> None:
        sets = scan_set_packing(self.market, min_vol_1h=20, max_results=10)
        directions = {s["direction"] for s in sets}
        self.assertIn("pack", directions)
        self.assertIn("unpack", directions)

        dharok_pack = next(s for s in sets if s["name"] == "Dharok's armour set [PACK]")
        # Parts buy: 520k + 1120k + 1050k + 810k = 3,500,000; set sell 3,780,000 - 2% (75,600) = 3,704,400 -> +204,400
        self.assertEqual(dharok_pack["profit_per_unit_gp"], 3_780_000 - ge_tax(3_780_000) - 3_500_000)

        cannon_unpack = next(s for s in sets if s["name"] == "Dwarf cannon set [UNPACK]")
        parts_net = sum(p - ge_tax(p) for p in (206_000, 204_000, 211_000, 208_000))
        self.assertEqual(cannon_unpack["profit_per_unit_gp"], parts_net - 740_000)

    def test_scan_processing_and_clues_ev(self) -> None:
        pc = scan_processing_and_clues(self.market)
        self.assertIn("processing", pc)
        self.assertIn("clues", pc)
        self.assertIn("server-side RNG", pc["rng_disclaimer"])
        self.assertGreaterEqual(len(pc["processing"]), 4)
        self.assertGreaterEqual(len(pc["clues"]), 5)

        med = next(c for c in pc["clues"] if c["tier"] == "medium")
        self.assertGreater(med["casket_ev_gp"], 150_000)
        self.assertGreater(med["profit_per_unit_gp"], 0)
        self.assertGreater(med["est_gp_per_hr"], 0)
        self.assertIn("server-side", med["notes"])

    def test_run_alpha_scan_schema_and_category_filter(self) -> None:
        rep = run_alpha_scan(budget_gp=15_000_000, category="all", offline=True, limit=5)
        self.assertEqual(rep["schema"], "osrs-terminal.alpha.v1")
        self.assertTrue(rep["offline"])
        self.assertEqual(rep["budget_gp"], 15_000_000)
        for key in ("flips", "high_alch", "decanting", "sets", "processing_and_clues", "top_summary"):
            self.assertIn(key, rep)
        self.assertLessEqual(len(rep["flips"]), 5)
        self.assertGreaterEqual(len(rep["top_summary"]), 3)

        only_dec = run_alpha_scan(category="decanting", offline=True, limit=3)
        self.assertGreaterEqual(len(only_dec["decanting"]), 1)
        self.assertEqual(only_dec["flips"], [])
        self.assertEqual(only_dec["sets"], [])

        with self.assertRaises(ValueError):
            run_alpha_scan(category="invalid_cat", offline=True)


if __name__ == "__main__":
    unittest.main()
