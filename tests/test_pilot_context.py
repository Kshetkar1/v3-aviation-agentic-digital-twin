"""Synthetic records verify safe reuse of pilot-specific learning versions."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.pilot_context import PilotContextError, PilotLearningContext
from v3.real_cohort import digest
from v3.real_learning import learn_reports
from v3.costs import safe_cost_summary, official_catalog


class FakePilotStore:
    def __init__(self, case, packet):
        self.case, self.packet = case, packet

    def get_case(self, case_id):
        if case_id != self.case["case_id"]: raise ValueError("Unknown fixture case")
        return deepcopy(self.case)

    def stage_input(self, case_id, stage_id):
        if case_id != self.case["case_id"] or stage_id != self.packet["stage_id"]:
            raise ValueError("Unknown fixture stage")
        return deepcopy(self.packet)


class PilotContextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.packages, self.learning, self.plans = (self.root / name for name in ("packages", "learning", "plans"))
        self.package_id = "a" * 32
        self.report_id = "report-" + "b" * 24
        self.calls = 0
        narratives = {"narr_accp": "A warning was observed. FULL_PRIVATE_HISTORY_TEXT", "narr_accf": "", "narr_cause": "Invented historical cause for a fixture."}
        self.report = {"report_id": self.report_id, "source": {"ev_id": "training-event", "aircraft_key": "1",
            "source_archive": "fixture.zip", "source_sha256": "c" * 64}, "event_date": "2020-01-01",
            "narratives": narratives, "field_sha256": {key: digest(value) for key, value in narratives.items()},
            "recipients": ["general"], "complete_source_fields_preserved": True}
        self.receipt = {"report_id": self.report_id, "source": deepcopy(self.report["source"]),
                        "field_sha256": deepcopy(self.report["field_sha256"]), "whole_report": True,
                        "private_extra": "FULL_PRIVATE_HISTORY_TEXT"}
        relative = "training/" + self.report_id + ".json"
        report_path = self.packages / self.package_id / relative
        report_path.parent.mkdir(parents=True)
        report_path.write_text(json.dumps(self.report))
        manifest = {"package_id": self.package_id, "files": {relative: hashlib.sha256(report_path.read_bytes()).hexdigest()}}
        manifest["manifest_sha256"] = digest(manifest)
        (self.packages / self.package_id / "manifest.json").write_text(json.dumps(manifest))
        self.case = {"case_id": "fixture-pilot", "label": "Synthetic test pilot", "development_only": True,
                     "event_date": "2024-01-01", "source": {"ev_id": "current-event"},
                     "contract_sha256": "d" * 64, "excluded_history_event_ids": ["current-event"],
                     "stages": [{"id": "initial", "label": "Initial evidence"}]}
        self.packet = {"case_id": self.case["case_id"], "stage_id": "initial", "narrative": "Invented current observation.",
                       "provenance": {"contract_sha256": self.case["contract_sha256"], "package_id": self.package_id}}
        self.pilot = FakePilotStore(self.case, self.packet)
        self.context = PilotLearningContext(self.pilot, self.packages, self.learning, self.plans)
        self.version = self.make_version()
        self.plan = self.write_plan(self.version)

    def tearDown(self): self.temp.cleanup()

    def callback(self, actor, stage, task):
        self.calls += 1
        return {"data": {"notes": [{"text": "A historical warning was recorded; this is not current evidence.",
            "report_id": self.report_id, "quote": "A warning was observed."}], "limitations": ["Invented test data."]},
            "response": {"model": "test-only-model", "scripted": True}}

    def make_version(self, excluded=None, cutoff="2024-01-01", callback=None, model=None):
        return learn_reports([self.report], [self.receipt], ["general"], callback or self.callback,
            model or {"actor": "astra", "provider": "test-only", "model_id": "test-only-model"},
            excluded_event_ids=excluded or ["current-event"], before_date=cutoff, root=self.learning)

    def write_plan(self, version):
        plan = {"case_id": self.case["case_id"], "stage_id": self.packet["stage_id"],
                "observation_sha256": digest(self.packet["narrative"]), "contract_sha256": self.case["contract_sha256"],
                "execute": True, "version_id": version["version_id"], "execution": version["execution"],
                "retrieval": {"receipts": [deepcopy(self.receipt)]}}
        path = self.plans / self.case["case_id"] / (version["version_id"] + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plan))
        return path

    def test_reuses_verified_notes_without_provider_calls_or_raw_history(self):
        before = self.calls
        result = self.context.load_context(self.case["case_id"], self.version["version_id"])
        self.assertEqual(self.calls, before)
        self.assertEqual(result["summary"]["status"], "verified_saved_learning")
        self.assertEqual(result["summary"]["source_report_count"], 1)
        self.assertEqual(result["summary"]["roles_with_notes"], 1)
        self.assertEqual(result["summary"]["role_changes"][0]["before_note_count"], 0)
        self.assertEqual(result["summary"]["role_changes"][0]["after_note_count"], 1)
        self.assertEqual(result["summary"]["provider_calls_on_reuse"], 0)
        self.assertNotIn("FULL_PRIVATE_HISTORY_TEXT", json.dumps(result))
        self.assertEqual(len(result["arm_context"]["historical_notes"]), 1)
        self.assertEqual(self.context.control_context()["historical_notes"], [])
        self.assertEqual(self.context.control_context()["source_report_ids"], [])
        result["arm_context"]["historical_notes"][0]["text"] = "changed local copy"
        self.assertNotEqual(self.context.load_context(self.case["case_id"], self.version["version_id"])["arm_context"]["historical_notes"][0]["text"], "changed local copy")

    def test_listing_has_metadata_only_and_flags_unusable_versions(self):
        result = self.context.list_versions(self.case["case_id"])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["version_id"], self.version["version_id"])
        self.assertNotIn("notes", result[0])
        self.assertNotIn("A warning was observed.", json.dumps(result))
        self.plan.write_text("invalid JSON")
        result = self.context.list_versions(self.case["case_id"])
        self.assertEqual(result[0]["status"], "unavailable")

    def test_case_contract_stage_and_receipt_tampering_are_rejected(self):
        original = json.loads(self.plan.read_text())
        for field, value in (("case_id", "another-case"), ("contract_sha256", "e" * 64),
                             ("stage_id", "later"), ("observation_sha256", "e" * 64), ("execute", False)):
            changed = deepcopy(original); changed[field] = value; self.plan.write_text(json.dumps(changed))
            with self.assertRaises(PilotContextError): self.context.load_context(self.case["case_id"], self.version["version_id"])
        changed = deepcopy(original); changed["retrieval"]["receipts"][0]["private_extra"] = "wrong"
        self.plan.write_text(json.dumps(changed))
        with self.assertRaises(PilotContextError): self.context.load_context(self.case["case_id"], self.version["version_id"])

    def test_cutoff_and_pilot_exclusion_verified_from_version_not_plan(self):
        for version in (self.make_version(excluded=["unrelated-event"]), self.make_version(cutoff="2023-01-01")):
            self.write_plan(version)
            with self.assertRaises(PilotContextError): self.context.load_context(self.case["case_id"], version["version_id"])

    def test_source_and_version_changes_are_rejected(self):
        path = self.packages / self.package_id / "training" / (self.report_id + ".json")
        original = path.read_text(); path.write_text(original + " ")
        with self.assertRaises(PilotContextError): self.context.load_context(self.case["case_id"], self.version["version_id"])
        path.write_text(original)
        version_path = self.learning / "versions" / (self.version["version_id"] + ".json")
        value = json.loads(version_path.read_text()); value["learning_effect"] = "tampered"
        version_path.write_text(json.dumps(value))
        with self.assertRaises(PilotContextError): self.context.load_context(self.case["case_id"], self.version["version_id"])

    def test_unsafe_ids_and_symlink_plans_are_rejected(self):
        for case_id, version_id in (("../fixture-pilot", self.version["version_id"]), (self.case["case_id"], "../version")):
            with self.assertRaises(PilotContextError): self.context.load_context(case_id, version_id)
        content = self.plan.read_text(); actual = self.root / "actual-plan.json"; actual.write_text(content)
        self.plan.unlink(); self.plan.symlink_to(actual)
        with self.assertRaises(PilotContextError): self.context.load_context(self.case["case_id"], self.version["version_id"])

    def test_original_learning_cost_is_read_from_usage_and_missing_receipt_is_unknown(self):
        def fixture_call(actor, stage, task):
            packet = self.callback(actor, stage, task)
            packet["request"] = {"model": "gpt-6.2-astra", "input": "DO_NOT_EXPOSE_FULL_PROMPT"}
            packet["response"] = {"model": "gpt-6.2-astra", "scripted": False,
                "text": "DO_NOT_EXPOSE_RAW_RESPONSE", "usage": {"input_tokens": 1000,
                    "output_tokens": 100, "input_tokens_details": {"cached_tokens": 0},
                    "PRIVATE_FIELD": "DO_NOT_EXPOSE_PRIVATE_USAGE"}}
            return packet
        version = self.make_version(callback=fixture_call,
            model={"actor": "astra", "provider": "openai", "model_id": "gpt-6.2-astra"})
        self.write_plan(version)
        calls = self.calls
        with patch("v3.pilot_context.safe_cost_summary", side_effect=lambda run: safe_cost_summary(run, official_catalog())):
            result = self.context.load_context(self.case["case_id"], version["version_id"])
            cost = result["summary"]["cost_summary"]
            self.assertEqual(cost["status"], "complete")
            self.assertEqual(cost["estimated_cost_usd"], "0.012")
            self.assertEqual(cost["provider_calls"], 1)
            self.assertNotIn("DO_NOT_EXPOSE", json.dumps(cost))
            self.assertEqual(self.calls, calls)
            response = self.learning / "attempts" / version["execution"]["attempt_id"] / "general-response.json"
            response.unlink()
            result = self.context.load_context(self.case["case_id"], version["version_id"])
            self.assertEqual(result["summary"]["cost_summary"]["status"], "unavailable")
            self.assertIsNone(result["summary"]["cost_summary"]["estimated_cost_usd"])
            self.assertIsNone(result["summary"]["cost_summary"]["zero_reason"])

    def test_missing_or_wrong_attempt_metadata_does_not_claim_zero_charge(self):
        plan = json.loads(self.plan.read_text())
        plan["execution"]["attempt_id"] = "e" * 32
        self.plan.write_text(json.dumps(plan))
        with patch("v3.pilot_context.safe_cost_summary", side_effect=lambda run: safe_cost_summary(run, official_catalog())):
            result = self.context.load_context(self.case["case_id"], self.version["version_id"])
        self.assertEqual(result["summary"]["cost_summary"]["status"], "unavailable")
        self.assertIsNone(result["summary"]["cost_summary"]["estimated_cost_usd"])


if __name__ == "__main__": unittest.main()
