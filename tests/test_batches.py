"""Independent bounded jobs, cancellation, and restart behavior without APIs."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from v3.batches import BatchStore, BatchError, BatchBusy, validate_request
from v3.engine import RunError, demo


def request(count=3, parallel=2):
    return {"label": "Offline batch", "max_parallel": parallel,
            "runs": [{"label": "Job " + str(n), "narrative": demo()["narrative"], "mode": "demo",
                      "condition": "without_history", "historical_reports": []} for n in range(count)]}


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.lock = threading.Lock()
        self.saved = []
        self.save_lock = threading.Lock()

    def tearDown(self):
        self.temp.cleanup()

    def saver(self, value):
        result = deepcopy(value); result["run_id"] = str(uuid.uuid4())
        with self.save_lock: self.saved.append(result)
        return result

    def store(self, runner):
        return BatchStore(self.temp.name, runner=runner, saver=self.saver, capacity_lock=self.lock)

    def finish(self, store, identifier):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = store.get(identifier)
            if result["status"] != "running": return result
            time.sleep(.005)
        self.fail("Batch did not finish")

    def test_parallel_capacity_and_failure_are_independent(self):
        gate, two_started = threading.Event(), threading.Event()
        active = maximum = calls = 0
        mutex = threading.Lock()
        def run(**values):
            nonlocal active, maximum, calls
            with mutex:
                active += 1; calls += 1; maximum = max(maximum, active)
                ordinal = calls
                if active == 2: two_started.set()
            gate.wait(2)
            with mutex: active -= 1
            if ordinal == 1:
                raise RunError("Invented stage failure", partial={"status": "failed", "mode": "demo", "events": []})
            return {"status": "completed", "mode": values["mode"], "events": [], "provider_calls": 0}
        store = self.store(run)
        batch = store.start(request())
        self.assertTrue(two_started.wait(1))
        self.assertTrue(self.lock.locked())
        with self.assertRaises(BatchBusy): store.start(request(2))
        gate.set(); final = self.finish(store, batch["batch_id"])
        self.assertEqual(maximum, 2)
        self.assertEqual(final["counts"]["completed"], 2)
        self.assertEqual(final["counts"]["failed"], 1)
        self.assertFalse(self.lock.locked())
        self.assertEqual(len(self.saved), 3)
        self.assertEqual(len({row["batch"]["job_id"] for row in self.saved}), 3)
        self.assertTrue(all(row["result_url"].startswith("/api/runs/") for row in final["jobs"]))

    def test_queued_stop_calls_no_runner_and_saves_once(self):
        gate, two_started = threading.Event(), threading.Event()
        calls = []
        mutex = threading.Lock()
        def run(**values):
            with mutex:
                calls.append(values)
                if len(calls) == 2: two_started.set()
            gate.wait(2)
            return {"status": "completed", "mode": "demo", "events": [], "provider_calls": 0}
        store = self.store(run); batch = store.start(request())
        self.assertTrue(two_started.wait(1))
        queued = batch["jobs"][2]
        stopped = store.stop(batch["batch_id"], queued["job_id"])
        self.assertEqual(stopped["jobs"][2]["status"], "cancelled")
        store.stop(batch["batch_id"], queued["job_id"])
        gate.set(); final = self.finish(store, batch["batch_id"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.saved), 3)
        self.assertEqual(final["counts"]["cancelled"], 1)
        cancelled = next(row for row in self.saved if row["status"] == "cancelled")
        self.assertEqual(cancelled["events"], [])
        self.assertEqual(cancelled["provider_calls"], 0)

    def test_stop_all_preserves_returned_usage_and_progress_contexts(self):
        gate, started = threading.Event(), threading.Event()
        count = 0; mutex = threading.Lock()
        def run(**values):
            nonlocal count
            with mutex:
                count += 1
                if count == 2: started.set()
            gate.wait(2)
            return {"status": "completed", "mode": "live", "events": [{"output": {"provider": {"usage": {"input_tokens": 5}}}}]}
        store = self.store(run); batch = store.start(request(2))
        self.assertTrue(started.wait(1)); store.stop(batch["batch_id"]); gate.set()
        final = self.finish(store, batch["batch_id"])
        self.assertEqual(final["status"], "cancelled")
        self.assertEqual(len({row["progress_id"] for row in final["jobs"]}), 2)
        self.assertTrue(all(row["status"] == "cancelled" for row in self.saved))
        self.assertTrue(all(row["events"][0]["output"]["provider"]["usage"]["input_tokens"] == 5 for row in self.saved))

    def test_validation_precedes_scheduling_and_never_substitutes_demo(self):
        calls = []
        store = self.store(lambda **values: calls.append(values))
        for edit in (lambda r: r.update(max_parallel=4), lambda r: r["runs"][1].update(narrative="Different narrative"),
                     lambda r: r["runs"][1].update(historical_reports=["Unexpected history"]), lambda r: r.update(runs=[])):
            body = request(); edit(body)
            with self.assertRaises(BatchError): store.start(body)
        self.assertEqual(calls, []); self.assertEqual(self.saved, [])
        self.assertFalse(self.lock.locked())

    def test_restart_marks_unfinished_interrupted_without_execution(self):
        store = self.store(lambda **values: {"status": "completed", "mode": "demo", "events": []})
        final = self.finish(store, store.start(request(2))["batch_id"])
        path = Path(self.temp.name) / (final["batch_id"] + ".json")
        envelope = json.loads(path.read_text()); envelope["record"]["jobs"][0]["status"] = "running"
        envelope["record"]["status"] = "running"
        envelope["sha256"] = hashlib.sha256(json.dumps(envelope["record"],sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
        path.write_text(json.dumps(envelope))
        calls = []
        restarted = self.store(lambda **values: calls.append(values))
        recovered = restarted.get(final["batch_id"])
        self.assertEqual(recovered["status"], "interrupted")
        self.assertEqual(recovered["jobs"][0]["status"], "interrupted")
        self.assertEqual(calls, [])
        self.assertEqual(len(self.saved), 2)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_three_workers_are_available_when_selected(self):
        gate = threading.Barrier(3)
        count = 0
        def runner(**values):
            nonlocal count
            gate.wait(2)
            with self.save_lock: count += 1
            return {"status": "completed", "mode": "demo", "events": []}
        store = self.store(runner)
        final = self.finish(store, store.start(request(3, 3))["batch_id"])
        self.assertEqual(count, 3)
        self.assertEqual(final["counts"]["completed"], 3)

    def test_partial_scheduling_failure_retains_reservation_until_workers_settle(self):
        calls = []
        class FailingPool(ThreadPoolExecutor):
            submissions = 0
            def submit(self, *args, **kwargs):
                self.submissions += 1
                if self.submissions == 2: raise RuntimeError("Invented scheduling failure")
                return super().submit(*args, **kwargs)
        store = self.store(lambda **values: calls.append(values))
        with patch("v3.batches.ThreadPoolExecutor", FailingPool):
            with self.assertRaises(BatchError) as caught:
                store.start(request())
        final = self.finish(store, caught.exception.batch_id)
        self.assertEqual(calls, [])
        self.assertFalse(self.lock.locked())
        self.assertEqual(len(self.saved), 3)
        self.assertEqual(sum(final["counts"][s] for s in ("failed", "cancelled")), 3)


if __name__ == "__main__": unittest.main()
