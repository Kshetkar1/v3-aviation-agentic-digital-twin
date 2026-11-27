"""Read-only, source-exact inputs for reviewed real development cases.

This module does not run providers, infer missing probabilities, expose full
reports, or read evaluator references. A signed-by-content preparation record
is an integrity check, not proof of independent scientific validation.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from .real_cohort import digest


ROOT = Path(__file__).resolve().parents[1]
CONTRACT_KEYS = {
    "schema_version", "case_id", "label", "status", "development_only",
    "package_id", "report_id", "source", "event_date", "cohort_sha256",
    "source_field_sha256", "scope", "review", "excluded_history_event_ids",
    "observation_spans", "stages", "limitations", "numerical_model_status",
    "causal_model_status", "decision_status", "contract_sha256",
}
SOURCE_KEYS = {"aircraft_key", "ev_id", "source_archive", "source_sha256"}
SCOPE_KEYS = {
    "physical_system", "inverse_unknown", "diagnosis_question", "prognosis_question",
    "decision_question", "causal_diagnosis_limit", "horizon", "diagnosis_type",
    "observed_actions_not_unknowns", "numerical_provenance",
}
REVIEW_KEYS = {
    "reviewer", "training_membership_verified", "test_membership_absent",
    "source_spans_verified", "release_basis", "exposure", "reference_cause_opened",
}
SPAN_KEYS = {"label", "field", "start", "end", "text", "text_sha256",
             "review_status", "availability", "do_not_infer_action"}
STAGE_KEYS = {"id", "label", "span_indices", "note"}


class RealPilotError(ValueError):
    """Fixed, public-safe validation failure; never includes source text."""


def _require(condition, message):
    if not condition:
        raise RealPilotError(message)


def _text(value):
    return type(value) is str and bool(value.strip())


def _identifier(value, pattern=r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", maximum=100):
    _require(type(value) is str and len(value) <= maximum and re.fullmatch(pattern, value) is not None,
             "Invalid real-case identifier.")
    return value


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _plain_strings(value, *, nonempty=False):
    return type(value) is list and (bool(value) or not nonempty) and all(_text(x) for x in value)


def _safe_path(path):
    """Reject symlinks at every component, including configured root ancestors."""
    path = Path(path).absolute()
    _require(not any(part.is_symlink() for part in (path, *path.parents)),
             "Real-case storage cannot contain symbolic links.")
    return path


def _read(path):
    path = _safe_path(path)
    try:
        data = path.read_bytes()
        _require(len(data) <= 16 * 1024 * 1024, "Real-case source is too large.")
        value = json.loads(data)
    except (OSError, ValueError, UnicodeError):
        raise RealPilotError("A real-case record is unavailable or invalid.") from None
    _require(type(value) is dict, "Unexpected real-case record schema.")
    return value, data


def _verify_content_hash(record, name, message):
    check = deepcopy(record)
    expected = check.pop(name, None)
    try:
        valid = _hash(expected) and digest(check) == expected
    except (TypeError, ValueError):
        valid = False
    _require(valid, message)


class RealPilotStore:
    """Expose only explicitly selected, integrity-checked development evidence."""

    def __init__(self, root=None, package_root=None):
        self.root = _safe_path(root if root is not None else ROOT / "runtime" / "real_pilot" / "cases")
        self.package_root = _safe_path(package_root if package_root is not None else ROOT / "runtime" / "real_research")

    def _load(self, case_id):
        _identifier(case_id)
        contract, _ = _read(self.root / (case_id + ".json"))
        _require(set(contract) == CONTRACT_KEYS, "Unexpected real-case contract fields.")
        _verify_content_hash(contract, "contract_sha256", "The real-case contract failed its integrity check.")
        _require(contract["schema_version"] == 1 and type(contract["schema_version"]) is int
                 and contract["case_id"] == case_id, "Unexpected real-case contract identity.")
        _require(contract["development_only"] is True and contract["status"] == "ready_for_evidence_preparation",
                 "Only reviewed development-case preparation is supported.")
        for name in ("label", "event_date", "numerical_model_status", "causal_model_status", "decision_status"):
            _require(_text(contract[name]), "Missing real-case metadata.")
        _identifier(contract["package_id"], r"[a-f0-9]{32}", 32)
        _identifier(contract["report_id"], r"report-[a-f0-9]{24}", 31)
        source = contract["source"]
        _require(type(source) is dict and set(source) == SOURCE_KEYS
                 and all(_text(source[x]) for x in SOURCE_KEYS) and _hash(source["source_sha256"]),
                 "Invalid real-case source identity.")
        scope, review = contract["scope"], contract["review"]
        _require(type(scope) is dict and set(scope) <= SCOPE_KEYS
                 and {"physical_system", "inverse_unknown", "diagnosis_question", "prognosis_question"} <= set(scope),
                 "Invalid real-case scope.")
        _require(all(_plain_strings(v) if k == "observed_actions_not_unknowns" else _text(v)
                     for k, v in scope.items()), "Invalid real-case scope values.")
        _require(type(review) is dict and set(review) == REVIEW_KEYS, "Invalid real-case review.")
        _require(all(review[k] is True for k in ("training_membership_verified", "test_membership_absent", "source_spans_verified"))
                 and review["reference_cause_opened"] is False
                 and all(_text(review[k]) for k in ("reviewer", "release_basis", "exposure")),
                 "The development-case preparation review is incomplete.")
        _require(_plain_strings(contract["limitations"], nonempty=True)
                 and _plain_strings(contract["excluded_history_event_ids"], nonempty=True)
                 and source["ev_id"] in contract["excluded_history_event_ids"],
                 "The case must retain limitations and exclude itself from historical learning.")

        package = self.package_root / contract["package_id"]
        manifest, _ = _read(package / "manifest.json")
        _verify_content_hash(manifest, "manifest_sha256", "The real-data package failed its integrity check.")
        _require(manifest.get("package_id") == contract["package_id"]
                 and _hash(contract["cohort_sha256"])
                 and manifest.get("cohort_sha256") == contract["cohort_sha256"],
                 "The case does not match its frozen cohort.")
        sources = manifest.get("sources")
        _require(type(sources) is list and any(type(s) is dict and s.get("archive") == source["source_archive"]
                 and s.get("sha256") == source["source_sha256"] for s in sources),
                 "The source archive does not match the prepared package.")
        relative = "training/" + contract["report_id"] + ".json"
        files = manifest.get("files", {})
        _require(type(files) is dict and _hash(files.get(relative)), "The case source is not a prepared training report.")
        report, raw = _read(package / relative)
        _require(hashlib.sha256(raw).hexdigest() == files[relative], "The training source failed its integrity check.")
        _require(report.get("report_id") == contract["report_id"] and report.get("source") == source
                 and report.get("event_date") == contract["event_date"]
                 and report.get("complete_source_fields_preserved") is True,
                 "The prepared report does not match the case identity.")
        narratives, hashes = report.get("narratives"), report.get("field_sha256")
        _require(type(narratives) is dict and type(hashes) is dict, "Missing factual source fields.")
        spans = contract["observation_spans"]
        _require(type(spans) is list and 1 <= len(spans) <= 100, "Invalid real-case observation spans.")
        fields, labels, occupied = set(), set(), []
        for span in spans:
            _require(type(span) is dict and set(span) == SPAN_KEYS, "Unexpected observation-span fields.")
            field = span["field"]
            _require(field in ("narr_accp", "narr_accf"), "Only factual narrative fields may provide input.")
            original = narratives.get(field)
            _require(type(original) is str and _hash(hashes.get(field)) and digest(original) == hashes[field],
                     "The factual source field failed its integrity check.")
            start, end = span["start"], span["end"]
            _require(type(start) is int and type(end) is int and 0 <= start < end <= len(original),
                     "An observation span is outside its factual source.")
            _require(_text(span["text"]) and original[start:end] == span["text"]
                     and _hash(span["text_sha256"])
                     and hashlib.sha256(span["text"].encode("utf-8")).hexdigest() == span["text_sha256"],
                     "An observation span differs from its factual source.")
            _identifier(span["label"], r"[a-z][a-z0-9_]*")
            _require(span["label"] not in labels, "Observation span labels must be unique.")
            labels.add(span["label"])
            _require(all(_text(span[k]) for k in ("review_status", "availability", "do_not_infer_action")),
                     "Missing observation preparation labels.")
            _require(not any(other_field == field and start < other_end and end > other_start
                             for other_field, other_start, other_end in occupied),
                     "Observation spans must not overlap or repeat.")
            occupied.append((field, start, end)); fields.add(field)
        _require(len(fields) == 1 and contract["source_field_sha256"] == hashes[next(iter(fields))],
                 "The case does not match its factual field identity.")

        stages = contract["stages"]
        _require(type(stages) is list and 1 <= len(stages) <= 100, "Invalid real-case stages.")
        stage_ids, previous = set(), []
        for stage in stages:
            _require(type(stage) is dict and set(stage) == STAGE_KEYS, "Unexpected real-case stage fields.")
            _identifier(stage["id"])
            indices = stage["span_indices"]
            _require(stage["id"] not in stage_ids and _text(stage["label"]) and _text(stage["note"]),
                     "Missing or duplicate real-case stage labels.")
            _require(type(indices) is list and indices and all(type(i) is int and 0 <= i < len(spans) for i in indices)
                     and indices == sorted(set(indices)) and set(previous) < set(indices),
                     "Stages must add unique ordered observation spans within bounds.")
            _require(not previous or indices[:len(previous)] == previous,
                     "Earlier observations must remain unchanged in later stages.")
            previous = indices; stage_ids.add(stage["id"])
        return contract

    @staticmethod
    def _summary(contract):
        return {key: deepcopy(contract[key]) for key in
                ("case_id", "label", "event_date", "development_only", "status", "numerical_model_status",
                 "causal_model_status", "decision_status")} | {
                    "stage_count": len(contract["stages"]), "mode": "live", "evidence_kind": "real"}

    def list_cases(self):
        _safe_path(self.root)
        if not self.root.exists():
            return []
        _require(self.root.is_dir(), "Real-case storage is unavailable.")
        return [self._summary(self._load(path.stem)) for path in sorted(self.root.glob("*.json"))]

    def get_case(self, case_id):
        contract = self._load(case_id)
        result = self._summary(contract)
        result.update({key: deepcopy(contract[key]) for key in
                       ("source", "scope", "review", "limitations", "excluded_history_event_ids",
                        "contract_sha256", "cohort_sha256", "source_field_sha256")})
        result["stages"] = [{"id": s["id"], "label": s["label"], "note": s["note"],
                             "observation_count": len(s["span_indices"]), "mode": "live"}
                            for s in contract["stages"]]
        return result

    def stage_input(self, case_id, stage_id):
        _identifier(stage_id)
        contract = self._load(case_id)
        stage = next((s for s in contract["stages"] if s["id"] == stage_id), None)
        _require(stage is not None, "Unknown real-case evidence stage.")
        selected = [contract["observation_spans"][i] for i in stage["span_indices"]]
        result = self._summary(contract)
        result.update({"stage_id": stage["id"], "stage_label": stage["label"], "stage_note": stage["note"],
                       "span_indices": list(stage["span_indices"]),
                       "narrative": "\n\n".join(s["text"] for s in selected),
                       "observations": [deepcopy(s) for s in selected],
                       "source": deepcopy(contract["source"]), "scope": deepcopy(contract["scope"]),
                       "review": deepcopy(contract["review"]), "limitations": deepcopy(contract["limitations"]),
                       "excluded_history_event_ids": deepcopy(contract["excluded_history_event_ids"]),
                       "provenance": {key: contract[key] for key in
                                      ("package_id", "report_id", "cohort_sha256", "source_field_sha256", "contract_sha256")},
                       "provider_calls": 0,
                       "preparation_only": True})
        return result
