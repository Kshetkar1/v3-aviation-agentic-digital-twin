"""Ephemeral run progress metadata; never stores request bodies or provider keys."""
from collections import OrderedDict
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
import math
import re
import threading
import time

_CURRENT = ContextVar("v3_progress_id", default=None)
_LOCK = threading.RLock()
_RECORDS = OrderedDict()
_MAX_RECORDS = 256
_ACTIVE_TTL = 3600.0
_FINISHED_TTL = 900.0
class RunCancelled(RuntimeError):
    """Raised at execution boundaries after an explicit user stop request."""


_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def _identifier(progress_id):
    if not isinstance(progress_id, str) or not _ID.fullmatch(progress_id):
        raise ValueError("Invalid progress identifier.")
    return progress_id


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError("Progress counts must be nonnegative integers.")
    return value


def _label(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 160:
        raise ValueError("Progress labels must be short strings.")
    return value


def _cleanup(now):
    expired = [key for key, record in _RECORDS.items()
               if now - record["_updated"] > (_FINISHED_TTL if record["status"] in {"completed", "failed", "cancelled"} else _ACTIVE_TTL)]
    for key in expired:
        del _RECORDS[key]
    while len(_RECORDS) > _MAX_RECORDS:
        _RECORDS.popitem(last=False)


def _public(record, now):
    result = {key: deepcopy(value) for key, value in record.items() if not key.startswith("_")}
    end = record.get("_finished", now)
    result["elapsed_seconds"] = round(max(0.0, end - record["_started"]), 3)
    total = result["total_steps"]
    if result["status"] == "completed":
        result["percent"] = 100
    elif total is not None and total > 0:
        result["percent"] = min(99, math.floor(100 * result["completed_steps"] / total))
    else:
        result["percent"] = None
    return result


def begin(progress_id, total_steps=None):
    """Begin a queued run. A total is optional until routing has completed."""
    key = _identifier(progress_id)
    if total_steps is not None:
        total_steps = _count(total_steps)
    now = time.monotonic()
    with _LOCK:
        _cleanup(now)
        if key in _RECORDS:
            raise ValueError("Progress identifier already exists.")
        record = {"progress_id": key, "status": "queued", "completed_steps": 0,
                  "total_steps": total_steps, "current_stage": "Queued", "current_actor": None, "stages": [],
                  "_started": now, "_updated": now, "_stop_event": threading.Event()}
        _RECORDS[key] = record
        _cleanup(now)
        return _public(record, now)


def update(progress_id, *, completed_steps=None, total_steps=None,
           current_stage=None, current_actor=None, status="running"):
    """Update actual completion counts and the currently executing stage."""
    key = _identifier(progress_id)
    if status not in {"queued", "running"}:
        raise ValueError("Use finish for terminal progress status.")
    if completed_steps is not None:
        completed_steps = _count(completed_steps)
    if total_steps is not None:
        total_steps = _count(total_steps)
    current_stage, current_actor = _label(current_stage), _label(current_actor)
    now = time.monotonic()
    with _LOCK:
        _cleanup(now)
        record = _RECORDS.get(key)
        if record is None:
            return None
        if record["status"] in {"completed", "failed", "cancelled"}:
            return _public(record, now)
        if completed_steps is not None:
            record["completed_steps"] = max(record["completed_steps"], completed_steps)
        if total_steps is not None:
            record["total_steps"] = max(total_steps, record["completed_steps"])
        elif record["total_steps"] is not None:
            record["total_steps"] = max(record["total_steps"], record["completed_steps"])
        if current_stage is not None:
            record["current_stage"] = current_stage
        # A stage may have no actor, so omission intentionally clears the actor.
        record["current_actor"] = current_actor
        record["status"] = "stopping" if record["_stop_event"].is_set() else status
        record["_updated"] = now
        _RECORDS.move_to_end(key)
        return _public(record, now)


def finish(progress_id, *, success=True, cancelled=False, completed_steps=None, total_steps=None):
    """Finish a run without claiming unobserved steps were performed."""
    key = _identifier(progress_id)
    if completed_steps is not None:
        completed_steps = _count(completed_steps)
    if total_steps is not None:
        total_steps = _count(total_steps)
    now = time.monotonic()
    with _LOCK:
        _cleanup(now)
        record = _RECORDS.get(key)
        if record is None:
            return None
        if record["status"] in {"completed", "failed", "cancelled"}:
            return _public(record, now)
        if completed_steps is not None:
            record["completed_steps"] = max(record["completed_steps"], completed_steps)
        if total_steps is not None:
            record["total_steps"] = max(total_steps, record["completed_steps"])
        if success and not cancelled:
            # Once complete, the observed count replaces the earlier plan.
            record["total_steps"] = record["completed_steps"]
        record.update(status="cancelled" if cancelled else "completed" if success else "failed", current_stage="Stopped by user" if cancelled else "Completed" if success else "Stopped after an error",
                      current_actor=None, _updated=now, _finished=now)
        return _public(record, now)


def get(progress_id):
    key = _identifier(progress_id)
    now = time.monotonic()
    with _LOCK:
        _cleanup(now)
        record = _RECORDS.get(key)
        return _public(record, now) if record is not None else None


@contextmanager
def track(progress_id):
    """Bind progress to this execution context; callers own begin/finish."""
    token = _CURRENT.set(_identifier(progress_id) if progress_id is not None else None)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def publish(stage, actor=None, status="running", completed_steps=None, total_steps=None):
    """Publish stage progress. A completed stage does not finish the whole run."""
    progress_id = _CURRENT.get()
    if progress_id is None:
        return None
    normalized = {"started": "running", "complete": "completed", "success": "completed"}.get(status, status)
    if normalized not in {"queued", "running", "completed", "computed", "unavailable", "rejected", "failed", "accepted", "skipped", "error", "cancelled"}:
        normalized = "running"
    with _LOCK:
        updated = update(progress_id, current_stage=stage, current_actor=actor,
                         status="queued" if normalized == "queued" else "running",
                         completed_steps=completed_steps, total_steps=total_steps)
        record = _RECORDS.get(progress_id)
        if record is None or record["status"] in {"completed", "failed", "cancelled"}:
            return updated
        stages = record["stages"]
        item = next((item for item in stages if item["stage"] == stage and item["actor"] == actor), None)
        if item is None:
            stages.append({"stage": stage, "actor": actor, "status": normalized})
            del stages[:-256]
        else:
            item["status"] = normalized
        return _public(record, time.monotonic())


def request_stop(progress_id):
    """Request cooperative cancellation; an in-flight provider may still return."""
    key = _identifier(progress_id)
    now = time.monotonic()
    with _LOCK:
        _cleanup(now)
        record = _RECORDS.get(key)
        if record is None:
            return None
        if record["status"] not in {"completed", "failed", "cancelled"}:
            record["_stop_event"].set()
            record["status"] = "stopping"
            record["_updated"] = now
        return _public(record, now)


def check_cancelled():
    """Check the bound run at a safe stage boundary without cancelling others."""
    progress_id = _CURRENT.get()
    if progress_id is None:
        return
    with _LOCK:
        record = _RECORDS.get(progress_id)
        cancelled = record is not None and record["_stop_event"].is_set()
    if cancelled:
        raise RunCancelled("Run stopped by user.")
