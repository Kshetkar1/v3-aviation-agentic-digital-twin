"""Linked-case HTTP integration with invented evidence only."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import server


class CaseApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from v3.cases import CaseStore
        cls.temp = tempfile.TemporaryDirectory()
        cls.store = CaseStore(root=Path(cls.temp.name) / "cases")
        cls.store_patch = patch.object(server, "CASE_STORE", cls.store)
        cls.store_patch.start()
        cls.httpd = server.make_server(0)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join()
        cls.store_patch.stop()
        cls.temp.cleanup()

    def request(self, method, path, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=15)
        body = json.dumps(payload) if payload is not None else None
        connection.request(method, path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        result = (response.status, json.loads(response.read()))
        connection.close()
        return result

    def create(self):
        status, fixture = self.request("GET", "/api/case-demo")
        self.assertEqual(status, 200)
        status, case = self.request("POST", "/api/cases", {"label": fixture["label"], "mode": "demo"})
        self.assertEqual(status, 201, case)
        self.assertEqual(case["stages"], [])
        return case, fixture

    def test_two_stages_and_decisions_survive_http_reload(self):
        case, fixture = self.create()
        path = "/api/cases/" + case["case_id"]
        status, first = self.request("POST", path + "/stages", {
            "evidence": fixture["stages"][0]["evidence"], "expected_previous_stage_id": None})
        self.assertEqual(status, 200, first)
        original = json.dumps(first["stages"][0], sort_keys=True)
        status, second = self.request("POST", path + "/stages", {
            "evidence": fixture["stages"][1]["evidence"], "expected_previous_stage_id": first["current_stage_id"]})
        self.assertEqual(status, 200, second)
        self.assertEqual(len(second["stages"]), 2)
        self.assertEqual(json.dumps(second["stages"][0], sort_keys=True), original)
        self.assertIn("decision", second["stages"][1])
        self.assertIn("comparison", second["stages"][1])
        status, loaded = self.request("GET", path)
        self.assertEqual(status, 200)
        self.assertEqual(loaded, {key: value for key, value in second.items() if key != "append_result"})

    def test_stale_stage_is_rejected_and_old_state_preserved(self):
        case, fixture = self.create()
        path = "/api/cases/" + case["case_id"]
        status, first = self.request("POST", path + "/stages", {
            "evidence": fixture["stages"][0]["evidence"], "expected_previous_stage_id": None})
        self.assertEqual(status, 200, first)
        status, error = self.request("POST", path + "/stages", {
            "evidence": fixture["stages"][1]["evidence"], "expected_previous_stage_id": None})
        self.assertEqual(status, 400, error)
        self.assertIn("error", error)
        self.assertEqual(self.request("GET", path)[1], {key: value for key, value in first.items() if key != "append_result"})

    def test_invalid_case_and_missing_head_are_rejected(self):
        self.assertEqual(self.request("POST", "/api/cases", {})[0], 400)
        for field in ("mode", "condition"):
            self.assertEqual(self.request("POST", "/api/cases", {"label": "Invalid options", field: []})[0], 400)
        case, fixture = self.create()
        self.assertEqual(self.request("POST", "/api/cases/" + case["case_id"] + "/stages", {
            "evidence": fixture["stages"][0]["evidence"]})[0], 400)


if __name__ == "__main__":
    unittest.main()
