"""Invented isolated fixtures verify learning sequencing, not aviation claims."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.engine import ROLES
from v3.progress import RunCancelled
from v3.real_cohort import prepare, digest
from v3.real_research import prepare_package
from v3.studies import StudyStore
from v3.study_learning import (StudyLearningStore, StudyLearningError, StudyLearningBusy,
                               bounded_prior_context, _wire_bytes, PRIOR_CONTEXT_BYTES)


class StudyLearningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        sources = [{"archive": name, "sha256": letter * 64, "listed_date": "fixture",
                    "bytes": 1, "mdb_sha256": letter * 64}
                   for name, letter in (("Pre2008.zip", "a"), ("avall.zip", "b"))]
        rows = [{"ev_id": "event-" + str(i), "aircraft_key": "1", "far_part": "121", "event_type": "ACC",
                 "event_year": 2000, "event_date": "2000-01-" + str(i + 1).zfill(2),
                 "source_archive": "Pre2008.zip", "source_sha256": "a" * 64,
                 "narrative_presence": dict.fromkeys(("narr_accp", "narr_accf", "narr_cause"), True)} for i in range(10)]
        self.cohort = prepare({"schema_version": 1, "sources": sources, "rows": rows}, "study-learning-fixture")
        self.test_ids = {row["ev_id"] for row in self.cohort["partitions"]["shared_test"]}
        reports = [{"ev_id": row["ev_id"], "aircraft_key": "1", "source_archive": "Pre2008.zip", "source_sha256": "a" * 64,
                    "narr_accp": "Engine vibration was reported.", "narr_accf": "Complete historical factual narrative.",
                    "narr_cause": "PRIVATE_TEST_CAUSE" if row["ev_id"] in self.test_ids else "Recorded historical engine condition."} for row in rows]
        self.reports = reports
        self.package = prepare_package(self.cohort, reports, self.root / "packages")
        cohort_file = self.root / "cohorts" / "fixture" / "cohort.json"
        cohort_file.parent.mkdir(parents=True)
        cohort_file.write_text(json.dumps({"cohort": self.cohort}))
        self.studies = StudyStore(self.root / "studies", self.root / "packages")
        self.study = self.studies.create({"title": "Fixture study", "package_id": self.package.name,
                                          "task_type": "diagnosis", "question": "What may explain the observation?", "forecast_horizon": None})
        self.store = StudyLearningStore(self.studies, self.root / "learning", self.root / "cohorts")
        self.model = {"actor": "astra", "provider": "fixture-only", "model_id": "fixture-model"}
        self.calls = []

    def plan(self, **kwargs):
        return self.store.prepare(self.study["study_id"], ROLES, self.model, **kwargs)

    def call(self, actor, stage, task):
        self.calls.append(deepcopy(task))
        report = task["context"]["complete_historical_reports"][0]
        self.assertNotIn(report["source"]["ev_id"], self.test_ids)
        self.assertNotIn("PRIVATE_TEST_CAUSE", json.dumps(task))
        self.assertNotIn("current_narrative", task["context"])
        return {"data": {"notes": [{"text": "A source-bound lesson for " + report["report_id"],
                                     "report_id": report["report_id"], "quote": report["narratives"]["narr_accp"]}],
                          "limitations": ["Invented fixture only; no general rule is proved."]},
                "response": {"model": "fixture-model", "scripted": True,
                             "usage": {"input_tokens": 10, "output_tokens": 5}}}

    def test_prepare_uses_only_training_reports_and_never_calls_models(self):
        import v3.real_research as real
        reader = real._read
        seen = []
        def allowed(path):
            path = Path(path)
            self.assertNotIn("evaluator", path.parts)
            self.assertNotIn("candidates", path.parts)
            self.assertNotIn("reviews", path.parts)
            seen.append(path)
            return reader(path)
        with patch.object(real, "_read", side_effect=allowed), patch("v3.providers.LiveProviders", side_effect=AssertionError("no provider")):
            plan = self.plan()
            self.assertEqual(plan, self.plan())
        self.assertTrue(seen)
        self.assertEqual(plan["report_count"], 7)
        self.assertEqual(plan["provider_calls"], 0)
        self.assertEqual(set(plan["excluded_event_ids"]), self.test_ids)
        self.assertEqual(plan["reports"], sorted(plan["reports"], key=lambda r: (r["event_date"], r["report_id"])))
        self.assertNotIn("PRIVATE_TEST_CAUSE", json.dumps(plan))
        self.assertFalse(self.calls)
        self.assertEqual(self.store.status(plan["plan_id"])["progress"]["status"], "ready")

    def test_successive_batches_retain_prior_notes_and_do_not_repeat_completed_reports(self):
        plan = self.plan()
        first = self.store.run_next(plan["plan_id"], self.call, max_reports=1)
        v1 = deepcopy(first["knowledge"])
        file = self.root / "learning" / plan["plan_id"] / "versions" / (v1["version_id"] + ".json")
        original = file.read_bytes()
        second = self.store.run_next(plan["plan_id"], self.call, max_reports=1)
        v2 = second["knowledge"]
        self.assertEqual(v2["parent_version_id"], v1["version_id"])
        self.assertEqual(second["progress"]["completed_reports"], 2)
        self.assertEqual(v2["role_states"]["general"]["before"]["note_count"], 1)
        self.assertEqual(v2["role_states"]["general"]["after"]["note_count"], 2)
        self.assertEqual(v2["role_states"]["electrical"]["status"], "unchanged_no_selected_reports")
        self.assertEqual(v2["role_states"]["electrical"]["after"]["note_count"], 0)
        self.assertEqual(file.read_bytes(), original)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.calls[2]["context"]["prior_specialist_knowledge"]["note_count"], 1)
        third = self.store.run_next(plan["plan_id"], self.call, max_reports=20)
        self.assertEqual(third["progress"]["status"], "learning_complete")
        self.assertEqual(len(set(third["knowledge"]["processed_report_ids"])), 7)
        calls = len(self.calls)
        self.store.run_next(plan["plan_id"], self.call)
        self.assertEqual(len(self.calls), calls)
        for path in (self.root / "learning").rglob("*.json"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_failure_stops_and_explicit_resume_reuses_successful_role_receipts(self):
        plan = self.plan()
        def fail_second(actor, stage, task):
            if len(self.calls) == 1:
                error = RuntimeError("PRIVATE_PROVIDER_ERROR")
                error.response = {"model": "fixture-model", "usage": {"input_tokens": 10}}
                raise error
            return self.call(actor, stage, task)
        with self.assertRaises(StudyLearningError):
            self.store.run_next(plan["plan_id"], fail_second, max_reports=3)
        state = self.store.status(plan["plan_id"])["progress"]
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["completed_reports"], 0)
        self.assertTrue(state["resume_required"])
        self.assertNotIn("PRIVATE_PROVIDER_ERROR", json.dumps(state))
        with self.assertRaises(StudyLearningError): self.store.run_next(plan["plan_id"], self.call)
        result = self.store.run_next(plan["plan_id"], self.call, resume=True)
        self.assertEqual(result["progress"]["completed_reports"], 1)
        self.assertEqual(result["progress"]["cached_calls"], 1)
        self.assertEqual(result["progress"]["provider_calls"], 1)
        self.assertEqual(len(self.calls), 2)

    def test_unknown_provider_outcome_requires_separate_retry_acknowledgement(self):
        plan = self.plan()
        def unknown(*args):
            raise TimeoutError("PRIVATE_TIMEOUT")
        with self.assertRaises(StudyLearningError): self.store.run_next(plan["plan_id"], unknown)
        state = self.store.status(plan["plan_id"])["progress"]
        self.assertEqual(state["unconfirmed_calls"], 1)
        self.assertEqual(state["total_provider_calls"], 1)
        with self.assertRaisesRegex(StudyLearningError, "acknowledgement"):
            self.store.run_next(plan["plan_id"], self.call, resume=True)
        self.assertFalse(self.calls)
        result = self.store.run_next(plan["plan_id"], self.call, resume=True, retry_unconfirmed=True)
        self.assertEqual(result["progress"]["unconfirmed_calls"], 0)
        self.assertEqual(result["progress"]["total_provider_calls"], 3)

    def test_prior_limitations_remain_with_the_notes_and_reach_later_prompt(self):
        plan = self.plan()
        def qualified(actor, stage, task):
            packet = self.call(actor, stage, task)
            report = task["context"]["complete_historical_reports"][0]
            packet["data"]["limitations"] = ["Only applies to source " + report["report_id"]]
            return packet
        first = self.store.run_next(plan["plan_id"], qualified)
        caveat = first["knowledge"]["role_states"]["general"]["limitations"][0]
        second = self.store.run_next(plan["plan_id"], qualified)
        state = second["knowledge"]["role_states"]["general"]
        self.assertIn(caveat, state["limitations"])
        self.assertEqual(len(state["limitation_sources"]), 2)
        self.assertIn(caveat, self.calls[2]["context"]["prior_specialist_knowledge"]["limitations"])

    def test_empty_new_notes_preserve_prior_knowledge_and_record_no_change(self):
        plan = self.plan()
        first = self.store.run_next(plan["plan_id"], self.call)
        def no_new_notes(actor, stage, task):
            packet = self.call(actor, stage, task)
            packet["data"]["notes"] = []
            return packet
        second = self.store.run_next(plan["plan_id"], no_new_notes)
        state = second["knowledge"]["role_states"]["general"]
        self.assertEqual(state["status"], "no_new_supported_notes")
        self.assertEqual(state["before"]["note_count"], 1)
        self.assertEqual(state["after"]["notes"], first["knowledge"]["role_states"]["general"]["after"]["notes"])
        self.assertEqual(len(state["after"]["report_ids"]), 2)

    def test_checkpoint_published_before_progress_failure_is_not_reprocessed(self):
        plan = self.plan()
        original = self.store._save_state
        failed = False
        def storage_once(state):
            nonlocal failed
            if state["completed_reports"] == 1 and not failed:
                failed = True
                raise OSError("fixture progress write interruption")
            return original(state)
        with patch.object(self.store, "_save_state", side_effect=storage_once), self.assertRaises(StudyLearningError):
            self.store.run_next(plan["plan_id"], self.call)
        self.assertEqual(self.store.status(plan["plan_id"])["progress"]["completed_reports"], 1)
        self.assertEqual(len(self.calls), 2)
        next_batch = self.store.run_next(plan["plan_id"], self.call, resume=True)
        self.assertEqual(next_batch["progress"]["completed_reports"], 2)
        self.assertEqual(len(self.calls), 4)

    def test_stop_preserves_returned_work_and_resume_does_not_repeat_call(self):
        plan = self.plan()
        def stop(actor, stage, task):
            packet = self.call(actor, stage, task)
            self.store.request_stop(plan["plan_id"])
            return packet
        with self.assertRaises(RunCancelled): self.store.run_next(plan["plan_id"], stop)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.store.status(plan["plan_id"])["progress"]["status"], "cancelled")
        result = self.store.run_next(plan["plan_id"], self.call, resume=True)
        self.assertEqual(result["progress"]["completed_reports"], 1)
        self.assertEqual(result["progress"]["cached_calls"], 1)
        self.assertEqual(len(self.calls), 2)

    def test_plan_selection_rejects_unknown_and_excluded_sources(self):
        with self.assertRaises(StudyLearningError): self.plan(report_ids=["report-" + "a" * 24])
        plan = self.plan()
        source = plan["reports"][0]
        with self.assertRaises(StudyLearningError):
            self.plan(report_ids=[source["report_id"]], excluded_event_ids=[source["source"]["ev_id"]])
        limited = self.plan(excluded_event_ids=[source["source"]["ev_id"]])
        self.assertEqual(limited["report_count"], 6)
        self.assertNotIn(source["report_id"], [r["report_id"] for r in limited["reports"]])

    def test_forged_loader_or_changed_source_is_rejected_before_call(self):
        from v3.real_research import RealResearchStore
        actual = RealResearchStore(self.package)
        def forged(report_id):
            report = actual.learning_report(report_id)
            report["source"]["ev_id"] = next(iter(self.test_ids))
            return report
        invalid = StudyLearningStore(self.studies, self.root / "bad-learning", self.root / "cohorts", forged)
        with self.assertRaises(StudyLearningError): invalid.prepare(self.study["study_id"], ROLES, self.model)
        plan = self.plan()
        report_id = plan["reports"][0]["report_id"]
        file = self.package / "training" / (report_id + ".json")
        file.write_text(file.read_text() + " ")
        with self.assertRaises(StudyLearningError): self.store.run_next(plan["plan_id"], self.call)
        self.assertFalse(self.calls)

    def test_invalid_quote_never_enters_cumulative_knowledge(self):
        plan = self.plan()
        def invalid(actor, stage, task):
            packet = self.call(actor, stage, task)
            packet["data"]["notes"][0]["quote"] = "fabricated quote"
            return packet
        with self.assertRaises(StudyLearningError): self.store.run_next(plan["plan_id"], invalid)
        result = self.store.status(plan["plan_id"])
        self.assertIsNone(result["knowledge"])
        self.assertEqual(result["progress"]["completed_reports"], 0)
        receipts = list((self.root / "learning" / plan["plan_id"] / "attempts").rglob("*-response.json"))
        self.assertEqual(len(receipts), 1)

    def test_active_plan_lock_rejects_another_start_and_interruption_needs_resume(self):
        plan = self.plan()
        with self.store._lock(plan["plan_id"]):
            with self.assertRaises(StudyLearningBusy): self.store.run_next(plan["plan_id"], self.call)
        state = self.store._initial(plan)
        state["status"] = "running"
        self.store._save_state(state)
        self.assertEqual(self.store.status(plan["plan_id"])["progress"]["status"], "interrupted")
        with self.assertRaises(StudyLearningError): self.store.run_next(plan["plan_id"], self.call)
        self.assertFalse(self.calls)
        result = self.store.run_next(plan["plan_id"], self.call, resume=True)
        self.assertEqual(result["progress"]["completed_reports"], 1)

    def test_batch_bound_and_no_model_callback_are_rejected(self):
        plan = self.plan()
        for count in (0, -1, 21, True, "1"):
            with self.assertRaises(StudyLearningError): self.store.run_next(plan["plan_id"], self.call, max_reports=count)
        with self.assertRaises(StudyLearningError): self.store.run_next(plan["plan_id"], None)
        self.assertFalse(self.calls)

    def test_large_prior_context_is_bounded_deterministic_and_keeps_qualifiers(self):
        prior = {"after": {"notes": [], "note_count": 400, "report_ids": []},
                 "limitations": [], "limitation_sources": []}
        for i in range(400):
            report_id = "history-" + str(i)
            note = {"text": ("engine vibration " if i == 399 else "unrelated historical lesson ") + "x" * 1800,
                    "quote": "a full historical quotation " + str(i), "report_id": report_id}
            prior["after"]["notes"].append(note)
            prior["after"]["report_ids"].append(report_id)
            prior["limitation_sources"].append({"report_id": report_id, "text": "Source-specific uncertainty " + str(i)})
        report = {"narratives": {"narr_accp": "engine vibration", "narr_accf": "", "narr_cause": "engine"}}
        original = deepcopy(prior)
        context, receipt = bounded_prior_context(prior, report)
        self.assertEqual((context, receipt), bounded_prior_context(prior, report))
        self.assertLessEqual(_wire_bytes(context), PRIOR_CONTEXT_BYTES)
        self.assertGreater(context["omitted_note_count"], 0)
        self.assertEqual(context["notes"][0]["report_id"], "history-399")
        self.assertEqual(len(receipt["included_note_ids"]) + len(receipt["omitted_note_ids"]), 400)
        self.assertEqual(len(context["limitation_sources"]), context["included_note_count"])
        for source in context["limitation_sources"]:
            self.assertIn(source["text"], context["limitations"])
        self.assertEqual(prior, original)

    def test_large_cumulative_knowledge_keeps_all_notes_while_prompt_uses_subset(self):
        plan = self.plan()
        def many_notes(actor, stage, task):
            packet = self.call(actor, stage, task)
            note = packet["data"]["notes"][0]
            packet["data"]["notes"] = [dict(note, text=str(i) + " " + "x" * 1900) for i in range(24)]
            return packet
        result = self.store.run_next(plan["plan_id"], many_notes, max_reports=3)
        self.assertEqual(result["knowledge"]["role_states"]["general"]["after"]["note_count"], 72)
        selected = self.calls[4]["context"]["prior_specialist_knowledge"]
        self.assertEqual(selected["note_count"], 48)
        self.assertGreater(selected["omitted_note_count"], 0)
        self.assertLessEqual(_wire_bytes(selected), PRIOR_CONTEXT_BYTES)
        self.assertEqual(self.calls[4]["context"]["complete_historical_reports"][0]["report_id"], plan["reports"][2]["report_id"])
        for call in self.calls:
            self.assertLessEqual(_wire_bytes(call), 250000)
            from v3.real_research import RealResearchStore
            full = call["context"]["complete_historical_reports"][0]
            self.assertEqual(full, RealResearchStore(self.package).learning_report(full["report_id"]))

    def test_oversize_complete_report_stops_before_provider_without_truncation(self):
        reports = deepcopy(self.reports)
        for report in reports:
            if report["ev_id"] not in self.test_ids:
                report["narr_accp"] = "engine " + "\u03c9" * 50000
        package = prepare_package(self.cohort, reports, self.root / "packages")
        study = self.studies.create({"title": "Oversize source fixture", "package_id": package.name,
                                     "task_type": "diagnosis", "question": "What explains the observation?", "forecast_horizon": None})
        plan = self.store.prepare(study["study_id"], ROLES, self.model)
        with self.assertRaises(StudyLearningError):
            self.store.run_next(plan["plan_id"], self.call, max_reports=2)
        result = self.store.status(plan["plan_id"])
        self.assertFalse(self.calls)
        self.assertEqual(result["progress"]["provider_calls"], 0)
        self.assertEqual(result["progress"]["completed_reports"], 0)
        self.assertIn("No report was truncated", result["progress"]["reason"])


if __name__ == "__main__":
    unittest.main()
