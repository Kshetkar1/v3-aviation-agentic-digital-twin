"""Whole-study control tested with invented callbacks, no paid calls or cases."""
from copy import deepcopy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import json

from v3.model_contracts import digest
from v3.study_runner import StudyRunner, StudyRunnerError


def plan(mode="offline"):
    settings = {"offline_fixture": True, "same_for_both_arms": True}
    return {"study_id": "invented-study", "mode": mode,
            "learning_reports": [{"report_id": "learn-1", "event_id": "old-1", "source_sha256": "1" * 64},
                                 {"report_id": "learn-2", "event_id": "old-2", "source_sha256": "2" * 64}],
            "tasks": [{"task_id": "task-1", "case_id": "case-1", "event_id": "new-1", "target_id": "fault",
                       "task": {"task_type": "diagnosis", "question": "Which fault?", "observation_cutoff": "Initial clue",
                                "forecast_event": None, "forecast_horizon": None},
                       "narrative": "An invented warning appeared.", "observations_sha256": digest("An invented warning appeared."),
                       "reviewed": True}],
            "shared_settings": settings,
            "frozen": {"dataset_sha256": "a" * 64, "shared_settings_sha256": digest(settings),
                       "source_policy_sha256": "b" * 64, "shared_model_sha256": "c" * 64,
                       "baseline_table_sha256": None, "initial_history_knowledge_sha256": "d" * 64,
                       "initial_history_table_sha256": None}}


def prediction(status="completed"):
    return {"status": status, "leading": {"target_id": "fault", "role": "cause", "polarity": "affirmed"} if status == "completed" else None,
            "candidates": [], "probabilities": {}, "probability_kind": "none", "text": "Invented prediction."}


class StudyRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runner = StudyRunner(Path(self.temp.name).resolve())
        self.calls = []

    def learn(self, report, context):
        self.calls.append(("learn", report["report_id"], context))
        self.assertNotIn("tasks", context)
        return {"knowledge_sha256": digest(report["report_id"]), "table_sha256": None,
                "receipt": {"report_id": report["report_id"], "fixture": True}}

    def predict(self, task, arm, context):
        self.calls.append(("predict", arm, context))
        self.assertTrue(context["fresh_context"])
        self.assertIsNone(context["previous_test_outputs"])
        return prediction()

    def reference(self, contract):
        self.calls.append(("reference", contract["case_id"]))
        pairs = self.runner.pairs.list_pairs("invented-study")
        self.assertTrue(all(p["locked"] for p in pairs))
        return {"task_type": "diagnosis", "reviewed": True, "scorable": True,
                "accepted_targets": ["fault"], "contradicted_targets": [], "answer_space_complete": False,
                "binary_labels": {"fault": True}, "categorical_target": None, "horizon": None,
                "source_receipt": {"source_id": "invented-only"}, "text": "An invented reference, loaded after lock."}

    def step(self, identity, **updates):
        args = {"learning_step": self.learn, "predictor": self.predict, "reference_loader": self.reference,
                "readiness": lambda p, phase, state: {"ready": True, "reasons": []}}
        args.update(updates)
        return self.runner.run_step(identity, **args)

    def test_learning_then_pair_then_reference_with_frozen_history_and_fresh_context(self):
        identity = self.runner.prepare(plan())["sha256"]
        self.assertEqual(self.calls, [])
        for _ in range(5): state = self.step(identity)
        self.assertEqual(state["status"], "completed")
        self.assertEqual([c[0] for c in self.calls], ["learn", "learn", "predict", "predict", "reference"])
        self.assertEqual(self.calls[1][2]["knowledge_sha256"], digest("learn-1"))
        without, with_history = self.calls[2][2]["provenance"], self.calls[3][2]["provenance"]
        self.assertIsNone(without["knowledge_sha256"])
        self.assertEqual(with_history["knowledge_sha256"], digest("learn-2"))
        self.assertNotEqual(without["fresh_context_id"], with_history["fresh_context_id"])
        self.assertEqual(without["observations_sha256"], with_history["observations_sha256"])
        self.step(identity)
        self.assertEqual(len(self.calls), 5)

    def test_task_answers_overlap_and_unreviewed_inputs_are_rejected_at_prepare(self):
        for mutation in ("answer", "overlap", "unreviewed", "changed_clue"):
            value = plan()
            if mutation == "answer": value["tasks"][0]["answer"] = "No!"
            elif mutation == "overlap": value["tasks"][0]["event_id"] = "old-1"
            elif mutation == "unreviewed": value["tasks"][0]["reviewed"] = False
            else: value["tasks"][0]["narrative"] = "Changed"
            with self.assertRaises(StudyRunnerError): self.runner.prepare(value)

    def test_readiness_and_monetary_budget_block_real_callbacks(self):
        identity = self.runner.prepare(plan("live"))["sha256"]
        state = self.step(identity)
        self.assertEqual(state["status"], "blocked")
        self.assertEqual(self.calls, [])
        budget = {"currency": "USD", "limit": 2, "spent": 0, "next_operation_maximum": 1, "authorized": True}
        state = self.step(identity, budget=budget, readiness=lambda *args: {"ready": False, "reasons": ["Unreviewed coding"]})
        self.assertEqual(state["status"], "blocked")
        self.assertEqual(self.calls, [])
        self.step(identity, budget=budget)
        self.step(identity, budget=budget)
        state = self.step(identity, budget=budget)
        self.assertEqual(state["status"], "blocked")
        self.assertEqual(len(self.calls), 2)

    def test_pause_requested_during_step_saves_checkpoint_then_stops_next_call(self):
        identity = self.runner.prepare(plan())["sha256"]
        def stop_after(report, context):
            result = self.learn(report, context)
            self.runner.request_pause(identity)
            return result
        state = self.step(identity, learning_step=stop_after)
        self.assertEqual(state["status"], "paused")
        self.assertEqual(state["learning_index"], 1)
        self.step(identity)
        self.assertEqual(len(self.calls), 1)
        self.runner.resume(identity)
        self.step(identity)
        self.assertEqual([c[1] for c in self.calls], ["learn-1", "learn-2"])

    def test_unknown_prediction_stops_until_explicit_retry_and_keeps_prior_arm(self):
        identity = self.runner.prepare(plan())["sha256"]
        for _ in range(3): self.step(identity)
        def unknown(*args): raise TimeoutError("Potentially billed")
        with self.assertRaises(StudyRunnerError): self.step(identity, predictor=unknown)
        count = len(self.calls)
        self.step(identity)
        self.assertEqual(len(self.calls), count)
        self.runner.resume(identity)
        with self.assertRaisesRegex(StudyRunnerError, "acknowledgement"): self.step(identity)
        self.step(identity, retry_unconfirmed=True)
        self.step(identity)
        self.assertEqual([c[1] for c in self.calls if c[0] == "predict"], ["without_history", "with_history"])
        self.assertEqual(self.runner.status(identity)["status"], "completed")

    def test_terminal_failed_prediction_is_saved_then_study_waits_for_resume(self):
        identity = self.runner.prepare(plan())["sha256"]
        self.step(identity); self.step(identity)
        state = self.step(identity, predictor=lambda *args: prediction("failed"))
        self.assertEqual(state["status"], "failed")
        saved = self.runner.pairs.get(state["pair_ids"][0])
        self.assertEqual(saved["predictions"]["without_history"]["prediction"]["status"], "failed")
        self.step(identity)
        self.assertEqual(len(self.calls), 2)
        self.runner.resume(identity)
        self.step(identity); self.step(identity)
        self.assertEqual(self.runner.status(identity)["status"], "completed")

    def test_stop_does_not_discard_saved_learning_or_restart_it(self):
        identity = self.runner.prepare(plan())["sha256"]
        self.step(identity)
        self.runner.request_stop(identity)
        self.assertEqual(self.step(identity)["status"], "stopped")
        self.assertEqual(len(self.calls), 1)
        self.runner.resume(identity)
        self.step(identity)
        self.assertEqual(self.calls[-1][1], "learn-2")

    def test_prediction_saved_before_checkpoint_failure_is_not_called_again(self):
        identity = self.runner.prepare(plan())["sha256"]
        self.step(identity); self.step(identity)
        original = self.runner._persist
        calls = []
        def fail_once(state):
            calls.append(1)
            if len(calls) == 2: raise OSError("interrupted checkpoint")
            return original(state)
        with patch.object(self.runner, "_persist", side_effect=fail_once):
            with self.assertRaises(StudyRunnerError): self.step(identity)
        self.runner.resume(identity)
        self.step(identity)
        self.assertEqual([c[1] for c in self.calls if c[0] == "predict"], ["without_history", "with_history"])

    def test_checkpoint_tampering_is_not_silently_restarted(self):
        identity = self.runner.prepare(plan())["sha256"]
        self.step(identity)
        path = self.runner.io.root / "study_states" / (identity + ".json")
        value = json.loads(path.read_text())
        value["learning_index"] = 0
        path.write_text(json.dumps(value))
        with self.assertRaises(StudyRunnerError): self.step(identity)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
