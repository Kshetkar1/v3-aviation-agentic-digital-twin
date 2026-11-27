"""HTTP boundary checks; all requests stay on loopback and use demo only."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import server


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.runs_patch = patch.object(server, "RUNS", Path(cls.temp.name) / "runs")
        cls.runs_patch.start()
        cls.httpd = server.make_server(0)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join()
        cls.runs_patch.stop()
        cls.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        encoded = json.dumps(body) if body is not None else None
        conn.request(method, path, encoded, headers or ({"Content-Type": "application/json"} if encoded else {}))
        response = conn.getresponse()
        data = response.read()
        result = (response.status, data, dict(response.getheaders()))
        conn.close()
        return result

    def test_full_demo_and_saved_run_replay(self):
        status, raw, _ = self.request("GET", "/api/demo")
        self.assertEqual(status, 200)
        fixture = json.loads(raw)
        status, raw, _ = self.request("POST", "/api/run", {"mode": "demo", "narrative": fixture["narrative"]})
        self.assertEqual(status, 200, raw)
        result = json.loads(raw)
        history_status, history_raw, _ = self.request("GET", "/api/run-history")
        self.assertEqual(history_status, 200)
        history_entry = next(item for item in json.loads(history_raw)["runs"] if item["run_id"] == result["run_id"])
        self.assertEqual(history_entry["status"], "completed")
        self.assertEqual(history_entry["created_at_source"], "saved_at")
        self.assertNotIn("events", history_entry)
        self.assertTrue(result["before"]["text"])
        self.assertTrue(result["after"]["text"])
        self.assertEqual(result["bayesian"]["status"], "computed")
        self.assertNotIn(fixture["narrative"], json.dumps(result["specialist_baselines"]))
        updates = {update["role"]: update for update in result["specialist_updates"]}
        self.assertIn("general", updates)
        self.assertEqual(updates["electrical"]["before"]["observations"], [])
        self.assertTrue(updates["electrical"]["after"]["observations"])
        graph = result["bayesian"]["graph"]
        self.assertTrue(graph["nodes"])
        self.assertTrue(graph["edges"])
        scenario = graph["most_likely_scenario"]
        self.assertEqual(set(scenario["states"]), {node["id"] for node in graph["nodes"]})
        self.assertEqual(scenario["states"]["warning"], "yes")
        self.assertEqual(scenario["states"]["low_voltage"], "yes")
        self.assertAlmostEqual(scenario["posterior_probability"],
                               result["bayesian"]["posterior"][scenario["states"]["cause"]])
        explanation = result["explanation_graph"]
        self.assertEqual(explanation["status"], "proposed")
        self.assertGreater(len(explanation["nodes"]), len(graph["nodes"]))
        self.assertTrue(explanation["roots"])
        for node in explanation["nodes"]:
            self.assertIsNone(node["probability"])
            if node["kind"] == "observation":
                self.assertTrue(node["evidence"])
                self.assertTrue(all(quote in fixture["narrative"] for quote in node["evidence"]))
        status, replay, _ = self.request("GET", "/api/runs/" + result["run_id"])
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(replay), result)

    def test_cross_site_submission_is_rejected(self):
        status, _, _ = self.request("POST", "/api/run", {"narrative": "private"}, {"Origin": "https://example.com", "Content-Type": "application/json"})
        self.assertEqual(status, 403)

    def test_untrusted_host_is_rejected(self):
        self.assertEqual(self.request("GET", "/api/demo", headers={"Host": "evil.example"})[0], 403)

    def test_files_outside_web_allowlist_cannot_be_read(self):
        for path in ["/../server.py", "/config/models.json", "/.env", "/runtime/runs/private.json"]:
            self.assertEqual(self.request("GET", path)[0], 404)

    def test_history_cannot_enter_without_history_condition(self):
        status, _, _ = self.request("POST", "/api/run", {"mode": "demo", "narrative": "x", "condition": "without_history", "historical_reports": ["entire report"]})
        self.assertEqual(status, 400)

    def test_non_json_and_non_object_are_rejected(self):
        self.assertEqual(self.request("POST", "/api/run", {}, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("POST", "/api/run", ["invalid"])[0], 400)

    def test_every_supported_history_id_can_be_opened(self):
        run_id = "44444444444444448444444444444444"
        server.RUNS.mkdir(exist_ok=True)
        path = server.RUNS / (run_id + ".json")
        path.write_text(json.dumps({"mode": "live", "status": "failed", "narrative": "Invented legacy record."}))
        try:
            status, raw, _ = self.request("GET", "/api/run-history")
            self.assertEqual(status, 200)
            self.assertIn(run_id, [item["run_id"] for item in json.loads(raw)["runs"]])
            self.assertEqual(self.request("GET", "/api/runs/" + run_id)[0], 200)
        finally:
            path.unlink()

    def test_local_font_is_served_with_correct_type(self):
        status, data, headers = self.request("GET", "/fonts/DMSans-Variable.ttf")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "font/ttf")
        self.assertEqual(data[:4], b"\x00\x01\x00\x00")

    def test_duplicate_run_is_rejected(self):
        with server.RUN_LOCK:
            self.assertEqual(self.request("POST", "/api/run", {"mode": "demo", "narrative": "fixture"})[0], 409)

    def test_failed_stage_retains_a_saved_partial_trace(self):
        from v3 import engine
        class Interrupted(ValueError):
            partial = {"mode": "live", "status": "failed", "events": [{"stage": "coordinate", "status": "failed"}]}
        with patch.object(engine, "run", side_effect=Interrupted("Connection unavailable.")):
            status, raw, _ = self.request("POST", "/api/run", {"mode": "live", "narrative": "Invented observation."})
        self.assertEqual(status, 400)
        partial = json.loads(raw)["partial"]
        self.assertEqual(partial["status"], "failed")
        self.assertEqual(self.request("GET", "/api/runs/" + partial["run_id"])[0], 200)

    def test_unexpected_execution_failure_is_saved_without_exception_details(self):
        from v3 import engine
        with patch.object(engine, "run", side_effect=RuntimeError("PRIVATE EXCEPTION DETAILS")):
            status, raw, _ = self.request("POST", "/api/run", {"mode": "live", "narrative": "Invented failed observation."})
        self.assertEqual(status, 502)
        self.assertNotIn(b"PRIVATE EXCEPTION DETAILS", raw)
        partial = json.loads(raw)["partial"]
        self.assertEqual(partial["status"], "failed")
        self.assertEqual(partial["events"], [])
        self.assertEqual(self.request("GET", "/api/runs/" + partial["run_id"])[0], 200)

    def test_settings_only_reveal_a_key_on_explicit_local_post(self):
        metadata = {"providers": [{"id": "openai", "configured": True}], "models": {}, "storage": {}}
        with patch("v3.settings.public_settings", return_value=metadata), patch("v3.settings.read_key_for_user", return_value={"provider": "openai", "key": "unit-test-secret"}) as reader:
            status, raw, headers = self.request("GET", "/api/settings")
            self.assertEqual(status, 200)
            self.assertNotIn(b"unit-test-secret", raw)
            reader.assert_not_called()
            self.assertEqual(self.request("GET", "/api/settings/key")[0], 404)
            self.assertEqual(self.request("POST", "/api/settings/key", {"provider": "openai"})[0], 400)
            reader.assert_not_called()
            self.assertEqual(self.request("POST", "/api/settings/key", {"provider": "openai", "action": "copy"}, {"Origin": "https://example.com", "Content-Type": "application/json"})[0], 403)
            reader.assert_not_called()
            status, raw, headers = self.request("POST", "/api/settings/key", {"provider": "openai", "action": "reveal"})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)["key"], "unit-test-secret")
            self.assertEqual(headers["Cache-Control"], "no-store")
            reader.assert_called_once_with("openai")

    def test_settings_failures_are_sanitized_and_save_waits_for_runs(self):
        with patch("v3.settings.read_key_for_user", side_effect=RuntimeError("unit-test-secret")):
            status, raw, _ = self.request("POST", "/api/settings/key", {"provider": "openai", "action": "copy"})
            self.assertEqual(status, 400)
            self.assertNotIn(b"unit-test-secret", raw)
        with server.RUN_LOCK, patch("v3.settings.save_settings") as saver:
            self.assertEqual(self.request("POST", "/api/settings", {"models": {"astra": "unit-test"}})[0], 409)
            saver.assert_not_called()
        with patch("v3.settings.save_settings", side_effect=RuntimeError("unit-test-secret")):
            status, raw, _ = self.request("POST", "/api/settings", {"keys": {"openai": "unit-test-secret"}})
            self.assertEqual(status, 503)
            self.assertNotIn(b"unit-test-secret", raw)

    def test_model_refresh_is_explicit_and_cost_calculation_is_read_only(self):
        with patch("v3.settings.public_model_options", return_value={"models": {}}), patch("v3.settings.refresh_model_options", return_value={"models": {}, "warnings": []}) as refresh:
            self.assertEqual(self.request("GET", "/api/settings/models")[0], 200)
            refresh.assert_not_called()
            self.assertEqual(self.request("POST", "/api/settings/models", {})[0], 200)
            refresh.assert_called_once_with()
        from v3.costs import official_catalog
        fixture = {"mode": "live", "status": "completed", "events": [{
            "actor": "astra", "stage": "synthesis", "response": {
                "model": "gpt-6.2-astra", "usage": {"input_tokens": 10, "output_tokens": 2,
                    "input_tokens_details": {"cached_tokens": 0}}}}]}
        with patch("v3.costs.load_pricing", return_value=official_catalog()):
            record = server.save_run(fixture)
            path = server.RUNS / (record["run_id"] + ".json")
            original = path.read_bytes()
            status, raw, _ = self.request("GET", "/api/runs/" + record["run_id"] + "/cost")
            self.assertEqual(status, 200)
            result = json.loads(raw)["cost_summary"]
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["estimated_cost_usd"], "0.00016")
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
