"""Invented source excerpts exercise stage isolation and numeric provenance."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from v3.pilot_rollout import PilotRolloutError, RolloutPilotStore
from v3.real_cohort import digest


class FixturePilot:
    def __init__(self):
        self.texts = ["INVENTED first sample: 40 knots at 4,000 feet remaining.",
                      "INVENTED second sample: 30 knots at 3,000 feet remaining.",
                      "LATER_SOURCE: At 1,000 feet and 500 feet remaining, 20 knots and 10 knots respectively."]
        self.calls = []
        self.contract_hash = "a" * 64

    def stage_input(self, case_id, stage_id):
        self.calls.append((case_id, stage_id))
        indices = [0, 1] if stage_id == "initial" else [0, 1, 2]
        return {"case_id": case_id, "stage_id": stage_id, "mode": "live", "evidence_kind": "real",
                "span_indices": indices,
                "observations": [{"label": "span_" + str(i), "text": self.texts[i],
                                  "text_sha256": hashlib.sha256(self.texts[i].encode()).hexdigest()} for i in indices],
                "source": {"ev_id": "synthetic-test-event", "aircraft_key": "1"},
                "provenance": {"contract_sha256": self.contract_hash, "cohort_sha256": "c" * 64},
                "limitations": ["LATER_METADATA_MUST_NOT_LEAK"]}


class PilotRolloutTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.pilot = FixturePilot()
        self.case_id = "invented-rollout"
        self.manifest = {"schema_version": 1, "case_id": self.case_id, "contract_sha256": self.pilot.contract_hash,
                         "review": {"reviewer": "Synthetic test review", "source_mapping_reviewed": True,
                                    "mapping_note": "LATER_MAP_NOTE_MUST_NOT_LEAK; manual semantic pairing fixture."},
                         "points": []}
        for i, (span, speed, distance, distance_token) in enumerate([(0, 40, 4000, "4,000"), (1, 30, 3000, "3,000"),
                                                                   (2, 20, 1000, "1,000"), (2, 10, 500, "500")]):
            self.manifest["points"].append({"id": "sample-" + str(i), "span_index": span, "speed_knots": speed,
                                            "remaining_feet": distance, "speed_token": str(speed), "distance_token": distance_token})
        self.save()
        self.store = RolloutPilotStore(pilot_store=self.pilot, root=self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def save(self, hash=True):
        if hash:
            self.manifest.pop("manifest_sha256", None)
            self.manifest["manifest_sha256"] = digest(self.manifest)
        (self.root / (self.case_id + ".json")).write_text(json.dumps(self.manifest))

    def test_initial_stage_calculates_only_two_admitted_samples(self):
        result = self.store.calculate(self.case_id, "initial")
        calculation = result["calculation"]
        self.assertEqual(calculation["status"], "computed_deterministic")
        self.assertEqual(calculation["sample_count"], 2)
        self.assertEqual([x["id"] for x in calculation["measurements"]], ["sample-0", "sample-1"])
        self.assertEqual(calculation["measurements"][0]["source_quote"], self.pilot.texts[0])
        self.assertEqual(result["provenance"]["selected_span_indices"], [0, 1])
        self.assertEqual(result["provider_calls"], 0)
        self.assertEqual(result["reference_comparison"], "not_performed")
        for text in ["LATER_SOURCE", "LATER_METADATA_MUST_NOT_LEAK", "LATER_MAP_NOTE_MUST_NOT_LEAK", str(self.root)]:
            self.assertNotIn(text, json.dumps(result))
        self.assertEqual(calculation["bayesian_probability_status"], "not_computed")
        self.assertEqual(calculation["causal_diagnosis_status"], "not_computed")

    def test_updated_stage_admits_both_compound_sentence_samples(self):
        result = self.store.calculate(self.case_id, "updated")
        self.assertEqual(result["calculation"]["sample_count"], 4)
        self.assertEqual(len(result["calculation"]["segments"]), 3)
        self.assertEqual([r["source_span_index"] for r in result["provenance"]["sample_sources"]], [0, 1, 2, 2])
        self.assertEqual(result["calculation"]["measurements"][-1]["source_quote"], self.pilot.texts[2])

    def test_model_identity_is_content_addressed_stable_and_copied(self):
        initial = self.store.calculate(self.case_id, "initial")
        updated = self.store.calculate(self.case_id, "updated")
        identity = initial["model_identity"]
        self.assertEqual(identity, updated["model_identity"])
        self.assertEqual(identity["model_id"], initial["calculation"]["model_id"])
        self.assertEqual(identity["version_label"], "v1")
        content = deepcopy(identity)
        version_id = content.pop("version_id")
        self.assertEqual(version_id, digest(content))
        self.assertEqual(len(identity["model_source_sha256"]), 64)
        self.assertEqual(len(identity["adapter_source_sha256"]), 64)
        identity["version_label"] = "changed local copy"
        self.assertEqual(self.store.calculate(self.case_id, "initial")["model_identity"]["version_label"], "v1")
        self.assertNotIn(str(self.root), json.dumps(updated["model_identity"]))

    def test_explicit_boundary_and_sensitivity_are_not_claimed_calibration(self):
        result = self.store.calculate(self.case_id, "initial", {"boundary_remaining_feet": 1000,
                                     "sensitivity": {"speed_delta_knots": 1, "distance_delta_feet": 10}})
        self.assertEqual(result["calculation"]["boundary_forecast"]["boundary_remaining_feet"], 1000)
        self.assertFalse(result["calculation"]["sensitivity"]["is_confidence_interval"])
        with self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial", {"probability": 0.9})
        with self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial", {"boundary_remaining_feet": -1})

    def test_manifest_tampering_contract_mismatch_and_review_failure_stop_calculation(self):
        self.manifest["review"]["mapping_note"] = "Changed without new hash"; self.save(hash=False)
        with self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial")
        self.manifest["contract_sha256"] = "b" * 64; self.save()
        with self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial")
        self.manifest["contract_sha256"] = self.pilot.contract_hash
        self.manifest["review"]["source_mapping_reviewed"] = False; self.save()
        with self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial")

    def test_extraction_numeric_value_and_token_must_match_whole_source_number(self):
        original = deepcopy(self.manifest)
        for change in [{"speed_knots": 41}, {"speed_token": "0", "speed_knots": 0},
                       {"speed_token": "forty"}, {"distance_token": "4,000", "remaining_feet": 400},
                       {"speed_token": "40", "speed_knots": True}]:
            self.manifest = deepcopy(original); self.manifest["points"][0].update(change); self.save()
            with self.subTest(change=change), self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial")

    def test_later_unavailable_source_is_not_required_for_initial_calculation(self):
        self.manifest["points"][2]["speed_token"] = "999"
        self.manifest["points"][2]["speed_knots"] = 999
        self.save()
        self.assertEqual(self.store.calculate(self.case_id, "initial")["calculation"]["sample_count"], 2)
        with self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "updated")

    def test_inconsistent_stage_indices_or_mode_are_rejected(self):
        original = self.pilot.stage_input
        for change in [{"span_indices": [0, 0]}, {"span_indices": [0]}, {"span_indices": [0, True]},
                       {"mode": "demo"}, {"evidence_kind": "synthetic"}]:
            self.pilot.stage_input = lambda c, s, change=change: {**original(c, s), **change}
            with self.subTest(change=change), self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial")

    def test_changed_admitted_text_hash_is_rejected_even_if_numbers_match(self):
        original = self.pilot.stage_input
        def altered(case_id, stage_id):
            value = original(case_id, stage_id)
            value["observations"][0]["text"] += " Modified without a matching source hash."
            return value
        self.pilot.stage_input = altered
        with self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial")

    def test_traversal_and_symlink_extraction_maps_are_rejected(self):
        for value in ["../other", "/tmp/file", "", None, "UPPERCASE"]:
            with self.subTest(value=value), self.assertRaises(PilotRolloutError): self.store.calculate(value, "initial")
        path = self.root / (self.case_id + ".json")
        target = self.root / "other.json"; path.rename(target); path.symlink_to(target)
        with self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial")

    def test_duplicate_samples_bad_order_or_unknown_fields_are_rejected(self):
        original = deepcopy(self.manifest)
        for change in [{"id": "sample-0"}, {"span_index": -1}, {"span_index": True}, {"probability": 0.5}]:
            self.manifest = deepcopy(original); self.manifest["points"][1].update(change); self.save()
            with self.subTest(change=change), self.assertRaises(PilotRolloutError): self.store.calculate(self.case_id, "initial")


if __name__ == "__main__":
    unittest.main()
