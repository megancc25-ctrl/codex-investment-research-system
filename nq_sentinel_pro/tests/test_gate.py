import json
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

import quality as q
import schedule_guard as guard

DAY = "2026-12-15"
START = datetime(2026, 12, 15, 22, 13, tzinfo=timezone.utc)


class Gate(unittest.TestCase):
    def setUp(self):
        self.row = dict(value=10, previous=9, observed=DAY, previous_date="2026-12-14",
                        provider="a", terms="test", basis="final_close", quality="verified",
                        license="test", received_utc=["test"], source=["test"])
        records = {k: dict(self.row, second=dict(self.row, provider="b")) for k in q.NQ}
        for k in q.RATES:
            records[k].update(quality="checked_source_date", license="US_government_fact",
                              unit="percent", source=["https://home.treasury.gov/test"])
        self.s = dict(market_date=DAY, schema_version=q.SCHEMA, revision=q.REVISION, records=records,
                      verified=True, data_quality="SHARED_DATA_PASS", production=False,
                      trading=False, commit="abc", run_id="1")
        grants = patch.dict(q.GRANTS, {(k, p): "test" for k in q.NQ for p in "ab"})
        grants.start()
        self.addCleanup(grants.stop)
        self.sign()

    def sign(self):
        self.s["coverage"] = {"NQ": q.coverage(self.s["records"], DAY),
                              "core": q.coverage(self.s["records"], DAY, q.CORE)}
        self.s["snapshot_id"] = q.identity(self.s)

    def test_serialized_primary_backup_and_duplicate(self):
        workflow = Path("../.github/workflows/nq-sentinel-daily.yml").read_text()
        self.assertIn("group: nq-sentinel-daily\n  cancel-in-progress: false", workflow)
        item = dict(expired=False, created_at=DAY, workflow_run=dict(head_branch="main", head_sha="abc", id=1))
        items = []
        def api(path):
            if path.startswith("runs/"):
                return json.dumps(dict(path=".github/workflows/" + guard.workflow))
            return json.dumps(dict(artifacts=items))
        with patch.object(guard, "api", api), patch.object(guard, "download", return_value=self.s):
            for source in ("schedule", "backup", "schedule"):
                t = START + timedelta(minutes=18 if source == "backup" else 0)
                if not guard.delivered(guard.target(t, t, source, DAY, "13 22 * * 2")):
                    items.append(item)
            self.assertEqual(len(items), 1)
            self.s["verified"] = False
            self.sign()
            self.assertFalse(guard.delivered(DAY))

    def test_revision_and_history(self):
        self.assertTrue(q.accepted(self.s, DAY))
        for key, value in (("revision", 0), ("schema_version", "pios-public-research-1"),
                           ("data_quality", "PARTIAL_RESEARCH_ONLY"), ("market_date", "2026-12-16")):
            with patch.dict(self.s, {key: value}):
                self.sign()
                self.assertFalse(q.accepted(self.s, DAY))

    def test_late(self):
        self.assertEqual(guard.target(START, START+timedelta(hours=6), "schedule", None, "13 22 * * 2"), DAY)
        with self.assertRaises(ValueError):
            guard.target(START, START+timedelta(days=1), "schedule", None, "13 22 * * 2")
        with self.assertRaises(ValueError):
            guard.target(START, START, "backup", DAY)

    def test_cross_midnight_creation(self):
        late = START + timedelta(hours=14)
        self.assertEqual(guard.target(late, late, "schedule", None, "13 22 * * 2"), DAY)
        self.assertFalse(guard.before_deadline(DAY, late))
        self.assertTrue(guard.before_deadline(DAY, START + timedelta(minutes=106)))
        self.assertFalse(guard.before_deadline(DAY, START + timedelta(minutes=107)))
        for cron in (None, "13 22 * * 1-5", "13 22 * * 3", "13 22 * * 1"):
            with self.assertRaises(ValueError):
                guard.target(late, late, "schedule", None, cron)

    def test_backup_window(self):
        for seconds in (1020, 2879):
            t = START + timedelta(seconds=seconds)
            self.assertEqual(guard.target(t, t, "backup", DAY), DAY)
        for seconds in (1019, 2880):
            t = START + timedelta(seconds=seconds)
            with self.assertRaisesRegex(ValueError, "backup window"):
                guard.target(t, t, "backup", DAY)

    def test_fixed_core_and_revision(self):
        self.assertEqual(self.s["coverage"]["core"]["total"], 10)
        self.assertEqual(self.s["coverage"]["NQ"]["total"], 16)
        self.s["revision"] -= 1
        self.sign()
        self.assertFalse(q.accepted(self.s, DAY))

    def test_denominator_urls_and_threshold(self):
        for k in ("QQQ", "SMH", "SOXX"):
            self.s["records"][k] = {"url": "test"}
        self.sign()
        self.assertTrue(q.accepted(self.s, DAY))
        del self.s["records"]["WTI"]
        self.sign()
        self.assertFalse(q.accepted(self.s, DAY))
        with patch.dict(q.GRANTS, {}, clear=True):
            self.assertEqual(q.coverage(self.s["records"], DAY)["shared"], 3)

    def test_dual_key_at_15(self):
        for k in q.DUAL:
            for field, value in (("previous", 8), ("value", 11), ("provider", "a"),
                                 ("basis", "intraday"), ("observed", "2026-12-14")):
                with patch.dict(self.s["records"][k]["second"], {field: value}):
                    self.sign()
                    self.assertFalse(q.accepted(self.s, DAY))
