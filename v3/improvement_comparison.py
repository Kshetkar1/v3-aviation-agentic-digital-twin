"""Explicit single-step exposed-case comparison. Importing makes no calls."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import math
from pathlib import Path
import time
import uuid
from tempfile import TemporaryDirectory

from .execution_budget import ExecutionBudget, _LOCK, _request_binding, _price_amount
from .model_contracts import digest
from .model_cost_adapter import FrozenPricingBudget, engine_task_input, exclusive_runtime
from .model_cost_benchmark import (_read, _write, _seal, _verify, _safe,
                                   GuardedBenchmarkProvider)
from .paired_evaluation import PairedEvaluationStore
from .providers import LiveProviders

VARIANTS = ("retrieval_only", "retrieval_and_causal_focus")
CONDITIONS = ("without_history", "with_history")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def pin(path):
    path = _safe(path)
    require(path.is_file(), "A comparison dependency is missing.")
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def sealed(path):
    value, _ = _read(path)
    _verify(value)
    return value


def check_pin(value):
    require(type(value) is dict and set(value) == {"path", "sha256"}
            and pin(value["path"]) == value, "A pinned comparison dependency changed.")


def required_code():
    base = Path(__file__).resolve().parent
    # Freeze the complete local implementation, including late-imported
    # validators; adding a new code file cannot silently change a running test.
    return sorted(base.glob("*.py")) + [base.parent / name for name in (
        "scripts/run_improvement_comparison.py", "server.py", "config/demo_network.json", "config/models.json")]


def load_design(path, runtime):
    """Verify frozen inputs without opening the evaluator reference."""
    runtime = _safe(runtime)
    m = sealed(path)
    require(m.get("kind") == "offline_improvement_comparison_design"
            and m.get("status") == "prepared_not_authorized", "A prepared comparison is required.")
    for entry in m["dependencies"] + m["constants"]["frozen_source_artifacts"]:
        check_pin(entry)
    constants = m["constants"]
    require(constants["new_web_search_allowed"] is False
            and constants["new_source_downloads_allowed"] is False, "No live source discovery is allowed.")
    inventory = constants["frozen_source_inventory"]
    _verify(inventory)
    inventory_pins = [entry for entry in m["dependencies"] if Path(entry["path"]).name == "source-inventory.json"]
    require(len(inventory_pins) == 1 and sealed(inventory_pins[0]["path"]) == inventory,
            "Inlined source inventory differs from its pinned file.")
    require(inventory["baseline_pair_id"] == m["baseline_pair_id"]
            and inventory["files"] == constants["frozen_source_artifacts"], "Source inventory differs.")
    store = PairedEvaluationStore(runtime / "study_execution/runner/pairs")
    dependency_paths = {str(_safe(entry["path"])) for entry in m["dependencies"]}
    require(all(str(store.root / m["baseline_pair_id"] / name) in dependency_paths
                for name in ("pair.json", "lock.json", "without_history.json", "with_history.json", "evaluation.json")),
            "All baseline pair records must be pinned.")
    pair, lock, predictions = store._locked(m["baseline_pair_id"])
    contract = pair["contract"]
    config = constants["candidate_configuration"]
    require(contract["case_id"] == constants["task"]["case_id"]
            and contract["observations_sha256"] == constants["task"]["observations_sha256"]
            and contract["shared_model_sha256"] == digest(config["models"]), "Baseline inputs or model configuration differ.")
    raws = {condition: predictions[condition]["prediction"]["raw_output"] for condition in CONDITIONS}
    for condition, raw in raws.items():
        require(raw["status"] == "completed" and raw["condition"] == condition
                and digest(raw["narrative"]) == contract["observations_sha256"]
                and raw["routing"]["decisions"] == constants["frozen_coordinator_decisions"][condition],
                "Baseline or saved routing differs.")
        engine_task_input(raw["task"])
    require(raws["with_history"]["narrative"] == raws["without_history"]["narrative"]
            and raws["with_history"]["task"] == raws["without_history"]["task"], "Baseline arms do not share inputs.")
    from .engine import _shared_reference_context
    selected = set(raws["without_history"]["routing"]["selected_roles"]) | set(raws["with_history"]["routing"]["selected_roles"])
    require(set(inventory["role_packets"]) == selected, "Source packets do not match saved specialist routing.")
    for role, packets in inventory["role_packets"].items():
        require(set(packets) == set(CONDITIONS) and packets[CONDITIONS[0]] == packets[CONDITIONS[1]],
                "The comparison conditions must use identical reference packets.")
        _shared_reference_context(packets[CONDITIONS[0]])
    provenance = inventory["source_provenance"]
    access = runtime / "research_access"
    if (access / "active.json").exists():
        active, _ = _read(access / "active.json")
        require(active.get("record_sha256") == digest({k:v for k,v in active.items() if k != "record_sha256"}),
                "Active source configuration changed.")
        config_path = access / "configurations" / (active["configuration_sha256"] + ".json")
        saved_sources, _ = _read(config_path)
        require(saved_sources.get("record_sha256") == active["configuration_sha256"] ==
                digest({k:v for k,v in saved_sources.items() if k != "record_sha256"}), "Source configuration changed.")
        source_policy, screening = saved_sources["policy"], saved_sources["screening"]
        source_pins = [pin(access / "active.json"), pin(config_path)]
    else:
        source_policy, _ = _read(access / "policy.json")
        screening, _ = _read(access / "screening.json")
        source_pins = [pin(access / "policy.json"), pin(access / "screening.json")]
    from .source_gateway import FrozenSourceGateway
    with TemporaryDirectory() as temporary:
        gateway = FrozenSourceGateway(source_policy, screening, root=Path(temporary).resolve(),
                                      allow_network=False, corpus_root=runtime / "source_screening/full_corpus")
        require(gateway.policy_sha256 == constants["source_policy_sha256"]
                and gateway.index_sha256 == constants["screening_sha256"], "Frozen source policy differs from the original.")
        child_policy = deepcopy(gateway.policy)
    child_policy.update(mode="development", discovery_hosts=[])
    require(digest(child_policy) == provenance["policy_sha256"]
            and provenance["screening_sha256"] == constants["screening_sha256"], "Child source admission policy differs.")
    source_paths = {str(_safe(entry["path"])) for entry in inventory["files"]}
    require(str(_safe(provenance["body_cache_path"])) in source_paths,
            "The admitted source body is not pinned.")
    body, _ = _read(provenance["body_cache_path"])
    require(body.get("body_encoding") == "utf8" and body.get("content_type") == "text/html"
            and hashlib.sha256(body["body"].encode()).hexdigest() == provenance["content_sha256"],
            "The frozen source bytes differ.")
    from .source_gateway import _VisibleText
    parser = _VisibleText(); parser.feed(body["body"]); visible = "\n".join(parser.parts)
    require(hashlib.sha256(visible.encode()).hexdigest() == provenance["visible_text_sha256"],
            "The frozen visible source differs.")
    for role, packets in inventory["role_packets"].items():
        for condition, refs in packets.items():
            require(not refs or role == provenance["role"], "An admitted source was assigned to another specialist.")
            for ref in refs:
                try:start,end = map(int, ref["id"].rsplit("-", 2)[1:])
                except (ValueError, KeyError):raise ValueError("Invalid frozen source offsets.") from None
                require(ref["id"] == provenance["source_id"] + f"-{start}-{end}"
                        and 0 <= start < end <= len(visible) and ref["text"] == visible[start:end]
                        and ref["url"] == provenance["source_url"], "Frozen reference does not match admitted source offsets.")
            if refs:
                receipt_path = provenance["condition_receipts"][condition]["receipt_path"]
                require(str(_safe(receipt_path)) in source_paths, "Source admission receipt is not pinned.")
                receipt, _ = _read(receipt_path)
                require(receipt.get("receipt_sha256") == digest({k:v for k,v in receipt.items() if k != "receipt_sha256"})
                        and receipt.get("decision") == "allowed" and receipt.get("condition") == condition
                        and receipt.get("content_sha256") == provenance["content_sha256"]
                        and receipt.get("policy_sha256") == provenance["policy_sha256"]
                        and receipt.get("screening_sha256") == constants["screening_sha256"]
                        and receipt.get("raw_blocked_material_released") is False,
                        "The exact source has no allowed receipt for this condition.")
    flp = constants["frozen_learning_predictor"]
    require(flp["completed_reports"] == 100 and flp["predictor_models"] == config["models"]
            and flp["semantic_evaluator"] == constants["evaluator_identity"] == contract["semantic_evaluator"],
            "Frozen learning or evaluator identity differs.")
    lineage_path = runtime / "learning_reuse" / (flp["learning_lineage_id"] + ".json")
    lineage = sealed(lineage_path)
    require(lineage["mode"] == "frozen_snapshot" and lineage["starting_version_id"] == flp["knowledge_version"],
            "The saved history must be a frozen snapshot.")
    source_plan = lineage["source_plan_id"]
    require(type(source_plan) is str and len(source_plan) == 32 and all(c in "0123456789abcdef" for c in source_plan),
            "Invalid saved learning identity.")
    version_path = runtime / "study_learning" / source_plan / "versions" / (flp["knowledge_version"] + ".json")
    version, _ = _read(version_path)
    require(version.get("version_id") == flp["knowledge_version"] == digest({k:v for k,v in version.items() if k != "version_id"})
            and len(version["processed_report_ids"]) == 100, "The frozen 100-report checkpoint differs.")
    from .study_service import history_context
    history, _ = history_context(version, raws["without_history"]["narrative"])
    require(all(raws["with_history"]["historical_learning"].get(k) == v for k,v in history.items()),
            "Saved historical inputs differ from the frozen checkpoint.")
    arms = {arm["id"]: arm for arm in m["arms"]}
    require(set(arms) == {"saved_baseline", *VARIANTS}, "Unexpected comparison variants.")
    for variant in VARIANTS:
        check_pin(arms[variant]["retrieval"])
    from .prompt_profiles import validate_prompt_profile
    require(arms["retrieval_only"]["prompt_profile"] is None, "Retrieval-only instructions changed.")
    validate_prompt_profile(arms["retrieval_and_causal_focus"]["prompt_profile"])
    return {"manifest": m, "raws": raws, "contract": contract, "history": history,
            "extra_pins": [pin(lineage_path), pin(version_path), *source_pins], "baseline_store": store, "arms": arms}


class ComparisonAuthorization:
    """An explicit new experiment cap, bounded again by the original trial."""
    def __init__(self, path, manifest_path, runtime):
        self.path, self.manifest_path, self.runtime = _safe(path), _safe(manifest_path), _safe(runtime)
        self.record = sealed(path)
        a = self.record
        require(a.get("kind") == "improvement_comparison_authorization" and a.get("approved") is True
                and a.get("schema_version") == 1, "A new explicit comparison authorization is required.")
        require(_safe(a["runtime_root"]) == self.runtime, "Authorization selects another runtime.")
        self.design = load_design(manifest_path, runtime)
        require(a["manifest_sha256"] == self.design["manifest"]["sha256"], "Authorization does not match the comparison.")
        check_pin(a["parent_authorization"])
        require(_safe(a["parent_authorization"]["path"]) == self.runtime / "full_study_prep/sol-budget-pilot-v1/authorization-v2.json",
                "Use the original shared trial authorization.")
        self.parent = sealed(a["parent_authorization"]["path"])
        require(self.parent["kind"] == "sol_budget_pilot_authorization" and self.parent["approved"] is True
                and self.parent["max_incremental_usd"] == "4"
                and type(self.parent.get("max_new_calls")) is int and 1 <= self.parent["max_new_calls"] <= 200,
                "Original trial authorization is required.")
        require(a["original_trial_baseline_reservation_count"] == self.parent["baseline_call_count"]
                and a["original_trial_baseline_committed_usd"] == self.parent["baseline_committed_usd"]
                and a["original_limits"] == self.parent["original_limits"]
                and a["acknowledged_holds"] == self.parent["acknowledged_holds"], "Original budget or holds changed.")
        cap = Decimal(a["incremental_cap_usd"])
        require(cap.is_finite() and 0 < cap <= Decimal("4") and type(a["max_new_calls"]) is int
                and 1 <= a["max_new_calls"] <= 120 and type(a["max_seconds"]) is int
                and 1 <= a["max_seconds"] <= 3600, "Invalid bounded comparison allowance.")
        require(type(a["baseline_reservation_count"]) is int
                and a["baseline_reservation_count"] >= self.parent["baseline_call_count"], "Invalid comparison ledger boundary.")
        require(Decimal(a["baseline_committed_usd"]) + cap <= Decimal(self.parent["baseline_committed_usd"]) + Decimal("4"),
                "The new allowance exceeds the remaining original trial.")
        self.check_static()
        self.pricing, _ = _read(a["pricing"]["path"])

    def check_static(self):
        a = self.record
        require(sealed(self.path) == a, "Comparison authorization changed.")
        require(sealed(self.manifest_path) == self.design["manifest"], "Comparison manifest changed.")
        check_pin(a["parent_authorization"]); check_pin(a["pricing"])
        pins = {str(_safe(entry["path"])): entry for entry in a["code"]}
        require(all(str(_safe(p)) in pins for p in required_code()), "Execution code pins are incomplete.")
        for entry in a["code"] + self.design["extra_pins"] + self.design["manifest"]["dependencies"] + self.design["manifest"]["constants"]["frozen_source_artifacts"]:
            check_pin(entry)
        from .costs import validate_pricing
        catalog = validate_pricing(_read(a["pricing"]["path"])[0])
        configurations = [self.design["manifest"]["constants"]["candidate_configuration"]]
        evaluator = deepcopy(configurations[0]); evaluator["models"]["astra"].update(self.design["manifest"]["constants"]["evaluator_identity"])
        configurations.append(evaluator)
        for config in configurations:
            for item in config["models"].values():
                matches = [row for row in catalog["rates"] if row["model_id"] == item["model_id"] and row["provider"] == item["provider"]]
                require(len(matches) == 1 and Decimal(matches[0]["rates"]["input"]) > 0
                        and Decimal(matches[0]["rates"]["output"]) >= 0, "Unique prices for every model are required.")

    def check(self, budget, *, next_body=None, pricing=None):
        self.check_static(); a = self.record
        require(time.time() <= a["approved_at_epoch"] + a["max_seconds"], "Comparison authorization expired.")
        with _LOCK, budget._process_lock():
            state = budget._read(); journal = budget._journal(state); flat = budget._flat_state(state)
            budget._acknowledge_flat_holds(state, a["acknowledged_holds"])
            start = a["baseline_reservation_count"]; prior = self.parent["baseline_call_count"]
            require(len(state["reservations"]) >= start
                    and digest(state["reservations"][:start]) == a["baseline_reservations_sha256"]
                    and digest(state["reservations"][:prior]) == self.parent["baseline_reservations_sha256"],
                    "Original ledger history changed.")
            settled = {row["reservation_index"]: Decimal(row["charge_usd"]) for row in journal}
            require(all(i in settled or (i in flat and flat[i]["state"] == "settled")
                        for i in range(start, len(state["reservations"]))), "A comparison call has unresolved usage; stop.")
            def total(boundary):
                return sum((settled[i] if i in settled else Decimal(flat[i]["usd"]) if i in flat
                            else Decimal(state["reservations"][i]["usd"]) for i in range(boundary, len(state["reservations"]))), Decimal(0))
            new, original = total(start), total(prior)
            count = len(state["reservations"]) - start
            original_count = len(state["reservations"]) - prior
        if next_body is not None:
            binding = _request_binding(next_body)
            rows = [r for r in pricing["rates"] if r["model_id"] == binding["model"]]
            require(len(rows) == 1, "No unique price for proposed request.")
            amount = _price_amount(binding["input_byte_bound"], binding["output_token_bound"], rows[0])
            new += amount; original += amount; count += 1; original_count += 1
        require(new <= Decimal(a["incremental_cap_usd"]) and original <= Decimal("4")
                and count <= a["max_new_calls"] and original_count <= self.parent["max_new_calls"],
                "Comparison or original trial spending limit reached.")
        return {"incremental_committed_usd": str(new), "original_trial_committed_usd": str(original), "new_calls": count}


@contextmanager
def allowance(budget, authority):
    a = authority.record
    with _LOCK, budget._process_lock():
        state = budget._read()
        require({k:state[k] for k in a["original_limits"]} == a["original_limits"], "Global budget limits changed.")
        state.update(max_usd=str(Decimal(a["baseline_committed_usd"])+Decimal(a["incremental_cap_usd"])),
                     max_calls=min(a["baseline_reservation_count"]+a["max_new_calls"],
                                   authority.parent["baseline_call_count"]+authority.parent["max_new_calls"]),
                     max_seconds=max(state["max_seconds"], math.ceil(time.time()-(state["started_at"] or time.time())+a["max_seconds"])))
        budget._write(state)
    try:yield
    finally:
        with _LOCK, budget._process_lock():
            state=budget._read();state.update(a["original_limits"]);budget._write(state)


def make_provider(configuration, budget):
    provider=LiveProviders(require_budget=False)
    provider.configuration=deepcopy(configuration);provider.budget=budget
    return provider


class ReplayRouting:
    def __init__(self, guarded, decisions, baseline_pair_id):
        self.guarded=guarded;self.configuration=guarded.configuration;self.seen=set()
        self.decisions={row["actor"].lower():deepcopy(row) for row in decisions};self.baseline=baseline_pair_id
    def preflight(self):return self.guarded.preflight()
    def request_body(self, actor, task):return self.guarded.request_body(actor,task)
    def complete(self, actor, stage, task):
        if stage != "coordinate":return self.guarded.complete(actor,stage,task)
        require(actor in self.decisions and actor not in self.seen, "Saved routing may be replayed once per coordinator.")
        self.guarded._check();self.seen.add(actor);row=self.decisions[actor]
        return {"request":{"replayed":True,"baseline_pair_id":self.baseline,"actor":actor},
                "response":{"model":self.configuration["models"][actor]["model_id"],"replayed":True},
                "data":{"roles":row["roles"],"reason":row["reason"]}}
    def score(self, task):return self.guarded.score(task)


class FrozenResearch:
    def __init__(self, constants, condition):self.constants=constants;self.condition=condition
    def __call__(self, role, context):
        require(context.get("condition") == self.condition, "Research condition changed.")
        packets=self.constants["frozen_source_inventory"]["role_packets"]
        require(role in packets, "Specialist has no frozen source packet.")
        refs=deepcopy(packets[role][self.condition])
        return {"references":refs,"receipts":[{"source_id":ref["id"],"status":"allowed",
                "reason":"Frozen screened practice source; development comparison only.",
                "policy_sha256":self.constants["frozen_source_inventory"]["source_provenance"]["policy_sha256"]} for ref in refs]}


def _prediction(raw, pair, condition):
    c=pair["contract"]
    return {"status":"completed" if raw["status"] == "completed" else "failed", "leading":None,
            "candidates":[],"probabilities":{},"probability_kind":"none","text":raw.get("after",{}).get("text","No completed answer."),
            "raw_output":deepcopy(raw),"provenance":{"contract_sha256":pair["contract_sha256"],
             **{k:c[k] for k in ("observations_sha256","shared_settings_sha256","source_policy_sha256","shared_model_sha256")},
             "knowledge_sha256":None if condition == "without_history" else c["history_knowledge_sha256"],
             "table_sha256":c["baseline_table_sha256" if condition == "without_history" else "history_table_sha256"],
             "fresh_context_id":uuid.uuid4().hex}}


def _mark_replayed_routing(raw, pricing):
    for event in raw.get("events", []):
        if event.get("stage") == "coordinate" and event.get("output", {}).get("provider", {}).get("replayed") is True:
            event["replayed"] = True
            event["provider_calls"] = 0
    from .costs import safe_cost_summary
    raw["cost_summary"] = safe_cost_summary(raw, pricing)
    return raw


def _export_once(raw, runtime, directory, manifest, variant, condition):
    import server
    old_root, old_runs = server.ROOT, server.RUNS
    try:
        server.ROOT = runtime.parent; server.RUNS = runtime / "runs"
        copied = deepcopy(raw)
        copied["label"] = f"Development {variant} {condition}"
        copied["improvement_comparison"] = {"manifest_sha256": manifest["sha256"], "variant": variant,
            "condition": condition, "baseline_pair_id": manifest["baseline_pair_id"], "fresh_accuracy_evidence": False}
        _write(directory / "export-started.json", _seal({"raw_sha256": digest(raw)}))
        exported = server.save_run(copied)
        _write(directory / "export.json", _seal({"run_id": exported["run_id"]}))
        return exported["run_id"]
    finally:
        server.ROOT, server.RUNS = old_root, old_runs


def run_operation(manifest_path, authorization_path, runtime, variant, condition=None, *, port=8763):
    """Run one prediction or one post-lock evaluation. Never retries or loops."""
    require(variant in VARIANTS and (condition is None or condition in CONDITIONS), "Unknown comparison operation.")
    authority = ComparisonAuthorization(authorization_path, manifest_path, runtime)
    runtime = _safe(runtime); design = authority.design; m = design["manifest"]; a = authority.record
    budget = ExecutionBudget(runtime / "execution_budget.json"); authority.check(budget)
    root = runtime / "full_study_prep/improvement-comparison-v1/live"
    operation = condition or "evaluate"; directory = root / variant / operation
    def verify_prior_attempts():
        require(not (directory / "attempt.json").exists(), "This operation already has an attempt; no automatic retry.")
        for path in root.glob("*/*/attempt.json"):
            attempt = sealed(path)
            require((path.parent / "completed.json").exists() and not (path.parent / "failure.json").exists(),
                    "A previous comparison attempt is failed or incomplete; stop.")
            complete = sealed(path.parent / "completed.json")
            require(complete.get("attempt_sha256") == attempt["sha256"]
                    and sealed(path.parent / "cost.json")["sha256"] == complete.get("cost_sha256")
                    and sealed(path.parent / "result.json")["sha256"] == complete.get("result_sha256"),
                    "Previous completion does not match its saved evidence.")
            if attempt["condition"] is not None:
                require(sealed(path.parent / "export.json")["sha256"] == complete.get("export_sha256"),
                        "Previous export changed.")
                check_pin(complete["run_pin"])
            else:
                saved = PairedEvaluationStore(root / "pairs").evaluation(complete["pair_id"])
                require(saved["evaluation_sha256"] == sealed(path.parent / "result.json")["evaluation_sha256"],
                        "Previous evaluation changed.")
    verify_prior_attempts()
    with exclusive_runtime(runtime, port):
        authority.check(budget); verify_prior_attempts()
        contract = deepcopy(design["contract"])
        contract["shared_settings_sha256"] = digest({"manifest": m["sha256"], "variant": variant})
        pairs = PairedEvaluationStore(root / "pairs"); pair = pairs.create(contract); pair_id = pair["pair_id"]
        if condition is None:
            ready = pairs.get(pair_id)
            require(len(ready["predictions"]) == 2 and all(p["prediction"]["status"] == "completed" for p in ready["predictions"].values()),
                    "Both completed predictions are required before evaluation.")
        attempt = _seal({"kind": "development_improvement_attempt", "variant": variant, "condition": condition,
            "operation": operation, "manifest_sha256": m["sha256"], "authorization_sha256": a["sha256"],
            "baseline_pair_id": m["baseline_pair_id"], "created_at": datetime.now(timezone.utc).isoformat()})
        _write(directory / "attempt.json", attempt)
        def guard():
            from .model_cost_adapter import app_is_listening
            require(not app_is_listening(port), "The local app started during the standalone comparison; stop.")
            authority.check(budget)
        def factory(config):
            shared = FrozenPricingBudget(budget, authority.pricing, authority, acknowledged_holds=a["acknowledged_holds"])
            delegate = make_provider(config, shared)
            return GuardedBenchmarkProvider(delegate, config, guard,
                lambda n, value: _write(directory / "calls" / (f"{n:04d}.json"), _seal(value)), a["max_new_calls"], guard)
        raw = None; run_id = None
        try:
            with allowance(budget, authority):
                if condition is None:
                    pairs.lock(pair_id)
                    config = deepcopy(m["constants"]["candidate_configuration"])
                    config["models"]["astra"]["model_id"] = m["constants"]["evaluator_identity"]["model_id"]
                    evaluator = factory(config); evaluator.preflight()
                    from .runtime_capabilities import semantic_matcher
                    matcher = semantic_matcher({"semantic_evaluator": contract["semantic_evaluator"]}, evaluator, directory)
                    def reference(_):
                        require(pairs.get(pair_id)["locked"], "Reference remains locked.")
                        return deepcopy(design["baseline_store"].evaluation(m["baseline_pair_id"])["reference"])
                    evaluation = pairs.evaluate(pair_id, reference, semantic_matcher=matcher)
                    _write(directory / "result.json", _seal({"pair_id": pair_id, "evaluation_sha256": evaluation["evaluation_sha256"]}))
                else:
                    guarded = factory(m["constants"]["candidate_configuration"])
                    replay = ReplayRouting(guarded, m["constants"]["frozen_coordinator_decisions"][condition], m["baseline_pair_id"])
                    from .engine import run
                    source = design["raws"][condition]
                    raw = run(source["narrative"], mode="live", condition=condition, providers=replay,
                        task=engine_task_input(source["task"]), shared_references=deepcopy(source.get("shared_refs", [])),
                        historical_knowledge=deepcopy(design["history"]) if condition == "with_history" else None,
                        research=FrozenResearch(m["constants"], condition),
                        prompt_profile=deepcopy(design["arms"][variant]["prompt_profile"]), cancel_check=guard)
                    _mark_replayed_routing(raw, authority.pricing)
                    _write(directory / "result.json", _seal({"raw_result": raw, "pair_id": pair_id}))
                    require(replay.seen == {"fable", "astra"} and raw["status"] == "completed",
                            "Prediction did not complete both saved routing decisions.")
                    pairs.save_prediction(pair_id, condition, _prediction(raw, pair, condition))
                guard()
            if raw is not None:
                run_id = _export_once(raw, runtime, directory, m, variant, condition)
            measured = authority.check(budget)
            cost = _seal(measured); _write(directory / "cost.json", cost)
            _write(directory / "completed.json", _seal({"status": "completed", "pair_id": pair_id,
                "attempt_sha256": attempt["sha256"], "cost_sha256": cost["sha256"],
                "result_sha256": sealed(directory / "result.json")["sha256"],
                "export_sha256": sealed(directory / "export.json")["sha256"] if run_id else None,
                "run_pin": pin(runtime / "runs" / (run_id + ".json")) if run_id else None,
                "quality": "pending_independent_review", "run_id": run_id}))
            return {"status": "completed", "operation": operation, "variant": variant, "pair_id": pair_id,
                    "run_id": run_id, **measured}
        except Exception as error:
            raw = raw if raw is not None else getattr(error, "partial", None)
            _write(directory / "failure.json", _seal({"status": "stopped", "error_type": type(error).__name__,
                "pair_id": pair_id, "reason": "Failed comparison operation; no automatic retry."}))
            if type(raw) is dict:
                _mark_replayed_routing(raw, authority.pricing)
                if not (directory / "result.json").exists():
                    _write(directory / "partial-result.json", _seal({"raw_result": raw, "pair_id": pair_id}))
                if not (directory / "export-started.json").exists():
                    try:_export_once(raw, runtime, directory, m, variant, condition)
                    except Exception as export_error:
                        _write(directory / "export-failure.json", _seal({"error_type": type(export_error).__name__}))
            try:_write(directory / "cost.json", _seal(authority.check(budget)))
            except Exception:
                _write(directory / "cost-unavailable.json", _seal({"status": "unresolved_or_invalid", "no_zero_cost_inferred": True}))
            raise
