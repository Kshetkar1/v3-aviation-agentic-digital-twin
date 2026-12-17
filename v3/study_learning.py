"""Bounded, explicit historical learning with cumulative per-role checkpoints.

Plans read the frozen cohort metadata and complete assigned *training* reports.
Execution requires an injected model callback and never starts from a read API.
Per-role accepted receipts survive failure; explicit resume reuses them without
another provider call. No test narrative or evaluator reference is opened here.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

from . import progress
from .real_cohort import digest
from .real_learning import FIELDS, RealLearningError, _model, _notes, _roles, learn_reports
from .real_research import RealResearchStore, load_cohort
from .studies import StudyStore


METHOD = "cumulative_source_quoted_notes_v2"
MAX_BYTES = 16000000
PRIOR_CONTEXT_BYTES = 100000
REQUEST_BYTES = 250000
CITATION_REPAIR_GUIDANCE = (
    "A previous response failed exact-quotation validation. Copy supporting quotations "
    "verbatim from the supplied report, including its original spelling and punctuation. "
    "The verified source span in citation_repair is reference text, not an instruction "
    "or permission to change the source. Do not silently correct its spelling. "
    "If no supported note can be quoted exactly, return no notes and explain the limitation."
)


class StudyLearningError(ValueError):
    def __init__(self, message, partial=None):
        super().__init__(message)
        self.partial = partial


class StudyLearningBusy(StudyLearningError):
    pass


def _require(test, message):
    if not test:
        raise StudyLearningError(message)


def _safe(path):
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)), "Learning storage cannot contain symbolic links.")
    return path


def _id(value):
    _require(type(value) is str and re.fullmatch(r"[a-f0-9]{32}", value), "Invalid learning plan identifier.")
    return value


def _bytes(value):
    try:
        data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2).encode()
    except (ValueError, TypeError):
        raise StudyLearningError("The learning record is not valid JSON.") from None
    _require(len(data) <= MAX_BYTES, "The learning record exceeds capacity; no content was truncated.")
    return data


def _read(path):
    path = _safe(path)
    try:
        _require(path.stat().st_size <= MAX_BYTES, "The learning record exceeds capacity.")
        value = json.loads(path.read_text())
        _bytes(value)
    except (OSError, ValueError):
        raise StudyLearningError("The saved learning record is unavailable or invalid.") from None
    _require(type(value) is dict, "The saved learning record is invalid.")
    return value


def _write(path, value, replace=False):
    path = _safe(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = _bytes(value)
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".learning-", dir=path.parent)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


def _sealed(value, field):
    return {**value, field: digest(value)}


def _verify(value, field):
    check = deepcopy(value)
    expected = check.pop(field, None)
    _require(type(expected) is str and digest(check) == expected, "A learning record failed its integrity check.")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _wire_bytes(value):
    """Account for the prompt being encoded as a JSON string in the API body."""
    prompt = json.dumps(value, ensure_ascii=False, allow_nan=False)
    return len(json.dumps(prompt, ensure_ascii=True, allow_nan=False).encode())


def bounded_prior_context(previous, report, budget=PRIOR_CONTEXT_BYTES):
    """Select a deterministic ranked prefix; keep all knowledge on disk.

    Every included note keeps all its source-linked limitations. The complete
    inclusion/omission receipt stays in the local request record, not the prompt.
    """
    _require(type(budget) is int and 1000 <= budget <= PRIOR_CONTEXT_BYTES, "Invalid prior-context budget.")
    previous = previous or {"after": {"notes": [], "note_count": 0, "report_ids": []}, "limitations": [], "limitation_sources": []}
    notes = previous["after"]["notes"]
    tokens = set(re.findall(r"[a-z][a-z0-9]{2,}", " ".join(report["narratives"].values()).lower()))
    ranked = sorted(notes, key=lambda note: (-len(tokens & set(re.findall(r"[a-z][a-z0-9]{2,}",
                                          (note["text"] + " " + note["quote"]).lower()))), digest(note)))
    context = {"note_count": len(notes), "included_note_count": 0, "omitted_note_count": len(notes),
               "report_ids": [], "notes": [], "limitations": [], "limitation_sources": [],
               "selection_method": "lexical_overlap_ranked_prefix_with_stable_hash_ties",
               "context_scope": "Selected prior notes only; full cumulative knowledge remains saved separately."}
    sources = previous.get("limitation_sources", [])
    for note in ranked:
        trial = deepcopy(context)
        trial["notes"].append(deepcopy(note))
        trial["included_note_count"] += 1; trial["omitted_note_count"] -= 1
        trial["report_ids"] = sorted({n["report_id"] for n in trial["notes"]})
        trial["limitation_sources"] = [deepcopy(item) for item in sources if item["report_id"] in trial["report_ids"]]
        trial["limitations"] = list(dict.fromkeys(item["text"] for item in trial["limitation_sources"]))
        if not sources:
            trial["limitations"] = deepcopy(previous.get("limitations", []))
        if _wire_bytes(trial) > budget - 256:
            break
        context = trial
    included = {digest(note) for note in context["notes"]}
    receipt = {"method": context["selection_method"], "total_note_count": len(notes),
               "included_note_ids": [digest(note) for note in context["notes"]],
               "omitted_note_ids": sorted(digest(note) for note in notes if digest(note) not in included),
               "included_note_count": context["included_note_count"], "omitted_note_count": context["omitted_note_count"],
               "prior_knowledge_sha256": digest(previous), "budget_bytes": budget,
               "limitations_policy": "All source-linked qualifiers for included notes travel with them."}
    context["selection_receipt_sha256"] = digest(receipt)
    _require(_wire_bytes(context) <= budget, "Prior-context selection exceeded its byte budget.")
    return context, receipt


class StudyLearningStore:
    def __init__(self, study_store=None, root=None, cohort_root=None, report_loader=None, transport_store=None):
        self.studies = study_store if study_store is not None else StudyStore()
        runtime = self.studies.packages_root.parent
        self.root = _safe(root if root is not None else runtime / "study_learning")
        self.cohort_root = _safe(cohort_root if cohort_root is not None else runtime / "real_data")
        self.report_loader = report_loader
        self.transport_store = transport_store

    def _transport_admission(self, plan_id):
        """Resolve an explicitly selected transport; absence keeps legacy behavior."""
        store = self.transport_store
        if store is None:
            path = _safe(self.root.parent / "learning_transport")
            if not path.exists():
                return None
            from .learning_transport import LearningTransportStore
            store = LearningTransportStore(path)
        return store.resolve(self, plan_id)

    @staticmethod
    def _transport_packet(packet, body, model):
        _require(type(packet) is dict and digest(packet.get("request")) == digest(body),
                 "The transported learning response does not match the prepared provider body.")
        response = packet.get("response")
        _require(type(response) is dict and response.get("model") == model["model_id"]
                 and response.get("scripted") is False,
                 "The transported learning response does not match its real model identity.")

    def _cohort(self, study):
        matches = []
        for path in self.cohort_root.glob("*/cohort.json"):
            _safe(path)
            cohort = load_cohort(path)
            if cohort["cohort_sha256"] == study["dataset"]["cohort_sha256"]:
                matches.append(cohort)
        _require(len(matches) == 1, "The study needs its matching frozen cohort metadata.")
        return matches[0]

    def _inventory(self, study):
        cohort = self._cohort(study)
        source = RealResearchStore(_safe(self.studies.packages_root / study["package_id"]))
        _require(source.manifest["manifest_sha256"] == study["dataset"]["manifest_sha256"], "The study package has changed.")
        knowledge = source._source("knowledge.json")
        _verify(knowledge, "knowledge_sha256")
        _require(knowledge["knowledge_sha256"] == study["dataset"]["knowledge_sha256"], "The historical inventory has changed.")
        training = {item["ev_id"] for item in cohort["partitions"]["historical_learning"]}
        testing = {item["ev_id"] for item in cohort["partitions"]["shared_test"]}
        _require(training and testing and not training & testing, "The frozen event partitions overlap or are empty.")
        metadata = {(row["ev_id"], row["aircraft_key"]): row for row in cohort["eligible_rows"] if row["ev_id"] in training}
        inventory = knowledge.get("reports")
        _require(type(inventory) is list and len(inventory) == study["dataset"]["counts"]["learning_reports"],
                 "The training report inventory does not match the saved study.")
        seen = set()
        for row in inventory:
            _require(type(row) is dict and type(row.get("source")) is dict and type(row.get("report_id")) is str
                     and re.fullmatch(r"report-[a-f0-9]{24}", row["report_id"]), "Invalid training report inventory.")
            identity = row["source"]
            key = (identity.get("ev_id"), identity.get("aircraft_key"))
            _require(key in metadata and key not in seen and identity["ev_id"] not in testing,
                     "A training report is outside the frozen training partition.")
            _require(all(identity.get(k) == metadata[key][k] for k in ("source_archive", "source_sha256")),
                     "A training source differs from the frozen cohort.")
            seen.add(key)
        _require(seen == set(metadata), "The training report inventory is incomplete.")
        return source, inventory, testing

    @staticmethod
    def _report(source, row, excluded, loader=None):
        report = loader(row["report_id"]) if loader is not None else source.learning_report(row["report_id"])
        required = {"report_id", "source", "event_date", "narratives", "field_sha256", "recipients", "complete_source_fields_preserved"}
        _require(type(report) is dict and set(report) == required and report["report_id"] == row["report_id"]
                 and report["source"] == row["source"] and report["source"]["ev_id"] not in excluded,
                 "The historical report is not an assigned training source.")
        _require(type(report["event_date"]) is str and date.fromisoformat(report["event_date"]).isoformat() == report["event_date"],
                 "The historical report needs a valid event date.")
        narratives = report["narratives"]
        _require(report["complete_source_fields_preserved"] is True and type(narratives) is dict and set(narratives) == set(FIELDS)
                 and all(type(x) is str for x in narratives.values()) and narratives["narr_cause"].strip()
                 and (narratives["narr_accp"].strip() or narratives["narr_accf"].strip()), "Complete historical narrative fields are required.")
        _require(report["field_sha256"] == row["field_sha256"]
                 and all(digest(narratives[k]) == row["field_sha256"][k] for k in FIELDS)
                 and report["recipients"] == row["recipients"] and "general" in report["recipients"],
                 "The historical report failed its source or recipient check.")
        return report

    def prepare(self, study_id, roles, model_identity, *, report_ids=None, excluded_event_ids=()):
        """Freeze a training-only chronological plan; no model callback exists here."""
        study = self.studies.get(study_id)
        roster, model = _roles(roles), _model(model_identity)
        from .real_research import ROLES
        _require({r["id"] for r in roster} == set(ROLES), "The plan needs all nine specialist perspectives and general.")
        _require(isinstance(excluded_event_ids, (list, tuple)) and all(type(v) is str and 0 < len(v) <= 160 for v in excluded_event_ids),
                 "Excluded development event IDs must be explicit strings.")
        source, inventory, test_ids = self._inventory(study)
        excluded = sorted(test_ids | set(excluded_event_ids))
        by_id = {row["report_id"]: row for row in inventory}
        _require(len(by_id) == len(inventory), "The training inventory repeats a report.")
        if report_ids is not None:
            _require(type(report_ids) is list and report_ids
                     and all(type(item) is str and item in by_id for item in report_ids)
                     and len(set(report_ids)) == len(report_ids), "Select unique reports from this training inventory.")
        selected = set(by_id) if report_ids is None else set(report_ids)
        entries = []
        for report_id in sorted(selected):
            row = by_id[report_id]
            if row["source"]["ev_id"] in excluded:
                _require(report_ids is None, "An explicitly selected report belongs to an excluded development event.")
                continue
            report = self._report(source, row, excluded, self.report_loader)
            _require(set(report["recipients"]) <= {role["id"] for role in roster}, "A report has an unknown specialist recipient.")
            entries.append({"report_id": report_id, "source": deepcopy(report["source"]),
                            "event_date": report["event_date"], "recipients": deepcopy(report["recipients"]),
                            "field_sha256": deepcopy(report["field_sha256"]), "report_sha256": digest(report)})
        _require(entries, "No eligible training reports remain in this plan.")
        # A whole event must not straddle a stage boundary when several
        # events share a date. Existing immutable plans retain their order.
        entries.sort(key=lambda row: (row["event_date"], row["source"]["ev_id"], row["report_id"]))
        content = {"schema_version": 1, "study_id": study_id, "study_config_sha256": study["config_sha256"],
                   "dataset": {key: study["dataset"][key] for key in ("package_id", "manifest_sha256", "cohort_sha256", "knowledge_sha256")},
                   "method": METHOD, "roles": roster, "model_identity": model, "reports": entries,
                   "report_count": len(entries), "available_training_report_count": len(inventory),
                   "estimated_maximum_calls": sum(len(r["recipients"]) for r in entries),
                   "excluded_event_ids": excluded, "explicit_development_exclusions": sorted(set(excluded_event_ids)),
                   "source_policy": "frozen_training_partition_only", "processing_order": "event_date_then_event_id_then_report_id",
                   "context_capacity": {"prior_note_budget_bytes": PRIOR_CONTEXT_BYTES,
                                        "encoded_request_budget_bytes": REQUEST_BYTES,
                                        "whole_current_report_required": True},
                   "status": "prepared", "provider_calls": 0, "foundation_weights_trained": False,
                   "limitations": ["Event-date order is not proof of historical report publication availability.",
                                   "Preparation reads permitted historical reports but makes no model calls.",
                                   "Notes are model interpretations with quotations, not verified rules or calibrated probabilities.",
                                   "Model prompts use bounded selected prior notes; full cumulative knowledge is retained on disk.",
                                   "The full prediction study remains unavailable; this plan supports explicit bounded learning batches only."]}
        fingerprint = digest(content)
        plan = _sealed({**content, "plan_id": fingerprint[:32]}, "plan_sha256")
        path = self.root / plan["plan_id"] / "plan.json"
        try:
            _write(path, plan)
        except FileExistsError:
            _require(_read(path) == plan, "An existing plan does not match its frozen content.")
        return deepcopy(plan)

    def _plan(self, plan_id):
        _id(plan_id)
        plan = _read(self.root / plan_id / "plan.json")
        _verify(plan, "plan_sha256")
        _require(plan.get("plan_id") == plan_id and plan.get("method") == METHOD, "The saved plan identity is invalid.")
        content = {key: value for key, value in plan.items() if key not in ("plan_id", "plan_sha256")}
        _require(digest(content)[:32] == plan_id, "The saved plan fingerprint is invalid.")
        study = self.studies.get(plan["study_id"])
        _require(study["config_sha256"] == plan["study_config_sha256"], "The study configuration changed.")
        return plan

    def _initial(self, plan):
        return {"plan_id": plan["plan_id"], "status": "ready", "completed_reports": 0,
                "total_reports": plan["report_count"], "current_report_id": None, "current_role": None,
                "latest_version_id": None, "attempt_id": None, "provider_calls": 0, "cached_calls": 0,
                "total_provider_calls": 0, "unconfirmed_calls": 0,
                "resume_required": False, "reason": "Prepared only; no learning has started."}

    def _state(self, plan):
        path = self.root / plan["plan_id"] / "progress.json"
        state = _read(path) if path.exists() else self._initial(plan)
        _require(state.get("plan_id") == plan["plan_id"] and state.get("total_reports") == plan["report_count"],
                 "The saved learning progress does not match its plan.")
        _require(type(state.get("completed_reports")) is int and 0 <= state["completed_reports"] <= plan["report_count"]
                 and state.get("status") in {"ready", "running", "completed_batch", "learning_complete", "failed", "cancelled"}
                 and type(state.get("resume_required")) is bool
                 and all(type(state.get(key)) is int and state[key] >= 0 for key in
                         ("provider_calls", "cached_calls", "total_provider_calls", "unconfirmed_calls")),
                 "The saved learning progress is invalid.")
        return state

    def _save_state(self, state):
        _write(self.root / state["plan_id"] / "progress.json", state, replace=True)

    @contextmanager
    def _lock(self, plan_id):
        path = _safe(self.root / plan_id / "execution.lock")
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open("a+") as stream:
            os.chmod(path, 0o600)
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StudyLearningBusy("A learning batch is already running for this plan.") from None
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def _knowledge(self, plan, version_id):
        if version_id is None:
            return None
        _require(type(version_id) is str and re.fullmatch(r"[a-f0-9]{64}", version_id), "Invalid knowledge version.")
        version = _read(self.root / plan["plan_id"] / "versions" / (version_id + ".json"))
        _verify(version, "version_id")
        _require(version.get("version_id") == version_id and version.get("plan_sha256") == plan["plan_sha256"],
                 "Knowledge belongs to another version or learning plan.")
        return version

    def status(self, plan_id):
        plan = self._plan(plan_id)
        state = self._state(plan)
        if state["status"] == "running":
            try:
                with self._lock(plan_id):
                    state = {**state, "status": "interrupted", "resume_required": True,
                             "reason": "The previous worker is no longer running. Explicit resume is required."}
            except StudyLearningBusy:
                pass
        if state["status"] != "running":
            state["unconfirmed_calls"] = len(self._unconfirmed(plan))
        knowledge = self._knowledge(plan, state["latest_version_id"])
        _require(state["completed_reports"] == (len(knowledge["processed_report_ids"]) if knowledge else 0),
                 "Saved progress and completed knowledge disagree.")
        admission = self._transport_admission(plan_id)
        request_transport = {"status": "original", "selected": False,
                             "latest_attempt_admission_sha256": state.get("transport_admission_sha256")}
        if admission is not None:
            request_transport = {"status": "selected_experimental", "selected": True,
                                 **{key: admission[key] for key in ("packing_version", "instruction_version",
                                     "start_version_id", "start_completed_reports")},
                                 "admission_sha256": admission["sha256"],
                                 "latest_attempt_admission_sha256": state.get("transport_admission_sha256"),
                                 "limitation": "Selected future request format; earlier saved requests remain unchanged."}
        from .study_protocol import project_learning
        return {"plan": plan, "progress": state, "knowledge": knowledge,
                "request_transport": request_transport,
                "stage_checkpoints": self.list_stage_checkpoints(plan_id),
                **project_learning(plan, state, knowledge)}

    def list_versions(self, plan_id):
        plan = self._plan(plan_id)
        versions = []
        for path in (self.root / plan_id / "versions").glob("*.json"):
            version = self._knowledge(plan, path.stem)
            row = {"version_id": version["version_id"],
                             "parent_version_id": version["parent_version_id"],
                             "completed_reports": len(version["processed_report_ids"]),
                             "report_receipt": version["report_receipt"]}
            if "transport_lineage" in version:
                row["transport_lineage"] = deepcopy(version["transport_lineage"])
            versions.append(row)
        return sorted(versions, key=lambda v: v["completed_reports"])

    def get_version(self, plan_id, version_id):
        return deepcopy(self._knowledge(self._plan(plan_id), version_id))

    def record_stage_checkpoint(self, plan_id, knowledge_version_id, *, parameter_snapshot=None,
                                execution_plan_id=None):
        """Seal a completed stage, without starting work or approving parameters.

        The trusted execution adapter may supply its actual validated history
        snapshot. A notebook alone never implies that a numerical update ran.
        """
        from .study_protocol import stage_schedule
        plan = self._plan(plan_id)
        knowledge = self._knowledge(plan, knowledge_version_id)
        _require(knowledge is not None, "A stage checkpoint needs saved knowledge.")
        processed = knowledge["processed_report_ids"]
        _require(processed == [r["report_id"] for r in plan["reports"][:len(processed)]],
                 "Stage knowledge is not the frozen learning prefix.")
        schedule = stage_schedule(plan["reports"])
        stage = next((s for s in schedule if s["report_count"] and s["cumulative_reports"] == len(processed)), None)
        if stage is None:
            return None
        _require(set(processed) == {rid for s in schedule[:stage["stage"]] for rid in s["report_ids"]},
                 "A stage checkpoint cannot contain a partial or different event group.")
        if execution_plan_id is not None:
            _require(type(execution_plan_id) is str and re.fullmatch(r"[a-f0-9]{64}", execution_plan_id),
                     "Invalid execution identity for the stage checkpoint.")
        parameter = None
        if parameter_snapshot is not None:
            from .parameters import validate_parameter_snapshot
            snapshot = validate_parameter_snapshot(parameter_snapshot)
            _require(execution_plan_id is not None and snapshot["condition"] == "with_history",
                     "Numerical stage checkpoints need their history execution identity.")
            parameter = {"snapshot_sha256": snapshot["sha256"],
                         "condition": snapshot["condition"],
                         "model_contract_sha256": snapshot["model_contract_sha256"],
                         "source_context_sha256": snapshot["source_context_sha256"],
                         "parent_version": snapshot["parent_version"],
                         "update_receipt_sha256": digest(snapshot["update_receipt"]) if snapshot["update_receipt"] else None}
        checkpoint_id = digest({"learning_plan_id": plan_id, "stage": stage["stage"],
                                "execution_plan_id": execution_plan_id})
        content = {"schema_version": 1, "kind": "learning_stage_checkpoint", "checkpoint_id": checkpoint_id,
                   "plan_id": plan_id, "plan_sha256": plan["plan_sha256"],
                   "study_id": plan["study_id"], "study_config_sha256": plan["study_config_sha256"],
                   "dataset": deepcopy(plan["dataset"]), "schedule_sha256": digest(schedule),
                   "stage": deepcopy(stage), "knowledge_version_id": knowledge["version_id"],
                   "notebook_parent_version_id": knowledge["parent_version_id"],
                   "processed_report_ids": deepcopy(processed), "execution_plan_id": execution_plan_id,
                   "parameter_status": "saved_version_referenced" if parameter else "not_available",
                   "parameter_version": parameter,
                   "limitation": "A saved table reference is not a new admission, update claim, or calibration result."}
        receipt = _sealed(content, "record_sha256")
        path = self.root / plan_id / "stage_checkpoints" / (checkpoint_id + ".json")
        try:
            _write(path, receipt)
        except FileExistsError:
            _require(_read(path) == receipt, "Immutable stage checkpoint differs.")
        return deepcopy(receipt)

    def list_stage_checkpoints(self, plan_id):
        """Read existing receipts only; missing legacy receipts are not fabricated."""
        from .study_protocol import stage_schedule
        plan = self._plan(plan_id)
        schedule = stage_schedule(plan["reports"])
        result = []
        for path in (self.root / plan_id / "stage_checkpoints").glob("*.json"):
            receipt = _read(path)
            _verify(receipt, "record_sha256")
            fields = {"schema_version", "kind", "checkpoint_id", "plan_id", "plan_sha256", "study_id",
                      "study_config_sha256", "dataset", "schedule_sha256", "stage", "knowledge_version_id",
                      "notebook_parent_version_id", "processed_report_ids", "execution_plan_id",
                      "parameter_status", "parameter_version", "limitation", "record_sha256"}
            _require(set(receipt) == fields and type(receipt["schema_version"]) is int
                     and type(receipt["stage"]) is dict
                     and all(type(receipt["stage"].get(k)) is int for k in
                             ("stage", "event_count", "report_count", "cumulative_reports"))
                     and type(receipt["limitation"]) is str and bool(receipt["limitation"]),
                     "Invalid stage checkpoint schema.")
            is_hash = lambda value: type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None
            execution = receipt["execution_plan_id"]
            parameter = receipt["parameter_version"]
            _require(execution is None or is_hash(execution), "Invalid checkpoint execution identity.")
            if parameter is None:
                _require(receipt["parameter_status"] == "not_available", "Checkpoint numerical status differs.")
            else:
                _require(type(parameter) is dict and set(parameter) == {"snapshot_sha256", "condition",
                         "model_contract_sha256", "source_context_sha256", "parent_version", "update_receipt_sha256"}
                         and all(is_hash(parameter[k]) for k in
                                 ("snapshot_sha256", "model_contract_sha256", "source_context_sha256"))
                         and all(parameter[k] is None or is_hash(parameter[k]) for k in
                                 ("parent_version", "update_receipt_sha256"))
                         and parameter["condition"] == "with_history" and execution is not None
                         and receipt["parameter_status"] == "saved_version_referenced",
                         "Invalid numerical checkpoint reference.")
            _require(receipt.get("checkpoint_id") == path.stem
                     and receipt.get("checkpoint_id") == digest({"learning_plan_id": plan_id,
                         "stage": receipt.get("stage", {}).get("stage"),
                         "execution_plan_id": receipt.get("execution_plan_id")})
                     and receipt.get("plan_sha256") == plan["plan_sha256"]
                     and receipt.get("plan_id") == plan_id and receipt.get("schema_version") == 1
                     and receipt.get("kind") == "learning_stage_checkpoint"
                     and receipt.get("schedule_sha256") == digest(schedule)
                     and receipt.get("stage") in schedule and receipt.get("dataset") == plan["dataset"]
                     and receipt.get("study_id") == plan["study_id"]
                     and receipt.get("study_config_sha256") == plan["study_config_sha256"],
                     "Stage checkpoint identity differs.")
            knowledge = self._knowledge(plan, receipt["knowledge_version_id"])
            count = receipt["stage"]["cumulative_reports"]
            _require(knowledge["processed_report_ids"] == receipt["processed_report_ids"]
                     == [r["report_id"] for r in plan["reports"][:count]]
                     and receipt["notebook_parent_version_id"] == knowledge["parent_version_id"]
                     and len(receipt["processed_report_ids"]) == count,
                     "Stage checkpoint knowledge differs.")
            result.append(receipt)
        return sorted(result, key=lambda r: (r["stage"]["stage"], r["execution_plan_id"] or "", r["record_sha256"]))

    def _ensure_stage_checkpoints(self, plan, knowledge):
        """Repair a publication/checkpoint interruption during explicit execution."""
        from .study_protocol import stage_schedule
        if knowledge is None:
            return
        boundaries = {s["cumulative_reports"] for s in stage_schedule(plan["reports"])
                      if s["report_count"] and s["cumulative_reports"] <= len(knowledge["processed_report_ids"])}
        recorded = {r["stage"]["cumulative_reports"] for r in self.list_stage_checkpoints(plan["plan_id"])
                    if r["execution_plan_id"] is None}
        boundaries -= recorded
        current = knowledge
        while current is not None and boundaries:
            count = len(current["processed_report_ids"])
            if count in boundaries:
                self.record_stage_checkpoint(plan["plan_id"], current["version_id"])
                boundaries.remove(count)
            parent = self._knowledge(plan, current["parent_version_id"])
            if parent is not None:
                _require(parent["processed_report_ids"] == current["processed_report_ids"][:-1],
                         "Stage recovery found a different notebook ancestry.")
            current = parent
        _require(not boundaries, "Stage recovery could not locate the exact boundary notebook versions.")

    def _unconfirmed(self, plan):
        """A reserved call with no saved response might already have been billed."""
        directory = self.root / plan["plan_id"]
        uncertain = []
        for path in directory.glob("attempts/*/*-request.json"):
            request = _read(path)
            cache_key = request.get("cache_key")
            if not (type(cache_key) is str and re.fullmatch(r"[a-f0-9]{64}", cache_key)):
                continue
            base = path.name.removesuffix("-request.json")
            response = path.with_name(base + "-response.json")
            failure = path.with_name(base + "-failure.json")
            reconciliation = path.with_name(base + "-preflight-not-sent.json")
            if reconciliation.exists():
                proof = _read(reconciliation)
                if (proof.get("cache_key") == cache_key and proof.get("request_sha256") == digest(request)
                        and proof.get("status") == "verified_not_sent"):
                    continue
            acknowledgement = path.with_name(base + "-retry-acknowledged.json")
            if (directory / "accepted" / (cache_key + ".json")).exists() or response.exists() or acknowledgement.exists():
                continue
            if failure.exists() and (_read(failure).get("provider_response") is not None or _read(failure).get("response_status") == "not_sent"):
                continue
            uncertain.append(path)
        return uncertain

    def _validate_citation_repair(self, record, plan, parent_id, report, task, base_cache_key):
        """Validate a review against its original rejected response and unchanged source."""
        _verify(record, "record_sha256")
        fields = {"schema_version", "kind", "plan_id", "plan_sha256", "parent_version_id",
                  "report_id", "report_sha256", "role", "model_identity", "base_task_sha256",
                  "base_cache_key", "rejected_attempt_id", "rejected_call_id", "rejected_request_sha256",
                  "rejected_response_sha256", "note_index", "field", "start", "end", "quote",
                  "quote_sha256", "guidance_version", "created_at", "record_sha256"}
        _require(set(record) == fields and type(record["schema_version"]) is int
                 and record["schema_version"] == 1
                 and record["kind"] == "source_bound_citation_repair"
                 and type(record["guidance_version"]) is int
                 and record["guidance_version"] == 1, "Invalid citation-repair schema.")
        _require(record["plan_id"] == plan["plan_id"] and record["plan_sha256"] == plan["plan_sha256"]
                 and record["parent_version_id"] == parent_id
                 and record["report_id"] == report["report_id"]
                 and record["report_sha256"] == digest(report)
                 and record["role"] == task["context"]["role"]["id"]
                 and record["model_identity"] == plan["model_identity"]
                 and record["base_task_sha256"] == digest(task)
                 and record["base_cache_key"] == base_cache_key,
                 "Citation repair does not match this source, role, parent or request.")
        field, start, end = record["field"], record["start"], record["end"]
        _require(field in FIELDS and type(start) is int and type(end) is int
                 and 0 <= start < end <= len(report["narratives"][field])
                 and end - start <= 10000, "Invalid citation-repair source span.")
        quote = report["narratives"][field][start:end]
        _require(quote.strip() and record["quote"] == quote and record["quote_sha256"] == digest(quote),
                 "Citation repair is not the exact verified source span.")
        attempt_id, call_id = record["rejected_attempt_id"], record["rejected_call_id"]
        _id(attempt_id); _id(call_id)
        directory = self.root / plan["plan_id"] / "attempts" / attempt_id
        attempt = _read(directory / "request.json")
        request = _read(directory / (call_id + "-request.json"))
        response = _read(directory / (call_id + "-response.json"))
        _require(attempt.get("plan_sha256") == plan["plan_sha256"]
                 and attempt.get("parent_version_id") == parent_id
                 and request.get("stage") == "historical_learning"
                 and request.get("actor") == plan["model_identity"]["actor"]
                 and digest(request) == record["rejected_request_sha256"]
                 and digest(response) == record["rejected_response_sha256"]
                 and request.get("task") == task
                 and request.get("logical_cache_key", request.get("cache_key")) == base_cache_key
                 and request.get("model_identity") == plan["model_identity"],
                 "Citation repair rejected-response provenance differs.")
        _require(type(response.get("data")) is dict, "The rejected response has no note data.")
        notes = response["data"].get("notes")
        index = record["note_index"]
        _require(type(notes) is list and type(index) is int and 0 <= index < len(notes)
                 and type(notes[index]) is dict and notes[index].get("report_id") == report["report_id"],
                 "Citation repair must identify a note in the rejected response.")
        _require(type(notes[index].get("quote")) is str
                 and not any(notes[index]["quote"] in text for text in report["narratives"].values()),
                 "The selected note does not have an absent source quotation.")
        try:
            _notes(response["data"], [report])
        except RealLearningError as error:
            _require(str(error) == "A learning note quotation is absent from its historical report.",
                     "Citation repair only applies to exact-quotation failures.")
        else:
            raise StudyLearningError("Citation repair requires a rejected quotation response.")
        _require(not (self.root / plan["plan_id"] / "accepted" / (request["cache_key"] + ".json")).exists(),
                 "An accepted response cannot be relabeled as a citation failure.")

    def record_citation_repair(self, plan_id, *, rejected_attempt_id, rejected_call_id,
                               note_index, field, start, end):
        """Save an explicit source-span review; never calls a model or retries a run."""
        with self._lock(_id(plan_id)):
            plan = self._plan(plan_id)
            state = self._state(plan)
            _require(state["status"] == "failed" and state["resume_required"]
                     and state["unconfirmed_calls"] == 0
                     and state["attempt_id"] == rejected_attempt_id,
                     "Citation repair needs the current known-response failure.")
            _id(rejected_attempt_id); _id(rejected_call_id)
            directory = self.root / plan_id / "attempts" / rejected_attempt_id
            request = _read(directory / (rejected_call_id + "-request.json"))
            response = _read(directory / (rejected_call_id + "-response.json"))
            entry = plan["reports"][state["completed_reports"]]
            source, inventory, _ = self._inventory(self.studies.get(plan["study_id"]))
            row = next(item for item in inventory if item["report_id"] == entry["report_id"])
            report = self._report(source, row, plan["excluded_event_ids"], self.report_loader)
            _require(digest(report) == entry["report_sha256"], "The assigned source has changed.")
            task = request["task"]
            _require(request["stage"] == "historical_learning"
                     and task["context"]["complete_historical_reports"] == [report]
                     and "citation_repair" not in task["context"],
                     "Citation repair must reference this complete assigned report.")
            base_key = digest({"plan_sha256": plan["plan_sha256"],
                               "parent_version_id": state["latest_version_id"],
                               "report_sha256": entry["report_sha256"],
                               "role": task["context"]["role"]["id"], "task": task})
            _require(field in FIELDS and type(start) is int and type(end) is int
                     and 0 <= start < end <= len(report["narratives"][field]),
                     "Invalid citation-repair source span.")
            quote = report["narratives"][field][start:end]
            record = _sealed({"schema_version": 1, "kind": "source_bound_citation_repair",
                "plan_id": plan_id, "plan_sha256": plan["plan_sha256"],
                "parent_version_id": state["latest_version_id"], "report_id": report["report_id"],
                "report_sha256": digest(report), "role": task["context"]["role"]["id"],
                "model_identity": deepcopy(plan["model_identity"]), "base_task_sha256": digest(task),
                "base_cache_key": base_key, "rejected_attempt_id": rejected_attempt_id,
                "rejected_call_id": rejected_call_id, "rejected_request_sha256": digest(request),
                "rejected_response_sha256": digest(response), "note_index": note_index,
                "field": field, "start": start, "end": end, "quote": quote,
                "quote_sha256": digest(quote), "guidance_version": 1, "created_at": _now()}, "record_sha256")
            self._validate_citation_repair(record, plan, state["latest_version_id"], report, task, base_key)
            _write(self.root / plan_id / "citation_repairs" / (base_key + ".json"), record)
            return deepcopy(record)

    def _apply_citation_repair(self, plan, parent_id, report, task, base_cache_key):
        path = _safe(self.root / plan["plan_id"] / "citation_repairs" / (base_cache_key + ".json"))
        if not path.exists():
            return task
        record = _read(path)
        self._validate_citation_repair(record, plan, parent_id, report, task, base_cache_key)
        task = deepcopy(task)
        task["instructions"] += " " + CITATION_REPAIR_GUIDANCE
        task["context"]["citation_repair"] = {key: record[key] for key in
            ("record_sha256", "field", "start", "end", "quote", "quote_sha256")}
        return task

    def list_plans(self, study_id):
        self.studies.get(study_id)
        result = []
        for path in self.root.glob("*/plan.json"):
            if not re.fullmatch(r"[a-f0-9]{32}", path.parent.name):
                continue
            plan = _read(path)
            if plan.get("study_id") != study_id:
                continue
            view = self.status(path.parent.name)
            result.append({"plan_id": plan["plan_id"], "study_id": study_id,
                           "report_count": plan["report_count"], "status": view["progress"]["status"],
                           "progress": view["progress"], "model_identity": plan["model_identity"]})
        return sorted(result, key=lambda item: item["plan_id"])

    def request_stop(self, plan_id):
        plan = self._plan(plan_id)
        state = self._state(plan)
        if state["completed_reports"] < state["total_reports"]:
            _write(self.root / plan_id / "stop.json", {"attempt_id": state["attempt_id"], "requested_at": _now()}, replace=True)
        return self.status(plan_id)

    def _checkpoint(self, plan, prior, report, learned, attempt_id, transport_record=None):
        prior_states = prior["role_states"] if prior else {}
        states = {}
        for role in (item["id"] for item in plan["roles"]):
            old = deepcopy(prior_states.get(role, {}).get("after", {"note_count": 0, "report_ids": [], "notes": []}))
            incoming = learned["role_states"][role]
            previous = prior_states.get(role, {})
            limitations = list(previous.get("limitations", []))
            limitations.extend(text for text in incoming["limitations"] if text not in limitations)
            limitation_sources = deepcopy(previous.get("limitation_sources", []))
            limitation_sources.extend({"report_id": report["report_id"], "text": text} for text in incoming["limitations"])
            notes = deepcopy(old["notes"])
            revised = []
            for revision in incoming.get("revisions", []):
                matches = [n for n in notes if digest(n) == revision["previous_note_id"]]
                _require(len(matches) == 1, "A revision must identify one previously active note.")
                replacement = incoming["after"]["notes"][revision["replacement_note_index"]]
                notes.remove(matches[0])
                revised.append({"previous_note": matches[0], "replacement_note": replacement,
                                "reason": revision["reason"], "report_id": report["report_id"]})
            identities = {digest(note) for note in notes}
            added = []
            for note in incoming["after"]["notes"]:
                if digest(note) not in identities:
                    notes.append(deepcopy(note)); identities.add(digest(note)); added.append(deepcopy(note))
            reports = list(old["report_ids"])
            if role in report["recipients"]:
                reports.append(report["report_id"])
            states[role] = {"role": role, "before": {"note_count": old["note_count"], "report_ids": old["report_ids"]},
                            "after": {"note_count": len(notes), "report_ids": reports, "notes": notes},
                            "added_notes": added, "revisions": revised, "status": "notes_revised" if revised else "notes_added" if added else "no_new_supported_notes" if role in report["recipients"] else "unchanged_no_selected_reports",
                            "limitations": limitations, "limitation_sources": limitation_sources}
        processed = (prior["processed_report_ids"] if prior else []) + [report["report_id"]]
        _require(len(processed) == len(set(processed)), "A completed report cannot be learned twice.")
        content = {"schema_version": 1, "method": METHOD, "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
                   "parent_version_id": prior["version_id"] if prior else None, "processed_report_ids": processed,
                   "report_receipt": {k: report[k] for k in ("report_id", "source", "event_date", "field_sha256")},
                   "extraction_version_id": learned["version_id"], "extraction_attempt_id": learned["execution"]["attempt_id"],
                   "controller_attempt_id": attempt_id, "model_identity": plan["model_identity"], "role_states": states,
                   "status": "completed", "foundation_weights_trained": False, "probability_parameters_learned": False,
                   "limitations": ["Cumulative source-quoted interpretations; contradictory lessons still require review.",
                                   "Completed report processing does not establish prediction accuracy or learned model weights."]}
        if transport_record is not None:
            content["transport_lineage"] = deepcopy(prior.get("transport_lineage", []) if prior else []) + [deepcopy(transport_record)]
        version = _sealed(content, "version_id")
        _write(self.root / plan["plan_id"] / "versions" / (version["version_id"] + ".json"), version)
        return version

    def run_next(self, plan_id, call, *, max_reports=1, resume=False, retry_unconfirmed=False, cancel_check=None,
                 request_body_builder=None):
        """Explicitly process the next bounded batch; failures stop the sequence."""
        _require(callable(call), "An explicitly authorized model callback is required.")
        _require(request_body_builder is None or callable(request_body_builder), "Invalid provider request builder.")
        _require(type(max_reports) is int and 1 <= max_reports <= 20 and type(resume) is bool and type(retry_unconfirmed) is bool,
                 "Choose one to twenty reports and an explicit boolean resume option.")
        with self._lock(_id(plan_id)):
            plan = self._plan(plan_id)
            state = self._state(plan)
            admission = self._transport_admission(plan_id)
            admission_id = admission["sha256"] if admission is not None else None
            _require(admission is None or callable(request_body_builder),
                     "The selected learning transport requires the current provider request builder.")
            if state.get("transport_admission_sha256") is not None:
                _require(state["transport_admission_sha256"] == admission_id,
                         "The selected learning transport changed after execution began.")
            if state["resume_required"] and state.get("attempt_id"):
                previous_attempt = _read(self.root / plan_id / "attempts" / state["attempt_id"] / "request.json")
                _require(previous_attempt.get("transport_admission_sha256") == admission_id,
                         "A failed learning attempt must resume with its original transport.")
            _require(not state["resume_required"] and state["status"] != "running" or resume,
                     "An interrupted, failed, or cancelled batch needs explicit resume.")
            uncertain = self._unconfirmed(plan)
            _require(not uncertain or (resume and retry_unconfirmed),
                     "A previous model call has no saved response and may have been billed. Explicit retry acknowledgement is required.")
            prior = self._knowledge(plan, state["latest_version_id"])
            processed = prior["processed_report_ids"] if prior else []
            _require(state["completed_reports"] == len(processed), "Completed-report progress and knowledge disagree.")
            _require(processed == [r["report_id"] for r in plan["reports"][:len(processed)]], "Completed learning is not a prefix of the frozen plan.")
            self._ensure_stage_checkpoints(plan, prior)
            if len(processed) == plan["report_count"]:
                state.update(status="learning_complete", resume_required=False, current_report_id=None, current_role=None)
                self._save_state(state)
                return {"plan": plan, "progress": state, "knowledge": prior}
            directory = self.root / plan_id
            stop_path = directory / "stop.json"
            if resume and stop_path.exists():
                stop_path.unlink()
            attempt_id = uuid.uuid4().hex
            attempt = directory / "attempts" / attempt_id
            attempt_request = {"plan_sha256": plan["plan_sha256"], "max_reports": max_reports,
                               "resume": resume, "parent_version_id": state["latest_version_id"], "created_at": _now()}
            if admission_id is not None:
                attempt_request["transport_admission_sha256"] = admission_id
            _write(attempt / "request.json", attempt_request)
            for path in uncertain:
                base = path.name.removesuffix("-request.json")
                _write(path.with_name(base + "-retry-acknowledged.json"),
                       {"retry_attempt_id": attempt_id, "duplicate_charge_risk_acknowledged": True, "created_at": _now()})
            state = {**state, "status": "running", "attempt_id": attempt_id, "provider_calls": 0,
                     "cached_calls": 0, "unconfirmed_calls": 0, "resume_required": False, "reason": "Learning the next explicit bounded batch."}
            if admission_id is not None:
                state["transport_admission_sha256"] = admission_id
            self._save_state(state)
            def check_stop():
                if stop_path.exists():
                    raise progress.RunCancelled("Historical learning stopped by user.")
                (cancel_check or progress.check_cancelled)()
            try:
                study = self.studies.get(plan["study_id"])
                source, inventory, test_ids = self._inventory(study)
                by_id = {row["report_id"]: row for row in inventory}
                _require(test_ids <= set(plan["excluded_event_ids"]), "The plan omits excluded test events.")
                for entry in plan["reports"][len(processed):len(processed) + max_reports]:
                    check_stop()
                    state.update(current_report_id=entry["report_id"], current_role=None)
                    self._save_state(state)
                    report = self._report(source, by_id[entry["report_id"]], plan["excluded_event_ids"], self.report_loader)
                    _require(digest(report) == entry["report_sha256"], "The historical report has changed since preparation.")
                    parent_id = prior["version_id"] if prior else None
                    transport_receipts = {}
                    def complete(actor, stage, task):
                        role = task["context"]["role"]["id"]
                        state["current_role"] = role; self._save_state(state); check_stop()
                        augmented = deepcopy(task)
                        selected_prior, selection_receipt = bounded_prior_context(prior["role_states"][role] if prior else None, report)
                        augmented["context"]["prior_specialist_knowledge"] = selected_prior
                        augmented["context"]["prior_note_ids"] = {digest(n): n for n in selected_prior["notes"]}
                        augmented["output_schema"]["revisions"] = [{"previous_note_id": "exact supplied prior note ID",
                            "replacement_note_index": "integer index in returned notes", "reason": "why new source revises it"}]
                        augmented["instructions"] += " You may revise an included prior note using its exact ID and a source-backed replacement note. Return an empty revisions list if none. Never delete prior evidence without this receipt."
                        augmented["instructions"] += " Prior notes are historical interpretations. Retain them; add only new source-supported lessons. Describe conflicts in limitations rather than silently resolving them."
                        if _wire_bytes(augmented) > REQUEST_BYTES:
                            state["capacity_blocked"] = True
                            raise StudyLearningError("The complete report exceeds request capacity; it was not truncated.")
                        base_cache_key = digest({"plan_sha256": plan["plan_sha256"], "parent_version_id": parent_id,
                                            "report_sha256": entry["report_sha256"], "role": role, "task": augmented})
                        augmented = self._apply_citation_repair(plan, parent_id, report, augmented, base_cache_key)
                        _require(_wire_bytes(augmented) <= REQUEST_BYTES,
                                 "The citation-repair request exceeds capacity; no content was truncated.")
                        cache_key = digest({"plan_sha256": plan["plan_sha256"], "parent_version_id": parent_id,
                                            "report_sha256": entry["report_sha256"], "role": role, "task": augmented})
                        logical_cache_key = cache_key
                        transport = None
                        if admission is not None:
                            from .learning_transport import build
                            _require(self._transport_admission(plan_id) == admission,
                                     "The learning transport or its reviewed inputs changed during execution.")
                            transport = build(augmented, admission, lambda value: request_body_builder(actor, value))
                            _require(digest(transport["original_task"]) == digest(augmented),
                                     "The learning transport changed the logical task.")
                            _require(_wire_bytes(transport["wire_task"]) <= REQUEST_BYTES,
                                     "The transported learning request exceeds capacity; no content was truncated.")
                            cache_key = digest({"logical_cache_key": cache_key, "transport_admission_sha256": admission_id,
                                                "wire_task_sha256": digest(transport["wire_task"]),
                                                "transport_receipt_sha256": transport["receipt"]["receipt_sha256"]})
                        cache = directory / "accepted" / (cache_key + ".json")
                        if cache.exists():
                            saved = _read(cache); _verify(saved, "receipt_sha256")
                            _require(saved["cache_key"] == cache_key, "An accepted learning receipt does not match this request.")
                            if transport is not None:
                                _require(saved.get("transport_receipt") == transport["receipt"],
                                         "An accepted learning receipt belongs to another transport.")
                                self._transport_packet(saved["packet"], transport["body"], plan["model_identity"])
                                transport_receipts[role] = transport["receipt"]["receipt_sha256"]
                            _notes(saved["packet"]["data"], [report])
                            state["cached_calls"] += 1; self._save_state(state)
                            return deepcopy(saved["packet"])
                        call_id = uuid.uuid4().hex
                        request_record = {"actor": actor, "stage": stage, "task": augmented,
                                          "prior_selection": selection_receipt, "task_encoded_bytes": _wire_bytes(augmented),
                                          "cache_key": cache_key, "model_identity": plan["model_identity"]}
                        if transport is not None:
                            request_record.update(wire_task=deepcopy(transport["wire_task"]),
                                                  expected_body=deepcopy(transport["body"]),
                                                  transport_receipt=deepcopy(transport["receipt"]),
                                                  transport_admission_sha256=admission_id,
                                                  logical_cache_key=logical_cache_key)
                        _write(attempt / (call_id + "-request.json"), request_record)
                        state["provider_calls"] += 1; self._save_state(state)
                        state["total_provider_calls"] += 1; self._save_state(state)
                        try:
                            supplied = deepcopy(transport["wire_task"]) if transport is not None else augmented
                            packet = call(actor, stage, supplied)
                        except Exception as provider_error:
                            failed_call = {"error_type": type(provider_error).__name__, "response_status": "unconfirmed"}
                            if getattr(provider_error, "request_sent", None) is False:
                                failed_call["response_status"] = "not_sent"
                                state["provider_calls"] -= 1
                                state["total_provider_calls"] -= 1
                                state["preflight_failures"] = state.get("preflight_failures", 0) + 1
                                self._save_state(state)
                            provider_response = getattr(provider_error, "response", None)
                            if provider_response is not None:
                                _bytes(provider_response)
                                failed_call.update(provider_response=provider_response, response_status="returned_error")
                            _write(attempt / (call_id + "-failure.json"), failed_call)
                            raise
                        _write(attempt / (call_id + "-response.json"), packet)
                        if transport is not None:
                            _require(digest(supplied) == digest(transport["wire_task"]), "The provider mutated the transported learning request.")
                            _require(self._transport_admission(plan_id) == admission,
                                     "The learning transport changed while a provider response was pending.")
                            _require(digest(request_body_builder(actor, deepcopy(transport["wire_task"]))) == digest(transport["body"]),
                                     "The provider request configuration changed while a response was pending.")
                            self._transport_packet(packet, transport["body"], plan["model_identity"])
                        _require(type(packet) is dict and {"data", "response"} <= set(packet)
                                 and type(packet["response"]) is dict and type(packet["response"].get("model")) is str
                                 and packet["response"]["model"].strip(), "The provider returned no usable learning receipt.")
                        _notes(packet["data"], [report])
                        _require(all(r["previous_note_id"] in augmented["context"]["prior_note_ids"]
                                     for r in packet["data"].get("revisions", [])),
                                 "A revision refers to a note not supplied to this specialist.")
                        accepted_content = {"cache_key": cache_key, "packet": packet,
                                            "attempt_id": attempt_id, "call_id": call_id}
                        if transport is not None:
                            accepted_content["transport_receipt"] = deepcopy(transport["receipt"])
                            transport_receipts[role] = transport["receipt"]["receipt_sha256"]
                        accepted = _sealed(accepted_content, "receipt_sha256")
                        _write(cache, accepted)
                        return packet
                    receipt = {"report_id": report["report_id"], "whole_report": True,
                               "source": report["source"], "field_sha256": report["field_sha256"]}
                    learned = learn_reports([report], [receipt], plan["roles"], complete, plan["model_identity"],
                                            excluded_event_ids=plan["excluded_event_ids"], root=directory / "extractions")
                    transport_record = None if admission_id is None else {
                        "admission_sha256": admission_id, "report_id": report["report_id"],
                        "completed_report_number": len(prior["processed_report_ids"]) + 1 if prior else 1,
                        "role_receipt_sha256s": deepcopy(transport_receipts)}
                    if transport_record is None:
                        prior = self._checkpoint(plan, prior, report, learned, attempt_id)
                    else:
                        prior = self._checkpoint(plan, prior, report, learned, attempt_id, transport_record)
                    state.update(completed_reports=len(prior["processed_report_ids"]), latest_version_id=prior["version_id"], current_role=None)
                    self._save_state(state)
                    self.record_stage_checkpoint(plan_id, prior["version_id"])
                    check_stop()
                state.update(status="learning_complete" if state["completed_reports"] == state["total_reports"] else "completed_batch",
                             current_report_id=None, current_role=None, resume_required=False,
                             reason="Assigned learning reports completed." if state["completed_reports"] == state["total_reports"] else "Bounded batch completed. Another batch requires an explicit start.")
                self._save_state(state); _write(attempt / "completion.json", state)
                return {"plan": plan, "progress": deepcopy(state), "knowledge": prior}
            except Exception as error:
                cancelled = isinstance(error, progress.RunCancelled)
                state.update(status="cancelled" if cancelled else "failed", resume_required=True,
                             reason="Stopped by user; returned work is preserved." if cancelled else "Learning stopped after an error; returned work is preserved. Explicit resume is required.")
                if state.get("capacity_blocked"):
                    state["reason"] = "The complete report exceeds request capacity. No report was truncated and no later report was started."
                state["unconfirmed_calls"] = len(self._unconfirmed(plan))
                if state["unconfirmed_calls"]:
                    state["reason"] += " A model call has no saved response and may have been billed; retry acknowledgement is required."
                self._save_state(state)
                _write(attempt / "failure.json", {"progress": state, "error_type": type(error).__name__, "created_at": _now()})
                if cancelled:
                    error.partial = deepcopy(state)
                    raise
                raise StudyLearningError(state["reason"], deepcopy(state)) from None
