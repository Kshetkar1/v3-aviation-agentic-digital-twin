"""Explicit development-only engine adapter; no automatic provider execution.

Preparation and inspection are local. ``run_screen`` is the sole live entry
point and checks the existing shared budget before constructing a provider.
The local app must be stopped; its source policies and model settings are never
changed. This adapter does not evaluate results or approve a model.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket

from .model_contracts import digest, task_contract
from .model_cost_benchmark import (ARMS, ModelCostBenchmarkError, ModelCostBenchmarkRunner,
                                  _budget_gate, _read, _safe, _seal, _verify, _write,
                                  validate_manifest)


def _require(ok, message):
    if not ok:
        raise ModelCostBenchmarkError(message)


def _entry(path):
    path = _safe(path)
    _require(path.is_file(), "A required runtime dependency is absent.")
    raw = path.read_bytes()
    return {"path": str(path), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _runtime_files(runtime, sources):
    """Pin cheap admission/config files; full ancestry is checked at arm boundaries."""
    runtime = _safe(runtime)
    paths = [runtime.parent / "config/models.json", runtime / "settings.json", runtime / "pricing.json",
             runtime / "research_access/active.json"]
    if sources.get("record_sha256"):
        paths.append(runtime / "research_access/configurations" / (sources["record_sha256"] + ".json"))
    else:
        paths.extend([runtime / "research_access/policy.json", runtime / "research_access/screening.json"])
    return [_entry(p) if p.exists() else {"path": str(_safe(p)), "bytes": None, "sha256": None}
            for p in paths]


def _check_runtime_files(entries):
    for item in entries:
        path = _safe(item["path"])
        if item["sha256"] is None:
            _require(not path.exists(), "A previously absent runtime configuration appeared.")
        else:
            _require(_entry(path) == item, "A runtime configuration changed during execution.")


def configuration_from_runtime(runtime):
    """Reproduce public model selection without opening credentials."""
    runtime = _safe(runtime)
    config, _ = _read(runtime.parent / "config/models.json")
    _require(type(config.get("models")) is dict and set(config["models"]) == {"astra", "fable", "jev"},
             "Use the original three-actor model configuration.")
    settings = runtime / "settings.json"
    selected = {}
    if settings.exists():
        value, _ = _read(settings)
        _require(set(value) == {"models"} and type(value["models"]) is dict
                 and set(value["models"]) <= {"astra", "fable"}, "Invalid saved model choices.")
        selected = value["models"]
    for actor, item in config["models"].items():
        choice = selected.get(actor, item["model_id"])
        name = item.get("environment_override")
        expected_override = {"astra": "V3_ASTRA_MODEL", "fable": "V3_FABLE_MODEL", "jev": None}[actor]
        _require(name == expected_override, "Only the original public model-override names may be read.")
        if name and os.environ.get(name, "").strip():
            choice = os.environ[name].strip()
        _require(type(choice) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", choice)
                 and "://" not in choice, "Invalid public model identifier.")
        item["model_id"] = choice
    return config


def engine_task_input(saved):
    """Validate the saved normalized envelope, then recover exact caller fields.

    ``engine.run`` itself adds schema/hash metadata. Passing its saved seven-
    field output back as its five-field input is invalid. This round trip uses
    the same validator as the engine and permits no unknown fields or changes.
    """
    fields = {"task_type", "question", "observation_cutoff", "forecast_event", "forecast_horizon"}
    _require(type(saved) is dict and set(saved) == fields | {"schema_version", "sha256"},
             "The saved task must be the exact normalized task envelope.")
    _require(type(saved["schema_version"]) is int and saved["schema_version"] == 1,
             "The saved task must use the exact supported schema version.")
    caller = {key: deepcopy(saved[key]) for key in fields}
    _require(task_contract(caller) == saved,
             "The saved task schema or fingerprint differs from its complete caller contract.")
    return caller


def runtime_evidence(runtime, plan_id, pair_id):
    """Full original lineage + current source admission, without reference access."""
    from .learning_reuse import LearningReuseStore
    from .paired_evaluation import PairedEvaluationStore
    from .source_gateway import FrozenSourceGateway
    from .studies import StudyStore
    from .study_learning import StudyLearningStore
    from .study_service import StudyService
    from .study_admin import load_source_configuration
    from .costs import load_pricing

    runtime = _safe(runtime)
    _require(type(plan_id) is str and re.fullmatch(r"[a-f0-9]{64}", plan_id)
             and type(pair_id) is str and re.fullmatch(r"[a-f0-9]{32}", pair_id),
             "Select explicit original plan and paired result identities.")
    studies = StudyStore(runtime / "studies", runtime / "real_research")
    learning = StudyLearningStore(study_store=studies, root=runtime / "study_learning")
    service = StudyService(runtime / "study_execution", studies=studies, learning=learning)
    binding = service._binding(plan_id)
    plan = service.runner.get_plan(plan_id)["plan"]
    _require(not plan["learning_reports"], "The comparison must not execute new learning.")
    lineage_id = plan["shared_settings"].get("learning_lineage_id")
    _require(type(lineage_id) is str, "An explicit frozen history link is required.")
    study = studies.get(binding["study_id"])
    reuse = LearningReuseStore(runtime / "learning_reuse").resolve(lineage_id, study, learning)
    lineage, version = reuse["binding"], reuse["knowledge"]
    _require(lineage == binding.get("learning_lineage")
             and lineage["mode"] == "frozen_snapshot"
             and lineage["starting_completed_reports"] == 100
             and len(version["processed_report_ids"]) == 100
             and version["version_id"] == lineage["starting_version_id"],
             "Only the original verified 100-report frozen history is supported.")
    pairs = PairedEvaluationStore(runtime / "study_execution/runner/pairs")
    pair, lock, predictions = pairs._locked(pair_id)
    progress = service.runner.status(plan_id)
    _require(pair_id in progress["pair_ids"] and pairs.get(pair_id)["evaluated"],
             "Use a previously completed and evaluated control from the original execution.")
    contract = pair["contract"]
    _require(contract["study_id"] == study["study_id"]
             and contract["history_knowledge_sha256"] == version["version_id"],
             "The saved controls do not belong to the selected history and study.")
    task = next((t for t in plan["tasks"] if t["task_id"] == contract["case_id"]), None)
    _require(task is not None and "input_disposition" not in task,
             "The original plan does not contain this runnable task.")
    _require(plan["tasks"].index(task) < progress["task_index"],
             "The control task has not completed the original execution.")
    review = service.observation_review(study, task["task_id"])
    _require(review["approved"] is True
             and review["review_sha256"] == binding["approved_reviews"][task["task_id"]]
             and review["observation_text"] == task["narrative"]
             and contract["observations_sha256"] == digest(task["narrative"]),
             "The original source-reviewed observations changed.")
    config = configuration_from_runtime(runtime)
    _require(digest(config["models"]) == contract["shared_model_sha256"],
             "The current original model configuration differs from the saved controls.")
    sources = load_source_configuration(runtime)
    gateway = FrozenSourceGateway(sources["policy"], sources["screening"],
        root=runtime / "research_access/receipts", allow_network=False,
        corpus_root=runtime / "source_screening/full_corpus")
    settings = plan["shared_settings"]
    _require(gateway.policy_sha256 == settings["source_policy_sha256"] == contract["source_policy_sha256"]
             and gateway.index_sha256 == settings["screening_sha256"],
             "Source policy or screening differs from the original approved setup.")
    _require(sources["screening"]["coverage_status"] == "reviewed",
             "Preserve the original reviewed source coverage.")
    _require(settings.get("prompt_profile") is None and not settings.get("task_model_bindings")
             and settings.get("model_contract") is None,
             "This first model screen preserves the original qualitative-only protocol.")
    info = {"schema_version": 1, "original_plan_id": plan_id, "original_pair_id": pair_id,
        "study_id": study["study_id"], "study_config_sha256": study["config_sha256"],
        "lineage_id": lineage_id, "lineage_sha256": lineage["sha256"],
        "knowledge_version": version["version_id"], "source_plan_sha256": reuse["plan"]["plan_sha256"],
        "observation_review_sha256": review["review_sha256"],
        "source_configuration_sha256": sources.get("record_sha256"),
        "source_policy_sha256": gateway.policy_sha256, "screening_sha256": gateway.index_sha256,
        "original_configuration_sha256": digest(config), "task_id": task["task_id"],
        "original_pricing_sha256": digest(load_pricing(runtime / "pricing.json")),
        "source_admission_scope_unchanged": True, "reference_accessed": False,
        "learning_model_identity": deepcopy(reuse["plan"]["model_identity"])}
    return {"admission": _seal(info), "configuration": config, "version": version,
            "pair": pair, "predictions": predictions, "plan": plan, "sources": sources,
            "version_path": runtime / "study_learning" / lineage["source_plan_id"] / "versions" / (version["version_id"] + ".json"),
            "pair_directory": pairs.root / pair_id}


def _experiment_pricing(runtime, candidate):
    from .costs import load_pricing
    catalog = deepcopy(load_pricing(_safe(runtime) / "pricing.json"))
    rates = {"gpt-6.2-sol": {"input": "2", "output": "10", "cached_input": "0.1",
                             "cache_write_30m": "2.5", "cache_write_12h": "5"},
             "gpt-6.1-terra": {"input": "1", "output": "5", "cached_input": "0.05",
                               "cache_write_30m": "1.25", "cache_write_12h": "2.5"}}
    _require(candidate in rates, "This reviewed screen supports only Sol and Terra as candidates.")
    row = {"provider": "openai", "model_id": candidate, "currency": "USD",
        "billing_tier": "standard", "source_kind": "official",
        "source": "https://developers.openai.com/api/docs/pricing/", "checked_at": "2026-11-29",
        "max_input_tokens": 200000,
        "rates": rates[candidate]}
    existing = [r for r in catalog["rates"] if r.get("model_id") == candidate]
    _require(not existing or existing == [row], "Existing candidate pricing differs; review it explicitly.")
    if not existing:
        catalog["rates"].append(row)
    return catalog


def prepare_screen(runtime, plan_id, pair_id, output, *, candidate="gpt-6.2-sol", max_calls_per_arm=40):
    """Write a local proposal only; never configure the app, budget or sources."""
    from .study_service import history_context
    runtime, output = _safe(runtime), _safe(output)
    _require("runtime" in output.parts, "Keep private proposals under runtime.")
    _require(candidate in {"gpt-6.2-sol", "gpt-6.1-terra"}, "Unknown reviewed candidate.")
    output = output / candidate
    info = runtime_evidence(runtime, plan_id, pair_id)
    original = info["configuration"]
    changed = deepcopy(original); changed["models"]["astra"]["model_id"] = candidate
    pricing = _experiment_pricing(runtime, candidate)
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, obj in (("policy", info["sources"]["policy"]), ("screening", info["sources"]["screening"]),
                      ("pricing", pricing), ("evaluation_protocol", info["plan"]["shared_settings"]["evaluation_protocol"])):
        _write(output / (name + ".json"), obj)
    raw = info["predictions"]["without_history"]["prediction"]["raw_output"]
    engine_task_input(raw["task"])
    history, _ = history_context(info["version"], raw["narrative"])
    pair_dir = info["pair_directory"]
    paths = {"engine": runtime.parent / "v3/engine.py", "source_policy": output / "policy.json",
        "screening": output / "screening.json", "pricing": output / "pricing.json",
        "evaluation_protocol": output / "evaluation_protocol.json", "frozen_history": info["version_path"],
        "control_pair": pair_dir / "pair.json", "control_lock": pair_dir / "lock.json",
        "control_without_history": pair_dir / "without_history.json", "control_with_history": pair_dir / "with_history.json"}
    manifest = _seal({"schema_version": 1, "kind": "saved_control_model_development_screen",
        "case_id": info["pair"]["contract"]["case_id"], "exposed_development_case": True,
        "history_report_count": 100, "dependencies": {k: _entry(v) for k, v in paths.items()},
        "original_configuration": original, "candidate_configuration": changed,
        "evaluator_configuration": deepcopy(original), "inputs": {"narrative": raw["narrative"],
            "task": deepcopy(raw["task"]), "shared_references": deepcopy(raw["shared_refs"]),
            "historical_knowledge": history}, "budget_path": str(runtime / "execution_budget.json"),
        "max_calls_per_arm": max_calls_per_arm})
    _write(output / "manifest.json", manifest)
    validate_manifest(output / "manifest.json")
    adapter = _seal({"schema_version": 1, "kind": "explicit_engine_model_screen_adapter",
        "runtime_root": str(runtime), "manifest_path": str(output / "manifest.json"),
        "manifest_sha256": manifest["sha256"], "original_admission": info["admission"],
        "runtime_files": _runtime_files(runtime, info["sources"]),
        "application_port": 8763, "live_run_approved": False,
        "scope": "Standalone exposed-case screen; no model admission or study-completion claim."})
    _write(output / "adapter-manifest.json", adapter)
    return {"status": "prepared_not_started", "adapter_manifest": str(output / "adapter-manifest.json"),
            "manifest_sha256": manifest["sha256"], "provider_calls": 0, "budget_changed": False}


def preflight_screen(path, *, runtime_root):
    adapter, _ = _read(path); _verify(adapter)
    fields = {"schema_version", "kind", "runtime_root", "manifest_path", "manifest_sha256",
              "original_admission", "runtime_files", "application_port", "live_run_approved", "scope", "sha256"}
    _require(set(adapter) == fields and adapter.get("kind") == "explicit_engine_model_screen_adapter"
             and adapter.get("schema_version") == 1 and adapter.get("live_run_approved") is False
             and adapter.get("application_port") == 8763, "Invalid development adapter declaration.")
    _require(_safe(adapter["runtime_root"]) == _safe(runtime_root),
             "A manifest cannot choose another runtime or budget.")
    manifest, _ = validate_manifest(adapter["manifest_path"])
    _require(manifest["sha256"] == adapter["manifest_sha256"], "The prepared manifest changed.")
    engine_task_input(manifest["inputs"]["task"])
    old = adapter["original_admission"]
    current = runtime_evidence(adapter["runtime_root"], old["original_plan_id"], old["original_pair_id"])
    _require(current["admission"] == old, "Original source/lineage admission changed.")
    _require(adapter["runtime_files"] == _runtime_files(runtime_root, current["sources"]),
             "The prepared runtime configuration files changed.")
    for name in ("policy", "screening"):
        copied, _ = _read(manifest["dependencies"]["source_policy" if name == "policy" else name]["path"])
        _require(copied == current["sources"][name], "Prepared source configuration differs.")
    _require(_safe(manifest["budget_path"]) == _safe(Path(adapter["runtime_root"]) / "execution_budget.json"),
             "Use only the original shared budget.")
    pricing, _ = _read(manifest["dependencies"]["pricing"]["path"])
    _require(pricing == _experiment_pricing(adapter["runtime_root"],
                manifest["candidate_configuration"]["models"]["astra"]["model_id"]),
             "Experiment pricing differs from the reviewed original and candidate rates.")
    return adapter, manifest


class TrialAllowance:
    """One root-approved allowance shared by both candidate manifests.

    Old hold releases cannot add capacity: only reservation indices at or after
    the fixed trial boundary contribute to this incremental accounting.
    """
    def __init__(self, path, *, runtime, manifest_sha256, original_pair_id, candidate):
        self.path = _safe(path)
        self.record, self.file_sha256 = _read(self.path)
        _verify(self.record)
        record = self.record
        required = {"schema_version", "kind", "approved", "budget_path", "original_pair_id",
                    "candidate_manifests", "baseline_reservation_count", "max_new_calls",
                    "incremental_cap_usd", "sha256"}
        _require(set(record) == required and record["schema_version"] == 1
                 and record["kind"] == "shared_model_screen_trial" and record["approved"] is True,
                 "An explicit approved shared trial record is required.")
        _require(_safe(record["budget_path"]) == _safe(runtime) / "execution_budget.json"
                 and record["original_pair_id"] == original_pair_id,
                 "The shared trial must bind the original budget and exposed pair.")
        _require(type(record["candidate_manifests"]) is dict
                 and set(record["candidate_manifests"]) == {"gpt-6.2-sol", "gpt-6.1-terra"}
                 and all(type(v) is str and re.fullmatch(r"[a-f0-9]{64}", v)
                         for v in record["candidate_manifests"].values())
                 and record["candidate_manifests"].get(candidate) == manifest_sha256,
                 "The shared trial must bind both exact candidate manifests.")
        _require(type(record["baseline_reservation_count"]) is int and record["baseline_reservation_count"] >= 0
                 and record["max_new_calls"] == 80 and record["incremental_cap_usd"] == "3",
                 "The shared trial must retain its $3 and 80-call total limits.")

    def check(self, budget, *, next_body=None, pricing=None):
        _require(_read(self.path)[1] == self.file_sha256, "Shared trial authorization changed.")
        from .execution_budget import _LOCK, _price_amount, _request_binding
        # Read the ledger and its validated journal together. Reservation is
        # serialized by the outer standalone lock; the app must remain stopped.
        with _LOCK, budget._process_lock():
            ledger = budget._read()
            entries = budget._journal(ledger)
        start = self.record["baseline_reservation_count"]
        _require(len(ledger["reservations"]) >= start, "Shared trial history was truncated.")
        settled = {e["reservation_index"]: Decimal(e["charge_usd"]) for e in entries}
        total = sum((settled.get(i, Decimal(row["usd"]))
                     for i, row in enumerate(ledger["reservations"]) if i >= start), Decimal(0))
        count = len(ledger["reservations"]) - start
        if next_body is not None:
            binding = _request_binding(next_body)
            rows = [r for r in pricing.get("rates", []) if r.get("model_id") == binding["model"]]
            _require(len(rows) == 1, "A unique frozen trial price is required.")
            total += _price_amount(binding["input_byte_bound"], binding["output_token_bound"], rows[0])
            count += 1
        _require(total <= Decimal("3") and count <= 80,
                 "The next call exceeds the shared $3 or 80-call trial allowance.")
        return {"incremental_committed_usd": str(total), "new_calls": count}


class FrozenPricingBudget:
    """Same shared ledger with explicitly frozen experimental prices."""
    def __init__(self, budget, pricing, trial=None, *, acknowledged_holds=None):
        _require(acknowledged_holds is None or trial is not None,
                 "Held-charge acknowledgement requires an explicit bounded trial.")
        self._acknowledged_holds = deepcopy(acknowledged_holds)
        self._acknowledged_holds_sha256 = digest(self._acknowledged_holds)
        self.delegate, self.path, self._pricing = budget, budget.path, deepcopy(pricing)
        self._pricing_sha256 = digest(self._pricing)
        self.trial = trial

    def _catalog(self):
        _require(digest(self._pricing) == self._pricing_sha256, "Experiment pricing changed during execution.")
        return deepcopy(self._pricing)

    def status(self):
        return self.delegate.status()

    def reserve(self, body):
        catalog = self._catalog()
        if self.trial is not None:
            self.trial.check(self.delegate, next_body=body, pricing=catalog)
        if self._acknowledged_holds is not None:
            _require(digest(self._acknowledged_holds) == self._acknowledged_holds_sha256,
                     "Pinned held-charge acknowledgement changed during execution.")
            return self.delegate.reserve(body, pricing=catalog,
                                         acknowledged_holds=deepcopy(self._acknowledged_holds))
        return self.delegate.reserve(body, pricing=catalog)

    def settle(self, *args, **kwargs):
        _require("pricing" not in kwargs, "Frozen experiment prices cannot be overridden.")
        return self.delegate.settle(*args, pricing=self._catalog(), **kwargs)


def app_is_listening(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as stream:
        stream.settimeout(.25)
        return stream.connect_ex(("127.0.0.1", port)) == 0


@contextmanager
def exclusive_runtime(runtime, port):
    """This standalone adapter never stops the app or steals an active lock."""
    _require(not app_is_listening(port), "Stop the local app before this standalone development run.")
    path = _safe(Path(runtime) / "model-cost-screen.lock")
    with path.open("a+") as stream:
        os.chmod(path, 0o600)
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ModelCostBenchmarkError("Another standalone model screen is active.") from None
        try:
            _require(not app_is_listening(port), "The local app started during admission.")
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def run_screen(path, arm, *, runtime_root, trial_path=None):
    """Explicit live entry: existing over-cap budget blocks before any provider."""
    from .execution_budget import ExecutionBudget
    _require(arm in ARMS, "Select one history condition.")
    adapter, _ = _read(path); _verify(adapter)
    runtime = _safe(runtime_root)
    _require(_safe(adapter["runtime_root"]) == runtime, "A manifest cannot choose another runtime or budget.")
    budget_path = runtime / "execution_budget.json"
    _budget_gate(budget_path)  # Deliberately before runtime/credential/provider construction.
    with exclusive_runtime(runtime, adapter["application_port"]):
        adapter, manifest = preflight_screen(path, runtime_root=runtime)
        _require(trial_path is not None, "An explicit shared trial authorization is required before execution.")
        trial = TrialAllowance(trial_path, runtime=runtime, manifest_sha256=manifest["sha256"],
            original_pair_id=adapter["original_admission"]["original_pair_id"],
            candidate=manifest["candidate_configuration"]["models"]["astra"]["model_id"])
        _, adapter_file_sha256 = _read(path)
        from . import engine
        from .providers import LiveProviders
        from .research_tools import from_runtime
        _require(_safe(engine.__file__) == _safe(manifest["dependencies"]["engine"]["path"]),
                 "Run the installed adapter alongside its bound original engine.")
        pricing, _ = _read(manifest["dependencies"]["pricing"]["path"])
        shared = FrozenPricingBudget(ExecutionBudget(budget_path), pricing, trial=trial)
        trial.check(shared.delegate)
        root = _safe(path).parent / "candidate-runs"
        runner = ModelCostBenchmarkRunner(root, budget_path=budget_path)

        def runtime_check():
            trial.check(shared.delegate)
            _require(not app_is_listening(adapter["application_port"]), "The app started during this exclusive run.")
            _require(_read(path)[1] == adapter_file_sha256, "Runtime admission changed during execution.")
            _check_runtime_files(adapter["runtime_files"])
            _require(digest(configuration_from_runtime(runtime)) == adapter["original_admission"]["original_configuration_sha256"],
                     "Original model selection changed during execution.")

        def execute(inputs, condition, config, factory):
            _budget_gate(budget_path)
            provider = LiveProviders(require_budget=False)
            provider.configuration = deepcopy(config)
            provider.budget = shared
            guarded = factory(provider)
            research = from_runtime(runtime, guarded)
            _require(hasattr(research, "gateway"), "No reviewed source gateway is configured.")
            _require(research.gateway.policy_sha256 == adapter["original_admission"]["source_policy_sha256"]
                     and research.gateway.index_sha256 == adapter["original_admission"]["screening_sha256"],
                     "Research source identities changed before prediction.")
            _write(root / condition / "runtime-admission.json", _seal({
                "adapter_manifest_sha256": adapter["sha256"], "source_admission": adapter["original_admission"],
                "trial_authorization_sha256": trial.record["sha256"],
                "predictor_configuration_sha256": digest(config), "created_at": datetime.now(timezone.utc).isoformat(),
                "condition": condition, "scope": "development screen only"}))
            raw = engine.run(inputs["narrative"], mode="live", condition=condition, providers=guarded,
                task=engine_task_input(inputs["task"]), shared_references=inputs["shared_references"],
                historical_knowledge=inputs.get("historical_knowledge"), research=research, cancel_check=runtime_check)
            try:
                runtime_check()
                _require(preflight_screen(path, runtime_root=runtime)[0] == adapter,
                         "Full admission changed before accepting the result.")
            except Exception as error:
                # The engine completed; keep its actual output if the final
                # ancestry/admission check fails. This is not an accepted run.
                error.partial = deepcopy(raw)
                raise
            return raw

        return runner.run_arm(adapter["manifest_path"], arm, execute, runtime_guard=runtime_check)
