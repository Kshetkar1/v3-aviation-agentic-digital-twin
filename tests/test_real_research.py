"""Small invented records exercise storage boundaries, not aircraft accuracy."""
from copy import deepcopy
import json
import hashlib
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def retrieval_fixture(self):
        """Two aircraft per invented event exercise whole-event exclusion."""
        source = {"archive": "avall.zip", "sha256": "a" * 64, "listed_date": "test",
                  "bytes": 1, "mdb_sha256": "b" * 64}
        sources = [source, {**source, "archive": "Pre2008.zip"}]
        rows = [{"ev_id": "retrieval-" + str(i), "aircraft_key": str(j), "far_part": "121", "event_type": "ACC",
                 "event_year": 2020, "event_date": "2020-01-01", "source_archive": "avall.zip",
                 "source_sha256": "a" * 64, "narrative_presence": dict.fromkeys(("narr_accp", "narr_accf", "narr_cause"), True)}
                for i in range(10) for j in (1, 2)]
        first = prepare({"schema_version": 1, "sources": sources, "rows": rows}, "retrieval-test")
        training = sorted(x["ev_id"] for x in first["partitions"]["historical_learning"])
        for row in rows:
            if row["ev_id"] == training[0]: row["event_date"] = "2020-06-01"
            elif row["ev_id"] == training[1]: row["event_date"] = "2020-07-01"
            elif row["ev_id"] == training[2]: row["event_date"] = "2020-05-01"
        cohort = prepare({"schema_version": 1, "sources": sources, "rows": rows}, "retrieval-test")
        reports = []
        for row in rows:
            own = row["ev_id"] == training[0]
            reports.append({"ev_id": row["ev_id"], "aircraft_key": row["aircraft_key"],
                            "source_archive": row["source_archive"], "source_sha256": row["source_sha256"],
                            "narr_accp": "marker " * 100 if own else "marker other words and details",
                            "narr_accf": "Complete secondary factual field.",
                            "narr_cause": "TRAINING_CAUSE" if row["ev_id"] in training else "SECRET_HELDOUT_CAUSE"})
        directory = prepare_package(cohort, reports, self.temp.name)
        return RealResearchStore(directory), training

    def test_retrieval_excludes_all_aircraft_of_top_matching_event(self):
        store, training = self.retrieval_fixture()
        unfiltered = store.retrieve("marker", limit=2)
        self.assertEqual({r["source"]["ev_id"] for r in unfiltered["receipts"]}, {training[0]})
        filtered = store.retrieve("marker", limit=20, exclude_event_ids=[training[0]])
        self.assertNotIn(training[0], {r["source"]["ev_id"] for r in filtered["receipts"]})
        self.assertEqual(filtered["candidate_counts"]["excluded_event_reports"], 2)
        self.assertEqual(filtered["candidate_counts"]["eligible_reports"], 12)
        self.assertEqual(filtered["excluded_event_ids"], [training[0]])
        self.assertNotEqual(unfiltered["filtered_pool_sha256"], filtered["filtered_pool_sha256"])
        self.assertIn("TRAINING_CAUSE", filtered["historical_reports"][0])
        self.assertNotIn("SECRET_HELDOUT_CAUSE", json.dumps(filtered))

    def test_date_cutoff_excludes_same_date_and_future_before_scoring(self):
        store, training = self.retrieval_fixture()
        result = store.retrieve("marker", limit=20, before_event_date="2020-06-01")
        dates = [store.learning_report(r["report_id"])["event_date"] for r in result["receipts"]]
        self.assertTrue(dates)
        self.assertTrue(all(date < "2020-06-01" for date in dates))
        self.assertEqual(result["candidate_counts"]["excluded_date_reports"], 4)
        self.assertEqual(result["candidate_counts"]["eligible_reports"], 10)
        self.assertEqual(result["before_event_date"], "2020-06-01")
        self.assertEqual(result["cohort_sha256"], store.manifest["cohort_sha256"])
        self.assertIn("publication", result["chronology_basis"])

    def test_filtered_corpus_recomputes_term_statistics(self):
        store, training = self.retrieval_fixture()
        result = store.retrieve("marker", limit=20, exclude_event_ids=[training[0]], before_event_date="2020-06-01")
        allowed = [row for row in store._source("knowledge.json")["reports"]
                   if row["source"]["ev_id"] not in training[:2]]
        self.assertEqual(len(allowed), 10)
        frequency = sum(row["token_counts"].get("marker", 0) > 0 for row in allowed)
        for receipt in result["receipts"]:
            index = next(row for row in allowed if row["report_id"] == receipt["report_id"])
            expected = math.log1p(len(allowed) / (1 + frequency)) * index["token_counts"]["marker"] / index["token_count"]
            self.assertAlmostEqual(receipt["score"], expected)

    def test_retrieval_empty_filtered_pool_has_no_fallback(self):
        store, training = self.retrieval_fixture()
        with self.assertRaises(RealResearchError): store.retrieve("marker", exclude_event_ids=training)
        with self.assertRaises(RealResearchError): store.retrieve("marker", before_event_date="2019-01-01")
        with self.assertRaises(RealResearchError): store.retrieve("unmatched_unique_query", exclude_event_ids=[training[0]])
        with self.assertRaises(RealResearchError): store.retrieve("marker", max_characters=1)

    def test_retrieval_filter_validation_rejects_ambiguous_ids_dates_and_queries(self):
        for ids in ["event-1", {"event-1"}, ["../event"], ["event/1"], [""], [True], [None], ["évent"], ["a" * 101]]:
            with self.subTest(ids=ids):
                with self.assertRaises(RealResearchError): self.store.retrieve("smoke", exclude_event_ids=ids)
        for date in [True, 20200101, "2020-1-1", "2020-02-30", "2020-01-01T00:00:00", "", "../2020-01-01"]:
            with self.subTest(date=date):
                with self.assertRaises(RealResearchError): self.store.retrieve("smoke", before_event_date=date)
        with self.assertRaises(RealResearchError): self.store.retrieve({"narr_cause": "not an observation"})

    def test_query_tokens_come_only_from_supplied_observation_and_no_test_sources_are_read(self):
        store, training = self.retrieval_fixture()
        from v3.real_research import _tokens
        original_source = store._source
        paths = []
        def read(relative):
            paths.append(relative)
            self.assertFalse(relative.startswith(("candidates/", "evaluator/")))
            return original_source(relative)
        with patch.object(store, "_source", side_effect=read), patch("v3.real_research._tokens", wraps=_tokens) as tokenize:
            result = store.retrieve("marker", exclude_event_ids=[training[0]], before_event_date="2020-06-01")
        tokenize.assert_called_once_with("marker")
        self.assertNotIn("SECRET_HELDOUT_CAUSE", json.dumps(result))
        self.assertTrue(all(r["whole_report"] for r in result["receipts"]))
        self.assertFalse(any("candidate" in path for path in paths))

    def test_retrieval_rejects_index_reference_outside_training_before_read(self):
        store, _ = self.retrieval_fixture()
        knowledge = store._source("knowledge.json")
        knowledge["reports"][0]["file"] = "evaluator/references.json"
        knowledge.pop("knowledge_sha256")
        knowledge["knowledge_sha256"] = digest(knowledge)
        data = json.dumps(knowledge, ensure_ascii=False, sort_keys=True, indent=2).encode()
        (store.directory / "knowledge.json").write_bytes(data)
        store.manifest["files"]["knowledge.json"] = hashlib.sha256(data).hexdigest()
        with self.assertRaises(RealResearchError): store.retrieve("marker")


if __name__ == "__main__":
    unittest.main()
