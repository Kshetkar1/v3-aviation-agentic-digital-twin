"""Source-bound prognosis releases and separate, post-lock outcome references.

Only explicit trusted review actions write records. Hashes detect changes; they
do not certify a reviewer's interpretation. No model or provider is called.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from .input_limits import MAX_NARRATIVE_CHARACTERS
from .model_contracts import digest, task_contract
from .observation_review import load_review_source


class PrognosisReviewError(ValueError):
    pass


def _require(ok, message):
    if not ok:
        raise PrognosisReviewError(message)


def _text(value, limit=10000):
    return type(value) is str and bool(value.strip()) and len(value) <= limit


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _safe(path):
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)),
             "Prognosis storage cannot use symbolic links.")
    return path


def _verified(value, key):
    _require(type(value) is dict and _hash(value.get(key))
             and value[key] == digest({k: v for k, v in value.items() if k != key}),
             "A prognosis record failed its integrity check.")


def review_source(source_store, task_id, material_id=None):
    """Read trusted two-column material, never the diagnosis cause column."""
    return deepcopy(load_review_source(source_store, task_id, material_id))


def _source(study, source):
    _verified(study, "config_sha256")
    _verified(source, "sha256")
    _require(study.get("task_type") == "prognosis", "Diagnosis approval cannot release prognosis observations.")
    _require(source.get("package_id") == study["dataset"]["package_id"]
             and source.get("package_manifest_sha256") == study["dataset"]["manifest_sha256"],
             "The prognosis source belongs to a different study package.")
    _require(_text(source.get("task_id"), 128) and type(source.get("source")) is dict
             and set(source["source"]) == {"ev_id", "aircraft_key", "source_archive", "source_sha256"}
             and _text(source["source"].get("ev_id"), 160)
             and type(source["source"].get("aircraft_key")) in (str, int)
             and _text(str(source["source"]["aircraft_key"]), 160),
             "The prognosis source needs an event, aircraft and task identity.")
    fields = source.get("fields")
    _require(type(fields) is dict and set(fields) == {"narr_accp", "narr_accf"}
             and all(type(v) is str for v in fields.values())
             and source.get("field_sha256") == {k: digest(v) for k, v in fields.items()},
             "The prognosis source must preserve both original narrative fields.")


def validate_source_window(source, window):
    """Return one exact contiguous early slice; no assembled or causal text."""
    _require(type(window) is dict and set(window) == {"field", "start", "end"},
             "A forecast source window needs exactly a field, start and end.")
    field, start, end = window["field"], window["start"], window["end"]
    _require(field in ("narr_accp", "narr_accf") and type(start) is int and type(end) is int,
             "Invalid forecast source window.")
    text = source["fields"][field]
    _require(0 <= start < end <= len(text) and text[start:end].strip()
             and end - start <= MAX_NARRATIVE_CHARACTERS,
             "Forecast observations must be a bounded exact source slice.")
    return text[start:end]


def _task(study, value):
    valid = task_contract(value)
    horizon = study.get("forecast_horizon")
    _require(type(horizon) is dict and set(horizon) == {"kind", "description"}
             and horizon["kind"] == "event" and _text(horizon["description"]),
             "This prognosis review requires an explicit event-bounded study horizon.")
    _require(valid["task_type"] == "prognosis" and valid["question"] == study["question"]
             and valid["forecast_horizon"] == horizon["description"],
             "The exact prognosis question or event horizon differs from the study.")
    return deepcopy(value), valid["sha256"]


def _review(value):
    required = {"approved", "reviewer", "scope", "timing_basis", "timing_checked",
                "outcome_leakage_checked", "source_identity_checked"}
    _require(type(value) is dict and set(value) == required
             and all(value[k] is True for k in ("approved", "timing_checked", "outcome_leakage_checked", "source_identity_checked"))
             and all(_text(value[k]) for k in ("reviewer", "scope", "timing_basis")),
             "Prognosis release requires explicit identity, timing and outcome-leakage review.")


class PrognosisReviewStore:
    def __init__(self, root, selection_store=None):
        self.root = _safe(root)
        # Explicit trusted dependency; a linked record never falls back to an
        # unlinked/manual review when its commitment store is unavailable.
        self.selection_store = selection_store

    def _selection(self, binding, study, source, task, window):
        _require(type(binding) is dict
                 and set(binding) == {'packet_id', 'commitment_sha256'}
                 and all(_hash(value) for value in binding.values()),
                 'A selection binding needs its exact packet and commitment identities.')
        _require(self.selection_store is not None
                 and callable(getattr(self.selection_store, 'review_candidate', None)),
                 'The trusted forecast selection store is required for this linked review.')
        candidate = self.selection_store.review_candidate(binding['packet_id'], study=study, source=source)
        _require(candidate['selection_commitment'] == binding
                 and candidate['task_id'] == source['task_id']
                 and candidate['task'] == task and candidate['source_window'] == window
                 and candidate['approved'] is False and candidate['execution_eligible'] is False,
                 'The review task, cutoff or commitment differs from the saved early selection.')
        provenance = candidate['selection_provenance']
        _require(type(provenance) is dict and set(provenance) == {'protocol_id', 'release_id'}
                 and all(_hash(value) for value in provenance.values()),
                 'The selection provenance is invalid.')
        return {**deepcopy(binding), **deepcopy(provenance)}

    def _path(self, kind, identity):
        _require(kind in {"reviews", "outcomes"} and _hash(identity), "Invalid prognosis record identity.")
        return _safe(self.root / kind / (identity + ".json"))

    def _read(self, kind, identity):
        path = self._path(kind, identity)
        _require(path.is_file() and path.stat().st_size <= 4_000_000, "Prognosis review is unavailable or too large.")
        try:
            value = json.loads(path.read_text(), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError, UnicodeError):
            raise PrognosisReviewError("The prognosis record is unreadable.") from None
        _verified(value, "record_sha256")
        return value

    def _write(self, kind, identity, value):
        path = self._path(kind, identity)
        data = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True).encode()
        _require(len(data) <= 4_000_000, "Prognosis review exceeds storage capacity.")
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _safe(path)
        fd, temporary = tempfile.mkstemp(prefix=".prognosis-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(data); stream.flush(); os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                _require(self._read(kind, identity) == value, "An immutable prognosis record already differs.")
        finally:
            Path(temporary).unlink(missing_ok=True)

    def save_review(self, study, source, payload):
        _source(study, source)
        required = {"task_id", "task", "source_window", "review"}
        _require(type(payload) is dict and set(payload) in (required, required | {'selection_commitment'}),
                 "A prognosis review needs its exact task, early window and explicit review.")
        _require(payload["task_id"] == source["task_id"], "The review belongs to another aircraft task.")
        task, task_hash = _task(study, payload["task"])
        _review(payload["review"])
        text = validate_source_window(source, payload["source_window"])
        selection = (self._selection(payload['selection_commitment'], study, source, task,
                                     payload['source_window'])
                     if 'selection_commitment' in payload else None)
        version = 2 if selection is not None else 1
        projection = {"schema_version": version, "approved": True, "study_id": study["study_id"],
            "study_config_sha256": study["config_sha256"], "task_id": source["task_id"],
            "source": deepcopy(source["source"]), "source_material_sha256": source["sha256"],
            "source_field_sha256": source["field_sha256"][payload["source_window"]["field"]],
            "source_window": deepcopy(payload["source_window"]), "observation_text": text,
            "task": task, "task_sha256": task_hash, "stage_id": "approved_forecast",
            "horizon": {"kind": "event", "description": task["forecast_horizon"]},
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "review_metadata_sha256": digest(payload["review"])}
        if selection is not None:
            projection['selection_commitment'] = selection
        projection["outcome_ref"] = digest(projection)
        projection["review_sha256"] = digest(projection)
        record = {"schema_version": version, "projection": projection, "private_review": deepcopy(payload["review"])}
        record["record_sha256"] = digest(record)
        self._write("reviews", projection["review_sha256"], record)
        return deepcopy(projection)

    create = save_review

    def get(self, review_id, study, source):
        _source(study, source)
        record = self._read("reviews", review_id)
        _require(set(record) == {"schema_version", "projection", "private_review", "record_sha256"}
                 and type(record['schema_version']) is int and record["schema_version"] in (1, 2),
                 "Invalid saved prognosis review.")
        version = record['schema_version']
        value = record["projection"]
        _verified(value, "review_sha256")
        expected = {"schema_version", "approved", "study_id", "study_config_sha256", "task_id", "source",
                    "source_material_sha256", "source_field_sha256", "source_window", "observation_text", "task",
                    "task_sha256", "stage_id", "horizon", "reviewed_at", "review_metadata_sha256", "outcome_ref", "review_sha256"}
        if version == 2:
            expected.add('selection_commitment')
        _require(set(value) == expected and value["review_sha256"] == review_id and value["approved"] is True
                 and type(value['schema_version']) is int and value["schema_version"] == version
                 and value["stage_id"] == "approved_forecast",
                 "The saved release is not a prognosis approval.")
        _review(record["private_review"])
        _require(value["review_metadata_sha256"] == digest(record["private_review"]), "Private review provenance differs.")
        _require(value["study_id"] == study["study_id"] and value["study_config_sha256"] == study["config_sha256"]
                 and value["task_id"] == source["task_id"] and value["source"] == source["source"]
                 and value["source_material_sha256"] == source["sha256"],
                 "The prognosis review belongs to a different study, event, aircraft or source version.")
        task, task_hash = _task(study, value["task"])
        text = validate_source_window(source, value["source_window"])
        _require(value["task_sha256"] == task_hash and value["observation_text"] == text
                 and value["source_field_sha256"] == source["field_sha256"][value["source_window"]["field"]]
                 and value["horizon"] == {"kind": "event", "description": task["forecast_horizon"]}
                 and value["outcome_ref"] == digest({k: v for k, v in value.items() if k not in {"outcome_ref", "review_sha256"}}),
                 "The forecast cutoff, observations, task or horizon changed.")
        if version == 2:
            selection = value['selection_commitment']
            _require(type(selection) is dict
                     and set(selection) == {'packet_id', 'commitment_sha256', 'protocol_id', 'release_id'}
                     and all(_hash(identity) for identity in selection.values()),
                     'Invalid saved selection commitment provenance.')
            resolved = self._selection({key: selection[key] for key in ('packet_id', 'commitment_sha256')},
                                       study, source, task, value['source_window'])
            _require(selection == resolved, 'The saved selection commitment provenance changed.')
        return deepcopy(value)

    def list_records(self, study_id, *, task_id=None):
        """Discovery metadata only; selected records still require get with trusted source."""
        result = []
        for path in sorted((self.root / "reviews").glob("*.json")):
            if not _hash(path.stem):
                continue
            record = self._read("reviews", path.stem)
            value = record.get("projection")
            _verified(value, "review_sha256")
            _require(value["review_sha256"] == path.stem, "Prognosis review identity differs from its filename.")
            if value.get("study_id") != study_id or (task_id is not None and value.get("task_id") != task_id):
                continue
            metadata = {k: deepcopy(value[k]) for k in ("review_sha256", "study_id", "task_id",
                                                       "approved", "stage_id", "reviewed_at")}
            metadata["source"] = {k: value["source"][k] for k in
                                  ("ev_id", "aircraft_key", "source_archive", "source_sha256")}
            result.append(metadata)
        return result

    def _validate_outcome(self, review, source, payload):
        _require(type(payload) is dict and set(payload) == {"status", "observed", "source_spans", "review"}
                 and payload["status"] in {"reviewed", "unclear", "unavailable"}, "Invalid prognosis outcome review.")
        checked = payload["review"]
        _require(type(checked) is dict and set(checked) == {"reviewer", "scope", "timing_basis", "timing_checked", "follow_through_checked"}
                 and all(_text(checked[k]) for k in ("reviewer", "scope", "timing_basis"))
                 and checked["timing_checked"] is True and type(checked["follow_through_checked"]) is bool,
                 "Outcome timing and follow-through need explicit review.")
        spans = payload["source_spans"]
        _require(type(spans) is list and len(spans) <= 2, "An outcome has at most two documented source spans.")
        texts, positions = {}, {}
        for span in spans:
            _require(type(span) is dict and set(span) == {"role", "field", "start", "end"}
                     and span["role"] in {"outcome", "follow_up"} and span["role"] not in texts,
                     "Outcome spans need distinct outcome/follow-up roles.")
            window = {k: span[k] for k in ("field", "start", "end")}
            text = validate_source_window(source, window)
            _require(span["field"] == review["source_window"]["field"]
                     and span["start"] >= review["source_window"]["end"],
                     "Outcome evidence must be later than the forecast input window.")
            texts[span["role"]] = text; positions[span["role"]] = (span["start"], span["end"])
        if "outcome" in positions and "follow_up" in positions:
            _require(positions["outcome"][1] <= positions["follow_up"][0], "Outcome and follow-through source order differs.")
        if payload["status"] == "reviewed":
            _require(type(payload["observed"]) is bool and checked["follow_through_checked"] is True
                     and set(texts) == {"outcome", "follow_up"},
                     "A scorable outcome needs a documented label and follow-through to the requested horizon.")
        else:
            _require(payload["observed"] is None, "Unclear or missing outcomes cannot carry a guessed label.")
        return texts

    def save_outcome(self, review_id, study, source, payload):
        review = self.get(review_id, study, source)
        self._validate_outcome(review, source, payload)
        record = {"schema_version": 1, "kind": "private_prognosis_outcome", "review_sha256": review_id,
                  "outcome_ref": review["outcome_ref"], "study_id": study["study_id"],
                  "study_config_sha256": study["config_sha256"], "source_material_sha256": source["sha256"],
                  "task_sha256": review["task_sha256"], "payload": deepcopy(payload)}
        record["record_sha256"] = digest(record)
        self._write("outcomes", review["outcome_ref"], record)
        return record["record_sha256"]

    def load_reference(self, review_id, contract, study, source, *, locked_pair):
        """Called only with the trusted PairedEvaluationStore.get result, after its lock check."""
        _require(type(locked_pair) is dict and locked_pair.get("locked") is True,
                 "Both predictions must be saved and locked before outcome access.")
        pair = locked_pair.get("pair")
        _verified(pair, "record_sha256")
        _require(pair.get("contract") == contract and pair.get("contract_sha256") == digest(contract)
                 and set(locked_pair.get("predictions", {})) == {"without_history", "with_history"},
                 "The locked pair does not match this outcome request.")
        for arm, prediction in locked_pair["predictions"].items():
            _verified(prediction, "prediction_sha256")
            _require(prediction.get("pair_id") == pair["pair_id"] and prediction.get("condition") == arm,
                     "Locked prediction identity differs.")
        review = self.get(review_id, study, source)
        expected_target = "question-" + digest({k: review["task"][k] for k in
                            ("task_type", "question", "forecast_event", "forecast_horizon")})[:32]
        _require(contract.get("study_id") == study["study_id"] and contract.get("case_id") == review["task_id"]
                 and contract.get("task_type") == "prognosis" and contract.get("task_sha256") == review["task_sha256"]
                 and contract.get("observations_sha256") == digest(review["observation_text"])
                 and contract.get("horizon") == review["horizon"] and contract.get("target_id") == expected_target,
                 "Locked task, observations or horizon differ from the outcome review.")
        reference = {"task_type": "prognosis", "reviewed": False, "scorable": False,
                     "accepted_targets": [], "contradicted_targets": [], "answer_space_complete": False,
                     "binary_labels": {}, "categorical_target": None, "horizon": deepcopy(review["horizon"]),
                     "source_receipt": {"review_sha256": review_id, "status": "outcome_not_reviewed"},
                     "text": "No reviewed later outcome is available for this exact forecast task."}
        path = self._path("outcomes", review["outcome_ref"])
        if not path.exists():
            return reference
        record = self._read("outcomes", review["outcome_ref"])
        _require(set(record) == {"schema_version", "kind", "review_sha256", "outcome_ref", "study_id",
                                "study_config_sha256", "source_material_sha256", "task_sha256", "payload", "record_sha256"}
                 and record["kind"] == "private_prognosis_outcome" and record["schema_version"] == 1
                 and all(record[k] == v for k, v in {"review_sha256": review_id, "outcome_ref": review["outcome_ref"],
                          "study_id": study["study_id"], "study_config_sha256": study["config_sha256"],
                          "source_material_sha256": source["sha256"], "task_sha256": review["task_sha256"]}.items()),
                 "The private outcome belongs to a different forecast review.")
        texts = self._validate_outcome(review, source, record["payload"])
        status = record["payload"]["status"]
        reference["reviewed"] = True
        reference["source_receipt"].update(status=status, outcome_record_sha256=record["record_sha256"])
        if status != "reviewed":
            reference["text"] = "The later outcome or follow-through remains unclear; this forecast is unscorable."
            return reference
        observed = record["payload"]["observed"]
        reference.update(scorable=True, accepted_targets=[expected_target] if observed else [],
                         contradicted_targets=[] if observed else [expected_target], binary_labels={expected_target: observed},
                         text="[outcome] " + texts["outcome"] + "\n[follow_up] " + texts["follow_up"])
        return reference
