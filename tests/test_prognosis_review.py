"""Invented sources verify forecast release privacy, chronology and binding."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.model_contracts import digest
from v3.paired_evaluation import ARMS, PairedEvaluationStore
from v3.prognosis_review import PrognosisReviewError, PrognosisReviewStore, review_source


def seal(value, key="sha256"):
    return {**value, key: digest(value)}


class PrognosisReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = PrognosisReviewStore(self.root / "reviews")
        self.study = seal({"study_id": "fixture-study", "task_type": "prognosis",
            "question": "Will the aircraft leave the runway?",
            "forecast_horizon": {"kind": "event", "description": "Before the landing roll ends"},
            "dataset": {"package_id": "fixture-package", "manifest_sha256": "a" * 64}}, "config_sha256")
        self.early = "The aircraft started its landing roll."
        self.later = "It then left the runway."
        self.followup = "The aircraft stopped in the grass."
        self.text = self.early + " " + self.later + " " + self.followup
        fields = {"narr_accp": self.text, "narr_accf": "Another narrative with no released facts."}
        self.source = seal({"task_id": "fixture-aircraft-1", "package_id": "fixture-package",
            "package_manifest_sha256": "a" * 64,
            "source": {"ev_id": "fixture-event", "aircraft_key": "1", "source_archive": "fixture", "source_sha256": "b" * 64},
            "fields": fields, "field_sha256": {k: digest(v) for k, v in fields.items()}})
        self.task = {"task_type": "prognosis", "question": self.study["question"],
            "observation_cutoff": "At the start of the landing roll", "forecast_event": "Leaving the runway",
            "forecast_horizon": self.study["forecast_horizon"]["description"]}
        self.payload = {"task_id": self.source["task_id"], "task": self.task,
            "source_window": {"field": "narr_accp", "start": 0, "end": len(self.early)},
            "review": {"approved": True, "reviewer": "Fixture reviewer", "scope": "PRIVATE_SCOPE_DO_NOT_RELEASE",
                       "timing_basis": "PRIVATE_TIMING_DO_NOT_RELEASE", "timing_checked": True,
                       "outcome_leakage_checked": True, "source_identity_checked": True}}
        start = len(self.early) + 1
        self.outcome = {"status": "reviewed", "observed": True,
            "source_spans": [{"role": "outcome", "field": "narr_accp", "start": start, "end": start + len(self.later)},
                             {"role": "follow_up", "field": "narr_accp", "start": self.text.index(self.followup), "end": len(self.text)}],
            "review": {"reviewer": "Fixture reviewer", "scope": "PRIVATE_OUTCOME_REVIEW", "timing_basis": "Documented order",
                       "timing_checked": True, "follow_through_checked": True}}

    def create(self):
        return self.store.save_review(self.study, self.source, deepcopy(self.payload))

    def locked(self, release, **overrides):
        contract = {"study_id": self.study["study_id"], "case_id": self.source["task_id"], "task_type": "prognosis",
            "target_id": "question-" + digest({k: self.task[k] for k in ("task_type", "question", "forecast_event", "forecast_horizon")})[:32],
            "horizon": release["horizon"], "task_sha256": release["task_sha256"],
            "observations_sha256": digest(release["observation_text"]), "shared_settings_sha256": "c" * 64,
            "source_policy_sha256": "d" * 64, "shared_model_sha256": "e" * 64,
            "history_knowledge_sha256": "f" * 64, "baseline_table_sha256": None, "history_table_sha256": None}
        contract.update(overrides)
        pairs = PairedEvaluationStore(self.root / "pairs")
        pair = pairs.create(contract)
        for arm in ARMS:
            prediction = {"status": "completed", "leading": None, "candidates": [], "probabilities": {},
                "probability_kind": "none", "text": "Invented forecast answer.",
                "provenance": {"contract_sha256": pair["contract_sha256"],
                    **{k: contract[k] for k in ("observations_sha256", "shared_settings_sha256", "source_policy_sha256", "shared_model_sha256")},
                    "knowledge_sha256": None if arm == "without_history" else contract["history_knowledge_sha256"],
                    "table_sha256": None, "fresh_context_id": arm}}
            pairs.save_prediction(pair["pair_id"], arm, prediction)
        pairs.lock(pair["pair_id"])
        return contract, pairs.get(pair["pair_id"])

    def test_public_projection_is_sealed_and_never_reads_or_exposes_outcome(self):
        released = self.create()
        self.store.save_outcome(released["review_sha256"], self.study, self.source, self.outcome)
        original = self.store._read
        def guarded(kind, identity):
            self.assertNotEqual(kind, "outcomes")
            return original(kind, identity)
        with patch.object(self.store, "_read", side_effect=guarded):
            opened = self.store.get(released["review_sha256"], self.study, self.source)
            listing = self.store.list_records(self.study["study_id"])
        self.assertEqual(opened["review_sha256"], digest({k: v for k, v in opened.items() if k != "review_sha256"}))
        self.assertEqual(opened["observation_text"], self.early)
        text = json.dumps([released, opened, listing])
        for secret in (self.later, self.followup, "PRIVATE_SCOPE", "PRIVATE_TIMING", "PRIVATE_OUTCOME", '"observed"'):
            self.assertNotIn(secret, text)

    def test_outcome_requires_real_locked_pair_and_exact_contract(self):
        released = self.create(); identity = released["review_sha256"]
        self.store.save_outcome(identity, self.study, self.source, self.outcome)
        contract, pair = self.locked(released)
        original = self.store._read
        def no_outcome(kind, record_id):
            self.assertNotEqual(kind, "outcomes")
            return original(kind, record_id)
        with patch.object(self.store, "_read", side_effect=no_outcome):
            with self.assertRaises(PrognosisReviewError):
                self.store.load_reference(identity, contract, self.study, self.source, locked_pair={"locked": False})
            wrong = dict(contract, task_sha256="1" * 64)
            with self.assertRaises(PrognosisReviewError):
                self.store.load_reference(identity, wrong, self.study, self.source, locked_pair=pair)
        result = self.store.load_reference(identity, contract, self.study, self.source, locked_pair=pair)
        self.assertTrue(result["scorable"])
        self.assertEqual(result["binary_labels"], {contract["target_id"]: True})
        self.assertIn(self.later, result["text"])

    def test_absent_or_unavailable_outcome_never_invents_a_label(self):
        released = self.create(); identity = released["review_sha256"]
        contract, pair = self.locked(released)
        missing = self.store.load_reference(identity, contract, self.study, self.source, locked_pair=pair)
        self.assertFalse(missing["reviewed"]); self.assertFalse(missing["scorable"])
        self.assertEqual(missing["binary_labels"], {})
        unavailable = deepcopy(self.outcome)
        unavailable.update(status="unavailable", observed=None, source_spans=[])
        unavailable["review"]["follow_through_checked"] = False
        self.store.save_outcome(identity, self.study, self.source, unavailable)
        result = self.store.load_reference(identity, contract, self.study, self.source, locked_pair=pair)
        self.assertTrue(result["reviewed"]); self.assertFalse(result["scorable"])
        self.assertEqual(result["accepted_targets"], [])
        self.assertEqual(result["binary_labels"], {})

    def test_other_valid_locked_horizon_is_rejected_before_outcome_read(self):
        released = self.create(); identity = released["review_sha256"]
        self.store.save_outcome(identity, self.study, self.source, self.outcome)
        contract, pair = self.locked(released, horizon={"kind": "event", "description": "After parking"})
        original = self.store._read
        def guarded(kind, record_id):
            self.assertNotEqual(kind, "outcomes")
            return original(kind, record_id)
        with patch.object(self.store, "_read", side_effect=guarded):
            with self.assertRaises(PrognosisReviewError):
                self.store.load_reference(identity, contract, self.study, self.source, locked_pair=pair)

    def test_changed_source_aircraft_study_task_cutoff_and_horizon_fail(self):
        released = self.create(); identity = released["review_sha256"]
        for key in ("question", "forecast_horizon", "task_type"):
            changed = {k: v for k, v in self.study.items() if k != "config_sha256"}
            changed[key] = "diagnosis" if key == "task_type" else "Changed"
            with self.assertRaises((PrognosisReviewError, ValueError)):
                self.store.get(identity, seal(changed, "config_sha256"), self.source)
        for field in ("source", "fields"):
            changed = deepcopy(self.source); changed.pop("sha256")
            if field == "source": changed["source"]["aircraft_key"] = "2"
            else:
                changed["fields"]["narr_accp"] += " changed"
                changed["field_sha256"]["narr_accp"] = digest(changed["fields"]["narr_accp"])
            with self.assertRaises(PrognosisReviewError):
                self.store.get(identity, self.study, seal(changed))
        for key in ("observation_cutoff", "forecast_event"):
            changed = deepcopy(self.payload); changed["task"][key] = "Changed"
            other = self.store.save_review(self.study, self.source, changed)
            self.assertNotEqual(identity, other["review_sha256"])
        for field in ("source_window", "task"):
            path = self.store._path("reviews", identity); data = json.loads(path.read_text())
            if field == "source_window": data["projection"][field]["end"] += 1
            else: data["projection"][field]["observation_cutoff"] = "Changed"
            path.write_text(json.dumps(data))
            with self.assertRaises(PrognosisReviewError): self.store.get(identity, self.study, self.source)
            path.write_text(json.dumps({"schema_version": 1, "projection": released,
                "private_review": self.payload["review"], "record_sha256": digest({"schema_version": 1,
                "projection": released, "private_review": self.payload["review"]})}))

    def test_temporal_order_and_missing_followthrough_cannot_be_scored(self):
        released = self.create()
        for update in ("early", "overlap", "missing", "wrong_field"):
            value = deepcopy(self.outcome)
            if update == "early": value["source_spans"][0].update(start=0, end=5)
            if update == "overlap": value["source_spans"][1] = dict(value["source_spans"][0], role="follow_up")
            if update == "missing": value["source_spans"].pop()
            if update == "wrong_field": value["source_spans"][0].update(field="narr_accf", start=0, end=5)
            with self.assertRaises(PrognosisReviewError):
                self.store.save_outcome(released["review_sha256"], self.study, self.source, value)
        value = deepcopy(self.outcome); value.update(status="unclear", observed=None)
        value["review"]["follow_through_checked"] = False
        value["source_spans"] = value["source_spans"][:1]
        self.store.save_outcome(released["review_sha256"], self.study, self.source, value)
        contract, pair = self.locked(released)
        result = self.store.load_reference(released["review_sha256"], contract, self.study, self.source, locked_pair=pair)
        self.assertTrue(result["reviewed"]); self.assertFalse(result["scorable"])
        self.assertFalse(result["binary_labels"])

    def test_storage_is_immutable_private_and_symlinks_are_rejected(self):
        released = self.create(); identity = released["review_sha256"]
        self.store.save_outcome(identity, self.study, self.source, self.outcome)
        changed = deepcopy(self.outcome); changed["observed"] = False
        with self.assertRaises(PrognosisReviewError):
            self.store.save_outcome(identity, self.study, self.source, changed)
        for path in self.store.root.rglob("*.json"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path = self.store._path("reviews", identity); raw = path.read_bytes(); path.unlink()
        target = self.root / "redirect.json"; target.write_bytes(raw); path.symlink_to(target)
        with self.assertRaises(PrognosisReviewError): self.store.get(identity, self.study, self.source)

    def test_adapter_uses_trusted_material_loader_and_diagnosis_is_rejected(self):
        fake = object()
        with patch("v3.prognosis_review.load_review_source", return_value=self.source) as loader:
            self.assertEqual(review_source(fake, "task", "material"), self.source)
            loader.assert_called_once_with(fake, "task", "material")
        diagnosis = deepcopy(self.study); diagnosis.pop("config_sha256"); diagnosis["task_type"] = "diagnosis"
        with self.assertRaises(PrognosisReviewError):
            self.store.save_review(seal(diagnosis, "config_sha256"), self.source, self.payload)
        bad = deepcopy(self.payload); bad["review"]["outcome_leakage_checked"] = False
        with self.assertRaises(PrognosisReviewError): self.store.save_review(self.study, self.source, bad)


if __name__ == "__main__":
    unittest.main()
