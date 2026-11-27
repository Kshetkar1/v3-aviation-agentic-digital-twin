"""Invented reports test learning provenance and isolation, not aviation accuracy."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest

from v3.real_cohort import digest
from v3.real_learning import RealLearningError, arm_context, learn_reports, load_version
from v3.progress import RunCancelled


class RealLearningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve() / "learning"
        self.reports = []
        for i, recipients in enumerate((["electrical", "general"], ["mechanical", "general"]), 1):
            narratives = {"narr_accp": f"INVENTED HISTORY {i}: A warning was reported.",
                          "narr_accf": f"INVENTED HISTORY {i}: Later inspection found a loose connector.",
                          "narr_cause": f"INVENTED TRAINING CAUSE {i}: A connector fault was recorded."}
            self.reports.append({"report_id": f"report-{i}", "source": {"ev_id": f"training-event-{i}",
                "aircraft_key": "1", "source_archive": "test-only.zip", "source_sha256": "a" * 64},
                "event_date": "2020-01-01", "narratives": narratives,
                "field_sha256": {key: digest(value) for key, value in narratives.items()},
                "recipients": recipients, "complete_source_fields_preserved": True})
        self.receipts = [{"report_id": r["report_id"], "source": deepcopy(r["source"]),
                          "field_sha256": deepcopy(r["field_sha256"]), "whole_report": True,
                          "selection_method": "invented fixture chosen without current narrative"} for r in self.reports]
        self.roles = ["general", "electrical", "weather"]
        self.model = {"actor": "astra", "provider": "test-only-provider", "model_id": "test-only-model"}
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def call(self, actor, stage, task):
        self.calls.append((actor, stage, deepcopy(task)))
        notes = [{"text": "A connector issue was recorded in this invented history; this is not a general failure rate.",
                  "report_id": r["report_id"], "quote": r["narratives"]["narr_cause"]}
                 for r in task["context"]["complete_historical_reports"]]
        return {"data": {"notes": notes, "limitations": ["Invented test records; no actual provider call."]},
                "request": {"test_only": True},
                "response": {"model": "test-only-model", "scripted": True, "usage": {"input_tokens": 100, "output_tokens": 20}}}

    def learn(self, **kwargs):
        return learn_reports(kwargs.pop("reports", self.reports), kwargs.pop("receipts", self.receipts),
            kwargs.pop("roles", self.roles), kwargs.pop("call", self.call), self.model,
            excluded_event_ids=kwargs.pop("excluded_event_ids", ["current-event"]), root=self.root, **kwargs)

    def test_complete_sources_are_routed_and_notes_reused_without_calls(self):
        version = self.learn(before_date="2021-01-01")
        self.assertEqual(len(self.calls), 2)  # No selected history for weather.
        tasks = {task["context"]["role"]["id"]: task for _, _, task in self.calls}
        self.assertEqual(tasks["general"]["context"]["complete_historical_reports"], self.reports)
        self.assertEqual(tasks["electrical"]["context"]["complete_historical_reports"], [self.reports[0]])
        self.assertNotIn("current_narrative", json.dumps(tasks))
        self.assertFalse(version["foundation_weights_trained"])
        self.assertEqual(version["role_states"]["general"]["before"]["note_count"], 0)
        self.assertEqual(version["role_states"]["general"]["after"]["note_count"], 2)
        self.assertEqual(version["role_states"]["weather"]["status"], "unchanged_no_selected_reports")
        self.assertEqual(version["model_receipts"]["general"]["served_model"], "test-only-model")
        loaded = load_version(version["version_id"], self.reports, root=self.root)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(loaded["role_states"], version["role_states"])
        control = arm_context(loaded, "without_history")
        self.assertEqual(control["historical_notes"], [])
        self.assertEqual(control["role_states"], {})
        self.assertIsNone(control["knowledge_version"])
        treatment = arm_context(loaded, "with_history", roles=["electrical"])
        self.assertEqual(treatment["source_report_ids"], ["report-1"])
        self.assertEqual(len(treatment["historical_notes"]), 1)
        treatment["historical_notes"][0]["text"] = "changed local copy"
        self.assertNotEqual(arm_context(loaded, "with_history", roles=["electrical"])["historical_notes"][0]["text"], "changed local copy")
        path = self.root / "versions" / (version["version_id"] + ".json")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_versions_are_deterministic_but_separate_exclusions_and_cutoffs(self):
        first = self.learn(before_date="2021-01-01")
        second = self.learn(before_date="2021-01-01")
        self.assertEqual(first["version_id"], second["version_id"])
        third = self.learn(before_date="2022-01-01")
        fourth = self.learn(before_date="2021-01-01", excluded_event_ids=["different-current-event"])
        self.assertNotEqual(first["version_id"], third["version_id"])
        self.assertNotEqual(first["version_id"], fourth["version_id"])
        self.assertEqual(len(list((self.root / "attempts").glob("*/completion.json"))), 4)

    def test_pilot_event_cutoff_and_source_changes_fail_before_calls(self):
        for options in ({"excluded_event_ids": ["training-event-1"]},
                        {"before_date": "2020-01-01"}, {"excluded_event_ids": []}):
            with self.assertRaises(RealLearningError): self.learn(**options)
        changed = deepcopy(self.reports); changed[0]["narratives"]["narr_accp"] += " edited"
        with self.assertRaises(RealLearningError): self.learn(reports=changed)
        self.assertFalse(self.calls)
        self.assertFalse(self.root.exists())

    def test_invalid_quote_preserves_received_work_and_rejects_success(self):
        def invalid(actor, stage, task):
            packet = self.call(actor, stage, task)
            if task["context"]["role"]["id"] == "general": packet["data"]["notes"][0]["quote"] = "ABSENT QUOTE"
            return packet
        with self.assertRaises(RealLearningError) as error: self.learn(call=invalid)
        self.assertEqual(error.exception.partial["completed_roles"], ["electrical"])
        self.assertEqual(error.exception.partial["calls_attempted"], 2)
        self.assertFalse((self.root / "versions").exists())
        attempt = next((self.root / "attempts").iterdir())
        self.assertTrue((attempt / "electrical-response.json").exists())
        self.assertTrue((attempt / "general-response.json").exists())
        self.assertTrue((attempt / "failure.json").exists())
        self.assertFalse((attempt / "completion.json").exists())

    def test_callback_failure_does_not_expose_its_error_or_retry(self):
        called = []
        def failing(*args):
            called.append(1)
            raise RuntimeError("PRIVATE_UPSTREAM_ERROR_DO_NOT_COPY")
        with self.assertRaises(RealLearningError): self.learn(call=failing)
        self.assertEqual(len(called), 1)
        failure = next((self.root / "attempts").glob("*/failure.json")).read_text()
        self.assertNotIn("PRIVATE_UPSTREAM_ERROR_DO_NOT_COPY", failure)
        self.assertIn("RuntimeError", failure)

    def test_cancellation_preserves_partial_work_and_propagates_stop(self):
        def stop(actor, stage, task):
            if task["context"]["role"]["id"] == "general":
                raise RunCancelled("Stopped by user")
            return self.call(actor, stage, task)
        with self.assertRaises(RunCancelled): self.learn(call=stop)
        failure = json.loads(next((self.root / "attempts").glob("*/failure.json")).read_text())
        self.assertEqual(failure["status"], "cancelled")
        self.assertEqual(failure["completed_roles"], ["electrical"])
        self.assertFalse((self.root / "versions").exists())

    def test_reuse_rejects_changed_source_or_version_and_control_receives_nothing(self):
        version = self.learn()
        changed = deepcopy(self.reports)
        changed[0]["narratives"]["narr_accp"] += " revised"
        changed[0]["field_sha256"]["narr_accp"] = digest(changed[0]["narratives"]["narr_accp"])
        with self.assertRaises(RealLearningError): load_version(version["version_id"], changed, root=self.root)
        path = self.root / "versions" / (version["version_id"] + ".json")
        raw = json.loads(path.read_text()); raw["role_states"]["general"]["after"]["notes"][0]["text"] = "tampered"
        path.write_text(json.dumps(raw))
        with self.assertRaises(RealLearningError): load_version(version["version_id"], self.reports, root=self.root)
        with self.assertRaises(RealLearningError): arm_context(raw, "with_history")
        self.assertEqual(arm_context(raw, "without_history")["role_states"], {})

    def test_no_notes_are_reported_as_no_learning_not_invented_notes(self):
        def empty(actor, stage, task):
            packet = self.call(actor, stage, task)
            packet["data"] = {"notes": [], "limitations": ["No supported reusable note found."]}
            return packet
        result = self.learn(call=empty)
        self.assertEqual(result["learning_effect"], "no_supported_notes")
        self.assertEqual(result["role_states"]["general"]["status"], "no_supported_notes")
        self.assertEqual(arm_context(result, "with_history")["historical_notes"], [])

    def test_source_symlinks_and_invalid_identity_are_rejected(self):
        actual = Path(self.temp.name).resolve() / "target"; actual.mkdir()
        link = Path(self.temp.name).resolve() / "link"; link.symlink_to(actual, target_is_directory=True)
        with self.assertRaises(RealLearningError):
            learn_reports(self.reports, self.receipts, self.roles, self.call, self.model,
                          excluded_event_ids=["current-event"], root=link)
        with self.assertRaises(RealLearningError): self.learn(roles=["electrical"])


if __name__ == "__main__":
    unittest.main()
