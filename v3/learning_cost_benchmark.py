"""Offline-testable candidate execution for an explicitly prepared benchmark.

Only the caller supplied to run_candidate can execute external work. This
module imports no provider, owns no budget, never retries or changes a learning
plan, and never adopts a candidate. The live adapter must enforce the existing
shared budget and current model binding before sending the exact prepared body.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .learning_prompt_packing import VERSION as PACKING_VERSION, validate as validate_packing
from .model_contracts import digest
from .real_learning import _notes, FIELDS

MAX_MANIFEST_BYTES = 64_000_000
MAX_RECORD_BYTES = 8_000_000


class LearningCostBenchmarkError(ValueError):
    pass


def _require(ok, message):
    if not ok:
        raise LearningCostBenchmarkError(message)


def _safe(path):
    _require(isinstance(path, (str, os.PathLike)), "A benchmark path must be explicit local text.")
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)), "Benchmark paths cannot use symbolic links.")
    return path


def _json(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise LearningCostBenchmarkError("Benchmark records require finite JSON data.") from None


def _same(a, b):
    return _json(a) == _json(b)


def _object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "Benchmark JSON contains duplicate fields.")
        result[key] = value
    return result


def _read(path, limit=MAX_RECORD_BYTES):
    path = _safe(path)
    _require(path.is_file() and path.stat().st_size <= limit, "A benchmark source is missing or too large.")
    raw = path.read_bytes()
    _require(len(raw) <= limit, "A benchmark source changed beyond capacity.")
    try:
        value = json.loads(raw, object_pairs_hook=_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError):
        raise LearningCostBenchmarkError("A benchmark record is invalid or ambiguous JSON.") from None
    _require(type(value) is dict, "A benchmark record must be an object.")
    return value, hashlib.sha256(raw).hexdigest(), len(raw)


def _seal(value):
    return {**value, "sha256": digest(value)}


def _verified(value):
    _require(type(value) is dict and value.get("sha256") == digest({k:v for k,v in value.items() if k != "sha256"}),
             "A saved benchmark record failed its integrity check.")
    return value


def _write(path, value):
    path = _safe(path)
    raw = _json(value)
    _require(len(raw) <= MAX_RECORD_BYTES, "A benchmark receipt exceeds capacity.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _safe(path)
    fd, name = tempfile.mkstemp(prefix=".benchmark-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(name, path)
        except FileExistsError:
            existing, _, _ = _read(path)
            _require(_same(existing, value), "An immutable benchmark receipt already differs.")
    finally:
        Path(name).unlink(missing_ok=True)


def validate_manifest(path):
    """Recheck the complete prepared v2 manifest and its original source files."""
    from scripts.prepare_learning_cost_benchmark import (
        LABELS, REPRESENTATION_VERSION, REPRESENTATION_INSTRUCTION, _quality_checklist, _provider_wire)
    value, file_hash, _ = _read(path, MAX_MANIFEST_BYTES)
    fields = {"schema_version","kind","created_at","packing_version","candidate_representation_instruction",
              "model_identity","provider_calls","approved_for_production","active_plan_changed","dataset_changed",
              "cases","quality_checklist","cost_status","selection_scope","sha256"}
    _require(set(value) == fields and type(value["schema_version"]) is int and value["schema_version"] == 2
             and value["kind"] == "offline_learning_cost_benchmark" and value["packing_version"] == PACKING_VERSION,
             "Use the exact prepared schema2 benchmark manifest.")
    _verified(value)
    _require(type(value["created_at"]) is str and value["created_at"].strip(), "The benchmark preparation time is missing.")
    _require(value["provider_calls"] == 0 and type(value["provider_calls"]) is int
             and value["approved_for_production"] is False and value["active_plan_changed"] is False
             and value["dataset_changed"] is False, "Preparation must not claim execution or production adoption.")
    _require(_same(value["candidate_representation_instruction"], {"version":REPRESENTATION_VERSION,"text":REPRESENTATION_INSTRUCTION})
             and _same(value["quality_checklist"], _quality_checklist()), "Benchmark instructions or review criteria changed.")
    _require(type(value["cases"]) is list and [r.get("label") for r in value["cases"] if type(r) is dict] == list(LABELS),
             "The benchmark must contain the three fixed labeled candidates.")
    identity = value["model_identity"]
    _require(type(identity) is dict and set(identity) == {"actor","provider","model_id"}
             and identity["provider"] in ("openai","anthropic")
             and all(type(v) is str and 0 < len(v.strip()) <= 200 for v in identity.values()),
             "The prepared model identity is invalid.")
    row_fields = {"label","request_file","baseline_response_file","model_identity","actor","stage","source_reports",
                  "original_request","original_task","candidate_task","packing","provider_wire","baseline_saved_response",
                  "baseline_quality_status","baseline_served_model","baseline_saved_usage","candidate_response",
                  "candidate_usage","quality_review","request_pair_binding_sha256","comparison_status","restoration_verified"}
    seen = set()
    for row in value["cases"]:
        _require(set(row) == row_fields and _same(row["model_identity"],identity)
                 and row["actor"] == identity["actor"] and row["stage"] == "historical_learning",
                 "Candidate fields or model identity differ from the prepared contract.")
        loaded = []
        for field in ("request_file","baseline_response_file"):
            source = row[field]
            _require(type(source) is dict and set(source) == {"path","file_sha256","bytes"}, "Invalid saved source-file binding.")
            obj, current_hash, size = _read(source["path"])
            _require(source["file_sha256"] == current_hash and type(source["bytes"]) is int and source["bytes"] == size,
                     "A benchmark source file changed after preparation.")
            loaded.append(obj)
        request, baseline = loaded
        req_path, resp_path = Path(row["request_file"]["path"]), Path(row["baseline_response_file"]["path"])
        _require(req_path.parent == resp_path.parent and req_path.name.endswith("-request.json")
                 and resp_path.name == req_path.name.removesuffix("-request.json") + "-response.json",
                 "The baseline response is not the selected request's saved response.")
        _require(type(baseline.get("data")) is dict and type(baseline["data"].get("notes")) is list
                 and type(baseline["data"].get("limitations")) is list and type(baseline.get("response")) is dict
                 and type(baseline["response"].get("model")) is str and bool(baseline["response"]["model"].strip()),
                 "The saved baseline is not a complete learning response.")
        task = request.get("task")
        _require(request.get("actor") == identity["actor"] and request.get("stage") == row["stage"]
                 and _same(request.get("model_identity"),identity) and _same(request,row["original_request"])
                 and _same(task,row["original_task"]) and _same(baseline,row["baseline_saved_response"]),
                 "The manifest differs from its original request or response.")
        _require(digest(task) not in seen, "Duplicate original tasks cannot become separate candidates.")
        seen.add(digest(task))
        validate_packing(row["packing"], original_task=task)
        _require(_same(row["candidate_task"],row["packing"]["packed_task"]), "The proposed candidate packing changed.")
        wire = _provider_wire(baseline,identity,task,row["candidate_task"])
        baseline_body=baseline["request"]
        prompt=baseline_body.get("input") if identity["provider"]=="openai" else baseline_body.get("messages",[{}])[0].get("content")
        try:
            decoded=json.loads(prompt, object_pairs_hook=_object,
                               parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError, TypeError):
            raise LearningCostBenchmarkError("The original provider prompt is invalid.") from None
        _require(_same(decoded,task), "The original provider prompt differs from the exact source task.")
        _require(_same(row["provider_wire"],wire), "The proposed provider body or byte evidence changed.")
        reports = task["context"].get("complete_historical_reports")
        _require(type(reports) is list and bool(reports) and all(type(r) is dict
                 and type(r.get("narratives")) is dict and set(r["narratives"]) == set(FIELDS)
                 and all(type(text) is str for text in r["narratives"].values()) for r in reports), "Complete original source reports are required.")
        _require(_same(row["source_reports"],[{"report_id":r.get("report_id"),"report_sha256":digest(r)} for r in reports])
                 and all(type(r.get("report_id")) is str and r["report_id"] for r in reports), "The complete source reports changed.")
        _require(row["request_pair_binding_sha256"] == digest({"request_file_sha256":row["request_file"]["file_sha256"],"response_file_sha256":row["baseline_response_file"]["file_sha256"]})
                 and row["baseline_served_model"] == baseline.get("response",{}).get("model")
                 and _same(row["baseline_saved_usage"],baseline.get("response",{}).get("usage"))
                 and row["candidate_response"] is None and row["candidate_usage"] is None and row["quality_review"] is None
                 and row["restoration_verified"] is True and row["comparison_status"] == "prepared_only_not_run",
                 "Prepared candidate source or execution state changed.")
    return deepcopy(value), file_hash


class LearningCostBenchmarkRunner:
    def __init__(self, output_root):
        self.root = _safe(output_root)
        _require("runtime" in self.root.parts, "Use a private runtime directory for benchmark receipts.")

    @contextmanager
    def _lock(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = _safe(self.root / "execution.lock")
        with path.open("a+") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LearningCostBenchmarkError("Another benchmark candidate is already active.") from None
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def _manifest_binding(self, manifest_path, manifest, file_hash, *, create=False):
        path = _safe(self.root / "manifest-binding.json")
        expected = _seal({"schema_version":1,"kind":"learning_cost_benchmark_binding",
            "manifest_path":str(_safe(manifest_path)),"manifest_sha256":manifest["sha256"],"manifest_file_sha256":file_hash})
        if path.exists():
            stored=_verified(_read(path)[0])
            _require(_same(stored,expected), "This output directory is already bound to a different immutable benchmark manifest.")
        elif create:
            _write(path,expected)
        return expected

    def _directory(self, manifest, label):
        _require(label in ("short","long","context-heavy"), "Unknown prepared candidate label.")
        return _safe(self.root / manifest["sha256"] / label)

    @staticmethod
    def _request(manifest, file_hash, row):
        return _seal({"schema_version":1,"kind":"learning_cost_candidate_request",
            "manifest_sha256":manifest["sha256"],"manifest_file_sha256":file_hash,"label":row["label"],
            "actor":row["actor"],"stage":row["stage"],"model_identity":deepcopy(row["model_identity"]),
            "expected_served_model":row["baseline_served_model"],
            "original_task_sha256":digest(row["original_task"]),"packing_receipt_sha256":row["packing"]["receipt"]["receipt_sha256"],
            "source_reports":deepcopy(row["source_reports"]),
            "body_sha256":row["provider_wire"]["candidate_body_sha256"],
            "body":deepcopy(row["provider_wire"]["candidate_proposed_body"])})

    @staticmethod
    def _accept(packet, row, body):
        _require(type(packet) is dict and type(packet.get("response")) is dict and type(packet.get("data")) is dict,
                 "The caller returned no complete candidate packet.")
        _require(type(packet.get("request")) is dict and _same(packet["request"],body),
                 "The exact sent candidate body is missing or unverified.")
        _require(packet["response"].get("scripted") is False and packet["response"].get("model") == row["baseline_served_model"],
                 "The served model differs from the saved baseline or is not a real-response receipt.")
        _notes(packet["data"],row["original_task"]["context"]["complete_historical_reports"])
        ids=row["original_task"]["context"]["prior_note_ids"]
        _require(all(r["previous_note_id"] in ids for r in packet["data"].get("revisions",[])),
                 "A candidate revision does not identify a supplied original note ID.")

    def _active(self):
        path = _safe(self.root / "execution.lock")
        if not path.exists():
            return False
        with path.open("rb") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(stream, fcntl.LOCK_UN)
        return False

    def _status(self, manifest, file_hash, row, *, active=False):
        directory = self._directory(manifest,row["label"])
        if not (directory/"request.json").exists():
            return {"status":"not_started","transport_status":"not_started","acceptance_status":"not_reviewed"}
        request=_verified(_read(directory/"request.json")[0])
        _require(_same(request,self._request(manifest,file_hash,row)), "Saved candidate request differs from the prepared source.")
        result={"candidate_id":request["sha256"],"manifest_sha256":manifest["sha256"],"label":row["label"],
                "quality_review_status":"pending_independent_review","cost_review_status":"pending_usage_and_cost_review",
                "approved_for_production":False,"active_plan_changed":False,"request_path":str(directory/"request.json")}
        if (directory/"failure.json").exists():
            failure=_verified(_read(directory/"failure.json")[0])
            _require(failure.get("request_sha256")==request["sha256"], "Candidate failure belongs to another request.")
            for filename, field in (("response.json","response_sha256"),("failure-response.json","failure_response_sha256")):
                if failure.get(field) is not None:
                    raw=_verified(_read(directory/filename)[0])
                    _require(raw["sha256"]==failure[field] and raw.get("request_sha256")==request["sha256"], "Saved failed response no longer matches its receipt.")
            return {**result,"status":"stopped","transport_status":failure["transport_status"],"acceptance_status":failure["acceptance_status"],"failure_path":str(directory/"failure.json")}
        if not (directory/"response.json").exists() or not (directory/"acceptance.json").exists():
            return {**result,"status":"running" if active else "stopped","transport_status":"pending" if active else "unconfirmed","acceptance_status":"unverified","reason":"Awaiting a saved response; no retry is allowed."}
        response=_verified(_read(directory/"response.json")[0]);accepted=_verified(_read(directory/"acceptance.json")[0])
        _require(response.get("request_sha256")==request["sha256"] and accepted.get("request_sha256")==request["sha256"]
                 and accepted.get("response_sha256")==response["sha256"], "Candidate receipts no longer match.")
        self._accept(response["packet"],row,request["body"])
        _require(accepted.get("acceptance_status")=="accepted", "The candidate was not accepted.")
        return {**result,"status":"completed_candidate","transport_status":"returned","acceptance_status":"accepted",
                "response_path":str(directory/"response.json"),"acceptance_path":str(directory/"acceptance.json"),
                "usage":deepcopy(response["packet"]["response"].get("usage"))}

    def status(self, manifest_path, label):
        manifest,file_hash=validate_manifest(manifest_path)
        self._manifest_binding(manifest_path,manifest,file_hash)
        row=next((r for r in manifest["cases"] if r["label"]==label),None)
        _require(row is not None,"Unknown candidate label.")
        return self._status(manifest,file_hash,row,active=self._active())

    def run_candidate(self, manifest_path, label, caller, *, reuse_completed=False):
        _require(callable(caller) and type(reuse_completed) is bool,"Supply an explicit caller and Boolean reuse decision.")
        with self._lock():
            manifest,file_hash=validate_manifest(manifest_path)
            self._manifest_binding(manifest_path,manifest,file_hash,create=True)
            row=next((r for r in manifest["cases"] if r["label"]==label),None)
            _require(row is not None,"Unknown candidate label.")
            for other in manifest["cases"]:
                previous=self._status(manifest,file_hash,other)
                if previous["status"]=="stopped":
                    raise LearningCostBenchmarkError("A prior candidate is failed, uncertain or incomplete; inspect it before any further execution.")
            previous=self._status(manifest,file_hash,row)
            if previous["status"]=="completed_candidate":
                _require(reuse_completed,"The candidate already completed; reuse requires an explicit decision.")
                return {**previous,"reused":True}
            directory=self._directory(manifest,label);request=self._request(manifest,file_hash,row)
            _write(directory/"request.json",request)
            # Last source/body check is inside the same serial execution lock.
            fresh_manifest,fresh_hash=validate_manifest(manifest_path)
            self._manifest_binding(manifest_path,fresh_manifest,fresh_hash)
            body=deepcopy(request["body"])
            metadata={k:deepcopy(request[k]) for k in ("actor","stage","model_identity","expected_served_model",
                "manifest_sha256","original_task_sha256","packing_receipt_sha256","source_reports","body_sha256")}
            expected_metadata=deepcopy(metadata)
            try:
                packet=caller(body,metadata)
            except Exception as error:
                raw=getattr(error,"response",None);failure_response=None
                if raw is not None:
                    try:
                        failure_response=_seal({"request_sha256":request["sha256"],"response":raw})
                        _write(directory/"failure-response.json",failure_response)
                    except (ValueError,OSError):failure_response=None
                failure=_seal({"schema_version":1,"request_sha256":request["sha256"],"error_type":type(error).__name__,
                    "transport_status":"not_sent" if getattr(error,"request_sent",None) is False else "returned_error" if failure_response is not None else "unconfirmed",
                    "failure_response_sha256":failure_response["sha256"] if failure_response is not None else None,
                    "acceptance_status":"not_accepted","reason":"The candidate caller failed; no automatic retry is permitted."})
                _write(directory/"failure.json",failure)
                return self._status(manifest,file_hash,row)
            response=None
            try:
                response=_seal({"schema_version":1,"request_sha256":request["sha256"],"packet":packet})
                _write(directory/"response.json",response)
                fresh_manifest,fresh_hash=validate_manifest(manifest_path)
                self._manifest_binding(manifest_path,fresh_manifest,fresh_hash)
                _require(_same(body,request["body"]) and _same(metadata,expected_metadata), "The caller changed the immutable candidate request or identity metadata.")
                self._accept(packet,row,request["body"])
                _write(directory/"acceptance.json",_seal({"schema_version":1,"request_sha256":request["sha256"],
                    "response_sha256":response["sha256"],"acceptance_status":"accepted",
                    "quality_review_status":"pending_independent_review","cost_review_status":"pending_usage_and_cost_review"}))
            except Exception as error:
                _write(directory/"failure.json",_seal({"schema_version":1,"request_sha256":request["sha256"],
                    "error_type":type(error).__name__,"transport_status":"returned",
                    "acceptance_status":"rejected" if (directory/"response.json").exists() and type(packet) is dict and type(packet.get("request")) is dict else "unverified",
                    "response_sha256":response["sha256"] if response is not None and (directory/"response.json").exists() else None,
                    "reason":"Returned candidate failed receipt, source, schema or note-ID validation; no retry is permitted."}))
            return self._status(manifest,file_hash,row)
