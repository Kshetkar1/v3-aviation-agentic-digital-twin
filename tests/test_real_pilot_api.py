"""HTTP integration uses invented source records and no provider connections."""
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server
import test_real_pilot as fixtures


class RealPilotAPITests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.RealPilotTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.store_patch = patch.object(server, "real_pilot_store", return_value=self.fixture.store)
        self.store_patch.start()
        self.addCleanup(self.store_patch.stop)
        self.rollout_patch = patch.object(server, "pilot_rollout_store")
        self.rollout = self.rollout_patch.start()
        self.addCleanup(self.rollout_patch.stop)
        packet = self.fixture.store.stage_input(self.fixture.case_id, "initial")
        self.rollout.return_value.calculate.return_value = {
            "case_id": self.fixture.case_id, "stage_id": "initial", "provider_calls": 0,
            "provenance": packet["provenance"], "calculation": {"status": "computed_deterministic"}}
        self.runs_patch = patch.object(server, "RUNS", Path(self.fixture.directory) / "runs")
        self.runs_patch.start()
        self.addCleanup(self.runs_patch.stop)
        self.http = server.make_server(0)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.base = "http://127.0.0.1:" + str(self.http.server_port)

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=3)

    def request(self, path, body=None):
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with urlopen(req) as response:
                return response.status, json.load(response)
        except HTTPError as response:
            return response.code, json.load(response)

    def prepared_request(self):
        packet = self.fixture.store.stage_input(self.fixture.case_id, "initial")
        return {"mode": "live", "condition": "without_history", "historical_reports": [],
                "narrative": packet["narrative"],
                "input_source": {"case_id": packet["case_id"], "stage_id": packet["stage_id"],
                                 "contract_sha256": packet["provenance"]["contract_sha256"]}}

    def test_metadata_and_selected_stage_are_read_only_and_answer_free(self):
        with patch("v3.engine.run") as run:
            for path in ["/api/real-pilot/cases", "/api/real-pilot/cases/" + self.fixture.case_id,
                         "/api/real-pilot/cases/" + self.fixture.case_id + "/stages/initial"]:
                code, result = self.request(path)
                self.assertEqual(code, 200)
                text = json.dumps(result)
                for sentinel in ("ANSWER_KEY_SENTINEL", "OUTCOME_SENTINEL", "PRIVATE_FULL_REPORT", "LATER_SENTINEL"):
                    self.assertNotIn(sentinel, text)
            run.assert_not_called()

    def test_corrupt_case_list_returns_safe_structured_error(self):
        self.fixture.report_path.write_text("corrupt")
        code, result = self.request("/api/real-pilot/cases")
        self.assertEqual(code, 503)
        self.assertIn("error", result)
        self.assertNotIn(str(self.fixture.directory), result["error"])

    def test_saved_run_retains_server_verified_provenance(self):
        with patch("v3.engine.run", return_value={"mode": "live", "status": "completed", "events": []}) as run:
            code, result = self.request("/api/run", self.prepared_request())
        self.assertEqual(code, 200)
        run.assert_called_once()
        self.assertNotIn("input_source", run.call_args.kwargs)
        self.assertEqual(result["input_provenance"]["stage_id"], "initial")
        saved = json.loads((server.RUNS / (result["run_id"] + ".json")).read_text())
        self.assertEqual(saved["input_provenance"], result["input_provenance"])
        self.assertEqual(saved["physical_model_evidence"], self.rollout.return_value.calculate.return_value)
        self.assertNotIn("physical_model_evidence", run.call_args.kwargs)

    def test_changed_text_contract_demo_or_unconnected_history_never_calls_provider(self):
        original = self.prepared_request()
        variants = []
        for field, value in (("narrative", "Unverified replacement"), ("mode", "demo"), ("condition", "with_history")):
            request = json.loads(json.dumps(original)); request[field] = value; variants.append(request)
        request = json.loads(json.dumps(original)); request["input_source"]["contract_sha256"] = "0" * 64; variants.append(request)
        with patch("v3.engine.run") as run:
            for request in variants:
                code, result = self.request("/api/run", request)
                self.assertEqual(code, 400)
                self.assertIn("error", result)
            run.assert_not_called()

    def test_failed_stage_retains_verified_source_without_fabricated_success(self):
        failure = ValueError("Invented stage failure")
        failure.partial = {"status": "failed", "mode": "live", "events": []}
        with patch("v3.engine.run", side_effect=failure):
            code, result = self.request("/api/run", self.prepared_request())
        self.assertEqual(code, 400)
        self.assertEqual(result["partial"]["status"], "failed")
        self.assertEqual(result["partial"]["input_provenance"]["case_id"], self.fixture.case_id)
        self.assertEqual(result["partial"]["physical_model_evidence"]["provider_calls"], 0)

    def test_unexpected_failure_retains_source_without_echoing_exception(self):
        with patch("v3.engine.run", side_effect=RuntimeError("PRIVATE_EXCEPTION_SENTINEL")):
            code, result = self.request("/api/run", self.prepared_request())
        self.assertEqual(code, 502)
        self.assertEqual(result["partial"]["status"], "failed")
        self.assertEqual(result["partial"]["input_provenance"]["stage_id"], "initial")
        self.assertNotIn("PRIVATE_EXCEPTION_SENTINEL", json.dumps(result))
        self.assertEqual(result["partial"]["physical_model_evidence"]["stage_id"], "initial")

    def test_changed_calculation_source_is_rejected_before_provider(self):
        self.rollout.return_value.calculate.return_value["provenance"] = {"contract_sha256": "f" * 64}
        with patch("v3.engine.run") as run:
            code, result = self.request("/api/run", self.prepared_request())
        self.assertEqual(code, 400)
        self.assertIn("source changed", result["error"])
        run.assert_not_called()

    def test_rollout_route_preserves_stage_and_never_calls_engine(self):
        with patch.object(server, "pilot_rollout_store") as helper, patch("v3.engine.run") as run:
            helper.return_value.calculate.return_value = {"stage_id": "initial", "provider_calls": 0}
            code, result = self.request("/api/real-pilot/cases/" + self.fixture.case_id + "/stages/initial/rollout")
        self.assertEqual(code, 200)
        helper.return_value.calculate.assert_called_once_with(self.fixture.case_id, "initial")
        run.assert_not_called()
        self.assertEqual(result["provider_calls"], 0)

    def test_saved_learning_is_loaded_on_server_and_common_references_are_attached(self):
        body = self.prepared_request()
        body.update(condition="with_history", knowledge_version="e" * 64)
        learning = {"version_id": "e" * 64, "arm_context": {"knowledge_version": "e" * 64}}
        with patch.object(server, "pilot_learning_context") as helper, patch(
                "v3.engine.run", return_value={"mode": "live", "status": "completed", "events": []}) as run:
            helper.return_value.load_context.return_value = learning
            code, result = self.request("/api/run", body)
        self.assertEqual(code, 200)
        helper.return_value.load_context.assert_called_once_with(self.fixture.case_id, "e" * 64)
        self.assertEqual(run.call_args.kwargs["historical_knowledge"], learning["arm_context"])
        self.assertTrue(run.call_args.kwargs["shared_references"])
        self.assertNotIn("knowledge_version", run.call_args.kwargs)
        self.assertEqual(result["input_provenance"]["knowledge_version"], "e" * 64)

    def test_control_cannot_load_a_saved_history_or_custom_reference(self):
        body = self.prepared_request()
        body["knowledge_version"] = "e" * 64
        with patch.object(server, "pilot_learning_context") as helper, patch("v3.engine.run") as run:
            code, result = self.request("/api/run", body)
            self.assertEqual(code, 400)
            helper.assert_not_called()
            run.assert_not_called()
        body.pop("knowledge_version")
        body["shared_references"] = [{"text": "unverified override"}]
        with patch("v3.engine.run") as run:
            self.assertEqual(self.request("/api/run", body)[0], 400)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
