"""Saved-run browsing must remain read-only, private and independent of providers."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server


class RunHistoryTests(unittest.TestCase):
    def test_completed_execution_retains_failed_pilot_check_without_private_evidence(self):
        saved = server.save_run({"mode": "live", "status": "completed", "pilot_checks": {
            "status": "failed", "expected_evidence": {"PRIVATE": "reference"},
            "actual_evidence": {"PRIVATE": "observation"}}})
        before = (self.runs / (saved["run_id"] + ".json")).read_bytes()
        result = server.run_history()
        self.assertEqual(result["runs"][0]["status"], "completed")
        self.assertEqual(result["runs"][0]["pilot_check_status"], "failed")
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(before, (self.runs / (saved["run_id"] + ".json")).read_bytes())

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.runs = self.root / "runs"
        self.runs.mkdir()
        self.patcher = patch.object(server, "RUNS", self.runs)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def test_history_lists_actual_metadata_without_calls_or_file_changes(self):
        from v3 import engine
        live = server.save_run({"mode": "live", "condition": "with_history", "status": "completed",
                                "narrative": "  Invented\n" + "observation " * 30,
                                "historical_reports": ["PRIVATE REPORT"],
                                "events": [{"output": "PRIVATE RESPONSE"}],
                                "execution_mode": "revalidated_saved_live_responses"})
        failed = server.save_run({"mode": "live", "condition": "without_history", "status": "failed",
                                  "narrative": "An invented failed attempt."})
        originals = {file.name: file.read_bytes() for file in self.runs.iterdir()}
        with patch.object(engine, "run", side_effect=AssertionError("Browsing must never run models")):
            result = server.run_history()
        by_id = {item["run_id"]: item for item in result["runs"]}
        self.assertEqual(len(by_id), 2)
        self.assertEqual(by_id[live["run_id"]]["created_at"], live["saved_at"])
        self.assertEqual(by_id[live["run_id"]]["created_at_source"], "saved_at")
        self.assertEqual(by_id[live["run_id"]]["execution_mode"], "revalidated_saved_live_responses")
        self.assertFalse(by_id[live["run_id"]]["partial"])
        self.assertTrue(by_id[failed["run_id"]]["partial"])
        self.assertLessEqual(len(by_id[live["run_id"]]["narrative_preview"]), 180)
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(originals, {file.name: file.read_bytes() for file in self.runs.iterdir()})

    def test_legacy_dates_corruption_and_external_files_are_handled(self):
        legacy_id = "11111111-1111-4111-8111-111111111111"
        corrupt_id = "22222222-2222-4222-8222-222222222222"
        link_id = "33333333-3333-4333-8333-333333333333"
        legacy = self.runs / (legacy_id + ".json")
        legacy.write_text(json.dumps({"mode": "demo", "status": "completed", "saved_at": "invalid"}))
        os.utime(legacy, (1000, 1000))
        (self.runs / (corrupt_id + ".json")).write_text("{")
        outside = self.root / "outside.json"
        outside.write_text('{"narrative":"PRIVATE OUTSIDE"}')
        (self.runs / (link_id + ".json")).symlink_to(outside)
        (self.runs / "unrelated.json").write_text("{}")
        result = server.run_history()
        self.assertEqual(len(result["runs"]), 1)
        self.assertEqual(result["runs"][0]["run_id"], legacy_id)
        self.assertEqual(result["runs"][0]["created_at_source"], "file_modified_time")
        self.assertEqual(result["runs"][0]["created_at"], "1970-01-01T00:16:40+00:00")
        self.assertEqual(result["skipped_count"], 1)
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_unified_history_retains_runs_cases_and_skips_damaged_case(self):
        from v3.cases import CaseStore, demo_case
        store = CaseStore(root=self.root / "cases")
        case = store.create_case("Saved staged example")
        fixture = demo_case()
        case = store.append_stage(case["case_id"], fixture["stages"][0]["evidence"], None)
        server.save_run({"mode": "live", "condition": "without_history", "status": "failed"})
        broken = store.root / ("a" * 32)
        broken.mkdir()
        originals = {str(file.relative_to(self.root)): file.read_bytes()
                     for file in self.root.rglob("*") if file.is_file()}
        with patch.object(server, "CASE_STORE", store):
            result = server.history_inventory()
        self.assertEqual(len(result["runs"]), 1)
        self.assertEqual(len(result["cases"]), 1)
        self.assertEqual(result["cases"][0]["stage_count"], 1)
        self.assertEqual(result["cases"][0]["updated_at"], case["stages"][0]["created_at"])
        self.assertNotIn("stages", result["cases"][0])
        self.assertEqual(result["skipped_count"], 1)
        self.assertEqual(originals, {str(file.relative_to(self.root)): file.read_bytes()
                                     for file in self.root.rglob("*") if file.is_file()})


if __name__ == "__main__":
    unittest.main()
