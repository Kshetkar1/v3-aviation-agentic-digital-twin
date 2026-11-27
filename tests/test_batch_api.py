"""HTTP batch controls use independent saved jobs and the shared run lock."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import server
from v3.batches import BatchStore
from v3.engine import demo


class BatchAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.gate, self.started = threading.Event(), threading.Event()
        self.calls = 0
        self.mutex = threading.Lock()
        def runner(**values):
            with self.mutex:
                self.calls += 1
                if self.calls == 2: self.started.set()
            self.gate.wait(2)
            return {"status": "completed", "mode": "demo", "condition": "without_history", "narrative": values["narrative"], "events": [], "provider_calls": 0}
        self.run_patch = patch.object(server, "RUNS", Path(self.temp.name) / "runs"); self.run_patch.start()
        self.batch = BatchStore(Path(self.temp.name) / "batches", runner=runner, saver=server.save_run, capacity_lock=server.RUN_LOCK)
        self.store_patch = patch.object(server, "BATCH_STORE", self.batch); self.store_patch.start()
        self.http = server.make_server(0)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True); self.thread.start()

    def tearDown(self):
        self.gate.set()
        deadline = time.monotonic() + 2
        while server.RUN_LOCK.locked() and time.monotonic() < deadline: time.sleep(.005)
        self.http.shutdown(); self.http.server_close(); self.thread.join(2)
        self.store_patch.stop(); self.run_patch.stop(); self.temp.cleanup()

    def call(self, method, path, body=None, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=3)
        headers = {"Content-Type": "application/json"}
        if origin: headers["Origin"] = origin
        conn.request(method,path,body=None if body is None else json.dumps(body),headers=headers)
        response=conn.getresponse(); data=json.loads(response.read()); code=response.status; conn.close()
        return code,data

    def payload(self):
        return {"label":"HTTP comparison", "max_parallel":2,
                "runs":[{"label":"Run A", "narrative":demo()["narrative"],"mode":"demo","condition":"without_history","historical_reports":[]},
                        {"label":"Run B", "narrative":demo()["narrative"],"mode":"demo","condition":"without_history","historical_reports":[]}]}

    def test_async_jobs_block_settings_and_other_runs_then_save_tagged_history(self):
        status,batch=self.call("POST","/api/batches",self.payload())
        self.assertEqual(status,202); self.assertTrue(self.started.wait(1))
        for path,body in (("/api/settings",{}),("/api/settings/pricing",{}),("/api/settings/models",{}),
                          ("/api/run",self.payload()["runs"][0] | {"label":None}),("/api/batches",self.payload())):
            if path=="/api/run": body.pop("label")
            self.assertEqual(self.call("POST",path,body)[0],409)
        self.gate.set()
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            status,done=self.call("GET","/api/batches/"+batch["batch_id"])
            if done["status"]!="running": break
            time.sleep(.005)
        self.assertEqual(done["status"],"completed")
        self.assertEqual(done["counts"]["completed"],2)
        status,history=self.call("GET","/api/run-history")
        self.assertEqual(len(history["runs"]),2)
        self.assertTrue(all(row["batch"]["batch_id"]==batch["batch_id"] for row in history["runs"]))
        for job in done["jobs"]:
            status,result=self.call("GET",job["result_url"])
            self.assertEqual(status,200); self.assertEqual(result["label"],job["label"])

    def test_stop_controls_and_cross_origin_are_bound_to_batch(self):
        self.assertEqual(self.call("POST","/api/batches",self.payload(),origin="https://invalid.example")[0],403)
        _,batch=self.call("POST","/api/batches",self.payload()); self.assertTrue(self.started.wait(1))
        identifier=batch["batch_id"]
        self.assertEqual(self.call("POST",f"/api/batches/{identifier}/jobs/{batch['jobs'][0]['job_id']}/stop",{})[0],200)
        self.assertEqual(self.call("POST",f"/api/batches/{identifier}/stop",{})[0],200)
        self.gate.set()
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            done=self.call("GET","/api/batches/"+identifier)[1]
            if done["status"]!="running": break
            time.sleep(.005)
        self.assertEqual(done["status"],"cancelled")
        self.assertEqual(self.call("GET","/api/batches/not-an-id")[0],404)


if __name__=="__main__": unittest.main()
