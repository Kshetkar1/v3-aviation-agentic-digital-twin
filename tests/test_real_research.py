"""Small invented records exercise storage boundaries, not aircraft accuracy."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from v3.real_cohort import prepare, digest
from v3.real_research import RealResearchError, RealResearchStore, prepare_package


class RealResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        sources = [{"archive": name, "sha256": letter * 64, "listed_date": "test release",
                    "bytes": 100, "mdb_sha256": letter * 64}
                   for name, letter in (("Pre2008.zip", "a"), ("avall.zip", "b"))]
        rows = [{"ev_id": "event-" + str(i), "aircraft_key": "1", "far_part": "121", "event_type": "ACC",
                 "event_year": 2000, "event_date": "2000-01-01", "source_archive": "Pre2008.zip",
                 "source_sha256": "a" * 64, "narrative_presence": dict.fromkeys(("narr_accp", "narr_accf", "narr_cause"), True)}
                for i in range(10)]
        self.cohort = prepare({"schema_version": 1, "sources": sources, "rows": rows}, "test-only-seed")
        self.training = {x["ev_id"] for x in self.cohort["partitions"]["historical_learning"]}
        self.reports = [{"ev_id": row["ev_id"], "aircraft_key": row["aircraft_key"],
                         "source_archive": row["source_archive"], "source_sha256": row["source_sha256"],
                         "narr_accp": "The crew reported smoke. Later investigation text is not approved.",
                         "narr_accf": "The electrical smoke event was reviewed.",
                         "narr_cause": "TRAINING_CAUSE" if row["ev_id"] in self.training else "SECRET_TEST_ANSWER"}
                        for row in rows]
        self.directory = prepare_package(self.cohort, iter(self.reports), self.temp.name)
        self.store = RealResearchStore(self.directory)

    def tearDown(self):
        self.temp.cleanup()

    def approve(self, task=None):
        task = task or self.store.list_tasks()[0]["task_id"]
        candidate = self.store.review_task(task)
        self.store.approve_task(task, {"reviewer": "test-only reviewer", "start": 0, "end": len(candidate["candidate_text"]),
                                     "cause_leakage_checked": True, "outcome_leakage_checked": True,
                                     "timing_checked": True, "timing_basis": "Invented test fixture only."})
        return task

    def test_complete_training_memory_and_no_test_answer_in_predictor_files(self):
        self.assertEqual(self.store.summary()["counts"]["learning_reports"], 7)
        self.assertEqual(len(self.store.list_tasks()), 3)
        for path in self.directory.rglob("*.json"):
            if "evaluator" not in path.parts:
                self.assertNotIn("SECRET_TEST_ANSWER", path.read_text())
        library = self.store._source("knowledge.json")
        self.assertEqual(library["role_states"]["general"]["updated_report_count"], 7)
        retrieved = self.store.retrieve("crew smoke", limit=2)
        self.assertEqual(len(retrieved["historical_reports"]), 2)
        self.assertTrue(all("TRAINING_CAUSE" in x for x in retrieved["historical_reports"]))

    def test_unreviewed_or_incomplete_review_never_runs(self):
        task = self.store.list_tasks()[0]["task_id"]
        with self.assertRaises(RealResearchError): self.store.run_pair(task, lambda x: self.fail("must not run"), ["shared reference"])
        with self.assertRaises(RealResearchError): self.store.approve_task(task, {"reviewer": "missing checks"})
        self.assertFalse((self.directory / "runs").exists())

    def test_pair_shares_inputs_and_only_treatment_gets_training_reports(self):
        task = self.approve(); seen = []
        def runner(request):
            seen.append(deepcopy(request))
            self.assertNotIn("SECRET_TEST_ANSWER", json.dumps(request))
            return {"status": "completed", "prediction": "test prediction", "bayesian_status": "unavailable"}
        result = self.store.run_pair(task, runner, ["shared engineering reference"], execution_settings={"temperature": 0})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(seen[0]["narrative"], seen[1]["narrative"])
        self.assertEqual(seen[0]["shared_references"], seen[1]["shared_references"])
        self.assertFalse(seen[0]["historical_reports"])
        self.assertTrue(seen[1]["historical_reports"])
        lock = self.directory / "runs" / result["run_id"] / "prediction_lock.json"
        self.assertTrue(lock.exists())
        self.assertFalse((lock.parent / "evaluation.json").exists())
        def evaluator(arms, reference):
            self.assertTrue(lock.exists())
            self.assertEqual(reference["narr_cause"], "SECRET_TEST_ANSWER")
            return {"evaluation": "test-only result"}
        evaluation = self.store.evaluate_pair(result["run_id"], evaluator)
        self.assertEqual(evaluation["scores"], {"evaluation": "test-only result"})
        with self.assertRaises(RealResearchError): self.store.evaluate_pair(result["run_id"], evaluator)

    def test_failed_execution_is_saved_without_fake_lock_or_evaluation(self):
        task = self.approve()
        def fail(request): raise RuntimeError("must not echo callback content")
        result = self.store.run_pair(task, fail, ["shared reference"])
        self.assertEqual(result["status"], "failed")
        directory = self.directory / "runs" / result["run_id"]
        self.assertFalse((directory / "prediction_lock.json").exists())
        self.assertNotIn("must not echo", (directory / "predictions.json").read_text())
        with self.assertRaises(RealResearchError): self.store.evaluate_pair(result["run_id"], lambda *args: {})

    def test_tampered_input_and_predictions_are_rejected(self):
        task = self.approve()
        result = self.store.run_pair(task, lambda request: {"status": "completed"}, ["shared reference"])
        path = self.directory / "runs" / result["run_id"] / "predictions.json"
        path.write_text(path.read_text() + " ")
        with self.assertRaises(RealResearchError): self.store.evaluate_pair(result["run_id"], lambda *args: {})
        candidate = self.directory / "candidates" / (task + ".json")
        candidate.write_text(candidate.read_text() + " ")
        with self.assertRaises(RealResearchError): self.store.review_task(task)

    def test_no_factual_narrative_requires_review_instead_of_using_final_summary(self):
        metadata = deepcopy(self.cohort)
        test_id = metadata["partitions"]["shared_test"][0]["ev_id"]
        reports = deepcopy(self.reports)
        next(x for x in reports if x["ev_id"] == test_id)["narr_accp"] = ""
        next(x for x in metadata["eligible_rows"] if x["ev_id"] == test_id)["narrative_presence"]["narr_accp"] = False
        metadata.pop("cohort_sha256")
        metadata["cohort_sha256"] = digest(metadata)
        directory = prepare_package(metadata, reports, self.temp.name)
        store = RealResearchStore(directory)
        candidate = next(store.review_task(task["task_id"]) for task in store.list_tasks()
                         if store.review_task(task["task_id"])["source"]["ev_id"] == test_id)
        self.assertEqual(candidate["candidate_text"], "")
        self.assertEqual(candidate["status"], "no_factual_input_review_required")

    def test_pilot_is_bounded_and_priced_only_from_supplied_estimates(self):
        task = self.approve()
        plan = self.store.pilot_plan([task])
        self.assertIsNone(plan["estimated_currency_units"])
        plan = self.store.pilot_plan([task], input_tokens_per_arm=1000, output_tokens_per_arm=100,
                                    input_price_per_million=2, output_price_per_million=10)
        self.assertAlmostEqual(plan["estimated_currency_units"], 0.006)
        self.assertFalse(plan["execution_started"])
        with self.assertRaises(RealResearchError): self.store.pilot_plan([task] * 11)


if __name__ == "__main__":
    unittest.main()
