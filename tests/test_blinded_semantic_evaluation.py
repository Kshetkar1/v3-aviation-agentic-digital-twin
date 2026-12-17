"""Opaque judging uses invented answers only; no provider or real references."""
from copy import deepcopy
import json
import unittest

from tests import test_paired_evaluation as fixtures
from v3.paired_evaluation import ARMS, PairedEvaluationError
from v3.model_contracts import digest


class BlindedSemanticTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PairedEvaluationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store, self.root = self.fixture.store, self.fixture.root
        contract = deepcopy(self.fixture.contract)
        contract["semantic_evaluator"] = {"provider": "fixture", "model_id": "invented-judge",
            "prompt_version": "paired_semantic_review_v2_blinded"}
        self.pair = self.fixture.pair = self.store.create(contract)
        self.reference = deepcopy(self.fixture.reference)
        self.reference["text"] = "An invented fault caused this event."
        self.reference["source_receipt"] = {"path": "PRIVATE_REFERENCE_PATH"}
        for arm, text, p in zip(ARMS, ("Alpha diagnosis.", "Beta diagnosis."), (.2, .8)):
            value = self.fixture.prediction(arm, text=text, probabilities={"fault": p},
                raw_output={"condition": arm, "historical_notes": "PRIVATE_NOTE",
                            "source_policy": "PRIVATE_POLICY", "events": ["PRIVATE_TRACE"]})
            self.store.save_prediction(self.pair["pair_id"], arm, value)

    def judge(self, payload):
        self.assertTrue((self.root / self.pair["pair_id"] / "lock.json").exists())
        encoded = json.dumps(payload)
        for private in (*ARMS, "PRIVATE_NOTE", "PRIVATE_POLICY", "PRIVATE_TRACE", "PRIVATE_REFERENCE_PATH",
                        "probabilities", "provenance", "raw_output", "binary_labels"):
            self.assertNotIn(private, encoded)
        self.assertEqual(set(payload["predictions"]), {"answer_1", "answer_2"})
        for prediction in payload["predictions"].values():
            self.assertEqual(set(prediction), {"text", "leading", "candidates"})
        return {"scores": {key: {"status": "reviewed",
            "category": "partly_correct" if answer["text"].startswith("Alpha") else "correct",
            "reason": "Invented semantic comparison.", "evidence_quotes": [
                {"source": "prediction", "quote": answer["text"]},
                {"source": "reference", "quote": self.reference["text"]}]}
            for key, answer in payload["predictions"].items()}}

    def test_blinding_and_remapping_preserve_saved_probabilities(self):
        self.store.lock(self.pair["pair_id"])
        original = {arm: self.store.get(self.pair["pair_id"])["predictions"][arm] for arm in ARMS}
        result = self.store.evaluate(self.pair["pair_id"], lambda _: self.reference, self.judge)
        self.assertEqual(result["scores"][ARMS[0]]["category"], "partly_correct")
        self.assertEqual(result["scores"][ARMS[1]]["category"], "correct")
        self.assertAlmostEqual(result["scores"][ARMS[0]]["probability_metrics"]["items"][0]["brier"], .64)
        self.assertAlmostEqual(result["scores"][ARMS[1]]["probability_metrics"]["items"][0]["brier"], .04)
        for arm in ARMS:
            self.assertEqual(self.store.get(self.pair["pair_id"])["predictions"][arm], original[arm])
        directory = self.root / self.pair["pair_id"] / "semantic_reviews"
        receipt = json.loads(next(directory.glob("*-blinding.json")).read_text())
        self.assertEqual(set(receipt["opaque_to_condition"].values()), set(ARMS))
        self.assertEqual(result["semantic_review"]["blinding_sha256"], receipt["blinding_sha256"])
        request = json.loads(next(directory.glob("*-request.json")).read_text())["payload"]
        for key, arm in receipt["opaque_to_condition"].items():
            self.assertEqual(request["predictions"][key]["text"], original[arm]["prediction"]["text"])

    def test_blinding_does_not_open_reference_or_call_judge_before_lock(self):
        called = []
        with self.assertRaises(PairedEvaluationError):
            self.store.evaluate(self.pair["pair_id"], lambda _: called.append("reference"),
                                lambda _: called.append("judge"))
        self.assertEqual(called, [])

    def test_wrong_or_missing_response_ids_reject_without_evaluation(self):
        self.store.lock(self.pair["pair_id"])
        for labels in (("without_history", "with_history"), ("answer_1",)):
            with self.subTest(labels=labels):
                with self.assertRaises(PairedEvaluationError):
                    self.store.evaluate(self.pair["pair_id"], lambda _: self.reference,
                        lambda _: {"scores": {key: {} for key in labels}}, retry_failed=True)
                self.assertFalse(self.store.get(self.pair["pair_id"])["evaluated"])

    def test_order_is_repeatable_across_explicit_failed_evaluation_retry(self):
        self.store.lock(self.pair["pair_id"])
        seen = []
        def failed(payload):
            seen.append(deepcopy(payload))
            raise RuntimeError("Invented evaluator failure")
        with self.assertRaises(PairedEvaluationError):
            self.store.evaluate(self.pair["pair_id"], lambda _: self.reference, failed)
        self.store.evaluate(self.pair["pair_id"], lambda _: self.reference,
            lambda payload: (seen.append(deepcopy(payload)) or self.judge(payload)), retry_failed=True)
        self.assertEqual(seen[0], seen[1])

    def test_text_only_correct_answer_has_unavailable_structured_coverage(self):
        self.fixture.pair = self.pair = self.store.create({**self.pair["contract"], "case_id": "text-only-fixture"})
        for arm, text in zip(ARMS, ("Alpha diagnosis.", "Beta diagnosis.")):
            self.store.save_prediction(self.pair["pair_id"], arm,
                self.fixture.prediction(arm, text=text, leading=None, candidates=[]))
        self.store.lock(self.pair["pair_id"])
        result = self.store.evaluate(self.pair["pair_id"], lambda _: self.reference, self.judge)
        self.assertEqual(result["scores"][ARMS[1]]["category"], "correct")
        for score in result["scores"].values():
            self.assertIsNone(score["candidate_coverage"])
            self.assertIn("no structured target mapping", score["candidate_coverage_reason"])

    def test_explicit_structured_miss_still_has_false_coverage(self):
        claim = {"target_id": "other", "role": "cause", "polarity": "affirmed"}
        self.fixture.pair = self.pair = self.store.create({**self.pair["contract"], "case_id": "mapped-miss-fixture"})
        for arm in ARMS:
            self.store.save_prediction(self.pair["pair_id"], arm,
                self.fixture.prediction(arm, leading=claim, candidates=[claim]))
        self.store.lock(self.pair["pair_id"])
        result = self.store.evaluate(self.pair["pair_id"], lambda _: self.reference)
        for score in result["scores"].values():
            self.assertEqual(score["category"], "incorrect")
            self.assertIs(score["candidate_coverage"], False)

    def test_saved_mapping_and_provider_receipts_are_checked_on_read(self):
        self.store.lock(self.pair["pair_id"])
        self.store.evaluate(self.pair["pair_id"], lambda _: self.reference, self.judge)
        self.assertEqual(self.store.evaluation(self.pair["pair_id"])["scores"][ARMS[1]]["category"], "correct")
        directory = self.root / self.pair["pair_id"] / "semantic_reviews"
        paths = {suffix: next(directory.glob("*-" + suffix + ".json"))
                 for suffix in ("blinding", "request", "response")}
        originals = {name: path.read_bytes() for name, path in paths.items()}
        for change in ("missing", "mapping", "request", "response"):
            with self.subTest(change=change):
                if change == "missing": paths["blinding"].unlink()
                else:
                    name = "blinding" if change == "mapping" else change
                    value = json.loads(originals[name])
                    if change == "mapping":
                        value["opaque_to_condition"] = {"answer_1": "without_history"}
                        value["blinding_sha256"] = digest({k: v for k, v in value.items() if k != "blinding_sha256"})
                    elif change == "request": value["payload"]["target_id"] = "changed"
                    else: value["response"] = {"scores": {}}
                    paths[name].write_text(json.dumps(value))
                with self.assertRaises(PairedEvaluationError): self.store.evaluation(self.pair["pair_id"])
                for name, path in paths.items(): path.write_bytes(originals[name])


if __name__ == "__main__":
    unittest.main()
