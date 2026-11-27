from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from v3.cases import CaseError, CaseStore, demo_case
from v3.engine import RunError, ScriptedProviders, run


class CaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.calls = []
        def execute(narrative, **kwargs):
            self.calls.append({"narrative": narrative, **deepcopy(kwargs)})
            return run(narrative, **kwargs)
        self.store = CaseStore(self.temporary.name, executor=execute)
        self.fixture = demo_case()
        self.case = self.store.create_case(self.fixture["label"])

    def tearDown(self):
        self.temporary.cleanup()

    def append(self, index, expected=None):
        head = self.case["current_stage_id"] if expected is None else expected
        self.case = self.store.append_stage(self.case["case_id"], self.fixture["stages"][index]["evidence"], head)
        return self.case

    def test_create_is_case_free_and_does_not_execute_a_provider(self):
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.case["current_stage_id"])
        self.assertEqual(self.case["stages"], [])
        self.assertEqual(self.case["baseline_decision"]["selected_action"], "collect_additional_evidence")
        for state in self.case["original_specialist_baselines"]:
            self.assertEqual(state["observations"], [])
            self.assertIsNone(state["numerical"]["posterior"])

    def test_staged_workflow_uses_only_available_evidence_and_original_prior(self):
        self.append(0)
        first = deepcopy(self.case["stages"][0])
        self.assertEqual(first["run"]["bayesian"]["evidence"], {"warning": "yes"})
        self.assertNotIn(self.fixture["stages"][1]["evidence"][0]["text"], self.calls[0]["narrative"])
        self.assertEqual(first["run"]["explanation_graph"]["roots"], ["reported_warning"])
        for assessment in first["run"]["assessments"]:
            self.assertNotIn("bus-voltage indication falls below its normal range", assessment["observations"])
        self.append(1)
        second = self.case["stages"][1]
        self.assertEqual(second["run"]["bayesian"]["evidence"], {"warning": "yes", "low_voltage": "yes"})
        self.assertAlmostEqual(second["run"]["bayesian"]["prior"]["electrical_fault"], 0.25)
        self.assertAlmostEqual(second["run"]["bayesian"]["posterior"]["electrical_fault"], 0.19125 / 0.27565)
        self.assertEqual(self.case["stages"][0], first)
        self.assertEqual(second["run"]["case_memory"]["previous_bayesian"], first["run"]["bayesian"])
        memory_index = next(i for i, event in enumerate(second["run"]["events"]) if event["stage"] == "case_memory")
        coordinator_index = next(i for i, event in enumerate(second["run"]["events"]) if event["stage"] == "coordinate")
        self.assertLess(memory_index, coordinator_index)
        old_update = next(u for u in first["run"]["specialist_updates"] if u["role"] == "electrical")
        new_update = next(u for u in second["run"]["specialist_updates"] if u["role"] == "electrical")
        self.assertEqual(new_update["before"]["numerical"]["posterior"], old_update["after"]["numerical"]["posterior"])
        self.assertEqual(second["run"]["events"][-1]["stage"], "decision")
        self.assertTrue(second["comparison"]["action_changed"])

    def test_duplicate_id_and_normalized_text_do_not_create_stage_or_call(self):
        self.append(0)
        head, count = self.case["current_stage_id"], len(self.calls)
        duplicate = deepcopy(self.fixture["stages"][0]["evidence"][0])
        duplicate["id"] = "different-id-same-observation"
        duplicate["text"] = "  " + duplicate["text"].upper().replace(" ", "  ") + "  "
        result = self.store.append_stage(self.case["case_id"], [duplicate], head)
        self.assertEqual(result["append_result"]["status"], "no_new_evidence")
        self.assertEqual(result["current_stage_id"], head)
        self.assertEqual(len(result["stages"]), 1)
        self.assertEqual(len(self.calls), count)
        conflict = {"id": self.fixture["stages"][0]["evidence"][0]["id"], "text": "Conflicting content"}
        with self.assertRaises(CaseError):
            self.store.append_stage(self.case["case_id"], [conflict], head)

    def test_repeated_old_observation_is_applied_once_with_new_evidence(self):
        self.append(0)
        both = deepcopy(self.fixture["stages"][0]["evidence"] + self.fixture["stages"][1]["evidence"])
        self.case = self.store.append_stage(self.case["case_id"], both, self.case["current_stage_id"])
        stage = self.case["stages"][-1]
        self.assertEqual(stage["duplicate_count"], 1)
        self.assertEqual(stage["new_evidence_count"], 1)
        self.assertEqual(len(stage["cumulative_evidence"]), 2)
        self.assertEqual(stage["run"]["shared_inverse_receipt"]["evidence_application_count"], 1)
        self.assertAlmostEqual(stage["run"]["bayesian"]["posterior"]["electrical_fault"], 0.19125 / 0.27565)

    def test_stale_head_and_model_drift_fail_before_execution(self):
        with self.assertRaises(CaseError):
            self.store.append_stage(self.case["case_id"], self.fixture["stages"][0]["evidence"], "0" * 32)
        self.append(0)
        count = len(self.calls)
        with self.assertRaises(CaseError):
            self.store.append_stage(self.case["case_id"], self.fixture["stages"][1]["evidence"], None)
        changed = deepcopy(self.case["bindings"])
        changed["numerical_model_sha256"] = "changed"
        with patch.object(self.store, "_current_bindings", return_value=changed):
            with self.assertRaisesRegex(CaseError, "changed"):
                self.store.append_stage(self.case["case_id"], self.fixture["stages"][1]["evidence"], self.case["current_stage_id"])
        self.assertEqual(len(self.calls), count)

    def test_immutable_stages_survive_restart_and_detect_tampering(self):
        self.append(0)
        stage_file = Path(self.temporary.name) / self.case["case_id"] / "stages" / (self.case["current_stage_id"] + ".json")
        before = stage_file.read_bytes()
        self.append(1)
        self.assertEqual(stage_file.read_bytes(), before)
        reopened = CaseStore(self.temporary.name).get_case(self.case["case_id"])
        self.assertEqual(reopened, self.store.get_case(self.case["case_id"]))
        self.assertEqual(len(reopened["stages"]), 2)
        stage_file.write_bytes(before + b" ")
        with self.assertRaisesRegex(CaseError, "integrity"):
            CaseStore(self.temporary.name).get_case(self.case["case_id"])

    def test_separate_cases_cannot_receive_each_others_previous_state(self):
        self.append(0)
        self.append(1)
        other = self.store.create_case("Another independent case")
        other = self.store.append_stage(other["case_id"], self.fixture["stages"][0]["evidence"], None)
        update = next(u for u in other["stages"][0]["run"]["specialist_updates"] if u["role"] == "electrical")
        self.assertIsNone(update["before"]["numerical"]["posterior"])
        self.assertEqual(other["stages"][0]["run"]["case_memory"]["case_id"], other["case_id"])
        self.assertIsNone(other["stages"][0]["run"]["case_memory"]["previous_bayesian"])

    def test_failed_run_records_attempt_without_advancing_case(self):
        calls = []
        def fail(*args, **kwargs):
            calls.append(1)
            raise RunError("Injected provider failure", partial={"status": "failed", "events": []})
        failing = CaseStore(self.temporary.name, executor=fail)
        with self.assertRaises(CaseError) as caught:
            failing.append_stage(self.case["case_id"], self.fixture["stages"][0]["evidence"], None)
        saved = failing.get_case(self.case["case_id"])
        self.assertIsNone(saved["current_stage_id"])
        self.assertEqual(saved["stages"], [])
        self.assertEqual(len(saved["failed_attempts"]), 1)
        self.assertEqual(saved["failed_attempts"][0]["attempt_id"], caught.exception.attempt_id)
        self.assertEqual(len(calls), 1)
        self.append(0)
        self.assertEqual(len(self.case["stages"]), 1)
        self.assertEqual(len(self.case["failed_attempts"]), 1)

    def test_latest_state_survives_a_temporarily_unselected_role(self):
        captured = []
        def sparse_executor(narrative, **kwargs):
            context = kwargs["case_context"]
            captured.append(deepcopy(context))
            role = "avionics" if context["stage_index"] == 2 else "electrical"
            after = deepcopy(context["previous_specialist_states"][role])
            after["observations"] = [narrative]
            return {"status": "completed", "events": [], "bayesian": {"posterior": {}, "status": "unavailable"},
                    "specialist_updates": [{"role": role, "after": after}]}
        store = CaseStore(self.temporary.name, executor=sparse_executor)
        case = store.create_case("Changing routes", mode="live")
        for index in range(1, 4):
            case = store.append_stage(case["case_id"], [{"id": str(index), "text": "Observation " + str(index)}], case["current_stage_id"])
        self.assertEqual(captured[2]["previous_specialist_states"]["electrical"]["observations"], ["Observation 1"])
        self.assertEqual(case["stages"][-1]["decision"]["status"], "unavailable")

    def test_concurrent_expected_head_allows_only_one_execution(self):
        results, errors = [], []
        barrier = threading.Barrier(2)
        def worker():
            barrier.wait()
            try:
                results.append(self.store.append_stage(self.case["case_id"], self.fixture["stages"][0]["evidence"], None))
            except CaseError as error:
                errors.append(error)
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
