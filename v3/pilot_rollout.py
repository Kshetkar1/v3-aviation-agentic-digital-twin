"""Source-exact adapter from reviewed pilot stages to conditional kinematics.

The extraction map is private, manually reviewed and content-addressed. This
adapter checks the stated numeric tokens, but does not pretend that matching
two numbers automatically establishes their semantic relationship.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import re

from .real_cohort import digest
from .real_pilot import RealPilotError, RealPilotStore
from . import rollout_model
from .rollout_model import MODEL_ID, RolloutModelError, analyze_rollout


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_KEYS = {"schema_version", "case_id", "contract_sha256", "review", "points", "manifest_sha256"}
POINT_KEYS = {"id", "span_index", "speed_knots", "remaining_feet", "speed_token", "distance_token"}
# Capture the source revision once for this loaded adapter. A running process
# keeps this identity even if source files on disk are changed before restart.
_MODEL_IDENTITY = {
    "schema_version": 1,
    "model_id": MODEL_ID,
    "version_label": "v1",
    "model_source_sha256": hashlib.sha256(Path(rollout_model.__file__).read_bytes()).hexdigest(),
    "adapter_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    "identity_basis": "SHA-256 of model and adapter source at adapter import",
}
_MODEL_IDENTITY["version_id"] = digest(_MODEL_IDENTITY)


class PilotRolloutError(ValueError):
    """Public-safe error which does not echo private source data or paths."""


def _require(condition, message):
    if not condition:
        raise PilotRolloutError(message)


def _identifier(value):
    _require(type(value) is str and len(value) <= 100
             and re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", value) is not None,
             "Invalid development case or stage identifier.")


def _safe(path):
    path = Path(path).absolute()
    _require(not any(part.is_symlink() for part in (path, *path.parents)),
             "Rollout extraction storage cannot contain symbolic links.")
    return path


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _numeric_token(token, value, text):
    _require(type(token) is str and re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", token) is not None,
             "Extraction tokens must contain exact source numbers.")
    _require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
             "Extracted speed and distance must be finite nonnegative numbers.")
    try:
        same = Decimal(token.replace(",", "")) == Decimal(str(value))
    except InvalidOperation:
        same = False
    _require(same, "A numeric extraction differs from its source token.")
    boundary = r"(?<![A-Za-z0-9_.,])" + re.escape(token) + r"(?![A-Za-z0-9_.,])"
    _require(re.search(boundary, text) is not None, "A numeric token is absent or is part of a different source number.")


class RolloutPilotStore:
    def __init__(self, pilot_store=None, root=None):
        self.pilot_store = pilot_store if pilot_store is not None else RealPilotStore()
        self.root = _safe(root if root is not None else ROOT / "runtime" / "real_pilot" / "models")

    def _manifest(self, case_id):
        path = _safe(self.root / (case_id + ".json"))
        try:
            _require(path.stat().st_size <= 2 * 1024 * 1024, "The rollout extraction map is too large.")
            value = json.loads(path.read_text())
        except (OSError, UnicodeError, ValueError):
            raise PilotRolloutError("A reviewed rollout extraction map is unavailable or invalid.") from None
        _require(type(value) is dict and set(value) == MANIFEST_KEYS, "Unexpected rollout extraction map fields.")
        check = deepcopy(value); expected = check.pop("manifest_sha256")
        try:
            valid_hash = _hash(expected) and digest(check) == expected
        except (TypeError, ValueError):
            valid_hash = False
        _require(valid_hash, "The rollout extraction map failed its integrity check.")
        _require(type(value["schema_version"]) is int and value["schema_version"] == 1
                 and value["case_id"] == case_id and _hash(value["contract_sha256"]),
                 "The rollout extraction map has an invalid identity.")
        review = value["review"]
        _require(type(review) is dict and set(review) == {"reviewer", "source_mapping_reviewed", "mapping_note"}
                 and review["source_mapping_reviewed"] is True
                 and all(type(review[key]) is str and review[key].strip() and len(review[key]) <= 3000
                         for key in ("reviewer", "mapping_note")),
                 "The numeric source pairing requires an explicit preparation review.")
        points = value["points"]
        _require(type(points) is list and 2 <= len(points) <= 1000, "The extraction map needs ordered sample points.")
        seen, last_span = set(), -1
        for point in points:
            _require(type(point) is dict and set(point) == POINT_KEYS, "Unexpected extracted point fields.")
            identifier = point["id"]
            _require(type(identifier) is str and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", identifier)
                     and identifier not in seen, "Extracted sample IDs must be valid and unique.")
            span = point["span_index"]
            _require(type(span) is int and span >= 0 and span >= last_span,
                     "Extracted samples must follow their reviewed source-span order.")
            seen.add(identifier); last_span = span
        return value

    def calculate(self, case_id, stage_id, assumptions=None):
        _identifier(case_id); _identifier(stage_id)
        options = {} if assumptions is None else deepcopy(assumptions)
        _require(type(options) is dict and set(options) <= {"boundary_remaining_feet", "sensitivity"},
                 "Unknown rollout calculation assumptions.")
        try:
            stage = self.pilot_store.stage_input(case_id, stage_id)
        except (RealPilotError, OSError, ValueError):
            raise PilotRolloutError("The selected pilot stage failed its source checks.") from None
        _require(type(stage) is dict and stage.get("case_id") == case_id and stage.get("stage_id") == stage_id
                 and stage.get("mode") == "live" and stage.get("evidence_kind") == "real",
                 "The rollout calculation requires a verified real development stage.")
        manifest = self._manifest(case_id)
        _require(manifest["contract_sha256"] == stage.get("provenance", {}).get("contract_sha256"),
                 "The extraction map belongs to a different source contract.")
        indices, spans = stage.get("span_indices"), stage.get("observations")
        _require(type(indices) is list and type(spans) is list and len(indices) == len(spans)
                 and all(type(index) is int and index >= 0 for index in indices)
                 and indices == sorted(set(indices)), "The selected stage has invalid observation indices.")
        by_index = dict(zip(indices, spans))
        samples, extraction_receipts = [], []
        for point in manifest["points"]:
            if point["span_index"] not in by_index:
                continue
            span = by_index[point["span_index"]]
            _require(type(span) is dict and type(span.get("text")) is str and type(span.get("label")) is str,
                     "An admitted observation span is incomplete.")
            _require(_hash(span.get("text_sha256"))
                     and hashlib.sha256(span["text"].encode("utf-8")).hexdigest() == span["text_sha256"],
                     "An admitted observation span failed its text integrity check.")
            _numeric_token(point["speed_token"], point["speed_knots"], span["text"])
            _numeric_token(point["distance_token"], point["remaining_feet"], span["text"])
            samples.append({"id": point["id"], "speed_knots": point["speed_knots"],
                            "remaining_feet": point["remaining_feet"], "source_quote": span["text"],
                            "source_span_id": span["label"]})
            extraction_receipts.append({"sample_id": point["id"], "source_span_index": point["span_index"],
                                        "source_span_id": span["label"], "source_text_sha256": span.get("text_sha256"),
                                        "speed_token": point["speed_token"], "distance_token": point["distance_token"]})
        _require(len(samples) >= 2, "This stage does not yet contain two reviewed rollout samples.")
        try:
            calculation = analyze_rollout(samples, **options)
        except (RolloutModelError, TypeError, ValueError):
            raise PilotRolloutError("The selected samples or assumptions do not support this rollout calculation.") from None
        _require(calculation.get("model_id") == _MODEL_IDENTITY["model_id"],
                 "The calculation returned an unexpected model identity.")
        return {"case_id": case_id, "stage_id": stage_id, "source": deepcopy(stage.get("source", {})),
                "model_identity": deepcopy(_MODEL_IDENTITY),
                "review": {"reviewer": manifest["review"]["reviewer"], "source_mapping_reviewed": True,
                           "mapping_note": "Numeric pairings for the admitted source spans were manually reviewed; token matching is not independent calibration."},
                "provenance": {**deepcopy(stage.get("provenance", {})),
                               "extraction_manifest_sha256": manifest["manifest_sha256"],
                               "selected_span_indices": list(indices), "sample_sources": extraction_receipts},
                "calculation": calculation,
                "limitations": [
                    "This is a deterministic, conditional kinematic calculation, not a causal Bayesian probability.",
                    "Reported values may be approximate; no measurement-error distribution is inferred from displayed precision.",
                    "The extraction mapping was manually reviewed; numeric token matching alone does not establish semantic pairing.",
                    "Only samples from this selected stage entered the calculation; no later reference outcome was used for scoring."],
                "provider_calls": 0, "reference_comparison": "not_performed"}
