"""Save real-study configurations without opening narratives or running models.

This first milestone is intentionally setup only. It preserves the existing
event-grouped partition; it never prepares a new split or starts a study.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import tempfile

from .real_cohort import digest
from .real_research import RealResearchStore


ROOT = Path(__file__).resolve().parents[1]
REQUEST_FIELDS = {"title", "package_id", "task_type", "question", "forecast_horizon"}
COUNT_FIELDS = ("eligible_events", "training_events", "test_events",
                "eligible_aircraft_records", "training_aircraft_records", "test_aircraft_records",
                "learning_reports", "test_aircraft_tasks", "candidate_factual_prefixes")
EXECUTION = {
    "enabled": False,
    "reason": "Study execution is not available in this setup milestone. Saving starts no learning or model calls.",
}
POLICIES = {
    "conditions": ["without_history", "with_history"],
    "shared_test_observations": True,
    "shared_engineering_references": True,
    "history_from_learning_partition_only": True,
    "test_answers": "Separate evaluator access only after both predictions are saved and locked.",
    "split_changes": "Not permitted in setup; this configuration uses the existing frozen event partition.",
}
BLOCKERS = [
    "The automatic study controller and cumulative learning workflow are not connected yet.",
    "Test observation timing and answer-leakage reviews must be admitted before prediction.",
    "The requested target, probability model, and evaluation method still need explicit review.",
]


class StudyError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise StudyError(message)


def _safe(path):
    path = Path(path).absolute()
    _require(not any(part.is_symlink() for part in (path, *path.parents)),
             "Study storage and package paths cannot contain symbolic links.")
    return path


def _id(value, label):
    _require(type(value) is str and re.fullmatch(r"[a-f0-9]{32}", value) is not None,
             "Invalid " + label + " identifier.")
    return value


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _read(path):
    path = _safe(path)
    try:
        _require(path.stat().st_size <= 100000, "The saved study exceeds storage capacity.")
        def invalid_constant(_):
            raise ValueError("Non-finite JSON constant")
        value = json.loads(path.read_text(), parse_constant=invalid_constant)
    except (OSError, UnicodeError, ValueError):
        raise StudyError("The saved study is unavailable or invalid.") from None
    _require(type(value) is dict, "The saved study is invalid.")
    return value


def _write_new(path, value):
    path = _safe(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _safe(path)
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".study-", dir=path.parent)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    indent=2, allow_nan=False).encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


def _text(value, maximum, label):
    _require(type(value) is str and 1 <= len(value.strip()) <= maximum
             and not any(ord(char) < 32 and char not in "\n\t" for char in value),
             label + " must be nonempty text of at most " + str(maximum) + " characters.")
    return value.strip()


def _request(value):
    _require(type(value) is dict and set(value) == REQUEST_FIELDS,
             "Supply only title, package_id, task_type, question, and forecast_horizon.")
    result = {
        "title": _text(value["title"], 120, "The study title"),
        "package_id": _id(value["package_id"], "package"),
        "task_type": value["task_type"],
        "question": _text(value["question"], 2000, "The study question"),
        "forecast_horizon": deepcopy(value["forecast_horizon"]),
    }
    _require(result["task_type"] in ("diagnosis", "prognosis"), "Choose diagnosis or prognosis.")
    horizon = result["forecast_horizon"]
    if result["task_type"] == "diagnosis":
        _require(horizon is None, "Diagnosis setup must not include a forecast horizon.")
    else:
        if type(horizon) is dict and set(horizon) == {"kind", "description"} and horizon.get("kind") == "event":
            horizon["description"] = _text(horizon["description"], 2000, "The event-defined forecast horizon")
        else:
            _require(type(horizon) is dict and set(horizon) == {"value", "unit"},
                     "Prognosis setup requires an event-defined horizon or a value and unit.")
            amount = horizon["value"]
            _require(type(amount) in (int, float) and 0 < amount <= 1000000 and math.isfinite(amount),
                     "The forecast horizon must be a finite positive number no greater than 1000000.")
            _require(type(horizon["unit"]) is str and horizon["unit"] in ("seconds", "minutes", "hours", "days"),
                     "Choose seconds, minutes, hours, or days for the forecast horizon.")
    return result


class StudyStore:
    def __init__(self, root=None, packages_root=None):
        self.root = _safe(root if root is not None else ROOT / "runtime/studies")
        self.packages_root = _safe(packages_root if packages_root is not None else ROOT / "runtime/real_research")

    def dataset(self, package_id):
        """Inspect manifest and task metadata only, never report or answer text."""
        _id(package_id, "package")
        path = _safe(self.packages_root / package_id)
        try:
            store = RealResearchStore(path)
            manifest = store.manifest
            _require(manifest.get("package_id") == package_id and manifest.get("schema_version") == 1,
                     "The package identity or schema is invalid.")
            _require(manifest.get("synthetic") is False
                     and manifest.get("status") == "real_source_prepared_review_required",
                     "Choose a prepared real-data package.")
            _require(all(_hash(manifest.get(key)) for key in
                         ("manifest_sha256", "cohort_sha256", "knowledge_sha256")),
                     "The prepared package needs source identity hashes.")
            original = manifest.get("counts")
            _require(type(original) is dict and all(type(original.get(key)) is int and 0 <= original[key] <= 1000000000
                                                  for key in COUNT_FIELDS), "The package counts are invalid.")
            counts = {key: original[key] for key in COUNT_FIELDS}
            _require(counts["training_events"] > 0 and counts["test_events"] > 0
                     and counts["training_events"] + counts["test_events"] == counts["eligible_events"]
                     and counts["training_aircraft_records"] + counts["test_aircraft_records"] == counts["eligible_aircraft_records"]
                     and counts["learning_reports"] == counts["training_aircraft_records"]
                     and counts["test_aircraft_tasks"] == counts["test_aircraft_records"]
                     and counts["candidate_factual_prefixes"] <= counts["test_aircraft_tasks"],
                     "The package split counts are inconsistent.")
            tasks = store._source("tasks.json")
            _require(type(tasks) is list and len(tasks) == counts["test_aircraft_tasks"],
                     "The package test-task inventory is inconsistent.")
            task_ids = []
            for task in tasks:
                _require(type(task) is dict and set(task) ==
                         {"task_id", "event_date", "status", "candidate_sha256", "cause_available"}
                         and type(task["task_id"]) is str
                         and re.fullmatch(r"task-[a-f0-9]{24}", task["task_id"]) is not None
                         and _hash(task["candidate_sha256"]) and task["cause_available"] is True
                         and task["status"] in ("review_required", "no_factual_input_review_required"),
                         "The package test-task metadata is invalid.")
                task_ids.append(task["task_id"])
            _require(len(set(task_ids)) == len(task_ids), "The package repeats a test task.")
        except (OSError, ValueError, KeyError, TypeError):
            raise StudyError("The real-data package is unavailable or its metadata could not be verified.") from None
        return {
            "package_id": package_id,
            "label": "P2 Part 121 events (accidents and incidents)" if manifest.get("preparation_method") == "p2_read_only_sqlite_candidate_adapter_v1" else "Prepared Part 121 accident narratives",
            "status": manifest["status"], "available": True,
            "manifest_sha256": manifest["manifest_sha256"],
            "cohort_sha256": manifest["cohort_sha256"],
            "knowledge_sha256": manifest["knowledge_sha256"],
            "counts": {**counts, "approved_test_tasks": None},
            "review_status": "not_checked_in_setup",
            "split": {"mode": "frozen_event_partition", "unit": "event", "editable": False,
                      "training_fraction": counts["training_events"] / counts["eligible_events"],
                      "test_fraction": counts["test_events"] / counts["eligible_events"],
                      "description": "Existing frozen event-grouped partition; percentages may reflect rounding."},
            "verification": "Package manifest and test-task metadata checked; narrative contents and review approvals are not opened by setup.",
            "execution": deepcopy(EXECUTION), "blockers": list(BLOCKERS),
        }

    def datasets(self):
        results = []
        for path in sorted(self.packages_root.glob("*")):
            if not re.fullmatch(r"[a-f0-9]{32}", path.name):
                continue
            try:
                results.append(self.dataset(path.name))
            except StudyError:
                results.append({"package_id": path.name, "label": "Unavailable prepared package",
                                "status": "unavailable", "available": False,
                                "execution": deepcopy(EXECUTION)})
        return results

    @staticmethod
    def _fingerprint(request, dataset):
        return digest({"request": request, "dataset": {key: dataset[key] for key in
                       ("package_id", "manifest_sha256", "cohort_sha256", "knowledge_sha256")}})

    def create(self, body):
        request = _request(body)
        dataset = self.dataset(request["package_id"])
        fingerprint = self._fingerprint(request, dataset)
        study_id = fingerprint[:32]
        record = {"schema_version": 1, "study_id": study_id, "status": "setup_saved",
                  "created_at": datetime.now(timezone.utc).isoformat(),
                  **request, "dataset": dataset, "policies": deepcopy(POLICIES),
                  "execution": deepcopy(EXECUTION), "request_sha256": fingerprint,
                  "provider_calls": 0}
        record["config_sha256"] = digest(record)
        try:
            _write_new(self.root / (study_id + ".json"), record)
        except FileExistsError:
            existing = self.get(study_id)
            _require(existing["request_sha256"] == fingerprint, "The saved study identifier conflicts with its request.")
            return existing
        return deepcopy(record)

    def get(self, study_id):
        _id(study_id, "study")
        record = _read(self.root / (study_id + ".json"))
        check = deepcopy(record)
        expected = check.pop("config_sha256", None)
        _require(_hash(expected) and digest(check) == expected, "The saved study failed its integrity check.")
        _require(set(record) == {"schema_version", "study_id", "status", "created_at", *REQUEST_FIELDS,
                               "dataset", "policies", "execution", "request_sha256", "provider_calls", "config_sha256"}
                 and record["schema_version"] == 1 and record["study_id"] == study_id
                 and record["status"] == "setup_saved" and record["provider_calls"] == 0
                 and record["policies"] == POLICIES and record["execution"] == EXECUTION,
                 "The saved study schema or execution policy is invalid.")
        request = _request({key: record[key] for key in REQUEST_FIELDS})
        dataset = self.dataset(request["package_id"])
        _require(record["dataset"] == dataset, "The study package changed; the saved configuration cannot silently switch data.")
        fingerprint = self._fingerprint(request, dataset)
        _require(record["request_sha256"] == fingerprint and study_id == fingerprint[:32],
                 "The saved study does not match its request.")
        return deepcopy(record)

    def list_studies(self):
        results = []
        for path in sorted(self.root.glob("*.json")):
            if not re.fullmatch(r"[a-f0-9]{32}\.json", path.name):
                continue
            try:
                results.append(self.get(path.stem))
            except StudyError:
                results.append({"study_id": path.stem, "status": "unavailable",
                                "execution": deepcopy(EXECUTION)})
        return sorted(results, key=lambda record: record.get("created_at", ""), reverse=True)
