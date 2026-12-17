"""Invented fixtures exercise controller transport, never live providers."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from tests import test_study_learning as fixtures
from v3.learning_prompt_packing import VERSION as PACKING_VERSION
from v3.learning_transport import VERSION
from v3.model_contracts import digest
from v3.providers import completion_request_body
from v3.study_learning import StudyLearningError
from scripts.prepare_learning_cost_benchmark import REPRESENTATION_VERSION


class SelectedFixture:
    def __init__(self, admission):
        self.admission = admission

    def resolve(self, learning, plan_id):
        return deepcopy(self.admission)


class LearningTransportIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.StudyLearningTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.model = {"actor": "astra", "provider": "openai", "model_id": "fixture-model"}
        self.plan = self.f.plan()
        self.first = self.f.store.run_next(self.plan["plan_id"], self.f.call)
        self.original_version_path = (self.f.store.root / self.plan["plan_id"] / "versions" /
                                      (self.first["knowledge"]["version_id"] + ".json"))
        self.original_version = self.original_version_path.read_bytes()
        content = {"schema_version": 1, "kind": "experimental_learning_transport_admission",
                   "transport_version": VERSION, "packing_version": PACKING_VERSION,
                   "instruction_version": REPRESENTATION_VERSION, "experimental_only": True,
                   "full_study_accuracy_established": False, "plan_id": self.plan["plan_id"],
                   "plan_sha256": self.plan["plan_sha256"],
                   "start_version_id": self.first["knowledge"]["version_id"],
                   "start_completed_reports": 1, "model_identity": self.f.model,
                   "created_at": "fixture-only", "completed_prefix_sha256": digest(self.first["knowledge"]["processed_report_ids"]),
                   "ordered_reports_sha256": digest(self.plan["reports"]), "roles": self.plan["roles"],
                   "roles_sha256": digest(self.plan["roles"]), "dataset_sha256": digest(self.plan["dataset"]),
                   "benchmark_evidence": {"provider_body_template": {
                       **completion_request_body({"models": {"astra": self.f.model}}, "astra", {}),
                       "input": None}},
                   "review": {"reviewer": "fixture", "decision": "approve_experimental_transport", "reason": "Isolated controller test."},
                   "selection_scope": "fixture-only", "limitations": ["Not an actual approval."]}
        self.admission = {**content, "sha256": digest(content)}
        self.selection = SelectedFixture(self.admission)
        self.f.store.transport_store = self.selection
        self.configuration = {"models": {"astra": deepcopy(self.f.model)}}
        self.wire_calls = []

    def builder(self, actor, task):
        return completion_request_body(self.configuration, actor, task)

    def caller(self, actor, stage, wire):
        self.wire_calls.append(deepcopy(wire))
        saved = [json.loads(path.read_text()) for path in
                 (self.f.store.root / self.plan["plan_id"] / "attempts").glob("*/*-request.json")]
        self.assertTrue(any(row.get("wire_task") == wire for row in saved),
                        "Original and wire tasks must be durable before provider entry")
        packet = self.f.call(actor, stage, wire["task"])
        packet["request"] = self.builder(actor, wire)
        packet["response"]["scripted"] = False
        return packet

    def run_next(self, **kwargs):
        return self.f.store.run_next(self.plan["plan_id"], self.caller,
                                     request_body_builder=self.builder, **kwargs)

    def test_opt_in_preserves_originals_and_records_transport_lineage(self):
        result = self.run_next()
        self.assertEqual(result["progress"]["completed_reports"], 2)
        self.assertEqual(self.original_version_path.read_bytes(), self.original_version)
        self.assertEqual(self.f.store._plan(self.plan["plan_id"]), self.plan)
        requests = [json.loads(p.read_text()) for p in
                    (self.f.store.root / self.plan["plan_id"] / "attempts").glob("*/*-request.json")]
        legacy = [r for r in requests if "wire_task" not in r]
        compact = [r for r in requests if "wire_task" in r]
        self.assertEqual(len(legacy), 2)
        self.assertEqual(len(compact), 2)
        for row in compact:
            self.assertNotEqual(row["cache_key"], row["logical_cache_key"])
            self.assertEqual(row["task"]["context"]["complete_historical_reports"],
                             row["wire_task"]["task"]["context"]["complete_historical_reports"])
            self.assertEqual(json.loads(row["expected_body"]["input"]), row["wire_task"])
            self.assertTrue(all(type(v) is dict for v in row["task"]["context"]["prior_note_ids"].values()))
            self.assertTrue(all(type(v) is int for v in row["wire_task"]["task"]["context"]["prior_note_ids"].values()))
        lineage = result["knowledge"]["transport_lineage"]
        self.assertEqual(len(lineage), 1)
        self.assertEqual(lineage[0]["completed_report_number"], 2)
        self.assertEqual(lineage[0]["admission_sha256"], self.admission["sha256"])
        self.assertEqual(len(lineage[0]["role_receipt_sha256s"]), 2)
        view = self.f.store.status(self.plan["plan_id"])
        self.assertEqual(view["request_transport"]["start_completed_reports"], 1)
        self.assertEqual(view["request_transport"]["latest_attempt_admission_sha256"], self.admission["sha256"])
        self.assertEqual(self.f.store.list_versions(self.plan["plan_id"])[-1]["transport_lineage"], lineage)

    def test_known_failure_reuses_exact_compact_receipt_without_fallback(self):
        roles = []
        def fail_second(actor, stage, wire):
            roles.append(wire["task"]["context"]["role"]["id"])
            if len(roles) == 2:
                error = RuntimeError("synthetic returned error")
                error.response = {"http_status": 429}
                raise error
            return self.caller(actor, stage, wire)
        with self.assertRaises(StudyLearningError):
            self.f.store.run_next(self.plan["plan_id"], fail_second, request_body_builder=self.builder)
        result = self.run_next(resume=True)
        self.assertEqual(result["progress"]["cached_calls"], 1)
        self.assertEqual(result["progress"]["provider_calls"], 1)
        self.assertEqual(result["progress"]["completed_reports"], 2)
        self.assertEqual(len(self.wire_calls), 2)
        self.selection.admission = None
        with self.assertRaisesRegex(StudyLearningError, "transport changed"):
            self.run_next()
        self.assertEqual(len(self.wire_calls), 2)

    def test_changed_model_stops_before_provider(self):
        self.configuration["models"]["astra"]["model_id"] = "changed-model"
        with self.assertRaises(StudyLearningError):
            self.run_next()
        self.assertFalse(self.wire_calls)
        self.assertEqual(self.f.store.status(self.plan["plan_id"])["progress"]["completed_reports"], 1)

    def test_invalid_quote_is_saved_but_never_accepted(self):
        def invalid(actor, stage, wire):
            packet = self.caller(actor, stage, wire)
            packet["data"]["notes"][0]["quote"] = "Invented quotation absent from source."
            return packet
        with self.assertRaises(StudyLearningError):
            self.f.store.run_next(self.plan["plan_id"], invalid, request_body_builder=self.builder)
        state = self.f.store.status(self.plan["plan_id"])["progress"]
        attempt = self.f.store.root / self.plan["plan_id"] / "attempts" / state["attempt_id"]
        request = json.loads(next(attempt.glob("*-request.json")).read_text())
        self.assertTrue(list(attempt.glob("*-response.json")))
        self.assertFalse((self.f.store.root / self.plan["plan_id"] / "accepted" / (request["cache_key"] + ".json")).exists())
        self.assertEqual(state["completed_reports"], 1)
        self.assertEqual(state["unconfirmed_calls"], 0)

    def test_body_or_model_mismatch_is_saved_and_rejected(self):
        def mismatch(actor, stage, wire):
            packet = self.caller(actor, stage, wire)
            packet["request"]["model"] = "wrong-model"
            return packet
        with self.assertRaises(StudyLearningError):
            self.f.store.run_next(self.plan["plan_id"], mismatch, request_body_builder=self.builder)
        state = self.f.store.status(self.plan["plan_id"])["progress"]
        self.assertEqual(state["completed_reports"], 1)
        self.assertEqual(state["unconfirmed_calls"], 0)

    def test_wrong_served_model_is_saved_and_rejected(self):
        def mismatch(actor, stage, wire):
            packet = self.caller(actor, stage, wire)
            packet["response"]["model"] = "wrong-served-model"
            return packet
        with self.assertRaises(StudyLearningError):
            self.f.store.run_next(self.plan["plan_id"], mismatch, request_body_builder=self.builder)
        self.assertEqual(self.f.store._state(self.plan)["completed_reports"], 1)

    def test_boolean_integer_body_alias_is_not_an_exact_request(self):
        def changed(actor, stage, wire):
            packet = self.caller(actor, stage, wire)
            packet["request"]["store"] = 0
            return packet
        with self.assertRaises(StudyLearningError):
            self.f.store.run_next(self.plan["plan_id"], changed, request_body_builder=self.builder)
        self.assertEqual(self.f.store._state(self.plan)["completed_reports"], 1)

    def test_revision_uses_original_id_and_preserves_old_version(self):
        def revise(actor, stage, wire):
            packet = self.caller(actor, stage, wire)
            note_id = next(iter(wire["task"]["context"]["prior_note_ids"]))
            packet["data"]["revisions"] = [{"previous_note_id": note_id,
                                              "replacement_note_index": 0,
                                              "reason": "New supplied report refines this fixture note."}]
            return packet
        result = self.f.store.run_next(self.plan["plan_id"], revise, request_body_builder=self.builder)
        self.assertTrue(result["knowledge"]["role_states"]["general"]["revisions"])
        self.assertEqual(self.original_version_path.read_bytes(), self.original_version)

    def test_unknown_call_requires_explicit_retry_and_keeps_transport(self):
        def unknown(*_):
            raise TimeoutError("synthetic unknown")
        with self.assertRaises(StudyLearningError):
            self.f.store.run_next(self.plan["plan_id"], unknown, request_body_builder=self.builder)
        with self.assertRaisesRegex(StudyLearningError, "acknowledgement"):
            self.run_next(resume=True)
        self.assertFalse(self.wire_calls)
        result = self.run_next(resume=True, retry_unconfirmed=True)
        self.assertEqual(result["progress"]["completed_reports"], 2)
        self.assertEqual(result["progress"]["transport_admission_sha256"], self.admission["sha256"])
        self.assertEqual(result["progress"]["unconfirmed_calls"], 0)

    def test_source_bound_citation_repair_uses_original_logical_identity(self):
        def invalid(actor, stage, wire):
            packet = self.caller(actor, stage, wire)
            packet["data"]["notes"][0]["quote"] = "Wrong citation."
            return packet
        with self.assertRaises(StudyLearningError):
            self.f.store.run_next(self.plan["plan_id"], invalid, request_body_builder=self.builder)
        state = self.f.store._state(self.plan)
        folder = self.f.store.root / self.plan["plan_id"] / "attempts" / state["attempt_id"]
        request_path = next(folder.glob("*-request.json"))
        request = json.loads(request_path.read_text())
        report = request["task"]["context"]["complete_historical_reports"][0]
        repair = self.f.store.record_citation_repair(self.plan["plan_id"],
            rejected_attempt_id=state["attempt_id"], rejected_call_id=request_path.name.removesuffix("-request.json"),
            note_index=0, field="narr_accp", start=0, end=len(report["narratives"]["narr_accp"]))
        self.assertEqual(repair["base_cache_key"], request["logical_cache_key"])
        result = self.run_next(resume=True)
        self.assertEqual(result["progress"]["completed_reports"], 2)
        self.assertTrue(any("citation_repair" in t["task"]["context"] for t in self.wire_calls))

    def test_changed_selection_during_response_stops_and_retains_raw(self):
        def changed(actor, stage, wire):
            packet = self.caller(actor, stage, wire)
            self.selection.admission["sha256"] = "b" * 64
            return packet
        with self.assertRaises(StudyLearningError):
            self.f.store.run_next(self.plan["plan_id"], changed, request_body_builder=self.builder)
        state = self.f.store._state(self.plan)
        attempt = self.f.store.root / self.plan["plan_id"] / "attempts" / state["attempt_id"]
        self.assertTrue(list(attempt.glob("*-response.json")))
        self.assertEqual(state["completed_reports"], 1)
        with self.assertRaises(StudyLearningError):
            self.run_next(resume=True)

    def test_selected_transport_without_builder_never_calls(self):
        with self.assertRaisesRegex(StudyLearningError, "request builder"):
            self.f.store.run_next(self.plan["plan_id"], self.caller)
        self.assertFalse(self.wire_calls)


if __name__ == "__main__":
    unittest.main()
