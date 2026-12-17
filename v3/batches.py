"""Bounded independent standalone jobs, with durable status and no auto-resume."""
from .input_limits import MAX_NARRATIVE_CHARACTERS
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

from . import progress

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
GLOBAL_BATCH_LOCK = threading.Lock()


class BatchError(ValueError):
    pass


class BatchBusy(BatchError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _hash(value):
    return sha256(_canonical(value).encode()).hexdigest()


def _id(value):
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise BatchError("Invalid batch or job identifier.")
    return value


def validate_request(payload):
    """Validate every request before scheduling any job or provider call."""
    from .engine import demo
    from .admission import admit
    if type(payload) is not dict or set(payload) - {"label", "max_parallel", "runs"}:
        raise BatchError("Supply a batch label, parallel limit and independent runs.")
    jobs = payload.get("runs")
    parallel = payload.get("max_parallel", 2)
    label = payload.get("label", "Independent run batch")
    if type(parallel) is not int or parallel not in (2, 3):
        raise BatchError("Choose two or three simultaneous runs.")
    if type(label) is not str or not label.strip() or len(label) > 120:
        raise BatchError("Batch label must contain one to 120 characters.")
    if type(jobs) is not list or len(jobs) not in (2, 3):
        raise BatchError("A batch requires two or three independent runs.")
    fixture = demo()
    cleaned = []
    for index, item in enumerate(jobs, 1):
        if type(item) is not dict or set(item) - {"label", "narrative", "mode", "condition", "historical_reports", "admitted_model"}:
            raise BatchError("A batch run contains unknown fields.")
        job_label = item.get("label", "Run " + str(index))
        narrative, mode, condition = item.get("narrative"), item.get("mode", "demo"), item.get("condition", "without_history")
        reports = item.get("historical_reports", [])
        if type(job_label) is not str or not job_label.strip() or len(job_label) > 120:
            raise BatchError("Each run label must contain one to 120 characters.")
        if type(narrative) is not str or not narrative.strip() or len(narrative) > MAX_NARRATIVE_CHARACTERS:
            raise BatchError("Each run needs a complete narrative within the supported size.")
        if mode not in ("demo", "live") or condition not in ("without_history", "with_history"):
            raise BatchError("Each run needs a supported mode and history condition.")
        if (type(reports) is not list or len(reports) > 20
                or any(type(text) is not str or not text.strip() for text in reports)
                or sum(len(text) for text in reports) > 150000):
            raise BatchError("Historical reports must be complete texts within the supported size.")
        if (condition == "without_history" and reports) or (condition == "with_history" and not reports):
            raise BatchError("Historical reports must match each run's history condition.")
        admitted = item.get("admitted_model")
        if mode == "demo":
            expected = [fixture["historical_report"]] if condition == "with_history" else []
            if narrative != fixture["narrative"] or reports != expected or admitted is not None:
                raise BatchError("Demo jobs require the exact invented fixture; other narratives need live mode.")
        elif admitted is not None:
            admit(admitted)
        clean = {"label": job_label.strip(), "narrative": narrative, "mode": mode,
                 "condition": condition, "historical_reports": deepcopy(reports)}
        if admitted is not None:
            clean["admitted_model"] = deepcopy(admitted)
        cleaned.append(clean)
    return {"label": label.strip(), "max_parallel": parallel, "runs": cleaned}


class BatchStore:
    def __init__(self, root=None, *, runner=None, saver=None, capacity_lock=None):
        self.root = Path(root) if root is not None else ROOT / "runtime/batches"
        if self.root.is_symlink():
            raise BatchError("Batch storage cannot be a symbolic link.")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.runner, self.saver = runner, saver
        self.capacity_lock = capacity_lock if capacity_lock is not None else GLOBAL_BATCH_LOCK
        self.lock = threading.RLock()
        self.records, self.active = {}, {}
        self._recover()

    def _persist(self, record):
        target = self.root / (_id(record["batch_id"]) + ".json")
        if target.is_symlink():
            raise BatchError("Batch storage cannot be a symbolic link.")
        envelope = {"record": record, "sha256": _hash(record)}
        fd, temporary = tempfile.mkstemp(prefix=".batch-", dir=self.root)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(_canonical(envelope)); stream.flush(); os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary): os.unlink(temporary)

    def _recover(self):
        for path in self.root.glob("*.json"):
            if not re.fullmatch(r"[a-f0-9]{32}", path.stem) or path.is_symlink():
                continue
            try:
                envelope = json.loads(path.read_text())
                record = envelope["record"]
                if envelope["sha256"] != _hash(record) or record["batch_id"] != path.stem:
                    continue
                changed = False
                for job in record["jobs"]:
                    if job["status"] not in TERMINAL:
                        job.update(status="interrupted", error="The process ended before this job finished. It was not restarted automatically.")
                        changed = True
                if changed:
                    record.update(status="interrupted", updated_at=_now())
                    self._persist(record)
                self.records[path.stem] = record
            except (OSError, ValueError, KeyError, TypeError):
                continue

    def _public(self, record):
        value = deepcopy(record)
        for job in value["jobs"]:
            job["mode"] = job["input"]["mode"]
            job["condition"] = job["input"]["condition"]
            job.pop("input", None)
        value["counts"] = {status: sum(job["status"] == status for job in value["jobs"])
                           for status in ("queued", "running", "completed", "failed", "cancelled", "interrupted")}
        return value

    def get(self, batch_id):
        with self.lock:
            record = self.records.get(_id(batch_id))
            if record is None: raise BatchError("Batch not found.")
            return self._public(record)

    def list(self):
        with self.lock:
            return sorted((self._public(record) for record in self.records.values()), key=lambda row: row["created_at"], reverse=True)

    def start(self, payload):
        request = validate_request(payload)
        if self.saver is None:
            raise BatchError("A saved-run destination is required before scheduling a batch.")
        if not self.capacity_lock.acquire(blocking=False):
            raise BatchBusy("Another run or batch is active. Wait for it to finish before starting this batch.")
        batch_id = uuid.uuid4().hex
        record = {"batch_id": batch_id, "label": request["label"], "max_parallel": request["max_parallel"],
                  "status": "running", "created_at": _now(), "updated_at": _now(), "stop_requested": False,
                  "isolation": "Each job receives its own inputs and progress context. No other job's result becomes evidence.",
                  "settings_policy": "Connection changes and other run groups wait until this batch ends.", "jobs": []}
        for item in request["runs"]:
            job_id, progress_id = uuid.uuid4().hex, uuid.uuid4().hex
            record["jobs"].append({"job_id": job_id, "label": item["label"], "progress_id": progress_id,
                                   "status": "queued", "run_id": None, "result_url": None, "error": None,
                                   "stop_requested": False,
                                   "input": {key: value for key, value in item.items() if key != "label"}})
        with self.lock:
            try:
                self._persist(record)
                self.records[batch_id] = record
                self.active[batch_id] = {"pool": None, "futures": {}, "released": False}
                for job in record["jobs"]:
                    progress.begin(job["progress_id"])
                pool = ThreadPoolExecutor(max_workers=request["max_parallel"], thread_name_prefix="v3-batch")
                self.active[batch_id]["pool"] = pool
                for job in record["jobs"]:
                    self.active[batch_id]["futures"][job["job_id"]] = pool.submit(self._work, batch_id, job["job_id"])
            except Exception:
                runtime = self.active.get(batch_id)
                if runtime is None:
                    self.capacity_lock.release()
                else:
                    # A started worker is blocked on this state lock until we
                    # leave. Signal it before releasing the lock, and keep the
                    # shared reservation until every launched worker settles.
                    for job in record["jobs"]:
                        progress.request_stop(job["progress_id"])
                        future = runtime["futures"].get(job["job_id"])
                        if future is None or future.cancel():
                            self._complete(batch_id, job["job_id"], self._stub(job, "failed", "The job could not be scheduled. No provider request was sent.", no_calls=True))
                problem = BatchError("The batch could not be scheduled completely. Inspect its saved status; no work was retried.")
                if batch_id in self.records: problem.batch_id = batch_id
                raise problem from None
            return self._public(record)

    def _find(self, batch_id, job_id):
        record = self.records.get(_id(batch_id))
        if record is None: raise BatchError("Batch not found.")
        job = next((job for job in record["jobs"] if job["job_id"] == _id(job_id)), None)
        if job is None: raise BatchError("Batch job not found.")
        return record, job

    def _stub(self, job, status, message, *, no_calls=False):
        value = {**deepcopy(job["input"]), "status": status, "events": [],
                 "error": message, "warnings": [message]}
        if no_calls: value["provider_calls"] = 0
        return value

    def _work(self, batch_id, job_id):
        from .engine import run, RunError
        with self.lock:
            record, job = self._find(batch_id, job_id)
            if job.get("stop_requested"):
                self._complete(batch_id, job_id, self._stub(job, "cancelled", "Run stopped by user", no_calls=True))
                return
            job.update(status="running"); record["updated_at"] = _now()
            inputs, identifier = deepcopy(job["input"]), job["progress_id"]
            if progress.get(identifier) is None:
                progress.begin(identifier)
            try:
                self._persist(record)
            except Exception:
                self._complete(batch_id, job_id, self._stub(job, "failed", "The batch status could not be saved. No provider request was sent.", no_calls=True))
                return
        runner_started = False
        try:
            with progress.track(identifier):
                progress.check_cancelled()
                runner_started = True
                result = (self.runner or run)(**inputs)
                try:
                    progress.check_cancelled()
                except progress.RunCancelled:
                    if type(result) is dict:
                        result["status"] = "cancelled"
                        result.setdefault("warnings", []).append("Run stopped by user")
                    else:
                        result = self._stub(job, "cancelled", "Run stopped by user")
            if type(result) is not dict or result.get("status") not in ("completed", "failed", "cancelled"):
                result = self._stub(job, "failed", "The job did not return a complete run record.")
        except progress.RunCancelled:
            result = self._stub(job, "cancelled", "Run stopped by user", no_calls=not runner_started)
        except RunError as error:
            result = deepcopy(error.partial) if type(error.partial) is dict else self._stub(job, "failed", "The job failed before a complete trace was returned.")
        except Exception:
            result = self._stub(job, "failed", "The job failed before a complete trace was returned. No substitute result was generated.")
        self._complete(batch_id, job_id, result)

    def _complete(self, batch_id, job_id, result):
        with self.lock:
            record, job = self._find(batch_id, job_id)
            if job["status"] in TERMINAL: return
            result = deepcopy(result)
            result["batch"] = {"batch_id": batch_id, "job_id": job_id, "label": record["label"], "job_label": job["label"]}
            result["label"] = job["label"]
            status = result.get("status", "failed")
            if status not in ("completed", "failed", "cancelled"): status = "failed"
            result["status"] = status
            try:
                saved = self.saver(result)
                job.update(run_id=saved["run_id"], result_url="/api/runs/" + saved["run_id"])
            except Exception:
                status = "failed"
                job["error"] = "The run result could not be saved to History. It was not executed again."
            job["status"] = status
            if status != "completed" and job["error"] is None:
                job["error"] = "Run stopped by user" if status == "cancelled" else "This job failed; inspect its saved partial result."
            progress.finish(job["progress_id"], success=status == "completed", cancelled=status == "cancelled")
            record["updated_at"] = _now()
            if all(item["status"] in TERMINAL for item in record["jobs"]):
                statuses = {item["status"] for item in record["jobs"]}
                record["status"] = "completed" if statuses == {"completed"} else "cancelled" if statuses == {"cancelled"} else "completed_with_errors"
            try:
                self._persist(record)
            except Exception:
                record["persistence_error"] = "The latest batch status could not be saved. Check the individual History records before another run."
            if record["status"] != "running":
                runtime = self.active[batch_id]
                if not runtime["released"]:
                    runtime["released"] = True
                    self.capacity_lock.release()
                    if runtime["pool"] is not None: runtime["pool"].shutdown(wait=False)

    def stop(self, batch_id, job_id=None):
        with self.lock:
            record = self.records.get(_id(batch_id))
            if record is None: raise BatchError("Batch not found.")
            if record["status"] != "running": return self._public(record)
            if job_id is not None:
                _, found = self._find(batch_id, job_id)
                targets = [found]
            else:
                record["stop_requested"] = True
                targets = list(record["jobs"])
            for job in targets:
                if job["status"] in TERMINAL: continue
                job["stop_requested"] = True
                progress.request_stop(job["progress_id"])
                runtime = self.active.get(batch_id)
                future = runtime["futures"].get(job["job_id"]) if runtime else None
                if future is not None and future.cancel():
                    self._complete(batch_id, job["job_id"], self._stub(job, "cancelled", "Run stopped by user", no_calls=True))
            record["updated_at"] = _now()
            try:
                self._persist(record)
            except Exception:
                record["persistence_error"] = "The stop request is active, but its latest status could not be saved."
            return self._public(record)
