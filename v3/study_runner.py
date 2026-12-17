"""One checkpoint at a time: learning, paired predictions, lock, evaluation.

This controller knows no provider, case-source loader or reference contents.
Those are explicit injected capabilities. Preparation never opens an answer.
"""
from .input_limits import MAX_NARRATIVE_CHARACTERS
from copy import deepcopy
import fcntl
import math
import uuid

from .model_contracts import digest, task_contract
from .model_service import ModelService
from .paired_evaluation import ARMS, PairedEvaluationStore
from .study_dispositions import INPUT_UNAVAILABLE_REASONS, PROGNOSIS_INPUT_UNAVAILABLE_REASONS
from .evaluation_protocol import VERSION as SEMANTIC_V3, POSSIBLE_CAUSES_VERSION as SEMANTIC_V4, validate_protocol, evaluation_context
from . import prognosis_evaluation_protocol as forecast_protocol
from .paired_evaluation import protocol_module, validate_bound_protocol


class StudyRunnerError(ValueError):
    def __init__(self, message, partial=None):
        super().__init__(message)
        self.partial = partial


def _require(ok, message):
    if not ok:
        raise StudyRunnerError(message)


def _hash(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _text(value):
    return type(value) is str and 0 < len(value.strip()) <= 160


def unavailable_prognosis_descriptor(record):
    """Accounting descriptor only: it deliberately has no forecast target or cutoff."""
    return {"schema_version":1, "kind":"unavailable_prognosis_task", "task_type":"prognosis",
            **{key:deepcopy(record[key]) for key in ("study_config_sha256", "question", "forecast_horizon",
                                                     "source_material_sha256", "source_identity")}}


def input_disposition(task):
    """Validate an explicit service-admitted absence, never infer one from text.

    The service authenticates the saved review record against the current source.
    This controller only enforces the frozen plan contract; a caller supplying an
    empty narrative without that contract cannot silently skip a case.
    """
    if "input_disposition" not in task:
        return None
    value = task["input_disposition"]
    forecast = type(value) is dict and value.get("schema_version") == 2
    _require(type(value) is dict and set(value) == ({"status", "record_sha256", "reason_code", "reason", "schema_version"} if forecast else {"status", "record_sha256", "reason_code", "reason"})
             and (not forecast or type(value["schema_version"]) is int)
             and value["status"] == "input_unavailable" and _hash(value["record_sha256"])
             and type(value["reason_code"]) is str
             and value["reason_code"] in (PROGNOSIS_INPUT_UNAVAILABLE_REASONS if forecast else INPUT_UNAVAILABLE_REASONS)
             and type(value["reason"]) is str and 0 < len(value["reason"].strip()) <= 4000,
             "Invalid reviewed input-unavailable disposition.")
    _require(task.get("reviewed") is True and task.get("narrative") == ""
             and task.get("observations_sha256") == digest(""),
             "Input-unavailable tasks must have reviewed, exactly empty observations.")
    if forecast:
        descriptor = task.get("task")
        fields = {"schema_version","kind","task_type","study_config_sha256","question","forecast_horizon","source_material_sha256","source_identity"}
        _require(type(descriptor) is dict and set(descriptor) == fields and descriptor["schema_version"] == 1
                 and type(descriptor["schema_version"]) is int and descriptor["kind"] == "unavailable_prognosis_task"
                 and descriptor["task_type"] == "prognosis" and _hash(descriptor["study_config_sha256"])
                 and _hash(descriptor["source_material_sha256"])
                 and type(descriptor["question"]) is str and 0 < len(descriptor["question"].strip()) <= 4000
                 and type(descriptor["forecast_horizon"]) is dict
                 and set(descriptor["forecast_horizon"]) == {"kind","description"}
                 and descriptor["forecast_horizon"]["kind"] == "event"
                 and type(descriptor["forecast_horizon"]["description"]) is str
                 and bool(descriptor["forecast_horizon"]["description"].strip())
                 and task.get("target_id") is None and task.get("task_id") == task.get("case_id"),
                 "Invalid forecast-unavailable descriptor; no target or cutoff may be invented.")
        source=descriptor["source_identity"]
        _require(type(source) is dict and set(source) == {"ev_id","aircraft_key","source_archive","source_sha256"}
                 and source.get("ev_id") == task.get("event_id") and _hash(source.get("source_sha256"))
                 and type(source.get("aircraft_key")) in (str,int) and str(source["aircraft_key"]).strip()
                 and type(source.get("source_archive")) is str and source["source_archive"].strip(),
                 "Forecast-unavailable source identity differs from the recorded event.")
    return deepcopy(value)


def input_unavailable_receipt(plan_id, plan, index):
    """Deterministic receipt, independently reproducible for report validation."""
    _require(type(index) is int and 0 <= index < len(plan["tasks"]), "Invalid input disposition position.")
    task = plan["tasks"][index]
    disposition = input_disposition(task)
    _require(disposition is not None, "This task has no reviewed input disposition.")
    result = {"schema_version": 1, "plan_id": plan_id, "task_index": index,
              **{k: task[k] for k in ("task_id", "case_id", "event_id", "target_id", "observations_sha256")},
              "task_sha256": digest(task["task"]), "status": "not_run_input_unavailable",
              **{k: disposition[k] for k in ("record_sha256", "reason_code", "reason")}}
    if disposition.get("schema_version") == 2:
        result.update(schema_version=2, task_type="prognosis", unavailable_task=deepcopy(task["task"]))
    selection = plan["shared_settings"].get("cohort_selection")
    if selection is not None:
        result.update(analysis_group=selection["analysis_group"],
                      cohort_disposition_id=selection["cohort_disposition_id"])
    result["receipt_sha256"] = digest(result)
    return result


class StudyRunner:
    def __init__(self, root, paired_store=None):
        self.io = ModelService(root)
        self.pairs = paired_store or PairedEvaluationStore(self.io.root / "pairs")

    def prepare(self, plan):
        required = {"study_id", "mode", "learning_reports", "tasks", "shared_settings", "frozen"}
        _require(type(plan) is dict and set(plan) == required, "Supply a complete answer-free study plan.")
        _require(_text(plan["study_id"]) and type(plan["mode"]) is str and plan["mode"] in {"live", "offline"}, "Invalid study identity or mode.")
        frozen_keys = {"dataset_sha256", "shared_settings_sha256", "source_policy_sha256", "shared_model_sha256",
                       "baseline_table_sha256", "initial_history_knowledge_sha256", "initial_history_table_sha256"}
        frozen = plan["frozen"]
        _require(type(frozen) is dict and set(frozen) == frozen_keys, "Complete frozen study version identities are required.")
        for key, value in frozen.items():
            _require(_hash(value) or (value is None and key in {"baseline_table_sha256", "initial_history_table_sha256"}),
                     "Invalid frozen study fingerprint.")
        _require(type(plan["shared_settings"]) is dict and digest(plan["shared_settings"]) == frozen["shared_settings_sha256"],
                 "Shared settings differ from their frozen identity.")
        if "prompt_profile" in plan["shared_settings"]:
            from .prompt_profiles import validate_prompt_profile
            validate_prompt_profile(plan["shared_settings"]["prompt_profile"])
        semantic = plan["shared_settings"].get("semantic_evaluator")
        if semantic is not None:
            _require(type(semantic) is dict and set(semantic) == {"provider", "model_id", "prompt_version"}
                     and all(_text(v) for v in semantic.values())
                     and semantic["prompt_version"] in {"paired_semantic_review_v1", "paired_semantic_review_v2_blinded", SEMANTIC_V3, SEMANTIC_V4, forecast_protocol.VERSION}, "Invalid frozen semantic evaluator identity.")
        if semantic and semantic["prompt_version"] in (SEMANTIC_V3, SEMANTIC_V4, forecast_protocol.VERSION):
            validate_bound_protocol(semantic["prompt_version"], plan["shared_settings"].get("evaluation_protocol"))
        else:
            _require("evaluation_protocol" not in plan["shared_settings"], "A detailed rubric requires its v3 evaluator.")
        _require(type(plan["learning_reports"]) is list and len(plan["learning_reports"]) <= 100000,
                 "Invalid learning inventory.")
        reports, learning_events = set(), set()
        for report in plan["learning_reports"]:
            _require(type(report) is dict and set(report) == {"report_id", "event_id", "source_sha256"}
                     and _text(report["report_id"]) and _text(report["event_id"]) and _hash(report["source_sha256"]),
                     "Learning inventory contains source metadata only, with exact identities.")
            _require(report["report_id"] not in reports, "Duplicate learning report.")
            reports.add(report["report_id"])
            learning_events.add(report["event_id"])
        _require(type(plan["tasks"]) is list and 1 <= len(plan["tasks"]) <= 100000,
                 "A study needs a bounded list of reviewed observation tasks.")
        numerical_models = plan["shared_settings"].get("task_model_bindings")
        if numerical_models is not None:
            from .execution_settings import validate_task_model_bindings
            validate_task_model_bindings(plan["shared_settings"])
            _require(frozen["baseline_table_sha256"] is None and frozen["initial_history_table_sha256"] is None,
                     "Per-task numerical plans cannot also carry global table identities.")
        tasks = set()
        task_keys = {"task_id", "case_id", "event_id", "target_id", "task", "narrative", "observations_sha256", "reviewed"}
        for task in plan["tasks"]:
            _require(type(task) is dict and task_keys <= set(task) <= task_keys | {"input_disposition", "numerical_binding"},
                     "Unexpected task fields; reference answers do not belong in study plans.")
            disposition = input_disposition(task)
            forecast_unavailable = disposition is not None and disposition.get("schema_version") == 2
            _require(all(_text(task[k]) for k in ("task_id", "case_id", "event_id"))
                     and (task["target_id"] is None if forecast_unavailable else _text(task["target_id"])), "Invalid task identity.")
            _require(task["task_id"] not in tasks and task["event_id"] not in learning_events,
                     "Task IDs must be unique and test events cannot overlap learning events.")
            tasks.add(task["task_id"])
            if not forecast_unavailable:
                task_contract(task["task"])
            if "prompt_profile" in plan["shared_settings"]:
                _require(task["task"].get("task_type") == plan["shared_settings"]["prompt_profile"]["task_type"],
                         "The causal-focus profile applies only to diagnosis tasks.")
            _require(semantic is None or ((task['task']['task_type'] == 'prognosis') == (semantic['prompt_version'] == forecast_protocol.VERSION)),
                     'Prognosis semantic scoring requires a separate validated outcome/horizon protocol.')
            numerical = task.get('numerical_binding')
            if 'numerical_binding' in task:
                _require('input_disposition' not in task and type(numerical) is dict
                         and set(numerical) == {'model_contract_sha256', 'baseline_table_sha256', 'history_table_sha256'}
                         and all(_hash(value) for value in numerical.values()), 'Invalid per-task numerical binding.')
                selected = plan['shared_settings'].get('task_model_bindings', {}).get(task['task_id'])
                _require(type(selected) is dict and numerical == {
                    'model_contract_sha256': selected.get('model_contract', {}).get('sha256'),
                    'baseline_table_sha256': selected.get('baseline_parameter_snapshot', {}).get('sha256'),
                    'history_table_sha256': selected.get('history_parameter_snapshot', {}).get('sha256')},
                    'Task numerical identities differ from the frozen settings.')
            if numerical_models is not None:
                _require((task['task_id'] in numerical_models) == ('numerical_binding' in task),
                         'Each selected task model must have its exact numerical binding in the plan.')
            if input_disposition(task) is None:
                _require(task["reviewed"] is True and type(task["narrative"]) is str and bool(task["narrative"].strip()) and len(task["narrative"]) <= MAX_NARRATIVE_CHARACTERS,
                         "Tasks need reviewed, bounded current observations.")
            _require(task["observations_sha256"] == digest(task["narrative"]), "Reviewed observation text changed.")
            if semantic and semantic["prompt_version"] in (SEMANTIC_V3, SEMANTIC_V4, forecast_protocol.VERSION) and input_disposition(task) is None:
                protocol_module(semantic["prompt_version"]).evaluation_context(task["task"], task["narrative"])
        all_forecast_unavailable = all(input_disposition(t) is not None and input_disposition(t).get("schema_version") == 2 for t in plan["tasks"])
        if all_forecast_unavailable and plan["mode"] == "offline":
            _require(not plan["learning_reports"], "All-unavailable offline forecast accounting cannot schedule new learning.")
        if plan["mode"] == "live" and any(t["task"].get("task_type") == "prognosis" for t in plan["tasks"]):
            _require(any(input_disposition(t) is None for t in plan["tasks"]), "A live prognosis study requires at least one runnable forecast task.")
        if numerical_models is not None:
            _require(set(numerical_models) <= tasks, 'Numerical settings contain an unselected task.')
        selection=plan['shared_settings'].get('cohort_selection')
        if selection is not None:
            _require(type(selection) is dict and selection.get('selection_sha256')==
                     digest({k:v for k,v in selection.items() if k!='selection_sha256'}), 'Invalid frozen cohort selection.')
            _require(_hash(selection.get('cohort_disposition_id')) and
                     all(type(selection.get(k)) is list and all(_text(v) for v in selection[k]) and
                         len(selection[k])==len(set(selection[k])) for k in ('event_ids','task_ids')),
                     'Cohort selection needs exact unique event and task identities.')
            _require(selection.get('analysis_group') in {'primary','flagged_sensitivity'} and
                     selection.get('cohort_disposition_id')==plan['shared_settings'].get('cohort_disposition_id') and
                     selection['analysis_group']==plan['shared_settings'].get('analysis_group'),
                     'Cohort group does not match its frozen settings.')
            _require(tasks<=set(selection['task_ids']) and
                     all(t['event_id'] in selection['event_ids'] for t in plan['tasks']) and
                     not learning_events.intersection(selection['event_ids']),
                     'Tasks or learning events are outside the selected cohort group.')
        else:
            _require(not {'cohort_disposition_id','analysis_group'} & set(plan['shared_settings']),
                     'A named cohort group requires its exact saved selection.')
        record = {"schema_version": 1, "plan": deepcopy(plan)}
        record["sha256"] = digest(record)
        self.io._write("study_plans", record["sha256"], record, immutable=True)
        return record

    def get_plan(self, plan_id):
        value = self.io._read("study_plans", plan_id)
        _require(value.get("sha256") == plan_id
                 and value["sha256"] == digest({k: v for k, v in value.items() if k != "sha256"}),
                 "Saved study plan changed.")
        return value

    def status(self, plan_id):
        plan = self.get_plan(plan_id)["plan"]
        try:
            state = self.io._read("study_states", plan_id)
            _require(type(state) is dict and state.get("checkpoint_sha256") ==
                     digest({k: v for k, v in state.items() if k != "checkpoint_sha256"}),
                     "Saved study checkpoint changed.")
        except FileNotFoundError:
            state = {"plan_id": plan_id, "status": "ready", "learning_index": 0, "task_index": 0,
                     "knowledge_sha256": plan["frozen"]["initial_history_knowledge_sha256"],
                     "history_table_sha256": plan["frozen"]["initial_history_table_sha256"],
                     "frozen_history": None, "learning_receipts": [], "pair_ids": [], "failures": [],
                     "input_dispositions": [],
                     "in_flight": None, "budget_audit": [], "reserved_budget": 0,
                     "budget_limit": None, "budget_currency": None, "retry_acknowledgements": []}
        _require(state.get("plan_id") == plan_id, "Study checkpoint identity mismatch.")
        _require(type(state["learning_index"]) is int and 0 <= state["learning_index"] <= len(plan["learning_reports"])
                 and type(state["task_index"]) is int and 0 <= state["task_index"] <= len(plan["tasks"]),
                 "Saved study position is invalid.")
        receipts = state.get("input_dispositions", [])
        _require(type(receipts) is list, "Invalid saved input disposition receipts.")
        indexes = set()
        for receipt in receipts:
            _require(type(receipt) is dict and type(receipt.get("task_index")) is int
                     and 0 <= receipt["task_index"] < state["task_index"]
                     and receipt["task_index"] not in indexes,
                     "Duplicate or invalid input disposition checkpoint.")
            index = receipt["task_index"]
            _require(receipt == input_unavailable_receipt(plan_id, plan, index),
                     "Input disposition checkpoint differs from the frozen task.")
            _require(self.io._read("study_input_dispositions", receipt["receipt_sha256"]) == receipt,
                     "Saved input disposition receipt changed.")
            indexes.add(index)
        _require(indexes == {index for index, task in enumerate(plan["tasks"][:state["task_index"]])
                             if "input_disposition" in task},
                 "An advanced input-unavailable task has no saved disposition receipt.")
        return deepcopy(state)

    def _persist(self, state):
        state["checkpoint_sha256"] = digest({k: v for k, v in state.items() if k != "checkpoint_sha256"})
        self.io._write("study_states", state["plan_id"], state)
        return deepcopy(state)

    def _control(self, plan_id):
        try:
            return self.io._read("study_controls", plan_id)["action"]
        except FileNotFoundError:
            return "run"

    def _set_control(self, plan_id, action):
        self.get_plan(plan_id)
        self.io._write("study_controls", plan_id, {"action": action})
        return {"plan_id": plan_id, "requested": action,
                "policy": "A running callback may finish; its returned work is saved before stopping."}

    def request_pause(self, plan_id):
        return self._set_control(plan_id, "pause")

    def request_stop(self, plan_id):
        return self._set_control(plan_id, "stop")

    def resume(self, plan_id):
        return self._set_control(plan_id, "resume")

    def _settle(self, state):
        action = self._control(state["plan_id"])
        if action not in {"run", "resume"}:
            state["status"] = "paused" if action == "pause" else "stopped"
        elif state["status"] not in {"completed", "failed", "blocked"}:
            state["status"] = "ready"
        return self._persist(state)

    def _pair_contract(self, plan, state, task):
        frozen = plan["frozen"]
        definition = task["task"]
        history = state["frozen_history"]
        result = {"study_id": plan["study_id"], "case_id": task["case_id"],
                "task_type": definition["task_type"], "target_id": task["target_id"],
                "task_sha256": digest(definition),
                "horizon": None if definition["task_type"] == "diagnosis" else
                           {"kind": "event", "description": definition["forecast_horizon"]},
                "observations_sha256": task["observations_sha256"],
                "shared_settings_sha256": frozen["shared_settings_sha256"],
                "source_policy_sha256": frozen["source_policy_sha256"], "shared_model_sha256": frozen["shared_model_sha256"],
                "history_knowledge_sha256": history["knowledge_sha256"],
                "baseline_table_sha256": frozen["baseline_table_sha256"],
                "history_table_sha256": history["table_sha256"]}
        if 'task_model_bindings' in plan['shared_settings']:
            numerical = task.get('numerical_binding')
            result['baseline_table_sha256'] = numerical['baseline_table_sha256'] if numerical else None
            result['history_table_sha256'] = numerical['history_table_sha256'] if numerical else None
            if numerical:
                result['numerical_model_contract_sha256'] = numerical['model_contract_sha256']
        if plan["shared_settings"].get("semantic_evaluator") is not None:
            result["semantic_evaluator"] = deepcopy(plan["shared_settings"]["semantic_evaluator"])
        if forecast_protocol.semantic_version(plan["shared_settings"]) in (SEMANTIC_V3, SEMANTIC_V4, forecast_protocol.VERSION):
            semantic = plan["shared_settings"]["semantic_evaluator"]
            result["evaluation_protocol"] = validate_bound_protocol(semantic["prompt_version"], plan["shared_settings"]["evaluation_protocol"])
            result["evaluation_context"] = protocol_module(semantic["prompt_version"]).evaluation_context(task["task"], task["narrative"])
        selection=plan['shared_settings'].get('cohort_selection')
        if selection is not None:
            result.update(cohort_disposition_id=selection['cohort_disposition_id'],analysis_group=selection['analysis_group'])
        return result

    def _budget(self, plan, state, budget, phase):
        if plan["mode"] == "offline":
            return
        fields = {"currency", "limit", "spent", "next_operation_maximum", "authorized"}
        _require(type(budget) is dict and set(budget) == fields and budget["authorized"] is True
                 and budget["currency"] == "USD", "Live execution needs an explicit authorized monetary budget.")
        for key in ("limit", "spent", "next_operation_maximum"):
            _require(type(budget[key]) in (int, float) and math.isfinite(budget[key])
                     and budget[key] >= 0, "Budget values must be finite and nonnegative.")
        _require(budget["limit"] > 0 and budget["next_operation_maximum"] > 0,
                 "An operation cost bound is required; it is not a measured charge.")
        _require(state["budget_limit"] in (None, budget["limit"]) and state["budget_currency"] in (None, budget["currency"]),
                 "This study's budget limit is frozen; authorize a new plan or explicit budget revision externally.")
        reserved = max(state["reserved_budget"], budget["spent"]) + budget["next_operation_maximum"]
        _require(reserved <= budget["limit"], "The next operation would exceed the authorized budget bound.")
        state.update(budget_limit=budget["limit"], budget_currency=budget["currency"], reserved_budget=reserved)
        state["budget_audit"].append({**deepcopy(budget), "phase": phase,
                                      "reservation_after": reserved, "actual_charge": None})

    def run_step(self, plan_id, *, learning_step, predictor, reference_loader, readiness,
                 budget=None, retry_unconfirmed=False, semantic_matcher=None):
        _require(type(retry_unconfirmed) is bool, "Unknown-call retry acknowledgement must be explicit.")
        record = self.get_plan(plan_id)
        lock_dir = self.io.root / "study_locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        with (lock_dir / (plan_id + ".lock")).open("a+") as lock:
            try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StudyRunnerError("This study is already running a step.") from None
            try:
                return self._step(record, learning_step, predictor, reference_loader, readiness, budget, retry_unconfirmed, semantic_matcher)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _step(self, record, learning_step, predictor, reference_loader, readiness, budget, retry_unconfirmed, semantic_matcher):
        plan, plan_id = record["plan"], record["sha256"]
        _require(semantic_matcher is None or (callable(semantic_matcher) and plan["shared_settings"].get("semantic_evaluator") is not None),
                 "Semantic evaluation needs a callable and a frozen evaluator identity.")
        state = self.status(plan_id)
        if state["status"] == "completed": return state
        action = self._control(plan_id)
        if action not in {"run", "resume"}: return self._settle(state)
        if state["status"] == "failed" and action != "resume" and not retry_unconfirmed:
            return state
        if action == "resume":
            self._set_control(plan_id, "run")
        # Reconcile a prediction/evaluation published just before a process
        # interruption; do not repeat its already-saved external operation.
        inflight = state["in_flight"]
        if inflight and inflight["phase"] in {"predict", "evaluate"}:
            saved = self.pairs.get(inflight["pair_id"])
            if ((inflight["phase"] == "predict" and inflight["arm"] in saved["predictions"])
                    or (inflight["phase"] == "evaluate" and saved["evaluated"])):
                state["in_flight"] = None
        if state["in_flight"] is not None:
            _require(retry_unconfirmed, "A previous operation has an unconfirmed outcome; explicit retry acknowledgement is required.")
            state["retry_acknowledgements"].append(deepcopy(state["in_flight"]))
            state["in_flight"] = None
        if state["learning_index"] < len(plan["learning_reports"]):
            phase = "learning"
        else:
            if state["frozen_history"] is None:
                state["frozen_history"] = {"knowledge_sha256": state["knowledge_sha256"],
                                            "table_sha256": state["history_table_sha256"]}
            if state["task_index"] >= len(plan["tasks"]):
                state["status"] = "completed"
                return self._persist(state)
            task = plan["tasks"][state["task_index"]]
            if input_disposition(task) is not None:
                receipt = input_unavailable_receipt(plan_id, plan, state["task_index"])
                # Publish the immutable local receipt before advancing. A crash
                # before the checkpoint reuses these exact bytes on resume.
                self.io._write("study_input_dispositions", receipt["receipt_sha256"], receipt, immutable=True)
                state.setdefault("input_dispositions", []).append(receipt)
                state["task_index"] += 1
                state["status"] = "completed" if state["task_index"] == len(plan["tasks"]) else "ready"
                return self._settle(state)
            pair = self.pairs.create(self._pair_contract(plan, state, task))
            pair_id = pair["pair_id"]
            if pair_id not in state["pair_ids"]: state["pair_ids"].append(pair_id)
            saved = self.pairs.get(pair_id)
            if saved["evaluated"]:
                state["task_index"] += 1
                state["status"] = "completed" if state["task_index"] == len(plan["tasks"]) else "ready"
                return self._settle(state)
            missing_arms = [arm for arm in ARMS if arm not in saved["predictions"]]
            phase = "predict" if missing_arms else "evaluate"
        _require(callable(readiness), "A real readiness check is required; readiness is never assumed.")
        gate = readiness(deepcopy(plan), phase, deepcopy(state))
        _require(type(gate) is dict and set(gate) == {"ready", "reasons"}
                 and type(gate["ready"]) is bool and type(gate["reasons"]) is list
                 and all(type(s) is str for s in gate["reasons"]), "Invalid readiness receipt.")
        if not gate["ready"]:
            state.update(status="blocked", readiness=gate)
            return self._persist(state)
        try:
            self._budget(plan, state, budget, phase)
        except StudyRunnerError as error:
            state.update(status="blocked", readiness={"ready": False, "reasons": [str(error)]})
            return self._persist(state)
        state.update(status="running", readiness=gate)
        if phase == "learning":
            report = plan["learning_reports"][state["learning_index"]]
            state["in_flight"] = {"phase": phase, "report_id": report["report_id"], "index": state["learning_index"]}
        else:
            state["in_flight"] = {"phase": phase, "pair_id": pair_id}
            if phase == "predict": state["in_flight"]["arm"] = missing_arms[0]
        self._persist(state)  # Save operation identity before any external call.
        operation = deepcopy(state["in_flight"])
        terminal_failure = False
        try:
            if phase == "learning":
                _require(callable(learning_step), "Learning callback is required.")
                result = learning_step(deepcopy(report), {
                    "study_id": plan["study_id"], "condition": "with_history",
                    "knowledge_sha256": state["knowledge_sha256"], "table_sha256": state["history_table_sha256"],
                    "idempotency_key": digest({"plan_id": plan_id, "report_id": report["report_id"]}),
                    "frozen": deepcopy(plan["frozen"])})
                _require(type(result) is dict and set(result) == {"knowledge_sha256", "table_sha256", "receipt"}
                         and _hash(result["knowledge_sha256"]) and (result["table_sha256"] is None or _hash(result["table_sha256"]))
                         and type(result["receipt"]) is dict and result["receipt"].get("report_id") == report["report_id"],
                         "Learning callback must return its saved version identities and receipt.")
                digest(result)
                state["learning_receipts"].append({"report_id": report["report_id"], **deepcopy(result)})
                state["learning_index"] += 1
                state["knowledge_sha256"] = result["knowledge_sha256"]
                state["history_table_sha256"] = result["table_sha256"]
            elif phase == "predict":
                _require(callable(predictor), "Prediction callback is required.")
                arm = missing_arms[0]
                c = pair["contract"]
                provenance = {"contract_sha256": pair["contract_sha256"], **{k: c[k] for k in
                              ("observations_sha256", "shared_settings_sha256", "source_policy_sha256", "shared_model_sha256")},
                              "knowledge_sha256": None if arm == "without_history" else c["history_knowledge_sha256"],
                              "table_sha256": c["baseline_table_sha256" if arm == "without_history" else "history_table_sha256"],
                              "fresh_context_id": uuid.uuid4().hex}
                prediction = predictor(deepcopy(task), arm, {"provenance": deepcopy(provenance),
                    "shared_settings": deepcopy(plan["shared_settings"]), "fresh_context": True,
                    "previous_test_outputs": None})
                _require(type(prediction) is dict, "Prediction callback must return a terminal structured result.")
                prediction = deepcopy(prediction)
                _require("provenance" not in prediction or prediction["provenance"] == provenance,
                         "Predictor changed its frozen input identities.")
                prediction["provenance"] = provenance
                self.pairs.save_prediction(pair_id, arm, prediction)
                if prediction["status"] == "failed":
                    terminal_failure = True
                    state["failures"].append({"phase": phase, "pair_id": pair_id, "arm": arm,
                                              "reason": "Prediction failed; terminal record retained."})
            else:
                self.pairs.lock(pair_id)
                self.pairs.evaluate(pair_id, reference_loader, semantic_matcher=semantic_matcher,
                                    retry_failed=retry_unconfirmed)
                state["task_index"] += 1
            state["in_flight"] = None
            state["status"] = ("failed" if terminal_failure else "completed" if state["learning_index"] == len(plan["learning_reports"])
                               and state["task_index"] == len(plan["tasks"]) else "ready")
            return self._settle(state)
        except Exception as error:
            from .progress import RunCancelled
            if isinstance(error, RunCancelled):
                state["status"] = "paused" if self._control(plan_id) == "pause" else "stopped"
                state.setdefault("cancellations", []).append({"operation": operation,
                    "partial": deepcopy(getattr(error, "partial", None)),
                    "reason": "User stopped the operation; completed callback work remains saved."})
                if getattr(error, "safe_to_resume", False): state["in_flight"] = None
                return self._persist(state)
            state.update(status="failed")
            state["failures"].append({**operation, "error_type": type(error).__name__,
                                      "reason": "Operation did not checkpoint a complete result; refresh and reconcile before retry."})
            self._persist(state)
            raise StudyRunnerError("Study step failed; completed work is retained. No automatic retry was made.", partial=state) from None
