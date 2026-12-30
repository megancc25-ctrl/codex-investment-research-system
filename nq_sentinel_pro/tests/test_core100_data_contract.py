import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core100_data_contract import build_input_manifest


class Core100DataContractTests(unittest.TestCase):
    def setUp(self):
        today = date.today()
        days = []
        d = today - timedelta(days=700)
        while d <= today:
            if d.weekday() < 5:
                days.append(d.isoformat())
            d += timedelta(days=1)
        self.sessions = days[-400:]
        newline = chr(10)
        self.csv_bytes = ("date,symbol,close" + newline + "".join(
            f"{day},NDX,{10000+i/10:.4f}" + newline for i, day in enumerate(self.sessions)
        )).encode()
        self.calendar_bytes = (newline.join(self.sessions) + newline).encode()
        self.secondary = {
            "provider": "IndependentVendor",
            "observed": self.sessions[-1],
            "basis": "official_final_close",
            "value": f"{10000+399/10:.4f}",
            "source_ref": "https://example.test/ndx-close",
            "terms_ref": "https://example.test/terms",
            "usage_rights_confirmed": True,
        }
        self.license = {
            "schema_version": "core100-ndx-input-v1",
            "provider": "Nasdaq",
            "product_code": "NDAQ/GITH",
            "symbol": "NDX",
            "vendor_ticker": "PENDING_NASDAQ_CONFIRMATION",
            "official_close_field": "PENDING_NASDAQ_CONFIRMATION",
            "official_final_close_confirmed": True,
            "service_order_ref": "TEST-SERVICE-ORDER",
            "confirmation_ref": "TEST-WRITTEN-CONFIRMATION",
            "confirmed_by": "Nasdaq",
            "effective_from": "2026-01-01",
            "effective_to": None,
            "history_start": self.sessions[0],
            "history_end": self.sessions[-1],
            "confirmation_date": "2026-12-30",
            "rights": {
                "internal_research": True,
                "local_storage": True,
                "derived_metrics": True,
                "asset_allocation_research": True,
                "internal_module_sharing": True,
                "cloud_processing": False,
                "cloud_sharing": False,
            },
        }

    def test_local_400_session_manifest_has_hashes_not_prices(self):
        result = build_input_manifest(
            self.csv_bytes, self.calendar_bytes, self.license, self.sessions[-1],
            "independent XNYS session calendar", self.secondary
        )
        self.assertEqual(result["row_count"], 400)
        self.assertEqual(result["symbol"], "NDX")
        self.assertEqual(result["environment"], "local")
        self.assertEqual(len(result["csv_sha256"]), 64)
        self.assertEqual(len(result["calendar_sha256"]), 64)
        self.assertTrue(result["secondary_close_check"]["matched_to_0_01"])
        self.assertFalse(result["raw_data_embedded"])
        self.assertNotIn("10000", str(result))

    def test_cloud_use_requires_explicit_rights(self):
        with self.assertRaisesRegex(ValueError, "Cloud use is not explicitly licensed"):
            build_input_manifest(
                self.csv_bytes, self.calendar_bytes, self.license, self.sessions[-1],
                "independent XNYS session calendar", self.secondary, "cloud"
            )

    def test_missing_authorization_is_fail_closed(self):
        license_copy = dict(self.license)
        license_copy["official_final_close_confirmed"] = False
        with self.assertRaisesRegex(ValueError, "official final-close semantics"):
            build_input_manifest(
                self.csv_bytes, self.calendar_bytes, license_copy, self.sessions[-1],
                "independent XNYS session calendar", self.secondary
            )

    def test_secondary_close_mismatch_is_rejected(self):
        secondary = dict(self.secondary, value="1.00")
        with self.assertRaisesRegex(ValueError, "does not match to 0.01"):
            build_input_manifest(
                self.csv_bytes, self.calendar_bytes, self.license, self.sessions[-1],
                "independent XNYS session calendar", secondary
            )

    def test_bad_symbol_or_incomplete_history_rejected(self):
        bad = self.csv_bytes.replace(b",NDX,", b",QQQ,", 1)
        with self.assertRaises(ValueError):
            build_input_manifest(
                bad, self.calendar_bytes, self.license, self.sessions[-1],
                "independent XNYS session calendar", self.secondary
            )
        with self.assertRaisesRegex(ValueError, ">=400"):
            build_input_manifest(
                self.csv_bytes, (chr(10).join(self.sessions[:-1])).encode(),
                self.license, self.sessions[-1], "independent XNYS session calendar", self.secondary
            )


if __name__ == "__main__":
    unittest.main()
