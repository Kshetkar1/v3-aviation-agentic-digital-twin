"""Whole-report learning, paired locks and scientific evaluation, without APIs."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.research import ResearchError, ResearchStore, demo_dataset, digest, learn_reports, validate_dataset
from v3.research_model import default_model, infer_observations, decision_analysis


def local_stage(model, observations, knowledge, condition, case_label, previous_stage=None):
    inference = infer_observations(model, observations, knowledge["prior"])
    return {"status": "completed", "synthetic": True, "condition": condition,
            "case_label": case_label, "inference": inference,
            "decision": decision_analysis(model, inference),
            "routing": {"decisions": [{"actor": "Fable", "roles": ["electrical", "avionics"]},
                                       {"actor": "Astra", "roles": ["electrical", "maintenance"]}],
                        "selected_roles": ["electrical", "avionics", "maintenance", "general"]},
            "observations": deepcopy(observations), "knowledge_version": knowledge["version"],
            "previous_posterior": previous_stage["inference"]["posterior"] if previous_stage else None,
            "before": {"text": "Synthetic candidate statements before numerical inference."},
            "after": {"text": "Synthetic numerical result; no physical validation."},
            "events": []}


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def store(self, **kwargs):
        return ResearchStore(self.root, runner=kwargs.pop("runner", local_stage), **kwargs)

    def test_complete_report_learning_is_source_bound_and_query_blind(self):
        data = demo_dataset()
        learned = learn_reports(data)
        self.assertEqual(len(learned["receipts"]), 7)
        self.assertEqual(learned["counts"], {"healthy": 1, "supply_fault": 5, "indication_fault": 1})
        self.assertEqual(learned["with_history"]["prior"], {"healthy": .2, "supply_fault": .6, "indication_fault": .2})
        self.assertEqual(learned["without_history"]["sources"], [])
        self.assertEqual(learned["without_history"]["references"], learned["with_history"]["references"])
        self.assertFalse(learned["evaluation_references_seen_during_learning"])
        altered = deepcopy(data)
        altered["evaluation_references"] = {"INVALID": {"private": "should not affect learning"}}
        altered["cases"] = []
        self.assertEqual(learn_reports(altered), learned)
        for report, receipt in zip(data["training_reports"], learned["receipts"]):
            self.assertTrue(receipt["full_report"])
            self.assertEqual(receipt["full_character_count"], len(report["text"]))
            self.assertEqual(receipt["sha256"], digest(report["text"]))
            self.assertNotEqual(receipt["before_version"], receipt["after_version"])
            unselected = next(change for change in receipt["changes"] if change["role"] == "weather")
            self.assertEqual(unselected["before"], unselected["after"])

    def test_dataset_rejects_training_overlap_and_lost_source_support(self):
        data = demo_dataset()
        data["cases"][0]["case_id"] = data["training_reports"][0]["report_id"]
        with self.assertRaises(ResearchError):
            validate_dataset(data)
        data = demo_dataset()
        data["training_reports"][0]["text"] = "The original source annotation has been removed." * 3
        with self.assertRaises(ResearchError):
            validate_dataset(data)
        data = demo_dataset()
        data["cases"][0]["stages"][1]["evidence"][0]["id"] = data["cases"][0]["stages"][0]["evidence"][0]["id"]
        with self.assertRaises(ResearchError):
            validate_dataset(data)

    def test_predictions_lock_before_evaluation_and_restart_preserves_snapshots(self):
        from v3 import research
        actual_evaluate = research.evaluate_locked
        calls = []
        def check_stage(**kwargs):
            serialized = json.dumps(kwargs)
            self.assertNotIn("true_state", serialized)
            self.assertNotIn("evaluation_references", serialized)
            self.assertEqual(len(kwargs["observations"]), 1 if kwargs["previous_stage"] is None else 2)
            calls.append(deepcopy(kwargs))
            return local_stage(**kwargs)
        def check_evaluate(cases, references, model):
            directories = list(self.root.iterdir())
            self.assertEqual(len(directories), 1)
            package = json.loads((directories[0] / "locked_predictions.json").read_text())
            self.assertFalse(package["evaluation_references_included"])
            self.assertNotIn("true_state", json.dumps(package))
            self.assertTrue((directories[0] / "prediction_lock.json").exists())
            return actual_evaluate(cases, references, model)
        with patch.object(research, "evaluate_locked", check_evaluate):
            result = self.store(runner=check_stage).run_demo()
        self.assertEqual(len(calls), 12)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["split"]["ratio"], "70/30")
        for case in result["cases"]:
            left, right = case["arms"]["without_history"], case["arms"]["with_history"]
            self.assertNotEqual(left["knowledge_version"], right["knowledge_version"])
            for a, b in zip(left["stages"], right["stages"]):
                self.assertEqual(a["cumulative_evidence"], b["cumulative_evidence"])
                self.assertEqual(a["run"]["routing"], b["run"]["routing"])
        reloaded = ResearchStore(self.root).get(result["experiment_id"])
        self.assertEqual(reloaded, result)
        effects = {row["outcome"] for row in result["evaluation"]["comparisons"]}
        self.assertIn("helped", effects)
        self.assertIn("worse", effects)
        self.assertEqual(result["evaluation"]["summary"]["without_history"]["independent_cases"], 3)

    def test_failure_is_retained_without_fabricated_completion(self):
        good = self.store().run_demo()
        original = (self.root / good["experiment_id"] / "experiment.json").read_bytes()
        with self.assertRaises(ResearchError):
            self.store(runner=lambda **kwargs: {"status": "failed"}).run_demo()
        records = ResearchStore(self.root).list_experiments()
        failed = next(item for item in records if item["status"] == "failed")
        result = ResearchStore(self.root).get(failed["experiment_id"])
        self.assertFalse(result["completed_comparison"])
        self.assertFalse((self.root / failed["experiment_id"] / "evaluation.json").exists())
        self.assertEqual((self.root / good["experiment_id"] / "experiment.json").read_bytes(), original)
        with self.assertRaises(ResearchError):
            ResearchStore(self.root).report(failed["experiment_id"])

    def test_mutated_learning_snapshot_is_rejected(self):
        result = self.store().run_demo()
        path = self.root / result["experiment_id"] / "learning.json"
        corrupted = json.loads(path.read_text())
        corrupted["with_history"]["prior"]["supply_fault"] = 1
        path.write_text(json.dumps(corrupted))
        with self.assertRaises(ResearchError):
            ResearchStore(self.root).get(result["experiment_id"])

    def test_reports_use_saved_numbers_and_explicit_limits(self):
        result = self.store().run_demo()
        for part in ("p1", "p2", "p3", "p4", "combined"):
            html = ResearchStore(self.root).report(result["experiment_id"], part)
            self.assertIn("<!doctype html>", html)
            self.assertIn("INVENTED DEMONSTRATION", html)
            self.assertIn("<svg", html)
            self.assertIn("scientifically wrong", html)
            self.assertIn("three independent", html)
            self.assertNotIn("<script", html)
        with self.assertRaises(ValueError):
            self.store().report(result["experiment_id"], "bad")

    def test_new_case_reuses_saved_learning_after_restart_without_mutating_original(self):
        original = self.store().run_demo()
        directory = self.root / original["experiment_id"]
        before = {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}
        observations = deepcopy(demo_dataset()["cases"][0]["stages"][0]["evidence"])
        observations[0]["id"] = "new-query-indicator"
        observed = []
        def inspect_call(**kwargs):
            observed.append(deepcopy(kwargs))
            self.assertIsNone(kwargs["previous_stage"])
            self.assertNotIn("true_state", json.dumps(kwargs))
            self.assertEqual(kwargs["observations"], observations)
            return local_stage(**kwargs)
        restarted = ResearchStore(self.root, runner=inspect_call)
        result = restarted.predict_case(original["experiment_id"], "New synthetic case", observations)
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[0]["knowledge"]["prior"], original["learning"]["without_history"]["prior"])
        self.assertEqual(observed[1]["knowledge"]["prior"], original["learning"]["with_history"]["prior"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["evaluation"], {"status": "unavailable", "reason": "No reference supplied"})
        self.assertEqual(result, ResearchStore(self.root).get_prediction(original["experiment_id"], result["prediction_id"]))
        self.assertEqual(len(restarted.list_predictions(original["experiment_id"])), 1)
        self.assertEqual(before, {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()})

    def test_new_case_rejects_real_data_and_duplicates_before_execution(self):
        original = self.store().run_demo()
        calls = []
        store = ResearchStore(self.root, runner=lambda **kwargs: calls.append(kwargs))
        observations = demo_dataset()["cases"][0]["stages"][0]["evidence"]
        with self.assertRaises(ResearchError):
            store.predict_case(original["experiment_id"], "Invalid real query", observations, synthetic=False)
        with self.assertRaises(ValueError):
            store.predict_case(original["experiment_id"], "Repeated observation", observations * 2)
        with self.assertRaises(ResearchError):
            store.predict_case(original["experiment_id"], "", observations)
        self.assertEqual(calls, [])
        self.assertEqual(store.list_predictions(original["experiment_id"]), [])

    def test_failed_followup_is_preserved_and_tampering_is_detected(self):
        original = self.store().run_demo()
        store = ResearchStore(self.root, runner=lambda **kwargs: {"status": "failed"})
        observations = demo_dataset()["cases"][0]["stages"][0]["evidence"]
        with self.assertRaises(ResearchError) as caught:
            store.predict_case(original["experiment_id"], "Failed synthetic query", observations)
        prediction_id = caught.exception.prediction_id
        saved = store.get_prediction(original["experiment_id"], prediction_id)
        self.assertEqual(saved["status"], "failed")
        path = self.root / original["experiment_id"] / "followups" / (prediction_id + ".json")
        contents = json.loads(path.read_text())
        contents["record"]["status"] = "completed"
        path.write_text(json.dumps(contents))
        with self.assertRaises(ResearchError):
            store.get_prediction(original["experiment_id"], prediction_id)

    def test_calculation_reopens_inputs_results_and_sources_after_restart(self):
        observations = demo_dataset()["cases"][0]["stages"][0]["evidence"]
        prior = {"healthy": .2, "supply_fault": .6, "indication_fault": .2}
        result = self.store().run_calculation(default_model(), observations, prior, "synthetic", title="Saved bench calculation")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["title"], "Saved bench calculation")
        self.assertEqual(result["observations"], observations)
        self.assertEqual(result["prior"], prior)
        self.assertEqual(result["inference"]["prior"], prior)
        self.assertEqual(result["provider_calls"], 0)
        self.assertEqual(result["source"]["observations"][0]["source"], observations[0]["source"])
        self.assertEqual(result["admission"]["status"], "accepted")
        restarted = ResearchStore(self.root)
        self.assertEqual(restarted.get_calculation(result["calculation_id"]), result)
        self.assertEqual(restarted.list_calculations()[0]["calculation_id"], result["calculation_id"])
        self.assertEqual(restarted.list_experiments(), [])
        path = self.root / "calculations" / (result["calculation_id"] + ".json")
        previous_bytes = path.read_bytes()
        other = restarted.run_calculation(default_model(), observations, None, "synthetic")
        self.assertNotEqual(result["calculation_id"], other["calculation_id"])
        self.assertEqual(path.read_bytes(), previous_bytes)

    def test_rejected_calculation_is_saved_without_substituting_synthetic_result(self):
        with self.assertRaises(ResearchError) as caught:
            self.store().run_calculation(default_model(), [], None, "real")
        result = ResearchStore(self.root).get_calculation(caught.exception.calculation_id)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["synthetic"])
        self.assertEqual(result["evidence_kind"], "real")
        self.assertEqual(result["admission"]["status"], "rejected")
        self.assertIsNone(result["inference"])
        self.assertIsNone(result["decision"])
        self.assertIn("error", result)

    def test_nonfinite_calculation_input_preserves_valid_failure_json(self):
        observations = deepcopy(demo_dataset()["cases"][0]["stages"][0]["evidence"])
        observations[0]["value"] = float("nan")
        with self.assertRaises(ResearchError) as caught:
            self.store().run_calculation(default_model(), observations, None, "synthetic")
        result = self.store().get_calculation(caught.exception.calculation_id)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["observations"][0]["value"], {"invalid_nonfinite_number": "nan"})
        self.assertEqual(result["admission"]["status"], "execution_failed")
        json.dumps(result, allow_nan=False)

    def test_calculation_integrity_and_identifier_checks(self):
        result = self.store().run_calculation(default_model(), [], None, "synthetic")
        with self.assertRaises(ResearchError):
            self.store().get_calculation("../escape")
        path = self.root / "calculations" / (result["calculation_id"] + ".json")
        contents = json.loads(path.read_text())
        contents["record"]["inference"]["posterior"]["healthy"] = .99
        path.write_text(json.dumps(contents))
        with self.assertRaises(ResearchError):
            self.store().get_calculation(result["calculation_id"])
        self.assertEqual(self.store().list_calculations()[0]["status"], "unavailable")

    def test_report_numbers_preserve_near_one_uncertainty(self):
        from v3.research_reports import _number, _bars, _table
        self.assertEqual(_number(1.00000005), "1.00000005")
        self.assertNotEqual(_number(.99999997), "1")
        self.assertEqual(_number(1 - 1e-14), "<1")
        self.assertIn("&lt;1", _bars({"near certain": 1 - 1e-14}, "Saved probability"))
        self.assertIn("&lt;1", _table(["Probability"], [(_number(1 - 1e-14),)]))


if __name__ == "__main__":
    unittest.main()
