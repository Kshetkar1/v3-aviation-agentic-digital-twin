"""Invented records test source boundaries; no real case narrative is a fixture."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from v3.real_cohort import digest
from v3.real_pilot import RealPilotError, RealPilotStore


class RealPilotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        # macOS's system temp alias passes through /var -> /private/var.
        # Use its canonical location; application-created symlinks remain errors.
        self.directory = Path(self.temp.name).resolve()
        self.case_root = self.directory / "cases"
        self.package_root = self.directory / "packages"
        self.case_root.mkdir()
        self.package_id = "a" * 32
        self.report_id = "report-" + "b" * 24
        self.case_id = "invented-test-case"
        self.package = self.package_root / self.package_id
        (self.package / "training").mkdir(parents=True)
        self.report_path = self.package / "training" / (self.report_id + ".json")
        self.sentences = ["INVENTED first observation: a gauge reads 12 volts.",
                          "INVENTED second observation: the switch is on — observed, not inferred.",
                          "LATER_SENTINEL: an independent gauge reads 10 volts."]
        self.source_text = " ".join(self.sentences) + " OUTCOME_SENTINEL: withheld outcome."
        self.source = {"aircraft_key": "1", "ev_id": "invented-training-event",
                       "source_archive": "avall.zip", "source_sha256": "c" * 64}
        self.report = {"report_id": self.report_id, "source": self.source,
                       "event_date": "2000-01-01", "complete_source_fields_preserved": True,
                       "narratives": {"narr_accp": self.source_text, "narr_accf": "PRIVATE_FULL_REPORT",
                                      "narr_cause": "ANSWER_KEY_SENTINEL"},
                       "field_sha256": {"narr_accp": digest(self.source_text),
                                        "narr_accf": digest("PRIVATE_FULL_REPORT"),
                                        "narr_cause": digest("ANSWER_KEY_SENTINEL")}}
        self.manifest = {"package_id": self.package_id, "cohort_sha256": "d" * 64,
                         "sources": [{"archive": "avall.zip", "sha256": "c" * 64}], "files": {}}
        self.contract = {
            "schema_version": 1, "case_id": self.case_id, "label": "Invented storage test",
            "status": "ready_for_evidence_preparation", "development_only": True,
            "package_id": self.package_id, "report_id": self.report_id, "source": self.source,
            "event_date": "2000-01-01", "cohort_sha256": "d" * 64,
            "source_field_sha256": digest(self.source_text),
            "scope": {"physical_system": "Invented gauge fixture", "inverse_unknown": "An unknown condition",
                      "diagnosis_question": "What is the state?", "prognosis_question": "What happens next?",
                      "observed_actions_not_unknowns": ["Switch state is observed."]},
            "review": {"reviewer": "Invented test reviewer", "training_membership_verified": True,
                       "test_membership_absent": True, "source_spans_verified": True,
                       "release_basis": "Invented controlled release", "exposure": "Invented development-only case",
                       "reference_cause_opened": False},
            "excluded_history_event_ids": [self.source["ev_id"]], "observation_spans": [],
            "stages": [{"id": "initial", "label": "Initial evidence", "span_indices": [0, 1], "note": "Two observations."},
                       {"id": "updated", "label": "Updated evidence", "span_indices": [0, 1, 2], "note": "One extra observation."}],
            "limitations": ["Invented source fixture; no aviation claim."],
            "numerical_model_status": "pending", "causal_model_status": "unavailable", "decision_status": "pending",
        }
        for i, sentence in enumerate(self.sentences):
            start = self.source_text.index(sentence)
            self.contract["observation_spans"].append({
                "label": "span_" + str(i), "field": "narr_accp", "start": start, "end": start + len(sentence),
                "text": sentence, "text_sha256": hashlib.sha256(sentence.encode()).hexdigest(),
                "review_status": "proposed_not_approved", "availability": "Invented release timing",
                "do_not_infer_action": "The switch position is evidence, not an unknown cause."})
        self.write_report()
        self.write_contract()
        self.store = RealPilotStore(self.case_root, self.package_root)

    def tearDown(self):
        self.temp.cleanup()

    def write_json(self, path, value):
        path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True))

    def write_manifest(self):
        self.manifest.pop("manifest_sha256", None)
        self.manifest["manifest_sha256"] = digest(self.manifest)
        self.write_json(self.package / "manifest.json", self.manifest)

    def write_report(self):
        self.write_json(self.report_path, self.report)
        self.manifest["files"]["training/" + self.report_id + ".json"] = hashlib.sha256(self.report_path.read_bytes()).hexdigest()
        self.write_manifest()

    def write_contract(self):
        self.contract.pop("contract_sha256", None)
        self.contract["contract_sha256"] = digest(self.contract)
        self.write_json(self.case_root / (self.case_id + ".json"), self.contract)

    def test_lists_safe_case_metadata_without_observation_or_reference_text(self):
        items = self.store.list_cases()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["mode"], "live")
        self.assertEqual(items[0]["stage_count"], 2)
        self.assertEqual(items[0]["case_id"], self.case_id)
        detail = self.store.get_case(self.case_id)
        text = json.dumps([items, detail])
        for private in [*self.sentences, "ANSWER_KEY_SENTINEL", "OUTCOME_SENTINEL", "PRIVATE_FULL_REPORT", str(self.directory)]:
            self.assertNotIn(private, text)
        self.assertNotIn("observation_spans", detail)
        self.assertEqual(detail["stages"][0]["observation_count"], 2)

    def test_initial_stage_has_only_two_exact_spans_and_later_stage_accumulates(self):
        first = self.store.stage_input(self.case_id, "initial")
        second = self.store.stage_input(self.case_id, "updated")
        self.assertEqual(first["narrative"], "\n\n".join(self.sentences[:2]))
        self.assertEqual(first["span_indices"], [0, 1])
        self.assertEqual(second["span_indices"], [0, 1, 2])
        self.assertEqual(second["narrative"], "\n\n".join(self.sentences))
        self.assertEqual(first["provider_calls"], 0)
        self.assertTrue(first["preparation_only"])
        self.assertEqual(first["excluded_history_event_ids"], [self.source["ev_id"]])
        for payload in [first, second]:
            text = json.dumps(payload)
            for private in ["ANSWER_KEY_SENTINEL", "OUTCOME_SENTINEL", "PRIVATE_FULL_REPORT", str(self.directory)]:
                self.assertNotIn(private, text)
            self.assertNotIn("narr_cause", text)
        self.assertNotIn("LATER_SENTINEL", json.dumps(first))

    def test_unicode_span_hash_uses_raw_utf8_not_json_digest(self):
        self.assertNotEqual(digest(self.sentences[1]), self.contract["observation_spans"][1]["text_sha256"])
        self.assertIn("—", self.store.stage_input(self.case_id, "initial")["narrative"])
        self.contract["observation_spans"][1]["text_sha256"] = digest(self.sentences[1])
        self.write_contract()
        with self.assertRaises(RealPilotError): self.store.stage_input(self.case_id, "initial")

    def test_bad_case_and_stage_identifiers_are_rejected(self):
        for bad in ["../outside", "/tmp/test", "case.json", "", None, "x/../y", "A", "x%2fy", "a" * 101]:
            with self.subTest(bad=bad):
                with self.assertRaises(RealPilotError): self.store.get_case(bad)
                with self.assertRaises(RealPilotError): self.store.stage_input(self.case_id, bad)
        with self.assertRaises(RealPilotError): self.store.stage_input(self.case_id, "unknown")

    def test_contract_tampering_is_detected_before_data_release(self):
        self.contract["label"] = "Modified without resigning"
        self.write_json(self.case_root / (self.case_id + ".json"), self.contract)
        with self.assertRaises(RealPilotError): self.store.list_cases()

    def test_raw_source_and_manifest_tampering_is_detected(self):
        self.report_path.write_text(self.report_path.read_text() + " ")
        with self.assertRaises(RealPilotError): self.store.stage_input(self.case_id, "initial")
        self.write_report()
        self.manifest["cohort_sha256"] = "e" * 64
        self.write_json(self.package / "manifest.json", self.manifest)
        with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)

    def test_source_field_and_identity_are_checked_even_after_manifest_update(self):
        for modify in [lambda r: r["narratives"].update(narr_accp="Changed source"),
                       lambda r: r["source"].update(ev_id="other-event"),
                       lambda r: r.update(report_id="report-" + "f" * 24),
                       lambda r: r.update(event_date="2001-01-01")]:
            original = deepcopy(self.report)
            modify(self.report); self.write_report()
            with self.assertRaises(RealPilotError): self.store.stage_input(self.case_id, "initial")
            self.report = original; self.write_report()

    def test_cohort_and_training_directory_membership_are_required(self):
        self.manifest["cohort_sha256"] = "e" * 64; self.write_manifest()
        with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)
        self.manifest["cohort_sha256"] = "d" * 64
        self.manifest["files"] = {"candidates/" + self.report_id + ".json": hashlib.sha256(self.report_path.read_bytes()).hexdigest()}
        self.write_manifest()
        with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)

    def test_missing_review_or_own_history_exclusion_is_rejected(self):
        original = deepcopy(self.contract)
        for mutate in [lambda c: c["review"].update(training_membership_verified=False),
                       lambda c: c["review"].update(reference_cause_opened=True),
                       lambda c: c.update(development_only=False),
                       lambda c: c.update(excluded_history_event_ids=[]),
                       lambda c: c.update(source_field_sha256="e" * 64)]:
            self.contract = deepcopy(original); mutate(self.contract); self.write_contract()
            with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)

    def test_bad_span_ranges_duplicate_spans_and_cause_fields_are_rejected(self):
        original = deepcopy(self.contract)
        for field, value in [("start", -1), ("end", 100000), ("start", True), ("field", "narr_cause"),
                             ("text", "Altered observation"), ("label", "../escape")]:
            self.contract = deepcopy(original)
            self.contract["observation_spans"][0][field] = value; self.write_contract()
            with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)
        self.contract = deepcopy(original)
        self.contract["observation_spans"][1] = deepcopy(self.contract["observation_spans"][0])
        self.contract["observation_spans"][1]["label"] = "different_label"
        self.write_contract()
        with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)

    def test_stage_indices_cannot_skip_bounds_repeat_reorder_or_remove_earlier_evidence(self):
        original = deepcopy(self.contract)
        for indices in [[0, 1, 3], [0, 1, True], [0, 0, 1], [2, 1, 0], [0, 1], [1, 2], []]:
            self.contract = deepcopy(original)
            self.contract["stages"][1]["span_indices"] = indices; self.write_contract()
            with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)

    def test_unknown_contract_fields_cannot_flow_to_public_payload(self):
        self.contract["narr_cause"] = "ANSWER_KEY_SENTINEL"
        self.write_contract()
        with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)

    def test_symlink_file_directory_and_ancestor_are_rejected(self):
        path = self.case_root / (self.case_id + ".json")
        target = self.directory / "contract.json"; path.rename(target); path.symlink_to(target)
        with self.assertRaises(RealPilotError): self.store.get_case(self.case_id)
        path.unlink(); target.rename(path)
        target = self.directory / "source.json"; self.report_path.rename(target); self.report_path.symlink_to(target)
        with self.assertRaises(RealPilotError): self.store.stage_input(self.case_id, "initial")
        self.report_path.unlink(); target.rename(self.report_path)
        alias = self.directory / "alias"; alias.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaises(RealPilotError): RealPilotStore(alias / "cases", self.package_root)

    def test_absent_root_has_no_cases_and_errors_do_not_echo_source_text(self):
        self.assertEqual(RealPilotStore(self.directory / "missing", self.package_root).list_cases(), [])
        self.report_path.write_text("ANSWER_KEY_SENTINEL")
        with self.assertRaises(RealPilotError) as raised: self.store.stage_input(self.case_id, "initial")
        self.assertNotIn("ANSWER_KEY_SENTINEL", str(raised.exception))
        self.assertNotIn(str(self.directory), str(raised.exception))


if __name__ == "__main__":
    unittest.main()
