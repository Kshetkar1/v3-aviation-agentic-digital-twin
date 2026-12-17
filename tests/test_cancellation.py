"""Cooperative stop tests: fake providers, real threads, no credentials or calls."""
from copy import deepcopy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from v3 import engine, progress
from v3.costs import official_catalog
from v3.providers import ProviderError
from v3.cases import CaseStore
import server


class BlockingProvider:
    def __init__(self, failure=False):
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = []
        self.preflights = 0
        self.failure = failure

    def preflight(self):
        self.preflights += 1

    def complete(self, actor, stage, task):
        self.calls.append((actor, stage))
        self.started.set()
        if not self.release.wait(4):
            raise AssertionError("Test did not release its fake provider")
        response = {"model": "claude-fable-5-2", "scripted": False,
                    "usage": {"input_tokens": 100, "output_tokens": 10,
                              "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}
        request = {"model": "claude-fable-5-2"}
        if self.failure:
            raise ProviderError("A deliberately simulated provider failure.", request, response)
        return {"request": request, "response": response,
                "data": {"roles": ["electrical"], "reason": "Synthetic voltage observation."}}

    def score(self, task):
        raise AssertionError("A stopped execution must never reach Jev")


class CancellationTests(unittest.TestCase):
    def setUp(self):
        self.price_patch = patch("v3.costs.load_pricing", return_value=official_catalog())
        self.price_patch.start()
        self.addCleanup(self.price_patch.stop)

    def identifier(self):
        return uuid.uuid4().hex

    def execution(self, identifier, provider, captured):
        with progress.track(identifier):
            try:
                captured["result"] = engine.run("A synthetic voltage warning is reported.", mode="live", providers=provider)
            except engine.RunError as error:
                captured["partial"] = error.partial
                captured["error"] = str(error)
                progress.finish(identifier, success=False, cancelled=error.partial.get("status") == "cancelled")
            except BaseException as error:
                captured["unexpected"] = repr(error)
            else:
                progress.finish(identifier)

    def test_stop_before_provider_call_starts_no_preflight_or_request(self):
        identifier, provider, result = self.identifier(), BlockingProvider(), {}
        progress.begin(identifier)
        progress.request_stop(identifier)
        self.execution(identifier, provider, result)
        self.assertNotIn("unexpected", result)
        self.assertEqual(provider.preflights, 0)
        self.assertEqual(provider.calls, [])
        self.assertEqual(result["partial"]["status"], "cancelled")
        self.assertEqual(progress.get(identifier)["status"], "cancelled")

    def test_stop_during_call_preserves_returned_usage_and_runs_no_later_stage(self):
        identifier, provider, result = self.identifier(), BlockingProvider(), {}
        progress.begin(identifier)
        worker = threading.Thread(target=self.execution, args=(identifier, provider, result))
        worker.start()
        try:
            self.assertTrue(provider.started.wait(2))
            stopped = progress.request_stop(identifier)
            self.assertEqual(stopped["status"], "stopping")
            self.assertEqual(progress.request_stop(identifier)["status"], "stopping")
            self.assertTrue(worker.is_alive(), "The in-flight call remains cooperative, not forcibly interrupted")
        finally:
            provider.release.set()
            worker.join(4)
        self.assertFalse(worker.is_alive())
        self.assertNotIn("unexpected", result)
        partial = result["partial"]
        self.assertEqual(partial["status"], "cancelled")
        self.assertEqual(provider.calls, [("fable", "coordinate")])
        completed = [e for e in partial["events"] if isinstance(e.get("output"), dict) and "provider" in e["output"]]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["status"], "completed")
        self.assertEqual(completed[0]["output"]["provider"]["usage"]["input_tokens"], 100)
        self.assertEqual(partial["cost_summary"]["estimated_cost_usd"], "0.0012")
        self.assertEqual(progress.get(identifier)["status"], "cancelled")
        self.assertNotEqual(progress.get(identifier)["percent"], 100)

    def test_stop_during_failed_call_preserves_error_and_billable_receipt(self):
        identifier, provider, result = self.identifier(), BlockingProvider(failure=True), {}
        progress.begin(identifier)
        worker = threading.Thread(target=self.execution, args=(identifier, provider, result))
        worker.start()
        try:
            self.assertTrue(provider.started.wait(2))
            progress.request_stop(identifier)
        finally:
            provider.release.set()
            worker.join(4)
        self.assertNotIn("unexpected", result)
        partial = result["partial"]
        failure = next(e for e in partial["events"] if e["status"] == "failed")
        self.assertIn("deliberately simulated", failure["output"]["error"])
        self.assertIn("usage", failure["output"]["provider"])
        self.assertEqual(partial["status"], "cancelled")
        self.assertEqual(partial["cost_summary"]["estimated_cost_usd"], "0.0012")

    def test_stop_is_isolated_and_terminal_states_are_immutable(self):
        cancelled, other = self.identifier(), self.identifier()
        progress.begin(cancelled)
        progress.begin(other)
        progress.request_stop(cancelled)
        with progress.track(other):
            progress.check_cancelled()
            progress.publish("Unrelated stage", completed_steps=1)
        self.assertEqual(progress.get(other)["status"], "running")
        with progress.track(cancelled):
            with self.assertRaises(progress.RunCancelled):
                progress.check_cancelled()
        for status in ("completed", "failed", "cancelled"):
            identifier = self.identifier()
            progress.begin(identifier)
            progress.finish(identifier, success=status == "completed", cancelled=status == "cancelled")
            before = deepcopy(progress.get(identifier))
            self.assertEqual(progress.request_stop(identifier), before)
            self.assertEqual(progress.get(identifier), before)

    def test_invalid_unknown_ids_and_context_restoration(self):
        for identifier in ("", "../escape", "x" * 129, None):
            with self.assertRaises(ValueError):
                progress.request_stop(identifier)
        self.assertIsNone(progress.request_stop(self.identifier()))
        progress.check_cancelled()
        identifier = self.identifier()
        progress.begin(identifier)
        progress.request_stop(identifier)
        with self.assertRaises(progress.RunCancelled):
            with progress.track(identifier):
                progress.check_cancelled()
        progress.check_cancelled()


class CancellationAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = CaseStore(Path(self.temp.name) / "cases")
        self.patches = [patch.object(server, "RUNS", Path(self.temp.name) / "runs"),
                        patch.object(server, "CASE_STORE", self.store),
                        # These HTTP tests inject a fake provider, so they must
                        # not open the user's real screening corpus while the
                        # engine constructs its optional research interface.
                        patch("v3.research_tools.from_runtime", return_value=None),
                        patch("v3.costs.load_pricing", return_value=official_catalog())]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.httpd = server.make_server(0)
        self.serving = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.serving.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.serving.join(3)

    def request(self, method, path, payload=None, origin=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=8)
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        connection.request(method, path, json.dumps(payload) if payload is not None else None, headers)
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def blocked_run(self, path, payload, provider):
        result = {}
        def send():
            try:
                result["response"] = self.request("POST", path, payload)
            except BaseException as error:
                result["unexpected"] = repr(error)
        worker = threading.Thread(target=send)
        worker.start()
        self.addCleanup(self.release_and_join, provider, worker)
        try:
            self.assertTrue(provider.started.wait(2), result)
        except BaseException:
            # Clean up before leaving the caller's fake-provider patch, even
            # when startup fails. Never release the production lock directly.
            self.release_and_join(provider, worker)
            raise
        return worker, result

    def release_and_join(self, provider, worker):
        provider.release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive(), "The fake request must finish before its server and patches are removed")

    def stop_and_join(self, identifier, provider, worker):
        try:
            status, stopping = self.request("POST", f"/api/progress/{identifier}/stop", {})
            self.assertEqual(status, 200, stopping)
            self.assertEqual(stopping["status"], "stopping")
            self.assertEqual(self.request("POST", f"/api/progress/{identifier}/stop", {})[0], 200)
        finally:
            provider.release.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.request("GET", f"/api/progress/{identifier}")[1]["status"], "cancelled")

    def test_http_stop_preserves_standalone_partial_and_history(self):
        identifier, provider = uuid.uuid4().hex, BlockingProvider()
        with patch.object(engine, "LiveProviders", return_value=provider):
            worker, result = self.blocked_run("/api/run", {"narrative": "Synthetic bench warning.", "mode": "live", "progress_id": identifier}, provider)
            self.stop_and_join(identifier, provider, worker)
        self.assertNotIn("unexpected", result)
        status, body = result["response"]
        self.assertEqual(status, 409, body)
        self.assertEqual(body["partial"]["status"], "cancelled")
        self.assertEqual(len(provider.calls), 1)
        history = self.request("GET", "/api/run-history")[1]["runs"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "cancelled")
        self.assertTrue(history[0]["partial"])
        self.assertEqual(history[0]["cost_summary"]["estimated_cost_usd"], "0.0012")
        self.assertEqual(self.request("POST", f"/api/progress/{identifier}/stop", {})[1]["status"], "cancelled")

    def test_cancelled_linked_case_does_not_advance_and_survives_reload(self):
        identifier, provider = uuid.uuid4().hex, BlockingProvider()
        case = self.store.create_case("Synthetic cancellation test", mode="live")
        path = f"/api/cases/{case['case_id']}"
        with patch.object(engine, "LiveProviders", return_value=provider):
            worker, result = self.blocked_run(path + "/stages", {
                "evidence": [{"id": "synthetic-observation", "text": "Synthetic bench warning."}],
                "expected_previous_stage_id": None, "progress_id": identifier}, provider)
            self.stop_and_join(identifier, provider, worker)
        self.assertNotIn("unexpected", result)
        self.assertEqual(result["response"][0], 409, result)
        status, loaded = self.request("GET", path)
        self.assertEqual(status, 200)
        self.assertIsNone(loaded["current_stage_id"])
        self.assertEqual(loaded["stages"], [])
        self.assertEqual(len(loaded["failed_attempts"]), 1)
        attempt = loaded["failed_attempts"][0]
        self.assertEqual(attempt["status"], "cancelled")
        self.assertEqual(attempt["partial"]["status"], "cancelled")
        reopened = CaseStore(self.store.root).get_case(case["case_id"])
        self.assertEqual(reopened, loaded)
        self.assertEqual(server.case_cost(loaded)["estimated_cost_usd"], "0.0012")

    def test_failed_start_assertion_joins_request_and_does_not_leak_capacity(self):
        identifier, provider = uuid.uuid4().hex, BlockingProvider()
        with patch.object(engine, "LiveProviders", return_value=provider), \
                patch.object(provider.started, "wait", return_value=False):
            with self.assertRaises(AssertionError):
                self.blocked_run("/api/run", {"narrative": "Synthetic cleanup warning.",
                                 "mode": "live", "progress_id": identifier}, provider)
        self.assertFalse(server.RUN_LOCK.locked())

    def test_stop_http_validation_and_cross_origin_gate(self):
        self.assertEqual(self.request("POST", "/api/progress/invalid!id/stop", {})[0], 404)
        self.assertEqual(self.request("POST", f"/api/progress/{uuid.uuid4().hex}/stop", {})[0], 404)
        identifier = uuid.uuid4().hex
        progress.begin(identifier)
        self.assertEqual(self.request("POST", f"/api/progress/{identifier}/stop", {"unexpected": 1})[0], 400)
        self.assertEqual(self.request("POST", f"/api/progress/{identifier}/stop", {}, origin="https://unrelated.example")[0], 403)
        self.assertEqual(progress.get(identifier)["status"], "queued")


if __name__ == "__main__":
    unittest.main()
