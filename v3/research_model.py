"""Auditable finite inverse problem for an explicitly scoped electrical bench.

The equations model a source, load, storage capacitor and voltage indicator.
They do not establish an aircraft model, sensor accuracy, or operational policy.
Admission checks consistency and an explicit review declaration; it cannot
independently verify the truth of a supplied source or empirical calibration.
"""
from copy import deepcopy
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path


STATES = ("healthy", "supply_fault", "indication_fault")
OBSERVATION_KINDS = ("indicated_voltage", "reference_voltage")
ROOT = Path(__file__).resolve().parents[1]


class ResearchModelError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise ResearchModelError(message)


def _finite(value, name, minimum=None, maximum=None):
    _require(type(value) in (int, float) and math.isfinite(value), name + " must be a finite number.")
    _require(minimum is None or value >= minimum, name + " is below its supported range.")
    _require(maximum is None or value <= maximum, name + " exceeds its supported range.")
    return value


def _nonempty(value):
    return type(value) is str and bool(value.strip())


def model_digest(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def default_model():
    return json.loads((ROOT / "config/research_model.json").read_text())


def _prior(prior):
    _require(type(prior) is dict and set(prior) == set(STATES), "Prior must contain all three declared hypotheses.")
    for value in prior.values():
        _finite(value, "Prior probability", 0, 1)
    _require(math.isclose(math.fsum(prior.values()), 1, rel_tol=0, abs_tol=1e-10), "Prior probabilities must sum to one.")
    return dict(prior)


def validate_model(spec, evidence_kind="synthetic"):
    """Validate the fixed equation family and provenance; return an isolated copy."""
    _require(evidence_kind in ("synthetic", "real"), "Unknown evidence kind.")
    _require(type(spec) is dict, "The bench model must be an object.")
    _require(set(spec) == {"schema_version", "model_id", "label", "invented", "scope", "prior", "parameters", "hypotheses", "provenance", "review", "decision"}, "Unknown or missing model fields.")
    _require(spec["schema_version"] == 1 and type(spec["schema_version"]) is int, "Unknown bench model schema.")
    _require(_nonempty(spec["model_id"]) and len(spec["model_id"]) <= 120 and _nonempty(spec["label"]), "Model identity and label are required.")
    _require(type(spec["invented"]) is bool, "The invented flag must be explicit.")
    _require(spec["scope"] in ("educational_electrical_bench", "reviewed_electrical_bench"), "Unsupported physical model family; aircraft applicability cannot be inferred.")
    _prior(spec["prior"])
    params = spec["parameters"]
    _require(type(params) is dict and set(params) == {"source_voltage_volts", "load_resistance_ohms", "capacitance_farads", "prediction_stddev_volts", "horizon_seconds", "low_voltage_threshold_volts"}, "Incomplete physical parameters.")
    for key in ("source_voltage_volts", "load_resistance_ohms", "capacitance_farads", "prediction_stddev_volts"):
        _finite(params[key], key, 1e-9, 1e6)
    _finite(params["horizon_seconds"], "horizon_seconds", 0, 1e9)
    _finite(params["low_voltage_threshold_volts"], "low_voltage_threshold_volts", 0, 1e6)
    hypotheses = spec["hypotheses"]
    _require(type(hypotheses) is dict and set(hypotheses) == set(STATES), "Exactly the three declared hypotheses are required.")
    for state, values in hypotheses.items():
        _require(type(values) is dict and set(values) == {"source_connected", "source_resistance_ohms", "initial_bus_voltage_volts", "gauge_bias_volts"}, "Each hypothesis requires source, initial voltage and bias parameters.")
        _require(type(values["source_connected"]) is bool, "Source connection must be Boolean.")
        _finite(values["source_resistance_ohms"], "source_resistance_ohms", 0, 1e6)
        _finite(values["initial_bus_voltage_volts"], "initial_bus_voltage_volts", 0, 1e6)
        _finite(values["gauge_bias_volts"], "gauge_bias_volts", -1e6, 1e6)
    _require(hypotheses["healthy"]["source_connected"] and hypotheses["indication_fault"]["source_connected"] and not hypotheses["supply_fault"]["source_connected"], "Hypotheses must preserve the declared connected/disconnected equation meanings.")
    _require(hypotheses["healthy"]["gauge_bias_volts"] == 0 and hypotheses["supply_fault"]["gauge_bias_volts"] == 0, "Only the indication-fault hypothesis may contain a gauge bias.")
    provenance, review = spec["provenance"], spec["review"]
    _require(type(provenance) is dict and set(provenance) == {"parameter_status", "source", "equations", "assumptions"}, "Parameter provenance is required.")
    _require(provenance["parameter_status"] in ("invented", "estimated", "published", "expert_assumption") and _nonempty(provenance["source"]), "Declare the parameter source/status.")
    for key in ("equations", "assumptions"):
        _require(type(provenance[key]) is list and provenance[key] and all(_nonempty(value) for value in provenance[key]), "Equations and assumptions must be explicit.")
    _require(type(review) is dict and set(review) == {"status", "reviewer", "evidence_kind", "notes"} and all(_nonempty(review[k]) for k in review), "A review declaration is required.")
    _require(review["evidence_kind"] == evidence_kind, "Model review does not cover this evidence kind.")
    if evidence_kind == "real":
        _require(not spec["invented"] and provenance["parameter_status"] != "invented", "Invented model parameters cannot be applied to real evidence.")
        _require(review["status"] == "reviewed" and spec["scope"] == "reviewed_electrical_bench", "Real evidence requires an explicitly reviewed bench model; schema checks do not confer review.")
    else:
        _require(review["status"] in ("synthetic_checked", "reviewed"), "Synthetic model has no admission review.")
    decision = spec["decision"]
    _require(type(decision) is dict and set(decision) == {"units", "source", "actions"} and _nonempty(decision["units"]) and _nonempty(decision["source"]), "A sourced decision model with units is required.")
    _require(type(decision["actions"]) is list and len(decision["actions"]) >= 2, "At least two decision alternatives are required.")
    ids = set()
    for action in decision["actions"]:
        _require(type(action) is dict and set(action) == {"id", "label", "losses"} and _nonempty(action["id"]) and _nonempty(action["label"]), "Each decision alternative requires identity, label and losses.")
        _require(action["id"] not in ids, "Decision identifiers must be unique.")
        ids.add(action["id"])
        _require(type(action["losses"]) is dict and set(action["losses"]) == set(STATES), "Every action needs a loss for every hypothesis.")
        for value in action["losses"].values():
            _finite(value, "Decision loss", 0, 1e12)
    return deepcopy(spec)


def forward_voltage(spec, state, time_seconds=0):
    """Mean physical bus voltage and mean indicated voltage, in volts."""
    _require(state in STATES, "Unknown physical hypothesis.")
    _finite(time_seconds, "Observation time", 0, 1e9)
    params, values = spec["parameters"], spec["hypotheses"][state]
    if values["source_connected"]:
        bus = params["source_voltage_volts"] * params["load_resistance_ohms"] / (values["source_resistance_ohms"] + params["load_resistance_ohms"])
        equation = "Vs * Rload / (Rsource + Rload)"
    else:
        bus = values["initial_bus_voltage_volts"] * math.exp(-time_seconds / (params["load_resistance_ohms"] * params["capacitance_farads"]))
        equation = "Vinitial * exp(-t / (Rload * C))"
    return {"actual_voltage": bus, "indicated_voltage": bus + values["gauge_bias_volts"], "time_seconds": time_seconds, "equation": equation, "unit": "V"}


def _observations(observations):
    _require(type(observations) is list and len(observations) <= 100, "Supply at most 100 observation records; an empty list yields the case-free prior.")
    seen, unique, duplicates = {}, [], []
    for observation in observations:
        _require(type(observation) is dict and {"id", "kind", "value", "unit", "source", "uncertainty"} <= set(observation) and set(observation) <= {"id", "kind", "value", "unit", "source", "uncertainty", "time_seconds", "release_stage", "text"}, "Observation requires identity, kind, voltage, source and uncertainty.")
        _require(_nonempty(observation["id"]) and len(observation["id"]) <= 120, "Observation identifier is required.")
        _require(observation["kind"] in OBSERVATION_KINDS and observation["unit"] == "V", "Unsupported measurement kind or unit; expected volts.")
        _require(_nonempty(observation["source"]), "Each observation requires a source.")
        _finite(observation["value"], "Observed voltage", -1e6, 1e6)
        _finite(observation.get("time_seconds", 0), "Observation time", 0, 1e9)
        uncertainty = observation["uncertainty"]
        _require(type(uncertainty) is dict and set(uncertainty) == {"distribution", "stddev", "source"} and uncertainty["distribution"] == "normal" and _nonempty(uncertainty["source"]), "Supply a sourced Normal measurement uncertainty.")
        _finite(uncertainty["stddev"], "Measurement standard deviation", 1e-9, 1e6)
        oid = observation["id"]
        if oid in seen:
            _require(observation == seen[oid], "A repeated observation ID has conflicting contents.")
            duplicates.append(oid)
            continue
        seen[oid] = deepcopy(observation)
        unique.append(deepcopy(observation))
    return unique, duplicates


def _cdf(value, mean, stddev):
    return 0.5 * math.erfc((mean - value) / (stddev * math.sqrt(2)))


def infer_observations(spec, observations, prior=None, evidence_kind="synthetic"):
    """Solve H from independent voltage likelihoods; recompute from the supplied original prior."""
    model = validate_model(spec, evidence_kind)
    prior = _prior(model["prior"] if prior is None else prior)
    observations, duplicate_ids = _observations(observations)
    arithmetic = []
    log_weights = {}
    for state in STATES:
        log_prior = math.log(prior[state]) if prior[state] else -math.inf
        rows, log_likelihood = [], 0.0
        for obs in observations:
            predicted = forward_voltage(model, state, obs.get("time_seconds", 0))
            mean = predicted["indicated_voltage"] if obs["kind"] == "indicated_voltage" else predicted["actual_voltage"]
            sigma = obs["uncertainty"]["stddev"]
            residual = obs["value"] - mean
            standardized = residual / sigma
            term = -0.5 * standardized * standardized - math.log(sigma) - 0.5 * math.log(2 * math.pi)
            log_likelihood += term
            rows.append({"observation_id": obs["id"], "kind": obs["kind"], "observed": obs["value"], "predicted_mean": mean, "unit": "V", "sigma": sigma, "residual": residual, "standardized_residual": standardized, "log_density": term, "density": math.exp(term), "forward": predicted})
        log_weights[state] = log_prior + log_likelihood
        arithmetic.append({"state": state, "prior": prior[state], "log_prior": log_prior if prior[state] else None, "likelihood_terms": rows, "log_likelihood": log_likelihood, "log_unnormalized_weight": log_weights[state] if prior[state] else None})
    shift = max(log_weights.values())
    _require(math.isfinite(shift), "Every hypothesis has zero prior probability.")
    scaled = {state: math.exp(value - shift) for state, value in log_weights.items()}
    normalizer = math.fsum(scaled.values())
    posterior = {state: value / normalizer for state, value in scaled.items()}
    top_probability = max(posterior.values())
    tied_conditions = sorted(state for state, value in posterior.items() if value == top_probability)
    for row in arithmetic:
        row["scaled_weight"] = scaled[row["state"]]
        row["posterior"] = posterior[row["state"]]
    p = model["parameters"]
    forecast_origin = max((obs.get("time_seconds", 0) for obs in observations), default=0)
    forecast_time = forecast_origin + p["horizon_seconds"]
    by_state = {}
    for state in STATES:
        actual = forward_voltage(model, state, forecast_time)["actual_voltage"]
        probability = _cdf(p["low_voltage_threshold_volts"], actual, p["prediction_stddev_volts"])
        by_state[state] = {"actual_voltage": actual, "probability_below_threshold": probability, "posterior_contribution": posterior[state] * probability}
    outcome = math.fsum(row["posterior_contribution"] for row in by_state.values())
    original_outcome = math.fsum(prior[state] * by_state[state]["probability_below_threshold"] for state in STATES)
    assignments = [{"states": {"condition": state, "future_low_voltage": outcome_state},
                    "posterior_probability": posterior[state] * (by_state[state]["probability_below_threshold"] if outcome_state == "yes" else 1 - by_state[state]["probability_below_threshold"])}
                   for state in STATES for outcome_state in ("yes", "no")]
    maximum = max(item["posterior_probability"] for item in assignments)
    winners = sorted((item for item in assignments if item["posterior_probability"] == maximum), key=lambda item: tuple(sorted(item["states"].items())))
    scenario = {**winners[0], "status": "computed", "tie_count": len(winners), "unique": len(winners) == 1, "method": "enumeration of conditional discrete condition/outcome joint", "meaning": "Most likely modeled discrete condition and future event conditional on observed continuous values, not the safest action."}
    nodes = [{"id": "condition", "label": "Underlying bench condition", "kind": "cause", "states": list(STATES), "prior": prior, "posterior": posterior, "observed_state": None}]
    edges = []
    for obs in observations:
        node_id = "observation:" + obs["id"]
        nodes.append({"id": node_id, "label": obs["kind"].replace("_", " "), "kind": "observation", "value": obs["value"], "unit": "V", "source": obs["source"], "uncertainty": obs["uncertainty"], "states": [], "prior": {}, "posterior": {}, "observed_state": None, "probability_note": "Observed continuous value; densities are not point probabilities."})
        edges.append({"from": "condition", "to": node_id})
    nodes.append({"id": "future_low_voltage", "label": "Bus voltage below threshold at the forecast horizon", "kind": "outcome", "states": ["yes", "no"], "prior": {"yes": original_outcome, "no": 1 - original_outcome}, "posterior": {"yes": outcome, "no": 1 - outcome}, "observed_state": None})
    edges.append({"from": "condition", "to": "future_low_voltage"})
    return {"status": "computed", "model_id": model["model_id"], "model_sha256": model_digest(model), "invented": model["invented"], "evidence_kind": evidence_kind,
            "prior": prior, "posterior": posterior, "observations": observations, "duplicate_ids_ignored": duplicate_ids,
            "diagnosis": {"selected_state": tied_conditions[0], "top_probability": top_probability, "tied_states": tied_conditions, "tie_count": len(tied_conditions), "tie_breaker": "Lexicographically first hypothesis among exactly tied posterior values; proper probability scores do not depend on this tie break."},
            "model_contract": {"physical_counterpart": "Defined DC bench with a source, source resistance, resistive load, capacitor and voltage indicator.",
                               "unknown": "H: healthy, disconnected supply, or biased voltage indicator.",
                               "updated_model_input": "Probability distribution over H; the posterior changes the mixture of forward predictions.",
                               "fixed_assumptions_not_estimated": "Electrical component values and within-hypothesis gauge biases remain fixed declared parameters. This is a finite-state inverse, not an estimate of every circuit parameter.",
                               "outputs": ["Condition posterior", "Physical/indicated voltage by hypothesis", "Future low-voltage probability", "Expected-loss decision"],
                               "equations": deepcopy(model["provenance"]["equations"])},
            "arithmetic": {"hypotheses": arithmetic, "log_weight_shift": shift, "scaled_weights": scaled, "scaled_normalizer": normalizer, "log_evidence_density": shift + math.log(normalizer), "formula": "log w(H) = log prior(H) + sum log Normal(y_i; forward(H,t_i), sigma_i^2); posterior = exp(log w - max log w) / sum exp(log w - max log w).", "density_note": "Gaussian likelihood values are densities with units inverse volts, not probabilities of an exact measured voltage. The normalized hypothesis weights are probabilities.", "duplicate_policy": "Exact repeated IDs ignored; conflicting repeated IDs rejected. Distinct IDs must denote genuinely independent observations."},
            "predictions": {"future_low_voltage_probability": outcome, "prior_future_low_voltage_probability": original_outcome, "forecast_origin_seconds": forecast_origin, "horizon_seconds": p["horizon_seconds"], "forecast_time_seconds": forecast_time, "threshold_volts": p["low_voltage_threshold_volts"], "prediction_stddev_volts": p["prediction_stddev_volts"], "by_state": by_state, "assumption": "No intervention, changed fault, or load change during this horizon."},
            "graph": {"status": "computed", "model_id": model["model_id"], "nodes": nodes, "edges": edges, "most_likely_scenario": scenario, "highlight_states": scenario["states"], "alternatives": assignments},
            "admission": {"review": model["review"], "schema_validated": True, "empirical_calibration_verified_by_software": False},
            "limitations": deepcopy(model["provenance"]["assumptions"])}


def _losses(actions, probabilities, multipliers=None):
    multipliers = multipliers or {}
    exact = {action["id"]: sum((Fraction(str(probabilities[state])) * Fraction(str(action["losses"][state])) for state in STATES), Fraction(0)) * Fraction(str(multipliers.get(action["id"], 1))) for action in actions}
    minimum = min(exact.values())
    ties = sorted(aid for aid, value in exact.items() if value == minimum)
    return {"selected_action": ties[0], "expected_losses": {aid: float(value) for aid, value in exact.items()}, "tied_actions": ties, "tie_count": len(ties)}


def decision_analysis(spec, inference):
    model = validate_model(spec, inference.get("evidence_kind", "synthetic"))
    _require(inference.get("status") == "computed" and inference.get("model_sha256") == model_digest(model), "Decision must use a computed result from exactly this admitted model.")
    posterior = _prior(inference["posterior"])
    actions = model["decision"]["actions"]
    result = _losses(actions, posterior)
    sensitivity = []
    for action in actions:
        for factor in (0.5, 1.0, 2.0):
            varied = _losses(actions, posterior, {action["id"]: factor})
            sensitivity.append({"varied_action": action["id"], "loss_multiplier": factor, **varied})
    labels = {a["id"]: a["label"] for a in actions}
    return {"status": "computed", "model_id": model["model_id"], "model_sha256": model_digest(model), "invented": model["invented"], **result,
            "selected_label": labels[result["selected_action"]], "probabilities": posterior, "basis": "case posterior", "units": model["decision"]["units"],
            "loss_model": deepcopy(model["decision"]), "sensitivity": sensitivity,
            "method": "minimum posterior expected loss; exact decimal-rational arithmetic", "tie_breaker": "Lexicographically first action among exactly tied expected losses.",
            "limitations": [model["decision"]["source"], "Lower expected loss under the declared assumptions is not observed decision benefit or operational validation."]}


def realized_loss(spec, action_id, true_state):
    """Evaluator-only cost lookup; no reference state is used during inference."""
    _require(true_state in STATES, "Unknown reference condition.")
    action = next((a for a in spec["decision"]["actions"] if a["id"] == action_id), None)
    _require(action is not None, "Unknown decision alternative.")
    return action["losses"][true_state]
