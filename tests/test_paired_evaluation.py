"""Paired evaluation fixtures are invented and contain no real held-out data."""
from copy import deepcopy
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from v3.paired_evaluation import ARMS, PairedEvaluationStore, PairedEvaluationError


class PairedEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = PairedEvaluationStore(self.root)
        self.contract = {"study_id": "fixture-study", "case_id": "fixture-event", "task_type": "diagnosis", "target_id": "fault",
                         "horizon": None, "observations_sha256": "a"*64, "shared_settings_sha256": "b"*64,
                         "source_policy_sha256": "c"*64, "shared_model_sha256": "d"*64,
                         "history_knowledge_sha256": "e"*64, "baseline_table_sha256": "f"*64, "history_table_sha256": "1"*64}
        self.pair = self.store.create(self.contract)
        self.reference = {"task_type": "diagnosis", "reviewed": True, "scorable": True, "accepted_targets": ["fault"],
                          "contradicted_targets": ["other"], "answer_space_complete": False, "binary_labels": {"fault": True},
                          "categorical_target": "fault", "categorical_states": ["fault", "other"], "horizon": None,
                          "source_receipt": {"source_id": "invented-reference"}, "text": "PRIVATE_REFERENCE_ONLY_AFTER_LOCK"}

    def prediction(self, arm, **updates):
        contract = self.pair["contract"]
        prediction = {"status": "completed", "leading": {"target_id": "fault", "role": "cause", "polarity": "affirmed"},
                      "candidates": [{"target_id": "fault", "role": "cause", "polarity": "affirmed"}],
                      "probabilities": {"fault": .8}, "probability_kind": "binary", "text": "A possible fault.",
                      "provenance": {"contract_sha256": self.pair["contract_sha256"],
                         **{key: contract[key] for key in ("observations_sha256", "shared_settings_sha256", "source_policy_sha256", "shared_model_sha256")},
                         "knowledge_sha256": None if arm == "without_history" else contract["history_knowledge_sha256"],
                         "table_sha256": contract["baseline_table_sha256" if arm == "without_history" else "history_table_sha256"],
                         "fresh_context_id": "fresh-" + arm}}
        prediction.update(updates)
        return prediction

    def lock(self, **updates):
        for arm in ARMS: self.store.save_prediction(self.pair["pair_id"], arm, self.prediction(arm, **updates))
        return self.store.lock(self.pair["pair_id"])

    def evaluate(self, reference=None):
        return self.store.evaluate(self.pair["pair_id"], lambda _: deepcopy(reference or self.reference))

    def test_reference_loader_never_called_before_both_answers_locked(self):
        loader = Mock(return_value=self.reference)
        with self.assertRaises(PairedEvaluationError): self.store.evaluate(self.pair["pair_id"], loader)
        self.store.save_prediction(self.pair["pair_id"], ARMS[0], self.prediction(ARMS[0]))
        with self.assertRaises(PairedEvaluationError): self.store.lock(self.pair["pair_id"])
        with self.assertRaises(PairedEvaluationError): self.store.evaluate(self.pair["pair_id"], loader)
        loader.assert_not_called()
        self.assertNotIn("PRIVATE_REFERENCE", json.dumps(self.store.get(self.pair["pair_id"])))

    def test_both_arms_have_identical_inputs_and_history_is_only_treatment(self):
        for changed in ("observations_sha256", "shared_settings_sha256", "source_policy_sha256"):
            bad = self.prediction(ARMS[0]); bad["provenance"][changed] = "0"*64
            with self.assertRaises(PairedEvaluationError): self.store.save_prediction(self.pair["pair_id"], ARMS[0], bad)
        bad = self.prediction(ARMS[0]); bad["provenance"]["knowledge_sha256"] = "e"*64
        with self.assertRaises(PairedEvaluationError): self.store.save_prediction(self.pair["pair_id"], ARMS[0], bad)

    def test_task_fingerprint_separates_questions_and_cutoffs_on_same_event(self):
        first = self.store.create({**self.contract, "task_sha256":"2"*64})
        second = self.store.create({**self.contract, "task_sha256":"3"*64})
        self.assertNotEqual(first["pair_id"], second["pair_id"])
        with self.assertRaises(PairedEvaluationError): self.store.create({**self.contract, "task_sha256":"not-a-fingerprint"})

    def test_predictions_are_immutable_and_contexts_are_distinct(self):
        first = self.prediction(ARMS[0])
        self.store.save_prediction(self.pair["pair_id"], ARMS[0], first)
        self.store.save_prediction(self.pair["pair_id"], ARMS[0], first)
        with self.assertRaises(PairedEvaluationError): self.store.save_prediction(self.pair["pair_id"], ARMS[0], self.prediction(ARMS[0], text="changed"))
        second = self.prediction(ARMS[1]); second["provenance"]["fresh_context_id"] = first["provenance"]["fresh_context_id"]
        self.store.save_prediction(self.pair["pair_id"], ARMS[1], second)
        with self.assertRaises(PairedEvaluationError): self.store.lock(self.pair["pair_id"])

    def test_cohort_group_and_disposition_are_part_of_immutable_pair_identity(self):
        primary = self.store.create({**self.contract, "cohort_disposition_id": "4" * 64,
                                     "analysis_group": "primary"})
        flagged = self.store.create({**self.contract, "cohort_disposition_id": "4" * 64,
                                     "analysis_group": "flagged_sensitivity"})
        changed = self.store.create({**self.contract, "cohort_disposition_id": "5" * 64,
                                     "analysis_group": "primary"})
        self.assertEqual(len({primary["pair_id"], flagged["pair_id"], changed["pair_id"], self.pair["pair_id"]}), 4)
        for extra in ({"analysis_group": "primary"}, {"cohort_disposition_id": "4" * 64},
                      {"cohort_disposition_id": "4" * 64, "analysis_group": "combined"}):
            with self.assertRaises(PairedEvaluationError):
                self.store.create({**self.contract, **extra})

    def test_summary_and_probability_quality_reject_mixed_analysis_groups(self):
        records=[]
        for group,case in (("primary","primary-case"),("flagged_sensitivity","flagged-case")):
            self.contract={**self.contract,"case_id":case,"cohort_disposition_id":"4"*64,"analysis_group":group}
            self.pair=self.store.create(self.contract)
            self.lock();self.evaluate()
            records.append(self.pair['pair_id'])
        with self.assertRaisesRegex(PairedEvaluationError,'analysis group'):
            self.store.summarize(records)
        with self.assertRaisesRegex(PairedEvaluationError,'analysis group'):
            self.store.probability_quality(records,ARMS[0])
        self.assertEqual(self.store.summarize([records[0]])['analysis_group'],'primary')

    def test_lock_rechecks_tampered_answers_before_reference_access(self):
        self.lock()
        path = self.root / self.pair["pair_id"] / (ARMS[0] + ".json")
        value = json.loads(path.read_text()); value["prediction"]["text"] = "altered"
        path.write_text(json.dumps(value))
        loader = Mock(return_value=self.reference)
        with self.assertRaises(PairedEvaluationError): self.store.evaluate(self.pair["pair_id"], loader)
        loader.assert_not_called()

    def test_failed_condition_is_retained_and_scored_as_unanswered(self):
        self.store.save_prediction(self.pair["pair_id"], ARMS[0], self.prediction(ARMS[0], status="failed", leading=None, probabilities={}, probability_kind="none"))
        self.store.save_prediction(self.pair["pair_id"], ARMS[1], self.prediction(ARMS[1]))
        lock = self.store.lock(self.pair["pair_id"])
        self.assertTrue(lock["includes_failures"])
        result = self.evaluate()
        self.assertEqual(result["scores"][ARMS[0]]["category"], "unanswered")
        summary = self.store.summarize([self.pair["pair_id"]])
        self.assertEqual(summary["failures"][ARMS[0]], 1)
        self.assertEqual(summary["paired_events"], 1)

    def test_negation_and_symptoms_do_not_match_positive_cause(self):
        self.store.save_prediction(self.pair["pair_id"], ARMS[0], self.prediction(ARMS[0], leading={"target_id":"fault","role":"cause","polarity":"negated"}))
        self.store.save_prediction(self.pair["pair_id"], ARMS[1], self.prediction(ARMS[1], leading={"target_id":"fault","role":"symptom","polarity":"affirmed"}))
        self.store.lock(self.pair["pair_id"])
        result = self.evaluate()
        self.assertTrue(all(score["category"] == "incorrect" for score in result["scores"].values()))

    def test_long_candidate_list_is_separate_from_leading_correctness(self):
        self.lock(leading={"target_id": "other", "role": "cause", "polarity": "affirmed"})
        result = self.evaluate()
        for score in result["scores"].values():
            self.assertEqual(score["category"], "incorrect")
            self.assertTrue(score["candidate_coverage"])

    def test_unreviewed_mapping_remains_pending_and_partial_review_is_separate(self):
        self.lock()
        ref = {**self.reference, "reviewed": False}
        self.evaluate(ref)
        original = (self.root / self.pair["pair_id"] / "evaluation.json").read_bytes()
        self.store.adjudicate(self.pair["pair_id"], ARMS[0], "partly_correct", "Human-reviewed partial explanation.", "fixture-reviewer")
        reviewed = self.store.reviewed_evaluation(self.pair["pair_id"])
        self.assertEqual(reviewed["scores"][ARMS[0]]["category"], "pending_review")
        self.assertEqual(reviewed["effective_scores"][ARMS[0]]["category"], "partly_correct")
        self.assertEqual(original, (self.root / self.pair["pair_id"] / "evaluation.json").read_bytes())
        self.assertIsNone(self.store.summarize([self.pair["pair_id"]])["partial_credit_weight"])

    def test_probability_scores_and_reliability_use_actual_saved_values(self):
        self.lock()
        result = self.evaluate()
        item = result["scores"][ARMS[0]]["probability_metrics"]["items"][0]
        self.assertAlmostEqual(item["brier"], .04)
        self.assertAlmostEqual(item["log_loss"], -math.log(.8))
        quality = self.store.probability_quality([self.pair["pair_id"]], ARMS[0])
        self.assertEqual(quality["targets"]["fault"]["sample_size"], 1)
        self.assertEqual(sum(b["count"] for b in quality["targets"]["fault"]["reliability_bins"]), 1)

    def test_categorical_score_requires_complete_reviewed_state_space(self):
        self.lock(probabilities={"fault": .8, "other": .2}, probability_kind="categorical")
        result = self.evaluate()
        self.assertAlmostEqual(result["scores"][ARMS[0]]["probability_metrics"]["brier"], .08)

    def test_missing_prognosis_timing_is_unscorable(self):
        self.contract.update(task_type="prognosis", horizon={"kind":"event","description":"before landing"})
        self.pair = self.store.create(self.contract)
        self.lock(leading={"target_id":"fault","role":"future_event","polarity":"affirmed"})
        reference = {**self.reference, "task_type":"prognosis", "horizon": None}
        result = self.evaluate(reference)
        self.assertTrue(all(score["category"] == "unscorable" for score in result["scores"].values()))

    def test_reference_failure_saves_safe_receipt_and_preserves_locked_answers(self):
        self.lock()
        def fail(_): raise RuntimeError("PRIVATE_REFERENCE_READER_PATH")
        with self.assertRaises(PairedEvaluationError) as error:
            self.store.evaluate(self.pair["pair_id"], fail)
        self.assertNotIn("PRIVATE_REFERENCE", str(error.exception))
        failures = list((self.root / self.pair["pair_id"] / "evaluation_failures").glob("*.json"))
        self.assertEqual(len(failures), 1)
        self.assertTrue(self.store.get(self.pair["pair_id"])["locked"])
        self.assertFalse(self.store.get(self.pair["pair_id"])["evaluated"])
        reader = Mock(return_value=self.reference)
        with self.assertRaisesRegex(PairedEvaluationError, "explicitly retrying"):
            self.store.evaluate(self.pair["pair_id"], reader)
        reader.assert_not_called()
        self.store.evaluate(self.pair["pair_id"], reader, retry_failed=True)
        reader.assert_called_once()

    def test_concurrent_evaluation_is_rejected_before_reference_access(self):
        self.lock()
        reader = Mock(return_value=self.reference)
        with self.store._evaluation_lock(self.pair["pair_id"]):
            with self.assertRaisesRegex(PairedEvaluationError, "already in progress"):
                self.store.evaluate(self.pair["pair_id"], reader)
        reader.assert_not_called()

    def test_semantic_review_is_frozen_quote_bound_and_keeps_probabilities(self):
        self.contract["semantic_evaluator"] = {"provider":"fixture", "model_id":"test-reviewer", "prompt_version":"paired_semantic_review_v1"}
        self.pair = self.store.create(self.contract)
        self.lock()
        def review(payload):
            self.assertTrue((self.root / self.pair["pair_id"] / "lock.json").exists())
            return {"scores": {arm: {"status":"reviewed", "category":"partly_correct", "reason":"Limited explanation, reviewed by fixture.",
                "evidence_quotes":[{"source":"prediction", "quote":"A possible fault."},
                                   {"source":"reference", "quote":self.reference["text"]}]} for arm in ARMS}}
        result = self.store.evaluate(self.pair["pair_id"], lambda _: self.reference, review)
        self.assertEqual(result["scores"][ARMS[0]]["category"], "partly_correct")
        self.assertEqual(result["semantic_review"]["identity"]["model_id"], "test-reviewer")
        self.assertAlmostEqual(result["scores"][ARMS[0]]["probability_metrics"]["items"][0]["brier"], .04)
        listed = self.store.list_pairs("fixture-study")
        self.assertTrue(any(p["pair_id"] == self.pair["pair_id"] for p in listed))
        self.assertNotIn("PRIVATE_REFERENCE", json.dumps(listed))

    def test_ambiguous_semantic_verdict_is_pending_even_if_model_says_correct(self):
        self.contract["semantic_evaluator"] = {"provider":"fixture", "model_id":"test-reviewer", "prompt_version":"paired_semantic_review_v1"}
        self.pair = self.store.create(self.contract); self.lock()
        response = {"scores": {arm: {"status":"ambiguous", "category":"correct", "reason":"Uncertain meaning.", "evidence_quotes":[]} for arm in ARMS}}
        result = self.store.evaluate(self.pair["pair_id"], lambda _: self.reference, lambda _: response)
        self.assertTrue(all(s["category"] == "pending_review" for s in result["scores"].values()))

    def test_invented_semantic_quote_is_rejected_and_receipts_remain(self):
        self.contract["semantic_evaluator"] = {"provider":"fixture", "model_id":"test-reviewer", "prompt_version":"paired_semantic_review_v1"}
        self.pair = self.store.create(self.contract); self.lock()
        response = {"scores": {arm: {"status":"reviewed", "category":"correct", "reason":"Invented support.",
                    "evidence_quotes":[{"source":"prediction","quote":"not in saved answer"}, {"source":"reference","quote":self.reference["text"]}]} for arm in ARMS}}
        with self.assertRaises(PairedEvaluationError): self.store.evaluate(self.pair["pair_id"], lambda _: self.reference, lambda _: response)
        self.assertFalse(self.store.get(self.pair["pair_id"])["evaluated"])
        self.assertEqual(len(list((self.root / self.pair["pair_id"] / "semantic_reviews").glob("*-response.json"))), 1)


if __name__ == "__main__": unittest.main()
