import sys
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core100_recheck import _dvol_series, _regime_stats, calculate


class Core100SchemeBTests(unittest.TestCase):
    def test_positive_returns_are_zeroed(self):
        closes = [Decimal("100")]
        for _ in range(19):
            closes.append(closes[-1] * Decimal("1.01"))
        closes.append(closes[-1] * Decimal("0.99"))
        vols = _dvol_series(closes)
        expected = (Decimal(504) * (Decimal("0.99").ln() ** 2 / Decimal(20))).sqrt() * Decimal(100)
        self.assertEqual(len(vols), 1)
        self.assertAlmostEqual(float(vols[0]), float(expected), places=12)

    def test_q80_is_201st_ascending_observation(self):
        q80, status, valid, count = _regime_stats([Decimal(i) for i in range(1, 253)])
        self.assertEqual(q80, Decimal(201))
        self.assertEqual(status, "VALID_252")
        self.assertTrue(valid)
        self.assertEqual(count, 252)

    def test_missing_q80_is_degraded_and_blocks_buys(self):
        q80, status, valid, count = _regime_stats([Decimal(i) for i in range(1, 252)])
        self.assertEqual(q80, Decimal("25"))
        self.assertEqual(status, "DEGRADED_FALLBACK_25_BLOCK_BUYS")
        self.assertFalse(valid)
        self.assertEqual(count, 251)

    def test_zero_is_a_valid_historical_observation_for_q80(self):
        q80, status, valid, count = _regime_stats([Decimal(0)] + [Decimal(i) for i in range(1, 252)])
        self.assertTrue(valid)
        self.assertEqual(count, 252)
        self.assertEqual(q80, Decimal(201))

    def test_400_close_calculation_is_same_window_and_version(self):
        today = date.today()
        days = []
        d = today - timedelta(days=700)
        while d <= today:
            if d.weekday() < 5:
                days.append(d.isoformat())
            d += timedelta(days=1)
        days = days[-400:]
        self.assertEqual(days[-1], today.isoformat())
        closes = [Decimal("10000")]
        for i in range(399):
            closes.append(closes[-1] * (Decimal("1.001") if i % 2 == 0 else Decimal("0.999")))
        rows = [[day, "NDX", str(close)] for day, close in zip(days, closes)]
        result = calculate(rows, days, days[-1])
        self.assertEqual(result["n_bars"], 400)
        self.assertEqual(result["dvol_formula_version"], "v72_plan_b_sqrt2")
        self.assertEqual(result["q80_sample_count"], 252)
        self.assertEqual(result["q80_order_statistic_1based"], 201)
        self.assertEqual(result["q80_status"], "VALID_252")
        self.assertEqual(result["dvol20_date"], days[-1])
        self.assertEqual(result["dvol_prev5_date"], days[-6])
        self.assertEqual(result["q80_window_start"], days[-252])
        self.assertEqual(result["q80_window_end"], days[-1])
        self.assertEqual(result["buy_gate"], "ALLOW_RESEARCH_CALC_ONLY")
        self.assertEqual(result["dvol20"], result["dvol20_exact"] and float(result["dvol20_exact"]))
        self.assertEqual(result["dvol_prev5"], result["dvol_prev5_exact"] and float(result["dvol_prev5_exact"]))
        self.assertIsInstance(result["k"], float)
        self.assertEqual(result["sell_signal_evaluation"], "NOT_PERFORMED_BY_OFFLINE_CALCULATOR")

    def test_duplicate_or_bad_calendar_rejected(self):
        today = date.today()
        days = []
        d = today - timedelta(days=700)
        while d <= today:
            if d.weekday() < 5:
                days.append(d.isoformat())
            d += timedelta(days=1)
        days = days[-400:]
        closes = [Decimal("10000")]
        for i in range(399):
            closes.append(closes[-1] * (Decimal("1.001") if i % 2 == 0 else Decimal("0.999")))
        rows = [[day, "NDX", str(close)] for day, close in zip(days, closes)]
        with self.assertRaises(ValueError):
            calculate(rows, days[:-1] + [days[-2]], days[-1])


if __name__ == "__main__":
    unittest.main()
