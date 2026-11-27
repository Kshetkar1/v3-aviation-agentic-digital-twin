"""Concurrent progress polling observes the executing request, not a timer guess."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

import server
from v3 import engine, progress


class ProgressApiTests(unittest.TestCase):
    def test_polling_observes_running_and_completed_request(self):
        started, release = threading.Event(), threading.Event()
        identifier = uuid.uuid4().hex
        responses = []

        def fake_run(**_):
            progress.publish("specialist", "Astra", completed_steps=3)
            started.set()
            release.wait(5)
            return {"mode": "demo", "status": "completed", "events": [], "provider_calls": 0}

        with tempfile.TemporaryDirectory() as folder, patch.object(server, "RUNS", Path(folder)), patch.object(engine, "run", side_effect=fake_run):
            httpd = server.make_server(0)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()

            def request(method, path, body=None):
                conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                conn.request(method, path, json.dumps(body) if body is not None else None,
                             {"Content-Type": "application/json"})
                response = conn.getresponse()
                data = response.status, json.loads(response.read())
                conn.close()
                return data

            sender = threading.Thread(target=lambda: responses.append(request("POST", "/api/run", {
                "mode": "demo", "narrative": "PRIVATE INPUT MUST NOT ENTER PROGRESS", "progress_id": identifier})))
            sender.start()
            try:
                self.assertTrue(started.wait(3))
                status, record = request("GET", "/api/progress/" + identifier)
                self.assertEqual(status, 200)
                self.assertEqual(record["current_stage"], "specialist")
                self.assertEqual(record["completed_steps"], 3)
                self.assertIsNone(record["percent"])
                self.assertNotIn("PRIVATE INPUT", json.dumps(record))
                release.set()
                sender.join(5)
                self.assertEqual(responses[0][0], 200)
                _, final = request("GET", "/api/progress/" + identifier)
                self.assertEqual(final["status"], "completed")
                self.assertEqual(final["percent"], 100)
                self.assertEqual(final["completed_steps"], 3)
            finally:
                release.set()
                sender.join(5)
                httpd.shutdown()
                httpd.server_close()
                thread.join()


if __name__ == "__main__":
    unittest.main()
