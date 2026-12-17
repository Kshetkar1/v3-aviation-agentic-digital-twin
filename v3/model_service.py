"""Persistent model workbench. Preparation is read-only with respect to models.

Only an explicit elicit call uses its injected provider. Draft definitions can be
inspected but cannot start probability calls, count updates or live inference.
"""
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
import ssl
from urllib.error import HTTPError

from .admission import admit
from .model_contracts import development_model_contracts, digest, model_readiness, validate_model_contract
from .parameters import (ParameterError, ParameterStore, elicit_parameters, parameter_context,
                         parameter_questions, _safe_json, _safe_runtime_path)
from .table_updates import update_parameter_snapshot


def _identity(value):
    if type(value) is not str or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ParameterError("Invalid saved model-workbench identity.")
    return value


def _time():
    return datetime.now(timezone.utc).isoformat()


def _failure_metadata(error):
    """Persist safe failure categories without provider bodies or secrets."""
    pending, seen, kinds, result = [error], set(), [], {}
    while pending and len(seen) < 12:
        current = pending.pop(0)
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current)); kinds.append(type(current).__name__)
        if (type(current).__module__ == "v3.providers" and type(current).__name__ == "ProviderError"
                and type(getattr(current, "request_sent", None)) is bool):
            result["request_sent"] = current.request_sent
        if isinstance(current, ssl.SSLCertVerificationError):
            result["category"] = "tls_certificate_verification"
            code = getattr(current, "verify_code", None)
            if type(code) is int: result["certificate_code"] = code
        elif isinstance(current, HTTPError):
            result.setdefault("category", "provider_http_error")
            if type(current.code) is int: result["http_status"] = current.code
        elif isinstance(current, TimeoutError):
            result.setdefault("category", "timeout")
        pending.extend([getattr(current, "__cause__", None),
                        getattr(current, "__context__", None),
                        getattr(current, "reason", None)])
    result["cause_types"] = kinds
    return result


class ModelService:
    def __init__(self, root):
        self.root = _safe_runtime_path(root)
        self.snapshots = ParameterStore(self.root / "snapshots")

    def _directory(self, kind):
        if type(kind) is not str or re.fullmatch(r'[a-z][a-z_]{0,63}', kind) is None:
            raise ParameterError('Invalid model runtime record type.')
        return _safe_runtime_path(self.root / kind)

    def _read(self, kind, identity):
        path = _safe_runtime_path(self._directory(kind) / (_identity(identity) + ".json"))
        try:
            value = json.loads(path.read_text(), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (UnicodeError, ValueError):
            raise ParameterError("Saved model-workbench record is unreadable.") from None
        return value

    def _write(self, kind, identity, value, *, immutable=False):
        _identity(identity)
        _safe_json(value)
        directory = self._directory(kind)
        directory.mkdir(parents=True, exist_ok=True)
        target = _safe_runtime_path(directory / (identity + ".json"))
        data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2).encode()
        name = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, prefix=".pending-", delete=False) as f:
                name = f.name
                os.chmod(name, 0o600)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if immutable:
                try:
                    os.link(name, target)
                except FileExistsError:
                    if self._read(kind, identity) != value:
                        raise ParameterError("Immutable model-workbench record conflict.")
            else:
                os.replace(name, target)
                name = None
        finally:
            if name is not None:
                try: os.unlink(name)
                except FileNotFoundError: pass

    def catalog(self):
        values = {c["sha256"]: c for c in development_model_contracts()}
        directory = self._directory("contracts")
        if directory.exists():
            for path in sorted(directory.glob("*.json")):
                value = validate_model_contract(self._read("contracts", path.stem))
                values[value["sha256"]] = value
        return [{"model_id": c["model_id"], "sha256": c["sha256"], "label": c["label"],
                 "task_type": c["task_type"], "question": c["question"], "horizon": c["horizon"],
                 "readiness": model_readiness(c)} for c in values.values()]

    def save_contract(self, contract):
        value = validate_model_contract(contract)
        self._write("contracts", value["sha256"], value, immutable=True)
        return deepcopy(value)

    def create_contract(self, contract):
        """Hash an explicitly edited definition server-side, then validate it."""
        if type(contract) is not dict:
            raise ParameterError("A model definition must be an object.")
        value = deepcopy(contract)
        value.pop("sha256", None)
        value["sha256"] = digest(value)
        return self.save_contract(value)

    def get_contract(self, identity):
        if type(identity) is not str:
            raise ParameterError("Model identity must be a string.")
        for contract in development_model_contracts():
            if identity in {contract["model_id"], contract["sha256"]}:
                return contract
        return validate_model_contract(self._read("contracts", identity))

    def prepare(self, contract_id, context):
        contract = self.get_contract(contract_id)
        context = parameter_context(context)
        record = {"schema_version": 1, "model_contract": contract, "source_context": context,
                  "questions": parameter_questions(contract, context), "readiness": model_readiness(contract)}
        record["sha256"] = digest(record)
        self._write("preparations", record["sha256"], record, immutable=True)
        return record

    def get_preparation(self, identity):
        value = self._read("preparations", identity)
        if value.get("sha256") != digest({k: v for k, v in value.items() if k != "sha256"}):
            raise ParameterError("Prepared parameter request changed.")
        contract = validate_model_contract(value["model_contract"])
        context = parameter_context(value["source_context"])
        if (value["questions"] != parameter_questions(contract, context)
                or value["readiness"] != model_readiness(contract)):
            raise ParameterError("Prepared parameter questions or readiness changed.")
        return value

    def status(self, preparation_id):
        self.get_preparation(preparation_id)
        try:
            value = self._read("operations", preparation_id)
        except FileNotFoundError:
            return {"preparation_id": preparation_id, "status": "not_started", "provider_calls": 0,
                    "in_flight_question": None, "completed_estimates": {}, "snapshot_id": None}
        if value.get("preparation_id") != preparation_id:
            raise ParameterError("Saved operation belongs to a different preparation.")
        return value

    def elicit(self, preparation_id, provider, *, retry_unconfirmed=False, on_receipt=None):
        if type(retry_unconfirmed) is not bool:
            raise ParameterError("Unconfirmed retry acknowledgement must be a boolean.")
        prepared = self.get_preparation(preparation_id)
        if prepared["readiness"]["status"] != "ready_for_parameter_review":
            raise ParameterError("Review the model population, coding and applicability before parameter elicitation.")
        lock_dir = self._directory("locks")
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_path = _safe_runtime_path(lock_dir / (_identity(preparation_id) + ".lock"))
        with lock_path.open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ParameterError("This parameter operation is already running.") from None
            try:
                return self._elicit_locked(prepared, provider, retry_unconfirmed, on_receipt)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _elicit_locked(self, prepared, provider, retry_unconfirmed, on_receipt):
        identity = prepared["sha256"]
        state = self.status(identity)
        if state["status"] == "completed":
            return self.get_snapshot(state["snapshot_id"])
        if state["in_flight_question"] is not None and not retry_unconfirmed:
            raise ParameterError("A previous call has an unconfirmed outcome. Acknowledge potential duplicate billing before retry.")
        if state["in_flight_question"] is not None:
            state.setdefault("unconfirmed_retry_acknowledgements", []).append(
                {"question_id": state["in_flight_question"], "at": _time()})
        state.update(status="running", in_flight_question=None, updated_at=_time())
        self._write("operations", identity, state)
        service = self

        class Adapter:
            def binary_probability(self, question):
                question_id = question["question_id"]
                if question_id in state["completed_estimates"]:
                    return deepcopy(state["completed_estimates"][question_id])
                state["in_flight_question"] = question_id
                state["provider_calls"] += 1
                service._write("operations", identity, state)
                return provider.binary_probability(question)

        def completed(question, packet):
            state["completed_estimates"][question["question_id"]] = deepcopy(packet)
            state.update(in_flight_question=None, updated_at=_time())
            service._write("operations", identity, state)
            if on_receipt is not None:
                on_receipt(deepcopy(question), deepcopy(packet))

        try:
            snapshot = elicit_parameters(prepared["model_contract"], prepared["source_context"],
                                         Adapter(), on_receipt=completed)
            snapshot_id = self.snapshots.save(snapshot)
            state.update(status="completed", snapshot_id=snapshot_id, in_flight_question=None, updated_at=_time())
            self._write("operations", identity, state)
            return snapshot
        except Exception as error:
            from .progress import RunCancelled
            state.update(status="cancelled" if isinstance(error, RunCancelled) else "failed", updated_at=_time(),
                         last_error={"type": type(error).__name__,
                                     **_failure_metadata(error),
                                     "message": "Parameter operation stopped; completed receipts are retained. Refresh status before retry."})
            # A persistence failure may have published the preceding record.
            # Caller must reconcile; no claim is made that the operation failed
            # before the provider or before a snapshot was saved.
            self._write("operations", identity, state)
            if isinstance(error, RunCancelled):
                raise
            raise ParameterError(state["last_error"]["message"], partial=deepcopy(state)) from None

    def get_snapshot(self, identity):
        return self.snapshots.load(identity)

    def apply_update(self, snapshot_id, records, *, prior_strengths, coding_review):
        value = update_parameter_snapshot(self.get_snapshot(snapshot_id), records,
                                          prior_strengths=prior_strengths, coding_review=coding_review)
        self.snapshots.save(value)
        return value

    def admission_package(self, snapshot_id, review):
        snapshot = self.get_snapshot(snapshot_id)
        if model_readiness(snapshot["model_contract"])["status"] != "ready_for_parameter_review":
            raise ParameterError("Unreviewed model definitions cannot be admitted for inference.")
        if (type(review) is not dict or type(review.get("parameter_sources")) is not list
                or "parameter-snapshot:" + snapshot_id not in review["parameter_sources"]):
            raise ParameterError("Explicit parameter review must identify this exact snapshot.")
        package = {"model": deepcopy(snapshot["model"]), "review": deepcopy(review)}
        admit(package)
        return package

    def save_admission(self, snapshot_id, review):
        package = self.admission_package(snapshot_id, review)
        value = {"schema_version": 1, "snapshot_id": snapshot_id, "package": package,
                 "status": "declared_review_validated", "calibration_claim": False}
        value["sha256"] = digest(value)
        self._write("admissions", value["sha256"], value, immutable=True)
        return value

    def get_admission(self, identity):
        value = self._read("admissions", identity)
        if value.get("sha256") != identity or identity != digest({k: v for k, v in value.items() if k != "sha256"}):
            raise ParameterError("Saved admission identity differs from its content.")
        if value.get("calibration_claim") is not False:
            raise ParameterError("A software admission receipt cannot establish calibration.")
        snapshot = self.get_snapshot(value["snapshot_id"])
        package = self.admission_package(snapshot["sha256"], value["package"]["review"])
        if package != value["package"]:
            raise ParameterError("Saved admission no longer matches its parameter snapshot.")
        return value
