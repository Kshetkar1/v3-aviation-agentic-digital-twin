"""Injected study integration uses invented inputs and no provider network."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from v3.engine import ScriptedProviders, demo
from v3.model_contracts import digest
from v3.study_service import StudyService, StudyServiceError, history_context


RID = "report-" + "a" * 24


class Studies:
    def get(self, identity):
        return {"study_id": identity, "package_id": "a" * 32, "config_sha256": "c" * 64,
                "task_type": "diagnosis", "question": "Which explanation is supported?", "forecast_horizon": None,
                "dataset": {"manifest_sha256": "b" * 64}}


class Source:
    manifest = {"package_id": "a" * 32, "manifest_sha256": "b" * 64}
    approved = True
    reference_reads = 0

    def list_tasks(self):
        return [{"task_id": "task-example", "review_status": "approved" if self.approved else "unreviewed", "event_date": "2000-01-01"}]

    def latest_review(self, identity):
        return {"approved": self.approved, "review_sha256": "f" * 64,
                "source": {"ev_id": "test-event"}, "observation_text": demo()["narrative"],
                "review": {"timing_basis": "Only the initial invented observations"}}

    def _source(self, relative):
        if relative != "evaluator/references.json": raise AssertionError(relative)
        self.reference_reads += 1
        return [{"task_id": "task-example", "narr_cause": "Invented reference, not a real cause.",
                 "cause_sha256": digest("Invented reference, not a real cause.")}]


class Learning:
    def __init__(self):
        self.knowledge = None
        self.calls = 0
        self.plan = {"plan_id": "learn-id", "study_id": "study", "study_config_sha256": "c" * 64,
                     "plan_sha256": "d" * 64, "dataset": {"manifest_sha256": "b" * 64},
                     "model_identity": {"actor": "astra", "provider": "openai", "model_id": "fixture"},
                     "reports": [{"report_id": RID, "source": {"ev_id": "learn-event"}, "report_sha256": "8" * 64}]}

    def status(self, identity):
        return {"plan": deepcopy(self.plan), "progress": {"completed_reports": 1 if self.knowledge else 0},
                "knowledge": deepcopy(self.knowledge), "events": []}

    def run_next(self, identity, call, **kwargs):
        assert kwargs["max_reports"] == 1
        self.calls += 1
        note = {"text": "An invented historical lesson.", "report_id": RID, "quote": "Historical fixture quote",
                "quote_fields": ["narr_accp"], "status": "model_interpretation_not_independently_verified"}
        self.knowledge = {"version_id": "e" * 64, "processed_report_ids": [RID],
                          "report_receipt": {"report_id": RID},
                          "role_states": {"general": {"after": {"notes": [note]}, "limitations": ["Fixture only"],
                                                      "limitation_sources": [{"report_id": RID, "text": "Fixture only"}]}}}
        return self.status(identity)

    def get_version(self, identity, version):
        assert version == self.knowledge["version_id"]
        return deepcopy(self.knowledge)

    def request_stop(self, identity): pass


class StudyServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.source, self.learning = Source(), Learning()
        self.service = StudyService(Path(self.temp.name).resolve(), Studies(), self.learning, self.source)
        self.settings = {"mode": "offline", "task_scope": "full_study", "shared_references": [],
                         "source_policy_sha256": "1" * 64, "shared_model_sha256": "2" * 64}

    def test_preparation_never_reads_references_and_no_reviewed_tasks_blocks(self):
        self.assertTrue(self.service.catalog("study")["ready_for_preparation"])
        self.assertEqual(self.source.reference_reads, 0)
        self.source.approved = False
        with self.assertRaisesRegex(StudyServiceError, "No reviewed"):
            self.service.prepare("study", "learn-id", self.settings)
        self.assertEqual(self.source.reference_reads, 0)

    def test_one_report_then_actual_engine_both_conditions_then_locked_reference(self):
        prepared = self.service.prepare("study", "learn-id", self.settings)
        identity = prepared["plan"]["sha256"]
        self.assertEqual(self.source.reference_reads, 0)
        for index in range(4):
            result = self.service.run_step(identity, ScriptedProviders(), budget=None,
                                          readiness=lambda *args: {"ready": True, "reasons": []})
            if index < 3: self.assertEqual(self.source.reference_reads, 0)
        self.assertEqual(result["state"]["status"], "completed")
        self.assertEqual(self.learning.calls, 1)
        self.assertEqual(self.source.reference_reads, 1)
        self.assertEqual(len(result["raw_runs"]), 2)
        runs = {r["condition"]: r["result"] for r in result["raw_runs"]}
        self.assertNotIn("historical_learning", runs["without_history"])
        self.assertEqual(runs["with_history"]["historical_learning"]["knowledge_version"], "e" * 64)
        self.assertEqual(runs["with_history"]["task"]["question"], Studies().get("study")["question"])
        self.assertTrue(result["events"])
        evaluation = self.service.runner.pairs.evaluation(result["state"]["pair_ids"][0])
        self.assertTrue(all(score["category"] == "pending_review" for score in evaluation["scores"].values()))

    def test_existing_learning_checkpoint_is_not_processed_again(self):
        self.learning.run_next("learn-id", None, max_reports=1)
        prepared = self.service.prepare("study", "learn-id", self.settings)
        self.assertEqual(prepared["plan"]["plan"]["learning_reports"], [])
        self.service.run_step(prepared["plan"]["sha256"], ScriptedProviders(), budget=None,
                              readiness=lambda *args: {"ready": True, "reasons": []})
        self.assertEqual(self.learning.calls, 1)

    def test_live_provider_and_missing_budget_remain_gated(self):
        settings = {**self.settings, "mode": "live"}
        prepared = self.service.prepare("study", "learn-id", settings)
        with self.assertRaisesRegex(StudyServiceError, "provider differs"):
            self.service.run_step(prepared["plan"]["sha256"], ScriptedProviders(), budget=None,
                                  readiness=lambda *args: {"ready": True, "reasons": []})
        self.assertEqual(self.learning.calls, 0)

    def test_history_selection_keeps_caveats_and_full_notebook(self):
        self.learning.run_next("learn-id", None, max_reports=1)
        version = deepcopy(self.learning.knowledge)
        packet, receipt = history_context(version, "An unrelated current clue.")
        self.assertEqual(packet["role_states"]["general"]["limitations"], ["Fixture only"])
        self.assertEqual(receipt["included_note_count"], 1)
        self.assertEqual(version, self.learning.knowledge)

    def test_large_notebook_is_bounded_with_whole_notes_and_omission_receipts(self):
        self.learning.run_next("learn-id", None, max_reports=1)
        version = deepcopy(self.learning.knowledge)
        original = version["role_states"]["general"]["after"]["notes"][0]
        version["role_states"]["general"]["after"]["notes"] = [
            {**original, "text": "Lesson " + str(i), "quote": "Historical fixture quote " + str(i)} for i in range(80)]
        packet, receipt = history_context(version, "Current clue")
        self.assertEqual(receipt["total_note_count"], 80)
        self.assertEqual(receipt["included_note_count"], 24)
        self.assertEqual(len(receipt["omitted_note_ids"]), 56)
        self.assertEqual(len(version["role_states"]["general"]["after"]["notes"]), 80)
        self.assertLess(receipt["context_bytes"], 1000000)

    def test_pause_during_actual_engine_preserves_partial_without_marking_failed_prediction(self):
        prepared = self.service.prepare("study", "learn-id", self.settings)
        identity = prepared["plan"]["sha256"]
        self.service.run_step(identity, ScriptedProviders(), budget=None,
                              readiness=lambda *args: {"ready": True, "reasons": []})
        service = self.service
        class StopProvider(ScriptedProviders):
            def complete(self, actor, stage, task):
                result = super().complete(actor, stage, task)
                service.request_pause(identity)
                return result
        result = service.run_step(identity, StopProvider(), budget=None,
                                  readiness=lambda *args: {"ready": True, "reasons": []})
        self.assertEqual(result["state"]["status"], "paused")
        self.assertEqual(result["raw_runs"][-1]["status"], "cancelled")
        self.assertEqual(len(result["pairs"][0]["predictions"]), 0)
        self.assertEqual(self.source.reference_reads, 0)

    def test_text_semantic_evaluation_is_frozen_after_lock_and_does_not_change_probabilities(self):
        settings = {**self.settings, "semantic_evaluator": {"provider": "offline", "model_id": "fixture-judge",
                    "prompt_version": "paired_semantic_review_v1"},
                    "semantic_reference_review": {"approved": True, "reviewer": "Offline reviewer", "scope": "Invented text comparison"}}
        prepared = self.service.prepare("study", "learn-id", settings)
        identity = prepared["plan"]["sha256"]
        calls = []
        def judge(payload):
            self.assertEqual(self.source.reference_reads, 1)
            self.assertTrue(all(p["locked"] for p in self.service.runner.pairs.list_pairs()))
            calls.append(payload)
            scores = {}
            for arm, prediction in payload["predictions"].items():
                scores[arm] = {"status": "reviewed", "category": "partly_correct", "reason": "Offline semantic fixture",
                               "evidence_quotes": [{"source": "prediction", "quote": prediction["text"][:30]},
                                                   {"source": "reference", "quote": payload["reference"]["text"]}]}
                prediction["probabilities"]["fixture"] = 1  # Mutating an injected copy cannot change saved output.
            return {"scores": scores}
        def map_prediction(task, raw):
            return {"leading": None, "candidates": [], "probabilities": {"fixture": .25}, "probability_kind": "binary"}
        for index in range(4):
            result = self.service.run_step(identity, ScriptedProviders(), budget=None,
                                          readiness=lambda *args: {"ready": True, "reasons": []},
                                          prediction_mapper=map_prediction, semantic_matcher=judge)
            if index < 3: self.assertEqual(calls, [])
        self.assertEqual(len(calls), 1)
        pair_id = result["state"]["pair_ids"][0]
        saved = self.service.runner.pairs.get(pair_id)
        self.assertTrue(all(p["prediction"]["probabilities"] == {"fixture": .25} for p in saved["predictions"].values()))
        evaluation = self.service.runner.pairs.evaluation(pair_id)
        self.assertTrue(all(s["category"] == "partly_correct" for s in evaluation["scores"].values()))
        self.assertTrue(all(not s["probability_metrics"] for s in evaluation["scores"].values()))

    def test_semantic_callback_does_not_approve_unreviewed_text_by_itself(self):
        settings = {**self.settings, "semantic_evaluator": {"provider": "offline", "model_id": "fixture-judge",
                    "prompt_version": "paired_semantic_review_v1"}}
        prepared = self.service.prepare("study", "learn-id", settings)
        calls = []
        for _ in range(4):
            result = self.service.run_step(prepared["plan"]["sha256"], ScriptedProviders(), budget=None,
                readiness=lambda *args: {"ready": True, "reasons": []}, semantic_matcher=lambda payload: calls.append(payload))
        self.assertEqual(calls, [])
        scores = self.service.runner.pairs.evaluation(result["state"]["pair_ids"][0])["scores"]
        self.assertTrue(all(s["category"] == "pending_review" for s in scores.values()))

    def test_injected_table_update_is_attached_and_next_table_identity_changes(self):
        from tests.test_model_parameters import snapshot, contract, context, event, update_args
        from v3.table_updates import update_parameter_snapshot
        c = contract()
        previous = snapshot(c=c, source=context("initial-only"))
        original_get = self.service.studies.get
        self.service.studies.get = lambda identity: {**original_get(identity), "question": c["question"]}
        settings = {**self.settings, "model_contract": c, "history_parameter_snapshot": previous}
        prepared = self.service.prepare("study", "learn-id", settings)
        seen = []
        def updater(report, version, parent):
            seen.append(parent["sha256"])
            return update_parameter_snapshot(parent, [event(parent, report["event_id"], report_id=report["report_id"])], **update_args(parent))
        result = self.service.run_step(prepared["plan"]["sha256"], ScriptedProviders(), budget=None,
            readiness=lambda *args: {"ready": True, "reasons": []}, table_updater=updater)
        self.assertEqual(seen, [previous["sha256"]])
        self.assertNotEqual(result["state"]["history_table_sha256"], previous["sha256"])
        receipt = result["state"]["learning_receipts"][0]["receipt"]
        self.assertTrue(receipt["probability_parameters_learned"])
        self.assertEqual(receipt["table_update"]["method"], "beta_dirichlet_event_counts")

    def test_table_updater_without_explicit_initial_table_is_blocked_before_learning(self):
        prepared = self.service.prepare("study", "learn-id", self.settings)
        with self.assertRaisesRegex(StudyServiceError, "explicit initial history table"):
            self.service.run_step(prepared["plan"]["sha256"], ScriptedProviders(), budget=None,
                readiness=lambda *args: {"ready": True, "reasons": []}, table_updater=lambda *args: {})
        self.assertEqual(self.learning.calls, 0)

    def policy_fixture(self):
        from tests.test_model_parameters import snapshot, contract, context, update_args
        from v3.table_updates import population_identity
        c = contract()
        previous = snapshot(c=c, source=context("initial-only"))
        original_get = self.service.studies.get
        self.service.studies.get = lambda identity: {**original_get(identity), "question": c["question"]}
        package = {"model": deepcopy(previous["model"]), "review": {"status": "reviewed", "reviewer": "Offline reviewer",
                   "scope": "Fixture algebra only", "parameter_sources": ["parameter-snapshot:" + previous["sha256"]]}}
        policy = {"approved": True, "reviewer": "Offline policy reviewer", "scope": "Offline update checks",
                  "model_contract_sha256": c["sha256"], "initial_snapshot_sha256": previous["sha256"],
                  "population_sha256": population_identity(c), "source_policy_sha256": previous["source_context"]["policy_sha256"],
                  "formula": "beta_dirichlet_event_counts", "prior_strengths": update_args(previous)["prior_strengths"],
                  "coding_method": update_args(previous)["coding_review"]["method"]}
        settings = {**self.settings, "source_policy_sha256": policy["source_policy_sha256"], "model_contract": c,
                    "history_parameter_snapshot": previous, "history_admitted_model": package, "table_update_policy": policy}
        return previous, package, settings

    def test_approved_policy_creates_new_exact_admission_without_mutating_original(self):
        from tests.test_model_parameters import event, update_args
        from v3.table_updates import update_parameter_snapshot
        previous, package, settings = self.policy_fixture()
        original = deepcopy(package)
        prepared = self.service.prepare("study", "learn-id", settings)
        policy = prepared["plan"]["plan"]["shared_settings"]["table_update_policy"]
        def updater(report, version, parent):
            return update_parameter_snapshot(parent, [event(parent, report["event_id"], report_id=report["report_id"])], **update_args(parent))
        result = self.service.run_step(prepared["plan"]["sha256"], ScriptedProviders(), budget=None,
            readiness=lambda *args: {"ready": True, "reasons": []}, table_updater=updater)
        updated_id = result["state"]["history_table_sha256"]
        receipt = self.service.io._read("table_admissions", digest({"snapshot": updated_id, "policy": policy["sha256"]}))
        self.assertEqual(receipt["method"], "validated_under_preapproved_update_policy")
        self.assertFalse(receipt["calibration_claim"])
        self.assertIn("parameter-snapshot:" + updated_id, receipt["package"]["review"]["parameter_sources"])
        self.assertNotEqual(updated_id, previous["sha256"])
        self.assertEqual(package, original)

    def test_policy_with_wrong_initial_hash_is_rejected_before_learning(self):
        _, _, settings = self.policy_fixture()
        settings["table_update_policy"]["initial_snapshot_sha256"] = "0" * 64
        with self.assertRaisesRegex(StudyServiceError, "policy differs"):
            self.service.prepare("study", "learn-id", settings)
        self.assertEqual(self.learning.calls, 0)

    def test_admission_factory_cannot_reuse_old_table_admission(self):
        from tests.test_model_parameters import event, update_args
        from v3.table_updates import update_parameter_snapshot
        from v3.study_runner import StudyRunnerError
        _, package, settings = self.policy_fixture()
        prepared = self.service.prepare("study", "learn-id", settings)
        def updater(report, version, parent):
            return update_parameter_snapshot(parent, [event(parent, report["event_id"], report_id=report["report_id"])], **update_args(parent))
        with self.assertRaises(StudyRunnerError):
            self.service.run_step(prepared["plan"]["sha256"], ScriptedProviders(), budget=None,
                readiness=lambda *args: {"ready": True, "reasons": []}, table_updater=updater,
                admission_factory=lambda *args: deepcopy(package))


if __name__ == "__main__": unittest.main()
