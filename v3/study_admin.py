"""Explicit administrative imports. No inferred reviews or provider operations."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from .model_contracts import digest, model_readiness
from .source_gateway import FrozenSourceGateway
from .study_readiness import GATES
from .table_updates import population_identity

ADMIN_RECORD_BYTES = 8_000_000
SOURCE_CONFIGURATION_BYTES = 64 * 1024 * 1024


class StudyAdminError(ValueError):
    pass


def _require(ok, message):
    if not ok: raise StudyAdminError(message)


def _safe(path):
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)), "Administrative storage cannot use symbolic links.")
    return path


def _read(path, *, max_bytes=ADMIN_RECORD_BYTES):
    path = _safe(path)
    _require(path.stat().st_size <= max_bytes, "Administrative record exceeds capacity.")
    value = json.loads(path.read_text(), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    _require(type(value) is dict, "Administrative record must be an object.")
    return value


def _write(path, value, immutable=False, *, max_bytes=ADMIN_RECORD_BYTES):
    path = _safe(path)
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    _require(len(data) <= max_bytes, "Administrative record exceeds capacity.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".admin-")
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        if immutable:
            try: os.link(name, path)
            except FileExistsError: _require(_read(path, max_bytes=max_bytes) == value, "Immutable administrative record differs.")
        else: os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _review(value):
    _require(type(value) is dict and set(value) == {"approved", "reviewer", "scope"}
             and value["approved"] is True and all(type(value[k]) is str and 0 < len(value[k].strip()) <= 2000 for k in ("reviewer", "scope")),
             "An explicit approved review with reviewer and scope is required.")
    return deepcopy(value)


def _sealed(value):
    return {**value, "record_sha256": digest(value)}


def _verify(value):
    _require(value.get("record_sha256") == digest({k: v for k, v in value.items() if k != "record_sha256"}),
             "Administrative record failed its integrity check.")
    return value


def load_source_configuration(runtime_root):
    directory = _safe(Path(runtime_root) / "research_access")
    if (directory / "active.json").exists():
        active = _verify(_read(directory / "active.json"))
        identity = active.get("configuration_sha256")
        _require(type(identity) is str and re.fullmatch(r"[a-f0-9]{64}", identity), "Invalid active source identity.")
        value = _verify(_read(directory / "configurations" / (identity + ".json"), max_bytes=SOURCE_CONFIGURATION_BYTES))
        _require(value["record_sha256"] == identity, "Source configuration identity mismatch.")
        FrozenSourceGateway(value["policy"], value["screening"], root=directory / "receipts", allow_network=False,
                            corpus_root=Path(runtime_root) / "source_screening/full_corpus")
        return value
    # Existing manually installed files are accepted only after full schema
    # validation and an explicit reviewed-coverage declaration. No event-source
    # binding is inferred for their assigned historical material.
    policy, index = (_read(directory / name, max_bytes=SOURCE_CONFIGURATION_BYTES)
                     for name in ("policy.json", "screening.json"))
    FrozenSourceGateway(policy, index, root=directory / "receipts", allow_network=False,
                            corpus_root=Path(runtime_root) / "source_screening/full_corpus")
    _require(index.get("coverage_status") == "reviewed", "Legacy source screening coverage has not been reviewed.")
    return {"policy": policy, "screening": index, "assigned_event_bindings": {},
            "review": None, "legacy_schema_verified": True}


def load_coding_receipt(runtime_root, report_id):
    _require(type(report_id) is str and re.fullmatch(r"report-[a-f0-9]{24}", report_id), "Invalid report identity.")
    return _verify(_read(Path(runtime_root) / "learning_codings" / (report_id + ".json")))


class StudyAdmin:
    def __init__(self, runtime_root, studies, learning, models):
        self.root, self.studies, self.learning, self.models = _safe(runtime_root), studies, learning, models

    def activate_sources(self, body):
        _require(type(body) is dict and set(body) == {"policy", "screening", "assigned_event_bindings", "review"},
                 "Supply policy, private screening index, explicit event bindings and review.")
        review = _review(body["review"])
        directory = self.root / "research_access"
        gateway = FrozenSourceGateway(body["policy"], body["screening"], root=directory / "receipts", allow_network=False,
                                      corpus_root=self.root / "source_screening/full_corpus")
        _require(body["screening"].get("coverage_status") == "reviewed", "Do not activate an incomplete screening review.")
        bindings = body["assigned_event_bindings"]
        assigned = {s["source_id"] for s in gateway.policy["sources"] if s["kind"] == "assigned_history"}
        _require(type(bindings) is dict and set(bindings) == assigned
                 and all(type(v) is str and 0 < len(v) <= 160 for v in bindings.values()),
                 "Every assigned-history source needs its explicitly reviewed event identity.")
        value = _sealed({"policy": deepcopy(body["policy"]), "screening": deepcopy(body["screening"]),
                         "assigned_event_bindings": deepcopy(bindings), "review": review})
        _write(directory / "configurations" / (value["record_sha256"] + ".json"), value, True,
               max_bytes=SOURCE_CONFIGURATION_BYTES)
        active = _sealed({"configuration_sha256": value["record_sha256"]})
        _write(directory / "active.json", active)
        return self.source_status()

    def source_status(self):
        value = load_source_configuration(self.root)
        gateway = FrozenSourceGateway(value["policy"], value["screening"], root=self.root / "research_access/receipts", allow_network=False,
                                      corpus_root=self.root / "source_screening/full_corpus")
        return {**gateway.summary(), "configuration_sha256": value.get("record_sha256"),
                "review": value["review"], "assigned_event_binding_count": len(value["assigned_event_bindings"]),
                "private_index_returned": False, "provider_calls": 0}

    def sources(self, condition):
        _require(condition in ("without_history", "with_history"), "Unknown history condition.")
        value = load_source_configuration(self.root)
        gateway = FrozenSourceGateway(value["policy"], value["screening"], root=self.root / "research_access/receipts", allow_network=False,
                                      corpus_root=self.root / "source_screening/full_corpus")
        sources = []
        for item in gateway.safe_sources(condition):
            event = value["assigned_event_bindings"].get(item["source_id"])
            sources.append({**item, "event_id": event, "parameter_eligible": item["kind"] == "background" or event is not None})
        return {"sources": sources, "condition": condition,
                "policy_sha256": gateway.policy_sha256, "screening_sha256": gateway.index_sha256}

    def retrieve(self, source_id, condition, *, fetcher=None):
        _require(type(source_id) is str and condition in ("without_history", "with_history"), "Select a configured source and condition.")
        value = load_source_configuration(self.root)
        gateway = FrozenSourceGateway(value["policy"], value["screening"], root=self.root / "research_access/receipts",
                                      allow_network=True, fetcher=fetcher, corpus_root=self.root / "source_screening/full_corpus")
        source = next((s for s in gateway.safe_sources(condition) if s["source_id"] == source_id), None)
        _require(source is not None, "This source is not permitted in the selected condition.")
        result = gateway.retrieve(source["url"], condition)
        if result["decision"] == "allowed":
            event = value["assigned_event_bindings"].get(source_id)
            result["parameter_source"] = None
            if source["kind"] == "background" or event is not None:
                text = result["content"]["text"]
                result["parameter_source"] = {"source_id": source_id, "event_id": event,
                    "kind": "shared_background" if source["kind"] == "background" else "assigned_learning",
                    "text": text, "sha256": digest(text),
                    "screening": {"status": "allowed", "policy_sha256": gateway.policy_sha256}}
            else:
                result["parameter_source_reason"] = "Register an explicit reviewed event binding before parameter elicitation."
        return result

    def save_readiness(self, study_id, body):
        study = self.studies.get(study_id)
        _require(type(study_id) is str and re.fullmatch(r"[a-f0-9]{32}", study_id), "Invalid study identity.")
        _require(type(body) is dict and set(body) == {"config_sha256", "gates", "review"}
                 and body["config_sha256"] == study["config_sha256"], "Readiness review must match the current study version.")
        review = _review(body["review"])
        gates = body["gates"]
        _require(type(gates) is dict and set(gates) == set(GATES), "Explicitly state every readiness gate.")
        for gate in gates.values():
            _require(type(gate) is dict and set(gate) == {"ready", "evidence"} and type(gate["ready"]) is bool
                     and type(gate["evidence"]) is str and len(gate["evidence"]) <= 10000
                     and (not gate["ready"] or gate["evidence"].strip()), "Ready gates need an explicit evidence reference.")
        value = _sealed({"study_id": study_id, "config_sha256": study["config_sha256"],
                         "gates": deepcopy(gates), "review": review})
        directory = self.root / "study_readiness"
        _write(directory / "versions" / (value["record_sha256"] + ".json"), value, True)
        _write(directory / (study_id + ".json"), value)
        return value

    def readiness_record(self, study_id):
        _require(type(study_id) is str and re.fullmatch(r"[a-f0-9]{32}", study_id), "Invalid study identity.")
        value = _verify(_read(self.root / "study_readiness" / (study_id + ".json")))
        _require(value["config_sha256"] == self.studies.get(study_id)["config_sha256"], "Readiness review belongs to an older study.")
        return value

    def save_coding(self, body):
        fields = {"learning_plan_id", "report_id", "source_sha256", "model_contract_id", "records", "coding_review", "review"}
        _require(type(body) is dict and set(body) == fields, "Supply the complete reviewed coding import.")
        _require(type(body["report_id"]) is str and re.fullmatch(r"report-[a-f0-9]{24}", body["report_id"]), "Invalid report identity.")
        review = _review(body["review"])
        plan = self.learning._plan(body["learning_plan_id"])
        report = next((r for r in plan["reports"] if r["report_id"] == body["report_id"]), None)
        _require(report is not None and report["report_sha256"] == body["source_sha256"], "Coding does not match a frozen learning report.")
        contract = self.models.get_contract(body["model_contract_id"])
        _require(model_readiness(contract)["status"] == "ready_for_parameter_review", "Review the model definitions before coding its states.")
        coding = body["coding_review"]
        _require(type(coding) is dict and set(coding) == {"reviewer", "population_sha256", "method", "prior_strength_basis", "sensitivity_review"}
                 and all(type(v) is str and v.strip() for v in coding.values())
                 and coding["population_sha256"] == population_identity(contract), "Coding review must match the model's population.")
        nodes = {n["id"]: n for n in contract["nodes"]}
        _require(type(body["records"]) is list and len(body["records"]) <= 1000, "Invalid coding records.")
        for record in body["records"]:
            _require(type(record) is dict and set(record) == {"event_id", "report_id", "partition", "population_sha256", "reviewed", "independent_event", "assignments"}
                     and record["event_id"] == report["source"]["ev_id"] and record["report_id"] == body["report_id"]
                     and record["partition"] == "learning" and record["population_sha256"] == coding["population_sha256"]
                     and record["reviewed"] is True and type(record["independent_event"]) is bool,
                     "A coding record has an unreviewed or different source/event/population.")
            assignments = record["assignments"]
            _require(type(assignments) is dict and set(assignments) <= set(nodes)
                     and all(v is None or (type(v) is str and v in nodes[k]["states"]) for k, v in assignments.items()),
                     "Use defined states or null for unknown; do not invent model states.")
        value = _sealed({**deepcopy(body), "model_contract_sha256": contract["sha256"]})
        directory = self.root / "learning_codings"
        _write(directory / "versions" / (value["record_sha256"] + ".json"), value, True)
        _write(directory / (body["report_id"] + ".json"), value)
        return value
