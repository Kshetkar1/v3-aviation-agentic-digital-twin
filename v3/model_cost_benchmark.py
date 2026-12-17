"""A manifest-bound development benchmark, never a study or model admission.

No provider is imported or constructed here. A future live adapter must supply
an execution callback and use GuardedBenchmarkProvider for *every* model call,
including research planning. The callback is injectable for offline fixtures.
A real shared budget is checked before the callback and before each model call.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .execution_budget import ExecutionBudget
from .model_contracts import digest
from .providers import ProviderError, completion_request_body

ARMS = ("without_history", "with_history")
DEPENDENCIES = {"engine", "source_policy", "screening", "frozen_history",
                "control_pair", "control_lock", "control_without_history", "control_with_history", "pricing", "evaluation_protocol"}
MAX_BYTES = 64_000_000


class ModelCostBenchmarkError(ValueError):
    pass


def _require(value, message):
    if not value:
        raise ModelCostBenchmarkError(message)


def _safe(value):
    _require(isinstance(value, (str, os.PathLike)), "Use an explicit local path.")
    path = Path(value).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)),
             "Benchmark paths cannot use symbolic links.")
    return path


def _bytes(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ModelCostBenchmarkError("Benchmark data must be finite JSON.") from None


def _object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "Duplicate JSON fields are not allowed.")
        result[key] = value
    return result


def _read(path):
    path = _safe(path)
    _require(path.is_file() and path.stat().st_size <= MAX_BYTES,
             "A benchmark file is missing or too large.")
    raw = path.read_bytes()
    _require(len(raw) <= MAX_BYTES, "A benchmark file grew beyond capacity.")
    try:
        value = json.loads(raw, object_pairs_hook=_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError):
        raise ModelCostBenchmarkError("Invalid benchmark JSON.") from None
    _require(type(value) is dict, "A benchmark file must contain an object.")
    return value, hashlib.sha256(raw).hexdigest()


def _seal(value):
    return {**value, "sha256": digest(value)}


def _verify(value):
    _require(type(value) is dict and value.get("sha256") ==
             digest({k: v for k, v in value.items() if k != "sha256"}),
             "Benchmark record integrity check failed.")


def _write(path, value):
    path = _safe(path)
    data = _bytes(value)
    _require(len(data) <= MAX_BYTES, "Benchmark record is too large.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _safe(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".model-benchmark-")
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            old, _ = _read(path)
            _require(_bytes(old) == data, "An immutable benchmark record already differs.")
    finally:
        Path(temporary).unlink(missing_ok=True)


def _validate_control_inputs(value):
    """Derive benchmark inputs from a verified original pair and frozen notebook.

    This opens the pair, lock and predictions only. It does not load the private
    evaluator reference or imply that the benchmark is an unexposed case.
    """
    from .paired_evaluation import PairedEvaluationStore
    from .study_service import history_context
    deps = value["dependencies"]
    paths = {name: _safe(deps[name]["path"]) for name in
             ("control_pair", "control_lock", "control_without_history", "control_with_history")}
    directory = paths["control_pair"].parent
    expected_names = {"control_pair": "pair.json", "control_lock": "lock.json",
                      "control_without_history": "without_history.json",
                      "control_with_history": "with_history.json"}
    _require(all(path.parent == directory and path.name == expected_names[name]
                 for name, path in paths.items()), "Use the original paired-store files together.")
    try:
        pair, lock, predictions = PairedEvaluationStore(directory.parent)._locked(directory.name)
    except (ValueError, OSError, KeyError, TypeError):
        raise ModelCostBenchmarkError("The original prediction pair is not valid and locked.") from None
    contract = pair["contract"]
    inputs = value["inputs"]
    _require(contract["case_id"] == value["case_id"] and contract["task_type"] == "diagnosis"
             and contract["observations_sha256"] == digest(inputs["narrative"])
             and contract["shared_model_sha256"] == digest(value["original_configuration"]["models"]),
             "Original case, narrative or model configuration does not match.")
    version, _ = _read(deps["frozen_history"]["path"])
    _require(type(version.get("version_id")) is str and version["version_id"] ==
             digest({k: v for k, v in version.items() if k != "version_id"})
             and version.get("status") == "completed"
             and type(version.get("processed_report_ids")) is list
             and len(version["processed_report_ids"]) == value["history_report_count"]
             and len(set(version["processed_report_ids"])) == value["history_report_count"]
             and version["version_id"] == contract["history_knowledge_sha256"],
             "Frozen history does not match the original pair and completed prefix.")
    try:
        selected, selection = history_context(version, inputs["narrative"])
    except (ValueError, TypeError, KeyError):
        raise ModelCostBenchmarkError("Frozen history cannot reproduce the original selection.") from None
    _require(_bytes(inputs["historical_knowledge"]) == _bytes(selected),
             "Historical input differs from deterministic original selection.")
    for arm in ARMS:
        pred = predictions[arm]["prediction"]
        raw = pred.get("raw_output")
        _require(pred.get("status") == "completed" and type(raw) is dict
                 and raw.get("status") == "completed" and raw.get("condition") == arm
                 and raw.get("narrative") == inputs["narrative"]
                 and _bytes(raw.get("task")) == _bytes(inputs["task"])
                 and _bytes(raw.get("shared_refs")) == _bytes(inputs["shared_references"]),
                 "The original completed controls do not match the prepared inputs.")
        if arm == "with_history":
            old = raw.get("historical_learning")
            _require(type(old) is dict and all(_bytes(old.get(k)) == _bytes(v) for k, v in selected.items())
                     and _bytes(raw.get("historical_context_selection")) == _bytes(selection),
                     "The frozen notebook selection differs from the original history control.")
        else:
            _require("historical_learning" not in raw and not raw.get("historical_reports")
                     and pred["provenance"].get("knowledge_sha256") is None,
                     "The original control contains historical learning.")


def validate_manifest(path):
    """Recheck identities and source bytes; no source is a model input by default."""
    value, file_hash = _read(path)
    _verify(value)
    fields = {"schema_version", "kind", "case_id", "exposed_development_case",
              "history_report_count", "dependencies", "original_configuration",
              "candidate_configuration", "evaluator_configuration", "inputs",
              "budget_path", "max_calls_per_arm", "sha256"}
    _require(set(value) == fields and type(value["schema_version"]) is int and value["schema_version"] == 1
             and value["kind"] == "saved_control_model_development_screen"
             and value["exposed_development_case"] is True,
             "Use an explicit exposed-case development manifest.")
    _require(type(value["case_id"]) is str and 0 < len(value["case_id"]) <= 160
             and type(value["history_report_count"]) is int
             and value["history_report_count"] == 100,
             "The case and exact frozen 100-report history must be declared.")
    deps = value["dependencies"]
    _require(type(deps) is dict and set(deps) == DEPENDENCIES,
             "Bind the engine, screening, history, pricing, rubric, policy and both saved controls.")
    for item in deps.values():
        _require(type(item) is dict and set(item) == {"path", "sha256", "bytes"},
                 "Invalid source binding.")
        source = _safe(item["path"])
        _require(type(item["bytes"]) is int and 0 <= item["bytes"] <= MAX_BYTES
                 and source.is_file() and source.stat().st_size == item["bytes"],
                 "A bound source has changed or is unavailable.")
        _require(hashlib.sha256(source.read_bytes()).hexdigest() == item["sha256"],
                 "A bound source fingerprint changed.")
    original, candidate, evaluator = (value[k] for k in
        ("original_configuration", "candidate_configuration", "evaluator_configuration"))
    for config in (original, candidate, evaluator):
        _require(type(config) is dict and type(config.get("models")) is dict
                 and set(config["models"]) == {"astra", "fable", "jev"},
                 "An exact three-actor configuration is required.")
        for model in config["models"].values():
            _require(type(model) is dict and type(model.get("model_id")) is str
                     and bool(model["model_id"].strip()) and type(model.get("provider")) is str,
                     "Invalid model identity.")
    expected = deepcopy(original)
    expected["models"]["astra"]["model_id"] = candidate["models"]["astra"]["model_id"]
    _require(_bytes(expected) == _bytes(candidate)
             and candidate["models"]["astra"]["model_id"] != original["models"]["astra"]["model_id"]
             and _bytes(evaluator) == _bytes(original),
             "Only the answer-generation model may change; keep evaluator and other settings fixed.")
    inputs = value["inputs"]
    _require(type(inputs) is dict and set(inputs) == {"narrative", "task", "shared_references", "historical_knowledge"}
             and type(inputs["narrative"]) is str and bool(inputs["narrative"].strip())
             and type(inputs["task"]) is dict and inputs["task"].get("task_type") == "diagnosis"
             and type(inputs["shared_references"]) is list
             and type(inputs["historical_knowledge"]) is dict,
             "Bind exact diagnosis inputs and frozen historical context.")
    _require(type(value["max_calls_per_arm"]) is int and 1 <= value["max_calls_per_arm"] <= 100,
             "Use a bounded per-arm call limit.")
    _safe(value["budget_path"])
    _validate_control_inputs(value)
    return deepcopy(value), file_hash


def _budget_gate(path):
    status = ExecutionBudget(path).status()
    accounting = status.get("accounting", {})
    try:
        remaining = Decimal(accounting.get("remaining_usd", "0"))
    except (InvalidOperation, TypeError):
        remaining = Decimal(0)
    _require(remaining.is_finite() and remaining > 0
             and not accounting.get("over_cap", True)
             and status["reserved_calls"] < status["max_calls"],
             "The shared budget blocks paid execution; no new provider request is authorized.")
    return status


def _jev_body(configuration, task):
    return {"model": configuration["models"]["jev"]["model_id"], "state": deepcopy(task),
            "questions": {c["id"]: {"type": "noul", "instructions":
                "Given the supplied current narrative and available context, estimate the probability that this specific proposition is true: " + c["statement"],
                "criteria": {"true": c["statement"], "false": "The stated proposition is false."}}
                for c in task["candidates"]}}


def _failed_provider_packet(error, expected):
    """Retain only the provider's already-masked, bound failure evidence.

    Never serialize exception messages or arbitrary exception attributes. A
    response without the exact prepared request cannot be attributed to this
    call. Unsupported/oversized fields are omitted, not trusted as receipts.
    """
    if type(error) is not ProviderError or type(error.request) is not dict:
        return None
    try:
        if _bytes(error.request) != _bytes(expected) or type(error.response) is not dict:
            return None
        source, response = error.response, {}
        model = source.get("model")
        if model is None or (type(model) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", model)):
            response["model"] = model
        text = source.get("text")
        if type(text) is str and len(text.encode("utf-8")) <= 400_000:
            response["text"] = text
        for field in ("scripted",):
            if type(source.get(field)) is bool:
                response[field] = source[field]
        for field in ("latency_ms", "http_status"):
            value = source.get(field)
            if type(value) in (int, float) and 0 <= value <= 1_000_000_000:
                response[field] = value
        for field in ("service_tier", "inference_geo", "speed"):
            value = source.get(field)
            if type(value) is str and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", value):
                response[field] = value
        # Token accounting is numeric only; reject arbitrary strings/objects.
        def tokens(value, depth=0):
            if type(value) is int and 0 <= value <= 1_000_000_000:
                return value
            if type(value) is dict and depth < 3 and len(value) <= 40:
                if all(type(k) is str and re.fullmatch(r"[a-z_]{1,60}", k) for k in value):
                    return {k: tokens(v, depth + 1) for k, v in value.items()}
            raise ValueError("Unsupported token metadata")
        if "usage" in source:
            try:
                response["usage"] = tokens(source["usage"])
            except ValueError:
                pass
        receipt = source.get("budget_receipt")
        if type(receipt) is dict:
            safe_receipt = {}
            for section in ("reservation", "reconciliation"):
                item = receipt.get(section)
                if type(item) is not dict:
                    continue
                cleaned = {}
                for field in ("reservation_id", "settlement_sha256"):
                    value = item.get(field)
                    if type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value):
                        cleaned[field] = value
                if type(item.get("reservation_index")) is int and item["reservation_index"] >= 0:
                    cleaned["reservation_index"] = item["reservation_index"]
                if item.get("status") in ("held", "settled", "unconfirmed"):
                    cleaned["status"] = item["status"]
                for field in ("usd", "charged_estimate_usd"):
                    value = item.get(field)
                    if type(value) is str and re.fullmatch(r"[0-9]{1,12}(\.[0-9]{1,18})?", value):
                        cleaned[field] = value
                if cleaned:
                    safe_receipt[section] = cleaned
            if safe_receipt:
                response["budget_receipt"] = safe_receipt
        return {"request": deepcopy(expected), "response": response}
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return None


class GuardedBenchmarkProvider:
    """Preserve each returned packet before checking model and request identity."""
    def __init__(self, delegate, configuration, guard, recorder, max_calls, admit):
        self.delegate = delegate
        self.configuration = deepcopy(configuration)
        self._expected = deepcopy(configuration)
        self.guard, self.recorder, self.max_calls = guard, recorder, max_calls
        self.admit = admit
        self.calls = 0
        _require(callable(guard) and callable(recorder) and callable(admit), "Call, budget and receipt guards are required.")

    def _check(self):
        self.guard()
        _require(_bytes(self.configuration) == _bytes(self._expected)
                 and _bytes(self.delegate.configuration) == _bytes(self._expected),
                 "Benchmark provider configuration changed.")

    def request_body(self, actor, task):
        self._check()
        return completion_request_body(self._expected, actor, task)

    def preflight(self):
        self._check()
        return self.delegate.preflight()

    def _call(self, actor, stage, task, score=False):
        self._check()
        self.admit()
        _require(self.calls < self.max_calls, "The benchmark call limit was reached.")
        private = deepcopy(task)
        task_hash = digest(task)
        body = _jev_body(self._expected, private) if score else completion_request_body(self._expected, actor, private)
        self.calls += 1
        try:
            packet = self.delegate.score(private) if score else self.delegate.complete(actor, stage, private)
        except Exception as error:
            failure = {"status": "call_failed", "actor": actor,
                "stage": stage, "expected_request_sha256": digest(body),
                "error_type": type(error).__name__}
            packet = _failed_provider_packet(error, body)
            if packet is not None:
                failure["packet"] = packet
                failure["packet_status"] = "bound_provider_failure_not_accepted"
            self.recorder(self.calls, failure)
            raise
        self.recorder(self.calls, {"status": "returned_unverified", "actor": actor,
            "stage": stage, "expected_request_sha256": digest(body), "packet": deepcopy(packet)})
        self._check()
        _require(digest(private) == task_hash and digest(task) == task_hash, "The provider mutated the prepared task.")
        _require(type(packet) is dict and type(packet.get("response")) is dict
                 and _bytes(packet.get("request")) == _bytes(body)
                 and packet["response"].get("model") == self._expected["models"][actor]["model_id"],
                 "Returned model or exact provider request differs from the benchmark.")
        return packet

    def complete(self, actor, stage, task):
        _require(actor in {"astra", "fable"}, "Unknown generative actor.")
        return self._call(actor, stage, task)

    def score(self, task):
        return self._call("jev", "score", task, True)


class ModelCostBenchmarkRunner:
    """One attempt per arm, no implicit retry, no evaluation or adoption side effect."""
    def __init__(self, root, *, budget_path):
        self.root = _safe(root)
        self.budget_path = _safe(budget_path)
        _require("runtime" in self.root.parts, "Keep benchmark outputs in private runtime storage.")

    @contextmanager
    def _lock(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = _safe(self.root / "execution.lock")
        with path.open("a+") as stream:
            os.chmod(path, 0o600)
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ModelCostBenchmarkError("Another benchmark attempt is active.") from None
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def run_arm(self, manifest_path, arm, execute, *, runtime_guard=None):
        """execute receives exact inputs, configuration and a mandatory guarded-provider factory.

        There is deliberately no default live adapter. A caller must route engine
        and research-planner calls through the factory, and preserve budget receipts.
        """
        _require(arm in ARMS and callable(execute), "Select one declared arm and explicit adapter.")
        _require(runtime_guard is None or callable(runtime_guard), "Runtime guard must be callable.")
        with self._lock():
            manifest, file_hash = validate_manifest(manifest_path)
            _require(_safe(manifest["budget_path"]) == self.budget_path,
                     "The manifest cannot substitute another authorized budget.")
            binding = _seal({"manifest_path": str(_safe(manifest_path)),
                             "manifest_file_sha256": file_hash, "manifest_sha256": manifest["sha256"]})
            _write(self.root / "manifest-binding.json", binding)
            directory = self.root / arm
            _require(not (directory / "attempt.json").exists(), "This arm already has an attempt; no automatic retry.")
            _budget_gate(manifest["budget_path"])
            attempt = _seal({"kind": "model_development_attempt", "arm": arm,
                "manifest_sha256": manifest["sha256"], "created_at": datetime.now(timezone.utc).isoformat(),
                "comparison_kind": "saved_control_not_fresh_randomized", "production_admission": False})
            _write(directory / "attempt.json", attempt)
            providers = []

            def guard():
                latest, latest_hash = validate_manifest(manifest_path)
                _require(latest_hash == file_hash and _bytes(latest) == _bytes(manifest), "Prepared benchmark changed.")
                if runtime_guard is not None:
                    runtime_guard()

            def factory(delegate):
                _require(not providers, "Use one shared guarded provider for engine and research calls.")
                _require(getattr(getattr(delegate, "budget", None), "path", None) is not None
                         and _safe(delegate.budget.path) == _safe(manifest["budget_path"]),
                         "The provider must use the same real shared budget.")
                def record(number, value):
                    _write(directory / "calls" / f"{number:04d}.json", _seal(value))
                provider = GuardedBenchmarkProvider(delegate, manifest["candidate_configuration"],
                    guard, record, manifest["max_calls_per_arm"],
                    lambda: _budget_gate(manifest["budget_path"]))
                providers.append(provider)
                return provider

            inputs = deepcopy(manifest["inputs"])
            if arm == "without_history":
                inputs.pop("historical_knowledge")
            try:
                raw = execute(deepcopy(inputs), arm, deepcopy(manifest["candidate_configuration"]), factory)
                # Keep a returned result even if its postconditions fail.
                result_record = _seal({"attempt_sha256": attempt["sha256"], "raw_result": deepcopy(raw)})
                _write(directory / "result.json", result_record)
                guard()
                _require(len(providers) == 1 and providers[0].calls > 0, "Execution did not use the guarded provider.")
                _require(type(raw) is dict and raw.get("status") == "completed"
                         and raw.get("condition") == arm, "The candidate arm did not complete correctly.")
                _write(directory / "acceptance.json", _seal({"attempt_sha256": attempt["sha256"],
                    "status": "transport_checks_passed", "calls": providers[0].calls,
                    "result_sha256": result_record["sha256"],
                    "quality_status": "not_reviewed", "production_admission": False}))
            except Exception as error:
                partial = getattr(error, "partial", None)
                partial_status = "not_supplied"
                if type(partial) is dict:
                    try:
                        _write(directory / "partial-result.json", _seal({
                            "attempt_sha256": attempt["sha256"], "raw_result": deepcopy(partial)}))
                        partial_status = "saved"
                    except (ValueError, TypeError, RecursionError):
                        partial_status = "invalid_partial_not_saved"
                _write(directory / "failure.json", _seal({"attempt_sha256": attempt["sha256"],
                    "status": "stopped", "error_type": type(error).__name__,
                    "partial_result_status": partial_status, "automatic_retry": False}))
                raise
            return {"arm": arm, "status": "transport_checks_passed", "quality_status": "not_reviewed",
                    "production_admission": False, "calls": providers[0].calls}
