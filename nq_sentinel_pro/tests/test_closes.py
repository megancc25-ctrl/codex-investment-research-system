import unittest
from closes import quote, public_checks


class CloseTests(unittest.TestCase):
    def test_prior_and_day(self):
        for rows in [[("2026-12-16", 1)], [("2026-12-16", 1), ("2026-12-17", 0)], [("2026-12-16", 1), ("2026-12-17", float("nan"))],
                     [("2026-12-16", 1), ("2026-12-17", 2), ("2026-12-17", 3)]]:
            with self.assertRaises((ValueError, KeyError)):
                quote(rows, "first", "2026-12-16", "2026-12-17")

    def test_projection(self):
        r = quote([("2026-12-16", 123.45), ("2026-12-17", 234.56)], "first", "2026-12-16", "2026-12-17")
        for other, expected in [(dict(r, provider="second"), True), (r, False),
                                (dict(r, provider="second", previous=3), False),
                                ({"error": "Timeout"}, False)]:
            out = public_checks({"NDX": {"first": r, "second": other}}, "2026-12-17")
            self.assertEqual(out["NDX"]["matched"], expected)
            self.assertNotIn("123.45", str(out))
            self.assertNotIn("234.56", str(out))
