"""Explicit unavailable-input decisions, separate from observations and scores.

A hash binds the declaration to a saved study and source version. It does not
certify the reviewer's scientific judgment. Reading or saving never activates it.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from .model_contracts import digest
from .observation_review import load_review_source


# Review findings are neither predictions nor reference-answer labels.
INPUT_UNAVAILABLE_REASONS = ("no_usable_observations", "source_binding_unresolved")
PROGNOSIS_INPUT_UNAVAILABLE_REASONS = (
    "no_usable_forecast_observations", "forecast_ordering_unresolved",
    "forecast_horizon_unresolved", "source_binding_unresolved")


class StudyInputDispositionError(ValueError):
    pass


def _require(value, message):
    if not value:
        raise StudyInputDispositionError(message)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _safe(path):
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)),
             "Input-disposition storage cannot use symbolic links.")
    return path


def _text(value, limit, label):
    _require(type(value) is str and bool(value.strip()) and len(value) <= limit
             and not any(ord(c) < 32 and c not in "\n\t" for c in value),
             label + " must be nonempty text within its length limit.")
    return value.strip()


REVIEW_FIELDS = {"source_material_sha256", "status", "reason_code", "reason", "reviewer", "approved"}
RECORD_FIELDS = REVIEW_FIELDS | {"schema_version", "kind", "study_id", "study_config_sha256",
    "package_id", "package_manifest_sha256", "task_id", "event_id", "created_at", "sha256"}
PROGNOSIS_RECORD_FIELDS = RECORD_FIELDS | {"task_type", "question", "forecast_horizon", "source_identity"}


def _review(review, *, prognosis=False):
    _require(type(review) is dict and set(review) == REVIEW_FIELDS,
             "Supply the source identity, unavailable status, reason and explicit reviewer confirmation.")
    _require(review["approved"] is True, "The unavailable-input decision requires explicit confirmation.")
    _require(review["status"] == "input_unavailable"
             and type(review["reason_code"]) is str
             and review["reason_code"] in (PROGNOSIS_INPUT_UNAVAILABLE_REASONS if prognosis else INPUT_UNAVAILABLE_REASONS),
             "Choose a supported unavailable-input reason for this study type.")
    _require(_hash(review["source_material_sha256"]), "Invalid source-material identity.")
    return {**deepcopy(review), "reason": _text(review["reason"], 4000, "The reason"),
            "reviewer": _text(review["reviewer"], 200, "The reviewer")}


def _forecast_context(value):
    """Validate declared study intent without inventing a predictor task."""
    _require(value.get('task_type') == 'prognosis', 'The unavailable forecast has the wrong study type.')
    _text(value.get('question'), 2000, 'The forecast study question')
    horizon = value.get('forecast_horizon')
    _require(type(horizon) is dict and set(horizon) == {'kind', 'description'}
             and horizon['kind'] == 'event', 'An unavailable forecast must retain its exact event-bounded study horizon.')
    _text(horizon['description'], 2000, 'The study horizon')
    source = value.get('source_identity')
    _require(type(source) is dict and set(source) == {'ev_id', 'aircraft_key', 'source_archive', 'source_sha256'}
             and source['ev_id'] == value.get('event_id')
             and type(source['aircraft_key']) in (str, int) and bool(str(source['aircraft_key']).strip())
             and _hash(source['source_sha256']), 'The unavailable forecast needs its original aircraft/source identity.')
    _text(str(source['aircraft_key']), 160, 'The source aircraft identity')
    _text(source['source_archive'], 4000, 'The source archive')


class StudyInputDispositionStore:
    def __init__(self, directory, studies, source_factory):
        self.directory = _safe(directory)
        self.studies = studies
        self.source_factory = source_factory

    def _path(self, record_id):
        _require(_hash(record_id), "Invalid input-disposition identity.")
        return _safe(self.directory / (record_id + ".json"))

    def _context(self, study_id, task_id):
        _require(type(study_id) is str and re.fullmatch(r"[a-f0-9]{32}", study_id), "Invalid study identity.")
        _require(type(task_id) is str and re.fullmatch(r"task-[a-zA-Z0-9_-]{1,100}", task_id), "Invalid task identity.")
        study = self.studies.get(study_id)
        _require(type(study) is dict and study.get("study_id") == study_id and _hash(study.get("config_sha256"))
                 and study["config_sha256"] == digest({k:v for k,v in study.items() if k != "config_sha256"}),
                 "The saved study failed its integrity check.")
        source = self.source_factory(study["package_id"])
        _require(source.manifest.get("package_id") == study["package_id"]
                 and source.manifest.get("manifest_sha256") == study["dataset"]["manifest_sha256"],
                 "The study source package has changed.")
        tasks = [t for t in source.list_tasks() if t.get("task_id") == task_id]
        _require(len(tasks) == 1, "The task does not belong to this study's frozen test inventory.")
        prognosis = study.get('task_type') == 'prognosis'
        _require(study.get('task_type') in ('diagnosis', 'prognosis'), 'Unknown study type for input disposition.')
        if not prognosis:
            _require(tasks[0].get("review_status") != "invalid_review", "The task has an invalid observation review.")
        if not prognosis and tasks[0].get("review_status") == "approved":
            approved = source.latest_review(task_id)
            _require(not (approved.get("approved") is True and type(approved.get("observation_text")) is str
                          and approved["observation_text"].strip()),
                     "This task already has an approved observation; it cannot be marked input unavailable.")
        material = load_review_source(source, task_id)
        event_id = material.get("source", {}).get("ev_id")
        _require(type(event_id) is str and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}", event_id),
                 "The reviewed source has an invalid event identity.")
        context = {"study_id": study_id, "study_config_sha256": study["config_sha256"],
                "package_id": study["package_id"], "package_manifest_sha256": study["dataset"]["manifest_sha256"],
                "task_id": task_id, "event_id": event_id, "source_material_sha256": material["sha256"]}
        if prognosis:
            context.update(task_type='prognosis', question=study.get('question'),
                           forecast_horizon=deepcopy(study.get('forecast_horizon')),
                           source_identity=deepcopy(material['source']))
            _forecast_context(context)
        return context

    def _read(self, record_id):
        path = self._path(record_id)
        _require(path.is_file() and path.stat().st_size <= 32000, "The saved input disposition is unavailable or oversized.")
        try:
            value = json.loads(path.read_text(), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError, UnicodeError):
            raise StudyInputDispositionError("The input disposition is unreadable.") from None
        prognosis = type(value) is dict and type(value.get('schema_version')) is int and value['schema_version'] == 2
        _require(type(value) is dict and set(value) == (PROGNOSIS_RECORD_FIELDS if prognosis else RECORD_FIELDS)
                 and type(value.get("schema_version")) is int and value["schema_version"] == (2 if prognosis else 1)
                 and value.get("kind") == ("reviewed_prognosis_input_disposition" if prognosis else "reviewed_input_disposition")
                 and value.get("sha256") == record_id
                 and digest({k:v for k,v in value.items() if k != "sha256"}) == record_id,
                 "The saved input disposition failed its integrity check.")
        _review({k:value[k] for k in REVIEW_FIELDS}, prognosis=prognosis)
        if prognosis:
            _forecast_context(value)
        try:
            stamp = datetime.fromisoformat(value["created_at"])
            _require(stamp.tzinfo is not None, "The disposition timestamp is invalid.")
        except (TypeError, ValueError):
            raise StudyInputDispositionError("The disposition timestamp is invalid.") from None
        return value

    def save(self, study_id, task_id, review):
        study = self.studies.get(study_id)
        prognosis = type(study) is dict and study.get('task_type') == 'prognosis'
        declaration = _review(review, prognosis=prognosis)
        context = self._context(study_id, task_id)
        _require(declaration["source_material_sha256"] == context["source_material_sha256"],
                 "The reviewed source material changed; inspect it again before saving.")
        value = {"schema_version":2 if prognosis else 1,
                 "kind":"reviewed_prognosis_input_disposition" if prognosis else "reviewed_input_disposition",
                 **context, **declaration,
                 "created_at":datetime.now(timezone.utc).isoformat()}
        value["sha256"] = digest(value)
        path = self._path(value["sha256"])
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        _safe(self.directory)
        fd, temporary = tempfile.mkstemp(dir=self.directory, prefix=".pending-")
        try:
            with os.fdopen(fd, "w") as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(value, stream, ensure_ascii=False, allow_nan=False)
                stream.flush(); os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                _require(self._read(value["sha256"]) == value, "An immutable disposition already differs.")
        finally:
            Path(temporary).unlink(missing_ok=True)
        return deepcopy(value)

    def get(self, study_id, record_id):
        value = self._read(record_id)
        _require(value["study_id"] == study_id, "The input disposition belongs to another study.")
        expected = self._context(study_id, value["task_id"])
        _require(value['schema_version'] == (2 if expected.get('task_type') == 'prognosis' else 1),
                 'A disposition for one task type cannot release another task type.')
        _require(all(k in value and value[k] == v for k,v in expected.items()),
                 "The input disposition is stale or belongs to another task or source.")
        return deepcopy(value)

    def list(self, study_id):
        """Scalar review metadata only; an entry still requires get before use."""
        self.studies.get(study_id)
        records = []
        for path in sorted(self.directory.glob("*.json")):
            if not _hash(path.stem):
                continue
            value = self._read(path.stem)
            if value["study_id"] != study_id:
                continue
            try:
                self.get(study_id, path.stem)
                value["binding_status"] = "current"
            except (ValueError, OSError):
                value["binding_status"] = "stale"
            records.append(value)
        return records
