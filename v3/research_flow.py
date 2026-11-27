"""Observable actor flow for a controlled synthetic research experiment.

All actor text/estimates here are scripted. The physical inverse and decision
calculations are executed by research_model, never by fabricated model calls.
"""
from copy import deepcopy
import hashlib
import json
import math

from .engine import ROLES, candidate_handoff


LABELS = {"healthy": "healthy bench circuit", "supply_fault": "supply-path fault",
          "indication_fault": "indication bias"}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _prior(knowledge, model):
    value = knowledge.get("prior", model.get("prior"))
    if type(value) is not dict or set(value) != set(LABELS):
        raise ValueError("Research knowledge needs an explicit prior over the three declared bench states.")
    if any(type(p) not in (int, float) or not math.isfinite(p) or p < 0 for p in value.values()):
        raise ValueError("Research priors must be finite nonnegative probabilities.")
    if not math.isclose(sum(value.values()), 1, abs_tol=1e-10):
        raise ValueError("Research priors must sum to one.")
    return deepcopy(value)


def run_stage(model, observations, knowledge, condition, case_label, previous_stage=None):
    from .research_model import validate_model, infer_observations, decision_analysis

    model = validate_model(model, evidence_kind="synthetic")
    if condition not in ("without_history", "with_history"):
        raise ValueError("Unknown research condition.")
    if type(knowledge) is not dict or knowledge.get("synthetic") is not True:
        raise ValueError("This scripted actor flow is only for explicitly synthetic research knowledge.")
    sources = deepcopy(knowledge.get("sources", []))
    if condition == "without_history" and sources:
        raise ValueError("The no-history arm cannot receive historical sources.")
    if previous_stage is not None and (previous_stage.get("condition") != condition or
                                       previous_stage.get("case_label") != case_label):
        raise ValueError("Previous case state belongs to a different case or condition.")
    prior = _prior(knowledge, model)
    inference = infer_observations(model, observations, prior=prior, evidence_kind="synthetic")
    decision = decision_analysis(model, inference)
    events = []

    def record(stage, actor, inputs, output, status="completed"):
        entry = {"id": "event-" + str(len(events) + 1), "stage": stage,
                 "actor": actor, "status": status, "input": deepcopy(inputs),
                 "output": deepcopy(output), "provider_calls": 0,
                 "execution_mode": "scripted_synthetic"}
        events.append(entry)
        return entry["id"]

    version = knowledge.get("version", _digest(knowledge))
    context = {"version": version, "sources": sources, "prior": prior,
               "role_states": deepcopy(knowledge.get("role_states", {})),
               "shared_references": deepcopy(knowledge.get("shared_references", knowledge.get("references", [])))}
    record("case_memory", "Saved research state", {
        "case_label": case_label, "condition": condition, "observations": observations,
        "previous_stage": previous_stage is not None, "historical_knowledge_version": version},
        {"prior_source": "original arm knowledge prior", "old_evidence_reapplied": False})
    # Neither router receives treatment-specific history. Selection is therefore
    # matched, while both independently authored decisions remain inspectable.
    route_input = {"observations": observations, "available_roles": ROLES,
                   "shared_references": context["shared_references"],
                   "history_access_for_routing": False}
    routes = [
        {"actor": "Fable (scripted synthetic)", "selected_roles": ["electrical", "maintenance"],
         "reason": "Voltage observations concern the supply path and investigation evidence."},
        {"actor": "Astra (scripted synthetic)", "selected_roles": ["electrical", "avionics"],
         "reason": "Compare the electrical supply with instrument-indication explanations."}]
    for route in routes:
        record("coordinate", route["actor"], route_input, route)
    selected_roles = ["electrical", "avionics", "maintenance", "general"]
    routing = {"decisions": routes, "selected_roles": selected_roles,
               "policy": "Union of both history-blind routing decisions, plus general; matched between arms."}
    receipt_id = "inverse-" + _digest({"model": model, "prior": prior, "observations": observations})[:20]
    record("specialist_inverse", "Exact physical-model inverse", {
        "model_id": inference.get("model_id"), "prior": prior, "observations": observations},
        {"receipt_id": receipt_id, "inference": inference}, status="computed")
    observations_text = [f"{entry['kind'].replace('_', ' ')}: {entry['value']:g} {entry['unit']}"
                         for entry in observations]
    previous_by_role = {entry["role"]: entry["after"]
                        for entry in (previous_stage or {}).get("specialist_updates", [])}
    updates, assessments = [], []
    for role in ROLES:
        role_id = role["id"]
        prior_role = deepcopy(context["role_states"].get(role_id, {}))
        before = deepcopy(previous_by_role.get(role_id, {
            "role": role_id, "observations": [], "hypotheses": [],
            "knowledge": prior_role, "knowledge_version": version, "posterior": prior}))
        after = deepcopy(before)
        active = role_id in selected_roles
        if active:
            after.update({"role": role_id, "observations": observations_text,
                          "hypotheses": [LABELS[name] for name in LABELS],
                          "knowledge": prior_role, "knowledge_version": version,
                          "posterior": deepcopy(inference["posterior"]),
                          "shared_inverse_receipt_id": receipt_id})
            assessment = {"role": role_id, "perspective": role["perspective"],
                          "observations": observations_text,
                          "hypotheses": [f"{label} remains a modeled alternative." for label in LABELS.values()],
                          "missing_information": ["The true condition is hidden until evaluation.",
                                                  "Bench assumptions do not establish aircraft applicability."],
                          "knowledge_version": version, "knowledge": prior_role}
            assessments.append(assessment)
            record("specialist", "Astra / " + role["label"] + " (scripted synthetic)", {
                "observations": observations, "knowledge": prior_role,
                "before": before, "shared_inverse_receipt_id": receipt_id}, assessment)
        updates.append({"role": role_id, "before": before, "after": after,
                        "evidence": deepcopy(observations) if active else [],
                        "status": "updated" if active else "unchanged",
                        "changes": ["Admitted observations update the current case; historical knowledge stays frozen."]
                                   if active else ["Not routed; the earlier state is retained."]})
    statements = {
        "healthy": "The bench circuit could be healthy, with the observed deviation explained by measurement uncertainty.",
        "supply_fault": "A supply-path fault could explain the reported voltage observations.",
        "indication_fault": "An instrument indication bias could explain the reported voltage observations."}
    candidates = [{"id": name, "statement": statements[name], "evidence": observations_text,
                   "status": "hypothesis"} for name in LABELS]
    record("synthesize", "Astra (scripted synthetic)", {"assessments": assessments},
           {"candidates": candidates})
    # These illustrative proposition estimates are neither posterior probabilities
    # nor inputs to the likelihood/CPT. Retain every candidate regardless of score.
    scores = {"healthy": 0.35, "supply_fault": 0.65, "indication_fault": 0.60}
    rankings = [{**candidate, "score": scores[candidate["id"]],
                 "source": "scripted illustrative Jev-role estimate; uncalibrated"} for candidate in candidates]
    rankings = sorted(rankings, key=lambda candidate: (-candidate["score"], candidate["id"]))
    selected = deepcopy(rankings)
    handoff = candidate_handoff(rankings)
    record("jev", "Jev (scripted synthetic)", {"candidates": candidates}, {"rankings": rankings,
           "selected": selected, "candidate_handoff": handoff, "affects_numerical_inference": False})
    before_text = "Candidate explanations from the scripted actors: " + " ".join(
        candidate["statement"] for candidate in selected) + " These are hypotheses, not verified conditions."
    encoding = {"actor": "Astra (scripted synthetic)", "observations": deepcopy(observations),
                "model_id": inference.get("model_id"), "observed_hypotheses": [],
                "forwarded_candidate_ids": list(handoff["forwarded_ids"]),
                "meaning": "Only measured evidence is encoded; proposed causes and Jev scores are not observations."}
    record("encode", encoding["actor"], {"observations": observations, "model": model,
           "selected_hypotheses": deepcopy(selected), "candidate_handoff": handoff}, encoding)
    record("bayesian", "Exact physical-model calculation", {"reuse_receipt_id": receipt_id},
           inference, status="computed")
    diagnosis = inference["diagnosis"]
    winner = diagnosis["selected_state"]
    def displayed_probability(value):
        rendered = format(value, ".12g")
        return "less than 1" if value < 1 and rendered == "1" else rendered

    values = "; ".join(f"{LABELS[state]} {displayed_probability(probability)}"
                       for state, probability in inference["posterior"].items())
    prediction = inference.get("predictions", {})
    risk = prediction.get("future_low_voltage_probability")
    forecast = (f" The modeled future low-voltage probability is {displayed_probability(risk)}."
                if isinstance(risk, (float, int)) else " See the saved future-state calculation for the forecast.")
    conclusion = (f"{LABELS[winner]} is the leading modeled explanation. " if diagnosis["tie_count"] == 1
                  else "The leading explanations are tied: " + ", ".join(LABELS[s] for s in diagnosis["tied_states"]) + ". ")
    after_text = ("Under the synthetic bench model, " + conclusion +
                  f"Posterior probabilities: {values}." + forecast +
                  " These results depend on the stated physical assumptions and are not aircraft operating guidance.")
    record("decode", "Astra (scripted synthetic)", {"inference": inference}, {"text": after_text})
    record("decision", "Expected-loss calculation", {"inference": inference}, decision, status="computed")
    result = {"status": "completed", "synthetic": True, "execution_mode": "scripted_synthetic",
            "provider_calls": 0, "case_label": case_label, "condition": condition,
            "observations": deepcopy(observations), "learning_context": context,
            "routing": routing, "events": events, "specialist_updates": updates,
            "assessments": assessments, "synthesis": {"candidates": candidates},
            "rankings": rankings, "selected": selected, "candidate_handoff": handoff, "encoding": encoding,
            "before": {"text": before_text}, "after": {"text": after_text},
            "inference": inference, "bayesian": inference, "decision": decision,
            "shared_inverse_receipt_id": receipt_id,
            "limitations": ["Actor responses and Jev estimates are scripted, not live provider responses.",
                            "The physical model, data and loss assumptions are synthetic teaching examples.",
                            "Historical parameter learning and current-case conditioning are different operations."]}
    from .outcomes import summarize_outcomes
    result["outcomes"] = summarize_outcomes(result)
    return result
