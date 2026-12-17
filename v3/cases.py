"""Persistent cases with immutable stages and optimistic head checks.

All user evidence and run traces live below ignored runtime/cases. An append
recomputes from the original model prior and cumulative unique observations;
it never treats the preceding posterior as a fresh prior.
"""

from .input_limits import MAX_NARRATIVE_CHARACTERS
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata
import uuid

from .bayes import infer
from .decisions import compare_decisions, demo_loss_model, expected_loss_decision, unavailable_decision
from .providers import model_configuration
from .specialist_updates import freeze_baselines


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "v3-case-v1"


class CaseError(ValueError):
    def __init__(self, message, case_id=None, attempt_id=None, partial=None):
        super().__init__(message)
        self.case_id, self.attempt_id, self.partial = case_id, attempt_id, partial


def _bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def demo_case():
    return json.loads((ROOT / "config/case_demo.json").read_text())


def _normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def _read(path):
    if path.is_symlink():
        raise CaseError("A case file cannot be a symlink.")
    try:
        raw = path.read_bytes()
        return json.loads(raw), hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError):
        raise CaseError("A saved case file is missing or invalid.") from None


def _write_new(path, value):
    data = _bytes(value)
    if path.is_symlink():
        raise CaseError("A case file cannot be a symlink.")
    try:
        descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        raise CaseError("An immutable case file could not be created.") from None
    return hashlib.sha256(data).hexdigest()


def _replace_head(path, value):
    temporary = path.with_name(".head-" + uuid.uuid4().hex + ".tmp")
    _write_new(temporary, value)
    try:
        os.replace(str(temporary), str(path))
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise CaseError("The case head could not be updated atomically.") from None


class CaseStore:
    def __init__(self, root=None, executor=None):
        self.root = Path(root) if root is not None else ROOT / "runtime/cases"
        if self.root.is_symlink():
            raise CaseError("The case store cannot be a symlink.")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        self.executor = executor

    def _directory(self, case_id):
        if type(case_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", case_id):
            raise CaseError("Invalid case identifier.")
        directory = self.root / case_id
        if not directory.is_dir() or directory.is_symlink():
            raise CaseError("The requested case does not exist.", case_id=case_id)
        return directory

    def _current_bindings(self, mode):
        model = json.loads((ROOT / "config/demo_network.json").read_text()) if mode == "demo" else None
        return {"numerical_model_sha256": _digest(model),
                "loss_model_sha256": _digest(demo_loss_model()) if mode == "demo" else _digest(None),
                "provider_model_configuration_sha256": _digest(model_configuration()),
                "staged_demo_fixture_sha256": _digest(demo_case()) if mode == "demo" else _digest(None)}

    @contextmanager
    def _locked(self, directory):
        lock_path = directory / ".lock"
        if lock_path.is_symlink():
            raise CaseError("A case lock cannot be a symlink.")
        descriptor = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(descriptor, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def create_case(self, label, mode="demo", condition="without_history", historical_reports=None):
        from .engine import ROLES, demo

        if type(label) is not str or not label.strip() or len(label) > 120:
            raise CaseError("A case label must contain between one and 120 characters.")
        if mode not in {"demo", "live"} or condition not in {"without_history", "with_history"}:
            raise CaseError("Unknown case mode or history condition.")
        reports = [] if historical_reports is None else historical_reports
        if type(reports) is not list or len(reports) > 20 or any(type(report) is not str or not report.strip() for report in reports):
            raise CaseError("Historical reports must be a list of complete text strings.")
        if sum(map(len, reports)) > 150000 or (condition == "without_history" and reports):
            raise CaseError("The case history exceeds capacity or conflicts with its condition.")
        if condition == "with_history" and not reports:
            raise CaseError("A with-history case requires complete supplied historical reports.")
        if mode == "demo" and condition == "with_history" and reports != [demo()["historical_report"]]:
            raise CaseError("The demo accepts only its complete invented historical report.")
        bindings = self._current_bindings(mode)
        model = json.loads((ROOT / "config/demo_network.json").read_text())
        baselines, prior, _ = freeze_baselines(ROLES, "Astra (scripted demo)" if mode == "demo" else "Astra", mode, model)
        decision = expected_loss_decision(prior["marginals"]["cause"], model["model_id"], "original_prior") if mode == "demo" else unavailable_decision()
        case_id = uuid.uuid4().hex
        directory = self.root / case_id
        directory.mkdir(mode=0o700)
        (directory / "stages").mkdir(mode=0o700)
        (directory / "attempts").mkdir(mode=0o700)
        manifest = {"schema_version": SCHEMA, "case_id": case_id, "label": label.strip(), "mode": mode,
                    "condition": condition, "historical_reports": deepcopy(reports), "created_at": _now(),
                    "model_id": model["model_id"] if mode == "demo" else None,
                    "model_sha256": bindings["numerical_model_sha256"], "bindings": bindings,
                    "baseline_decision": decision, "original_specialist_baselines": baselines}
        manifest_hash = _write_new(directory / "manifest.json", manifest)
        _write_new(directory / "head.json", {"case_id": case_id, "manifest_sha256": manifest_hash,
                                            "current_stage_id": None, "stage_sha256": None})
        return self.get_case(case_id)

    def get_case(self, case_id):
        directory = self._directory(case_id)
        manifest, manifest_hash = _read(directory / "manifest.json")
        head, _ = _read(directory / "head.json")
        if manifest.get("schema_version") != SCHEMA or manifest.get("case_id") != case_id or head.get("case_id") != case_id or head.get("manifest_sha256") != manifest_hash:
            raise CaseError("The case manifest integrity check failed.", case_id=case_id)
        stages, seen = [], set()
        stage_id, expected_hash = head.get("current_stage_id"), head.get("stage_sha256")
        while stage_id is not None:
            if type(stage_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", stage_id) or stage_id in seen or len(seen) >= 100:
                raise CaseError("The saved case stage chain is invalid.", case_id=case_id)
            seen.add(stage_id)
            stage, actual_hash = _read(directory / "stages" / (stage_id + ".json"))
            if actual_hash != expected_hash or stage.get("case_id") != case_id or stage.get("stage_id") != stage_id:
                raise CaseError("A saved stage integrity check failed.", case_id=case_id)
            stages.append(stage)
            stage_id, expected_hash = stage.get("previous_stage_id"), stage.get("previous_stage_sha256")
        if expected_hash is not None:
            raise CaseError("The saved case chain has an invalid starting hash.", case_id=case_id)
        stages.reverse()
        if any(stage.get("index") != index for index, stage in enumerate(stages, start=1)):
            raise CaseError("Saved stage ordering is invalid.", case_id=case_id)
        attempts = [_read(path)[0] for path in sorted((directory / "attempts").glob("*.json"))]
        return {**deepcopy(manifest), "stages": stages, "current_stage_id": head["current_stage_id"],
                "failed_attempts": attempts}

    def list_cases(self):
        summaries = []
        for directory in self.root.iterdir():
            if directory.is_dir() and not directory.is_symlink() and re.fullmatch(r"[a-f0-9]{32}", directory.name):
                case = self.get_case(directory.name)
                summaries.append({key: case[key] for key in ("case_id", "label", "mode", "condition", "model_id", "created_at", "current_stage_id")})
                summaries[-1].update({"stage_count": len(case["stages"]), "failed_attempt_count": len(case["failed_attempts"])})
        return sorted(summaries, key=lambda item: item["created_at"], reverse=True)

    def _merge_evidence(self, previous, evidence):
        if type(evidence) is not list or not evidence or len(evidence) > 50:
            raise CaseError("Submit between one and fifty evidence entries.")
        cumulative = deepcopy(previous)
        by_id = {item["id"]: item for item in cumulative}
        text_ids = {_normalize(item["text"]): item["id"] for item in cumulative}
        accepted, submitted, duplicate_count = [], [], 0
        request_ids = {}
        for entry in evidence:
            if type(entry) is not dict or not {"id", "text"} <= set(entry) or not set(entry) <= {"id", "text", "source", "uncertainty"}:
                raise CaseError("Each evidence entry needs an ID and text with optional source and uncertainty.")
            identifier, text = entry["id"], entry["text"]
            if type(identifier) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}", identifier):
                raise CaseError("An evidence ID is invalid.")
            if type(text) is not str or not text.strip() or len(text) > MAX_NARRATIVE_CHARACTERS:
                raise CaseError("Evidence text must be nonempty and within capacity.")
            item = {"id": identifier, "text": text, "source": entry.get("source", ""), "uncertainty": entry.get("uncertainty", "")}
            if any(type(item[key]) is not str or len(item[key]) > 3000 for key in ("source", "uncertainty")):
                raise CaseError("Evidence source and uncertainty must be bounded text.")
            normalized = _normalize(text)
            if identifier in request_ids and request_ids[identifier] != normalized:
                raise CaseError("The same evidence ID was submitted with conflicting text.")
            request_ids[identifier] = normalized
            if identifier in by_id and _normalize(by_id[identifier]["text"]) != normalized:
                raise CaseError("An existing evidence ID cannot be assigned different text.")
            submitted.append(item)
            if identifier in by_id or normalized in text_ids:
                duplicate_count += 1
                continue
            by_id[identifier] = item
            text_ids[normalized] = identifier
            accepted.append(item)
            cumulative.append(item)
        if len("\n".join(item["text"] for item in cumulative)) > MAX_NARRATIVE_CHARACTERS:
            raise CaseError("Cumulative evidence exceeds the complete-narrative capacity; nothing was truncated.")
        return submitted, cumulative, accepted, duplicate_count

    def append_stage(self, case_id, evidence, expected_previous_stage_id):
        directory = self._directory(case_id)
        with self._locked(directory):
            case = self.get_case(case_id)
            if expected_previous_stage_id != case["current_stage_id"]:
                raise CaseError("The case has advanced. Reload it before submitting new evidence.", case_id=case_id)
            if case["bindings"] != self._current_bindings(case["mode"]):
                raise CaseError("The case model or fixed configuration changed. This case cannot silently switch models.", case_id=case_id)
            previous = case["stages"][-1] if case["stages"] else None
            old_evidence = previous["cumulative_evidence"] if previous else []
            submitted, cumulative, accepted, duplicate_count = self._merge_evidence(old_evidence, evidence)
            if not accepted:
                return {**case, "append_result": {"status": "no_new_evidence", "new_evidence_count": 0, "duplicate_count": duplicate_count}}
            if len(case["stages"]) >= 100:
                raise CaseError("This case has reached its stage capacity.", case_id=case_id)
            index = len(case["stages"]) + 1
            if case["mode"] == "demo":
                fixture = demo_case()
                expected = [item["text"] for fixture_stage in fixture["stages"][:index] for item in fixture_stage["evidence"]]
                if index > len(fixture["stages"]) or [item["text"] for item in cumulative] != expected:
                    raise CaseError("The staged demo accepts only its next fixed invented evidence stage.", case_id=case_id)
            stage_id, attempt_id = uuid.uuid4().hex, uuid.uuid4().hex
            states = {item["role"]: deepcopy(item) for item in case["original_specialist_baselines"]}
            for saved_stage in case["stages"]:
                states.update({item["role"]: deepcopy(item["after"]) for item in saved_stage["run"]["specialist_updates"]})
            previous_decision = previous["decision"] if previous else case["baseline_decision"]
            context = {"case_id": case_id, "stage_index": index, "previous_stage_id": case["current_stage_id"],
                       "stage_id": stage_id,
                       "model_sha256": case["model_sha256"], "evidence_count": len(cumulative),
                       "admitted_evidence": deepcopy(cumulative),
                       "previous_specialist_states": states, "original_specialist_baselines": deepcopy(case["original_specialist_baselines"]),
                       "previous_decision": deepcopy(previous_decision),
                       "previous_bayesian": deepcopy(previous["run"]["bayesian"]) if previous else None}
            narrative = "\n".join(item["text"] for item in cumulative)
            try:
                if self.executor is None:
                    from .engine import run
                    execute = run
                else:
                    execute = self.executor
                run_result = execute(narrative, mode=case["mode"], condition=case["condition"],
                                     historical_reports=deepcopy(case["historical_reports"]), case_context=context)
                if run_result.get("status") != "completed":
                    raise CaseError("The stage execution did not complete.", partial=run_result)
                decision = expected_loss_decision(run_result["bayesian"]["posterior"], case["model_id"], "case_posterior") if case["mode"] == "demo" else unavailable_decision()
                comparison = compare_decisions(previous_decision, decision, case["current_stage_id"])
                run_result["decision"], run_result["decision_comparison"] = deepcopy(decision), deepcopy(comparison)
                run_result["events"].append({"id": "event-" + str(len(run_result["events"]) + 1), "stage": "decision",
                                              "actor": "Explicit expected-loss calculation (invented research matrix)" if case["mode"] == "demo" else "Decision model admission",
                                              "status": decision["status"],
                                              "input": {"probabilities": deepcopy(decision["probabilities"]),
                                                        "loss_model": deepcopy(decision.get("loss_model")),
                                                        "previous_decision": deepcopy(previous_decision)},
                                              "output": {"decision": deepcopy(decision), "comparison": deepcopy(comparison)}})
            except Exception as error:
                partial = getattr(error, "partial", None)
                cancelled = isinstance(partial, dict) and partial.get("status") == "cancelled"
                attempt = {"attempt_id": attempt_id, "case_id": case_id, "index": index,
                           "created_at": _now(), "previous_stage_id": case["current_stage_id"],
                           "submitted_evidence": submitted, "cumulative_evidence": cumulative,
                           "status": "cancelled" if cancelled else "failed", "error": str(error), "partial": partial}
                _write_new(directory / "attempts" / (attempt_id + ".json"), attempt)
                raise CaseError(("The stage was stopped; " if cancelled else "The stage failed; ") + "the previous saved stage remains current. " + str(error),
                                case_id=case_id, attempt_id=attempt_id, partial=partial) from None
            head, _ = _read(directory / "head.json")
            stage = {"case_id": case_id, "stage_id": stage_id, "index": index, "created_at": _now(),
                     "previous_stage_id": case["current_stage_id"], "previous_stage_sha256": head["stage_sha256"],
                     "submitted_evidence": submitted, "cumulative_evidence": cumulative,
                     "run": run_result, "decision": decision, "comparison": comparison,
                     "new_evidence_count": len(accepted), "duplicate_count": duplicate_count}
            stage_hash = _write_new(directory / "stages" / (stage_id + ".json"), stage)
            _replace_head(directory / "head.json", {"case_id": case_id, "manifest_sha256": head["manifest_sha256"],
                                                    "current_stage_id": stage_id, "stage_sha256": stage_hash})
            return {**self.get_case(case_id), "append_result": {"status": "appended", "new_evidence_count": len(accepted), "duplicate_count": duplicate_count}}


def create_case(label, mode="demo", condition="without_history", historical_reports=None):
    return CaseStore().create_case(label, mode, condition, historical_reports)


def list_cases():
    return CaseStore().list_cases()


def get_case(case_id):
    return CaseStore().get_case(case_id)


def append_stage(case_id, evidence, expected_previous_stage_id):
    return CaseStore().append_stage(case_id, evidence, expected_previous_stage_id)
