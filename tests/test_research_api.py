import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import server
from v3.research import ResearchStore


class ResearchApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.store = ResearchStore(root=Path(cls.temp.name))
        cls.patcher = patch.object(server, "RESEARCH_STORE", cls.store)
        cls.patcher.start()
        cls.httpd = server.make_server(0)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close(); cls.thread.join()
        cls.patcher.stop(); cls.temp.cleanup()

    def request(self, method, path, payload=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=30)
        conn.request(method, path, json.dumps(payload) if payload is not None else None,
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        result = response.status, response.read(), dict(response.getheaders())
        conn.close()
        return result

    def test_run_reopen_reports_and_real_evidence_gate(self):
        status, raw, _ = self.request("POST", "/api/research/demo", {})
        self.assertEqual(status, 200, raw[:300])
        result = json.loads(raw)
        path = "/api/research/experiments/" + result["experiment_id"]
        self.assertEqual(result, json.loads(self.request("GET", path)[1]))
        for part in ("p1", "p2", "p3", "p4", "combined"):
            status, raw, headers = self.request("GET", path + "/reports/" + part)
            self.assertEqual(status, 200)
            self.assertIn("text/html", headers["Content-Type"])
            self.assertTrue(b"synthetic" in raw.lower(), part)
            self.assertIn("'unsafe-inline'", headers["Content-Security-Policy"])
        status, raw, _ = self.request("POST", "/api/research/infer", {"evidence_kind": "real", "observations": []})
        self.assertEqual(status, 400)
        self.assertIn(b"reviewed model", raw)

    def test_saved_calculations_failures_and_followup_are_reopenable(self):
        from v3.research_model import default_model
        status, raw, _ = self.request("POST", "/api/research/infer", {
            "model": default_model(), "observations": [], "title": "HTTP saved calculation"})
        self.assertEqual(status, 200, raw[:300])
        calculation = json.loads(raw)
        path = "/api/research/calculations/" + calculation["calculation_id"]
        self.assertEqual(calculation, json.loads(self.request("GET", path)[1]))
        listed = json.loads(self.request("GET", "/api/research/calculations")[1])["calculations"]
        self.assertTrue(any(c["calculation_id"] == calculation["calculation_id"] for c in listed))
        status, raw, _ = self.request("POST", "/api/research/infer", {
            "model": default_model(), "observations": [], "evidence_kind": "real"})
        self.assertEqual(status, 400)
        failure = json.loads(raw)
        record = json.loads(self.request("GET", "/api/research/calculations/" + failure["calculation_id"])[1])
        self.assertEqual(record["status"], "failed")
        experiment = json.loads(self.request("POST", "/api/research/demo", {})[1])
        path = "/api/research/experiments/" + experiment["experiment_id"]
        status, raw, _ = self.request("POST", path + "/predictions", {
            "label": "New synthetic case", "observations": [{"id": "new-indicated", "kind": "indicated_voltage",
                "value": 12.5, "unit": "V", "source": "Invented HTTP test",
                "uncertainty": {"distribution": "normal", "stddev": 0.3, "source": "Test assumption"}}], "synthetic": True})
        self.assertEqual(status, 200, raw[:300])
        prediction = json.loads(raw)
        self.assertEqual(prediction, json.loads(self.request("GET", path + "/predictions/" + prediction["prediction_id"])[1]))
        status, raw, headers = self.request("GET", path + "/reports/p3.pdf")
        self.assertEqual(status, 200, raw[:200])
        self.assertEqual(headers["Content-Type"], "application/pdf")
        self.assertTrue(raw.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
