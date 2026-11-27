"""Persisted, query-blind synthetic learning and paired research experiment.

This is a reproducible software demonstration, never an aircraft validation study.
The learning algorithm consumes complete annotated synthetic reports; it does not
claim that a language model was trained or silently read those reports.
"""

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import uuid


ROOT = Path(__file__).resolve().parents[1]
STATES = ("healthy", "supply_fault", "indication_fault")
ROLES = ("mechanical", "electrical", "avionics", "weather", "aerodynamics",
         "structures", "operations", "airports_atc", "maintenance", "general")


class ResearchError(ValueError):
    """An experiment was rejected or could not be reproduced."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return sha256(_canonical(value).encode()).hexdigest()


def _receipt_safe(value):
    """Keep invalid numerical inputs inspectable without emitting invalid JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return {"invalid_nonfinite_number": str(value)}
    if isinstance(value, dict):
        return {str(key): _receipt_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_receipt_safe(item) for item in value]
    if value is None or type(value) in (str, int, float, bool):
        return value
    return {"invalid_input_type": type(value).__name__}


def _write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("x", encoding="utf-8") as handle:
        os.chmod(path, 0o600)
        handle.write(_canonical(value))
        handle.flush()
        os.fsync(handle.fileno())


def _read(path):
    if path.is_symlink():
        raise ResearchError("A research record cannot be a symbolic link.")
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ResearchError("The saved research record cannot be read.") from error


def demo_dataset():
    return json.loads((ROOT / "config/research_dataset.json").read_text())


def validate_dataset(data):
    """Validate group separation and whole-report annotations before execution."""
    if type(data) is not dict or data.get("synthetic") is not True:
        raise ResearchError("This experiment path accepts explicitly synthetic data only.")
    reports, cases, references = data.get("training_reports"), data.get("cases"), data.get("evaluation_references")
    if type(reports) is not list or not reports or type(cases) is not list or not cases or type(references) is not dict:
        raise ResearchError("Training reports, separate query cases and references are required.")
    ids = [item.get("report_id") for item in reports] + [item.get("case_id") for item in cases]
    if any(type(identifier) is not str or not identifier for identifier in ids) or len(ids) != len(set(ids)):
        raise ResearchError("Training and evaluation identifiers must be unique and disjoint.")
    if set(references) != {case["case_id"] for case in cases}:
        raise ResearchError("Every held-out query must have a separate evaluation reference.")
    for report in reports:
        if report.get("complete") is not True or report.get("synthetic") is not True:
            raise ResearchError("Each report must be a complete explicitly synthetic report.")
        if type(report.get("text")) is not str or len(report["text"]) < 40 or len(report["text"]) > 30000:
            raise ResearchError("Historical report text is missing or exceeds capacity; no truncation is performed.")
        if report.get("state") not in STATES or type(report.get("support_quote")) is not str or report["support_quote"] not in report["text"]:
            raise ResearchError("An annotated learning state requires exact support in the whole report.")
        if not report.get("recipients") or any(role not in ROLES for role in report["recipients"]):
            raise ResearchError("Historical recipients must use the declared specialist roster.")
    evidence_ids = set()
    for case in cases:
        if type(case.get("stages")) is not list or not case["stages"]:
            raise ResearchError("Each query case requires at least one evidence stage.")
        for stage in case["stages"]:
            if type(stage.get("evidence")) is not list or not stage["evidence"]:
                raise ResearchError("Each evidence stage must contain an observation.")
            for observation in stage["evidence"]:
                identifier = observation.get("id")
                if type(identifier) is not str or identifier in evidence_ids:
                    raise ResearchError("Evidence IDs must be unique; repeated evidence is not a new stage.")
                evidence_ids.add(identifier)
    refs = data.get("shared_references")
    if type(refs) is not list or not refs or any(not item.get("text") for item in refs):
        raise ResearchError("Both conditions need the same explicit external model references.")
    return deepcopy(data)


def learn_reports(data):
    """Learn annotated prevalence and source-backed specialist notes, before queries."""
    # Deliberately form a learning-only projection. Neither the queries nor
    # evaluator outcomes are inspected or passed to the learner.
    if data.get("synthetic") is not True:
        raise ResearchError("Historical demonstration data must be explicitly synthetic.")
    data = {"training_reports": deepcopy(data["training_reports"]),
            "shared_references": deepcopy(data["shared_references"])}
    alpha = {state: 1 for state in STATES}
    base_roles = {role: {"role": role, "notes": [], "reports_received": [], "numerical_counts": dict(alpha)} for role in ROLES}
    for state in base_roles.values():
        state["version"] = digest(state)
    common = {"synthetic": True, "references": deepcopy(data["shared_references"]),
              "reference_sha256": digest(data["shared_references"]),
              "prior": {state: 1 / len(STATES) for state in STATES},
              "sources": [], "role_states": base_roles,
              "learning_method": "No historical reports. Shared external model note and declared symmetric Dirichlet baseline only."}
    common["version"] = digest(common)
    learned = deepcopy(common)
    receipts = []
    for report in data["training_reports"]:
        if (report.get("complete") is not True or report.get("synthetic") is not True
                or report.get("state") not in STATES or not report.get("support_quote")
                or report["support_quote"] not in report.get("text", "")):
            raise ResearchError("Learning requires complete reports and exact annotated source support.")
        before = learned["version"]
        report_hash = digest(report["text"])
        alpha[report["state"]] += 1
        changes = []
        for role in ROLES:
            old_state = deepcopy(learned["role_states"][role])
            if role in report["recipients"]:
                entry = {"report_id": report["report_id"], "report_sha256": report_hash,
                         "claim": report["support_quote"], "evidence_quote": report["support_quote"],
                         "applicability": "This synthetic bench configuration only; not an aircraft failure-rate estimate."}
                learned["role_states"][role]["notes"].append(entry)
                learned["role_states"][role]["reports_received"].append(report["report_id"])
                learned["role_states"][role]["numerical_counts"][report["state"]] += 1
                learned["role_states"][role]["version"] = digest({key: value for key, value in learned["role_states"][role].items() if key != "version"})
                changes.append({"role": role, "status": "updated", "before": old_state,
                                "after": deepcopy(learned["role_states"][role]), "added": [entry],
                                "reason": "Complete annotated synthetic report is relevant to this perspective.",
                                "uncertainty": "Source-backed synthetic example; applicability and sampling limitations remain."})
            else:
                changes.append({"role": role, "status": "unchanged", "before": old_state, "after": old_state,
                                "added": [], "reason": "No relevant new specialist fact was assigned from this report.",
                                "uncertainty": "Unchanged is not a claim that the role is irrelevant to real aircraft."})
        learned["sources"].append({"report_id": report["report_id"], "text": report["text"], "sha256": report_hash,
                                   "state": report["state"], "source": report["source"]})
        total = sum(alpha.values())
        learned["prior"] = {state: alpha[state] / total for state in STATES}
        learned["learning_method"] = "Deterministic full-report annotation learning: source-backed role notes plus Dirichlet(1,1,1) count update. No LLM-weight training or unrecorded model call."
        learned["version"] = digest({key: value for key, value in learned.items() if key != "version"})
        receipts.append({"report_id": report["report_id"], "sha256": report_hash,
                         "full_report": True, "full_character_count": len(report["text"]),
                         "recipients": list(report["recipients"]), "before_version": before,
                         "after_version": learned["version"], "changes": changes,
                         "method": learned["learning_method"]})
    return {"without_history": common, "with_history": learned, "receipts": receipts,
            "counts": {state: alpha[state] - 1 for state in STATES},
            "prior_formula": "P(H=k | training labels) = (1 + count[k]) / (3 + number of complete training reports)",
            "queries_seen_during_learning": [], "evaluation_references_seen_during_learning": False,
            "limitations": ["Whole synthetic reports are consumed by a documented annotation algorithm, not a live language-model reading experiment.",
                            "The empirical prevalence comes from seven hand-authored examples and is not an aviation base rate."]}


def _posterior(run):
    inference = run.get("inference", run.get("bayesian", {}))
    result = inference.get("posterior", {})
    if set(result) != set(STATES) or any(type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1 for value in result.values()) or not math.isclose(sum(result.values()), 1, abs_tol=1e-9):
        raise ResearchError("A completed stage needs valid probabilities for every declared state.")
    return result


def evaluate_locked(cases, references, model):
    """Called only after the immutable prediction package has been written."""
    from .research_model import realized_loss
    rows = []
    for case in cases:
        truth = references[case["case_id"]]
        if truth.get("true_state") not in STATES or type(truth.get("future_low_voltage")) is not bool:
            raise ResearchError("The evaluator needs a declared synthetic state and threshold outcome.")
        for condition, arm in case["arms"].items():
            for stage in arm["stages"]:
                run = stage["run"]
                posterior = _posterior(run)
                predicted = sorted(posterior, key=lambda state: (-posterior[state], state))[0]
                inference = run.get("inference", run.get("bayesian", {}))
                tied_states = sorted(state for state, probability in posterior.items() if probability == posterior[predicted])
                future = inference.get("predictions", {}).get("future_low_voltage_probability")
                if type(future) not in (int, float) or not math.isfinite(future) or not 0 <= future <= 1:
                    raise ResearchError("The prognosis probability is invalid.")
                decision = run["decision"]
                p_true = posterior[truth["true_state"]]
                rows.append({"case_id": case["case_id"], "stage": stage["stage"], "condition": condition,
                             "predicted_state": predicted, "true_state": truth["true_state"], "correct": predicted == truth["true_state"],
                             "tied_states": tied_states, "tie_count": len(tied_states),
                             "brier": sum((p - int(state == truth["true_state"])) ** 2 for state, p in posterior.items()),
                             "log_loss": -math.log(max(p_true, 1e-300)),
                             "future_probability": future, "future_outcome": truth["future_low_voltage"],
                             "prognosis_brier": (future - int(truth["future_low_voltage"])) ** 2,
                             "selected_action": decision["selected_action"],
                             "realized_loss": realized_loss(model, decision["selected_action"], truth["true_state"]),
                             "posterior": posterior})
    summary = {}
    for condition in ("without_history", "with_history"):
        arm_rows = [row for row in rows if row["condition"] == condition]
        final_rows = [row for row in arm_rows if row["stage"] == max(item["stage"] for item in arm_rows if item["case_id"] == row["case_id"])]
        summary[condition] = {"stage_evaluations": len(arm_rows), "independent_cases": len(final_rows),
                              "accuracy": sum(row["correct"] for row in final_rows) / len(final_rows),
                              **{metric: sum(row[metric] for row in final_rows) / len(final_rows)
                                 for metric in ("brier", "log_loss", "prognosis_brier", "realized_loss")}}
    lookup = {(row["case_id"], row["stage"], row["condition"]): row for row in rows}
    comparisons = []
    updates = []
    outcome = lambda delta: "helped" if delta < -1e-9 else "worse" if delta > 1e-9 else "unchanged"
    for case in cases:
        for stage in case["arms"]["without_history"]["stages"]:
            baseline = lookup[(case["case_id"], stage["stage"], "without_history")]
            learned = lookup[(case["case_id"], stage["stage"], "with_history")]
            delta = learned["brier"] - baseline["brier"]
            comparisons.append({"case_id": case["case_id"], "stage": stage["stage"],
                                "diagnosis_brier_change": delta,
                                "decision_loss_change": learned["realized_loss"] - baseline["realized_loss"],
                                "outcome": outcome(delta), "metric": "Multiclass Brier difference; lower is better."})
        for condition in ("without_history", "with_history"):
            arm_rows = sorted([row for row in rows if row["case_id"] == case["case_id"] and row["condition"] == condition], key=lambda row: row["stage"])
            for previous, current in zip(arm_rows, arm_rows[1:]):
                delta = current["brier"] - previous["brier"]
                updates.append({"case_id": case["case_id"], "condition": condition,
                                "previous_stage": previous["stage"], "stage": current["stage"],
                                "diagnosis_brier_change": delta, "outcome": outcome(delta),
                                "decision_loss_change": current["realized_loss"] - previous["realized_loss"],
                                "decision_changed": current["selected_action"] != previous["selected_action"]})
    return {"status": "completed", "predictions_locked": True, "rows": rows, "summary": summary,
            "comparisons": comparisons, "updates": updates,
            "failure_types": {"scientific": "A complete prediction can be wrong or worsen a score; measured below.",
                              "execution": "A failed software stage is stored separately and not scored as a completed prediction."},
            "metric_definitions": {"brier": "Sum over states of (probability - one-hot truth)^2; lower is better.",
                                   "log_loss": "-log(probability of the true class); lower is better.",
                                   "prognosis_brier": "(forecast probability - binary synthetic outcome)^2.",
                                   "realized_loss": "Declared research loss for the chosen action and assigned synthetic true state.",
                                   "accuracy": "Top-state accuracy uses the lexicographically first state in an exact tie; tie_count and tied_states are retained. Proper probability scores retain the full distribution."},
            "limitations": ["Three independent held-out synthetic cases are insufficient for empirical calibration or general accuracy claims.",
                            "Repeated evidence stages are not independent test cases.",
                            "The outcomes are assigned by the same synthetic model; this assesses internal consistency, not physical validity."]}


class ResearchStore:
    def __init__(self, root=None, runner=None, dataset=None, model=None):
        self.root = Path(root) if root is not None else ROOT / "runtime/research"
        if self.root.is_symlink():
            raise ResearchError("The research store cannot be a symbolic link.")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.runner = runner
        self.dataset = dataset
        self.model = model

    def _directory(self, identifier):
        if type(identifier) is not str or not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise ResearchError("Invalid experiment identifier.")
        directory = self.root / identifier
        if directory.is_symlink() or not directory.is_dir():
            raise ResearchError("Experiment not found.")
        return directory

    def run_demo(self):
        from .research_model import default_model, validate_model
        from .research_flow import run_stage
        data = validate_dataset(self.dataset if self.dataset is not None else demo_dataset())
        model = validate_model(self.model if self.model is not None else default_model(), evidence_kind="synthetic")
        identifier = uuid.uuid4().hex
        directory = self.root / identifier
        directory.mkdir(mode=0o700)
        runner = self.runner or run_stage
        protocol = {"purpose": "Reproducible synthetic software/research-method demonstration, not aircraft validation",
                    "conditions": ["without_history", "with_history"],
                    "changed_factor": "Complete synthetic historical reports produce source-backed specialist notes and a Dirichlet-smoothed prior.",
                    "shared_factors": ["physical equations", "component values", "measurement likelihoods", "current observations", "specialist roster and routing policy", "decision losses", "evaluation definitions"],
                    "routing_policy": "Both coordinators route from the same current evidence without historical access; their union plus general is used identically in both arms.",
                    "learning_before_queries": True, "same_case_original_prior_recomputation": True,
                    "foundation_model_weight_training": False, "provider_calls": 0,
                    "scope": "Current synthetic input only; no live provider or real-data validation."}
        split = {"training_ids": [item["report_id"] for item in data["training_reports"]],
                 "evaluation_ids": [item["case_id"] for item in data["cases"]],
                 "training_count": len(data["training_reports"]), "evaluation_count": len(data["cases"]),
                 "ratio": f"{100*len(data['training_reports'])/(len(data['training_reports'])+len(data['cases'])):g}/{100*len(data['cases'])/(len(data['training_reports'])+len(data['cases'])):g}",
                 "basis": "Declared synthetic training/query allocation; not randomized aviation sampling."}
        manifest = {"experiment_id": identifier, "label": "Synthetic electrical bench · paired learning and update experiment",
                    "created_at": _now(), "synthetic": True, "dataset_id": data["dataset_id"],
                    "dataset_sha256": digest(data), "model_sha256": digest(model),
                    "protocol": protocol, "split": split, "status": "running"}
        _write_new(directory / "manifest.json", manifest)
        try:
            learning = learn_reports(data)
            _write_new(directory / "learning.json", learning)
            cases = []
            for source_case in data["cases"]:
                case = {"case_id": source_case["case_id"], "label": source_case["label"], "arms": {}}
                for condition in protocol["conditions"]:
                    arm = {"knowledge_version": learning[condition]["version"], "stages": []}
                    cumulative, previous = [], None
                    for number, stage in enumerate(source_case["stages"], 1):
                        cumulative += deepcopy(stage["evidence"])
                        run = runner(model=deepcopy(model), observations=deepcopy(cumulative),
                                     knowledge=deepcopy(learning[condition]), condition=condition,
                                     case_label=case["label"], previous_stage=deepcopy(previous))
                        if run.get("status") != "completed":
                            raise ResearchError("A paired stage did not complete; no comparison was published.")
                        _posterior(run)
                        record = {"stage": number, "label": stage["label"],
                                  "new_evidence": deepcopy(stage["evidence"]), "cumulative_evidence": deepcopy(cumulative),
                                  "run": run, "run_sha256": digest(run)}
                        arm["stages"].append(record)
                        previous = run
                    case["arms"][condition] = arm
                for a, b in zip(case["arms"]["without_history"]["stages"], case["arms"]["with_history"]["stages"]):
                    if a["cumulative_evidence"] != b["cumulative_evidence"] or a["run"].get("routing") != b["run"].get("routing"):
                        raise ResearchError("The paired conditions received mismatched evidence or routing.")
                cases.append(case)
            predictions = {"experiment_id": identifier, "model_sha256": digest(model), "cases": cases,
                           "learning_sha256": digest(learning), "locked_at": _now(),
                           "evaluation_references_included": False}
            _write_new(directory / "locked_predictions.json", predictions)
            prediction_hash = digest(predictions)
            _write_new(directory / "prediction_lock.json", {"sha256": prediction_hash, "locked_at": predictions["locked_at"]})
            # Only now may the evaluator consume the separate outcome resource.
            evaluation = evaluate_locked(cases, data["evaluation_references"], model)
            evaluation["prediction_sha256"] = prediction_hash
            evaluation["reference_source"] = data["reference_source"]
            _write_new(directory / "evaluation.json", evaluation)
            experiment = {**manifest, "status": "completed", "completed_at": _now(), "model": model,
                          "shared_references": deepcopy(data["shared_references"]), "learning": learning,
                          "cases": cases, "evaluation": evaluation, "prediction_lock": {"sha256": prediction_hash, "locked_at": predictions["locked_at"]},
                          "limitations": deepcopy(data["limitations"]) + evaluation["limitations"],
                          "reports": {part: f"/api/research/experiments/{identifier}/reports/{part}" for part in ("p1", "p2", "p3", "p4", "combined")}}
            _write_new(directory / "experiment.json", experiment)
            _write_new(directory / "completion.json", {"experiment_sha256": digest(experiment), "prediction_sha256": prediction_hash,
                                                        "learning_sha256": digest(learning), "evaluation_sha256": digest(evaluation)})
            return experiment
        except Exception as error:
            _write_new(directory / "failure.json", {"status": "failed", "created_at": _now(),
                                                    "error": str(error), "completed_comparison": False})
            if isinstance(error, ResearchError):
                raise
            raise ResearchError("The synthetic experiment stopped; its failure receipt was saved.") from error

    def get(self, identifier):
        directory = self._directory(identifier)
        if (directory / "failure.json").exists() and not (directory / "completion.json").exists():
            return {**_read(directory / "manifest.json"), **_read(directory / "failure.json")}
        experiment = _read(directory / "experiment.json")
        completion = _read(directory / "completion.json")
        checks = (("experiment_sha256", experiment), ("prediction_sha256", _read(directory / "locked_predictions.json")),
                  ("learning_sha256", _read(directory / "learning.json")), ("evaluation_sha256", _read(directory / "evaluation.json")))
        if any(completion.get(key) != digest(value) for key, value in checks):
            raise ResearchError("A saved research record failed its integrity check.")
        return experiment

    def list_experiments(self):
        records = []
        for directory in self.root.iterdir():
            if directory.is_dir() and not directory.is_symlink() and re.fullmatch(r"[a-f0-9]{32}", directory.name):
                try:
                    record = self.get(directory.name)
                    records.append({key: record.get(key) for key in ("experiment_id", "label", "status", "created_at", "synthetic", "error")})
                except ResearchError:
                    records.append({"experiment_id": directory.name, "label": "Unreadable or incomplete experiment", "status": "unavailable", "synthetic": True})
        return sorted(records, key=lambda item: item.get("created_at") or "", reverse=True)

    def predict_case(self, experiment_id, label, observations, synthetic=True):
        """Reuse frozen learned knowledge on a new case after any process restart."""
        from .research_flow import run_stage
        from .research_model import infer_observations
        if synthetic is not True:
            raise ResearchError("Saved demonstration knowledge and model cannot be applied as real-aircraft inference.")
        if type(label) is not str or not label.strip() or len(label) > 120:
            raise ResearchError("The new case needs a label between one and 120 characters.")
        if type(observations) is not list or not observations or len(observations) > 50:
            raise ResearchError("Supply between one and fifty structured synthetic observations.")
        observation_ids = [item.get("id") for item in observations if type(item) is dict]
        if len(observation_ids) != len(observations) or any(type(item) is not str for item in observation_ids) or len(observation_ids) != len(set(observation_ids)):
            raise ResearchError("A new query requires distinct structured observation IDs; duplicate evidence is not resubmitted.")
        experiment = self.get(experiment_id)
        if experiment.get("status") != "completed":
            raise ResearchError("Only a completed verified experiment has reusable knowledge.")
        # Validate before any stage execution. No reference answer is requested
        # or accepted, and no previous aircraft/case posterior is used as prior.
        infer_observations(experiment["model"], observations,
                           experiment["learning"]["without_history"]["prior"], evidence_kind="synthetic")
        prediction_id = uuid.uuid4().hex
        record = {"prediction_id": prediction_id, "experiment_id": experiment_id,
                  "label": label.strip(), "synthetic": True, "status": "running", "created_at": _now(),
                  "model_sha256": digest(experiment["model"]),
                  "observations": deepcopy(observations), "arms": {},
                  "knowledge_versions": {condition: experiment["learning"][condition]["version"]
                                         for condition in ("without_history", "with_history")},
                  "evaluation": {"status": "unavailable", "reason": "No reference supplied"},
                  "limitations": ["This new query reuses the verified synthetic model and learned source records; it is not real-aircraft inference.",
                                   "No new learning or empirical accuracy evaluation is performed by this query."]}
        runner = self.runner or run_stage
        try:
            for condition in ("without_history", "with_history"):
                record["arms"][condition] = runner(model=deepcopy(experiment["model"]),
                                                    observations=deepcopy(observations),
                                                    knowledge=deepcopy(experiment["learning"][condition]),
                                                    condition=condition, case_label=record["label"], previous_stage=None)
                if record["arms"][condition].get("status") != "completed":
                    raise ResearchError("A follow-up case stage did not complete.")
                _posterior(record["arms"][condition])
            if record["arms"]["without_history"].get("routing") != record["arms"]["with_history"].get("routing"):
                raise ResearchError("Follow-up conditions have mismatched routing.")
            record["status"] = "completed"
        except Exception as error:
            record["status"] = "failed"
            record["error"] = str(error)
            envelope = {"record": record, "sha256": digest(record)}
            _write_new(self._directory(experiment_id) / "followups" / (prediction_id + ".json"), envelope)
            problem = ResearchError("The follow-up prediction failed; its incomplete record was saved.")
            problem.prediction_id = prediction_id
            raise problem from error
        envelope = {"record": record, "sha256": digest(record)}
        _write_new(self._directory(experiment_id) / "followups" / (prediction_id + ".json"), envelope)
        return {**record, "record_sha256": envelope["sha256"]}

    def get_prediction(self, experiment_id, prediction_id):
        experiment = self.get(experiment_id)
        if type(prediction_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", prediction_id):
            raise ResearchError("Invalid prediction identifier.")
        envelope = _read(self._directory(experiment_id) / "followups" / (prediction_id + ".json"))
        record = envelope.get("record")
        if (type(record) is not dict or envelope.get("sha256") != digest(record)
                or record.get("prediction_id") != prediction_id or record.get("experiment_id") != experiment_id
                or record.get("model_sha256") != digest(experiment["model"])
                or record.get("knowledge_versions") != {condition: experiment["learning"][condition]["version"]
                                                        for condition in ("without_history", "with_history")}):
            raise ResearchError("The saved follow-up prediction failed its integrity or knowledge-version check.")
        return {**record, "record_sha256": envelope["sha256"]}

    def list_predictions(self, experiment_id):
        self.get(experiment_id)
        records = []
        for path in (self._directory(experiment_id) / "followups").glob("*.json"):
            if re.fullmatch(r"[a-f0-9]{32}", path.stem):
                record = self.get_prediction(experiment_id, path.stem)
                records.append({key: record[key] for key in ("prediction_id", "experiment_id", "label", "status", "created_at", "synthetic", "record_sha256")})
        return sorted(records, key=lambda record: (record["created_at"], record["prediction_id"]), reverse=True)

    def run_calculation(self, model, observations, prior=None, evidence_kind="synthetic", title=None):
        """Persist a numerical request and its result, including rejected attempts.

        This route runs the supplied physical model, not an agent or a fallback
        model. Admission checks establish schema/provenance consistency only.
        """
        from .research_model import validate_model, infer_observations, decision_analysis
        identifier = uuid.uuid4().hex
        safe_model, safe_observations = _receipt_safe(model), _receipt_safe(observations)
        model_label = model.get("label") if isinstance(model, dict) else None
        label = title if title is not None else (model_label or "Numerical model calculation")
        provenance = safe_model.get("provenance") if isinstance(safe_model, dict) else None
        sources = [{"observation_id": item.get("id"), "source": item.get("source")}
                   for item in safe_observations if isinstance(item, dict)] if isinstance(safe_observations, list) else []
        record = {"calculation_id": identifier, "title": _receipt_safe(label), "status": "running",
                  "created_at": _now(), "completed_at": None, "evidence_kind": _receipt_safe(evidence_kind),
                  "synthetic": evidence_kind == "synthetic", "source": {"model": provenance, "observations": sources},
                  "model": safe_model, "model_sha256": digest(safe_model),
                  "observations": safe_observations, "prior": _receipt_safe(prior),
                  "inference": None, "decision": None, "provider_calls": 0,
                  "admission": {"status": "pending", "schema_validated": False,
                                "empirical_calibration_verified_by_software": False}}
        error = None
        try:
            if type(label) is not str or not label.strip() or len(label) > 160:
                raise ResearchError("Calculation title must contain one to 160 characters.")
            record["title"] = label.strip()
            validated = validate_model(model, evidence_kind=evidence_kind)
            record["admission"] = {"status": "accepted", "schema_validated": True,
                                   "review": deepcopy(validated["review"]),
                                   "empirical_calibration_verified_by_software": False,
                                   "reason": "Declared schema and provenance accepted; this is not independent empirical validation."}
            record["inference"] = infer_observations(validated, observations, prior=prior, evidence_kind=evidence_kind)
            record["decision"] = decision_analysis(validated, record["inference"])
            record["status"] = "completed"
        except Exception as problem:
            error = problem
            record["status"] = "failed"
            record["error"] = {"type": type(problem).__name__, "message": str(problem)}
            record["admission"]["status"] = "execution_failed" if record["admission"]["schema_validated"] else "rejected"
            record["admission"]["reason"] = str(problem)
        record["completed_at"] = _now()
        record = _receipt_safe(record)
        envelope = {"record": record, "sha256": digest(record)}
        directory = self.root / "calculations"
        if directory.is_symlink():
            raise ResearchError("The calculations directory cannot be a symbolic link.")
        # Unique IDs and exclusive files make every attempt immutable. No
        # experiment directory or previous numerical request is overwritten.
        _write_new(directory / (identifier + ".json"), envelope)
        if error is not None:
            problem = ResearchError("The numerical calculation failed; its request and failure receipt were saved.")
            problem.calculation_id = identifier
            raise problem from error
        return {**record, "record_sha256": envelope["sha256"]}

    def get_calculation(self, calculation_id):
        if type(calculation_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", calculation_id):
            raise ResearchError("Invalid calculation identifier.")
        directory = self.root / "calculations"
        if directory.is_symlink():
            raise ResearchError("The calculations directory cannot be a symbolic link.")
        envelope = _read(directory / (calculation_id + ".json"))
        try:
            record = envelope.get("record") if type(envelope) is dict else None
            valid = (type(record) is dict and envelope.get("sha256") == digest(record)
                     and record.get("calculation_id") == calculation_id
                     and record.get("status") in ("completed", "failed")
                     and record.get("model_sha256") == digest(record.get("model")))
        except (ValueError, TypeError):
            valid = False
        if not valid:
            raise ResearchError("The saved calculation failed its integrity check.")
        return {**record, "record_sha256": envelope["sha256"]}

    def list_calculations(self):
        directory = self.root / "calculations"
        if directory.is_symlink():
            raise ResearchError("The calculations directory cannot be a symbolic link.")
        records = []
        for path in directory.glob("*.json"):
            if not re.fullmatch(r"[a-f0-9]{32}", path.stem):
                continue
            try:
                record = self.get_calculation(path.stem)
                records.append({key: record.get(key) for key in
                                ("calculation_id", "title", "status", "created_at", "completed_at",
                                 "evidence_kind", "synthetic", "source", "error", "record_sha256")})
            except ResearchError:
                records.append({"calculation_id": path.stem, "title": "Unreadable calculation",
                                "status": "unavailable", "created_at": None})
        return sorted(records, key=lambda record: (record.get("created_at") or "", record["calculation_id"]), reverse=True)

    def report(self, identifier, part="combined"):
        from .research_reports import render_report
        record = self.get(identifier)
        if record.get("status") != "completed":
            raise ResearchError("An incomplete experiment has no completed report.")
        return render_report(record, part)
