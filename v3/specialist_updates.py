"""Case-free specialist snapshots and explicit evidence-driven state updates.

Only two configured demo perspectives have numerical targets. Other updates
record observations and hypotheses without inventing priors or claiming that
language-model weights were trained.
"""

from copy import deepcopy
import hashlib
import json

from .bayes import BayesianError, infer


NUMERICAL_TARGETS = {"electrical": "electrical_fault", "avionics": "indication_fault"}
SHARED_LIMITATION = ("The specialist inverse and downstream Bayesian view reuse the same model and observation receipt. "
                     "They are not independent evidence or corroborating calculations.")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def freeze_baselines(roles, actor, mode, model):
    """This function intentionally accepts no narrative or historical reports."""
    prior = infer(model, {}) if mode == "demo" else None
    model_hash = _digest(model) if mode == "demo" else None
    prior_id = _digest({"model_sha256": model_hash, "evidence": {}, "calculation": prior}) if prior else None
    baselines = []
    for role in roles:
        target = NUMERICAL_TARGETS.get(role["id"])
        numerical = {"status": "unavailable", "target": target, "prior": None, "posterior": None,
                     "model_id": None, "parameters_source": None,
                     "method": "No reviewed numerical starting model is configured for this role.",
                     "details": {"phase": "before_current_narrative", "evidence": {}, "current_case_received": False}}
        if mode == "demo" and target:
            numerical.update({"status": "computed", "prior": prior["marginals"]["cause"][target],
                              "model_id": model["model_id"], "parameters_source": model["parameters_source"],
                              "method": "Exact prior marginal from the explicitly invented model; no case-conditioned posterior yet.",
                              "details": {"phase": "prior_only", "evidence": {}, "current_case_received": False,
                                          "prior_receipt_id": prior_id, "target_node": "cause",
                                          "all_alternative_priors": deepcopy(prior["marginals"]["cause"])}})
        baselines.append({"role": role["id"], "actor": actor,
                          "snapshot_phase": "before_current_narrative", "current_case_received": False,
                          "perspective": role["perspective"], "observations": [], "hypotheses": [],
                          "numerical": numerical})
    return baselines, prior, {"model_sha256": model_hash, "prior_receipt_id": prior_id}


def fixed_demo_evidence(narrative):
    """The admitted observations in the one fixed invented demo, once each."""
    mappings = [
        {"node": "warning", "state": "yes", "source_quote": "charging-system warning illuminates"},
        {"node": "low_voltage", "state": "yes", "source_quote": "bus-voltage indication falls below its normal range"},
    ]
    if any(entry["source_quote"] not in narrative for entry in mappings):
        raise BayesianError("The fixed demo evidence cannot be found in the narrative.")
    return {entry["node"]: entry["state"] for entry in mappings}, mappings


def inverse_receipt(model, prior, prior_metadata, evidence, mapping):
    """Compute the full posterior once, retaining every alternative."""
    posterior = infer(model, evidence)
    content = {
        "status": "computed", "model_id": model["model_id"],
        "model_sha256": prior_metadata["model_sha256"],
        "prior_receipt_id": prior_metadata["prior_receipt_id"],
        "parameters_source": model["parameters_source"], "invented": True,
        "evidence": deepcopy(evidence), "mapping": deepcopy(mapping),
        "prior_calculation": deepcopy(prior), "posterior_calculation": deepcopy(posterior),
        "method": "exact_joint_enumeration", "inverse_problem": "Infer the latent toy cause category from reported warning and voltage outputs.",
        "evidence_application_count": 1, "independent_corroboration": False,
        "limitations": [SHARED_LIMITATION, "The toy tables are not calibrated aviation probabilities or learned physical parameters."]}
    return {"receipt_id": _digest(content), **content}


def update_specialist(baseline, assessment, mode, receipt=None):
    """A saved before snapshot is copied, never rewritten with later evidence."""
    before = deepcopy(baseline)
    after = deepcopy(baseline)
    after.update({"snapshot_phase": "after_current_narrative", "current_case_received": True,
                  "observations": deepcopy(assessment["observations"]), "hypotheses": deepcopy(assessment["hypotheses"])})
    numerical = after["numerical"]
    numerical["details"].update({"phase": "after_current_narrative", "current_case_received": True})
    changes = []
    if after["observations"]:
        changes.append("The specialist state now records the quoted current observations.")
    if after["hypotheses"]:
        changes.append("The specialist state now records its proposed explanations, kept separate from observations.")
    limitations = ["This is an update to the saved reasoning/evidence state, not training or modification of model weights."]
    target = numerical["target"]
    if mode == "demo" and target:
        if receipt is None:
            raise BayesianError("The demo numerical specialist requires its shared inference receipt.")
        posterior = receipt["posterior_calculation"]
        numerical.update({"status": "computed", "posterior": posterior["marginals"]["cause"][target],
                          "method": "Bayesian inverse: condition the invented latent cause category on the admitted reported outputs, marginalizing all alternatives.",
                          "details": {"phase": "posterior", "current_case_received": True,
                                      "target_node": "cause", "evidence": deepcopy(receipt["evidence"]),
                                      "source_mapping": deepcopy(receipt["mapping"]), "receipt_id": receipt["receipt_id"],
                                      "prior_receipt_id": receipt["prior_receipt_id"],
                                      "all_alternative_priors": deepcopy(receipt["prior_calculation"]["marginals"]["cause"]),
                                      "all_alternative_posteriors": deepcopy(posterior["marginals"]["cause"]),
                                      "unnormalized_alternative_weights": deepcopy(posterior["unnormalized_marginals"]["cause"]),
                                      "normalizer": posterior["evidence_probability"],
                                      "target_weight": posterior["unnormalized_marginals"]["cause"][target],
                                      "equation": "P(target | observations) = target joint weight / sum of all alternative joint weights",
                                      "same_receipt_as_downstream": True, "evidence_application_count": 1}})
        changes.append("The explicitly invented prior is updated to the computed posterior from the same admitted observations.")
        limitations.extend(receipt["limitations"])
        method = "Qualitative state update plus an exact invented-model Bayesian inverse."
    else:
        numerical.update({"status": "unavailable", "prior": None, "posterior": None})
        if mode == "live":
            limitations.append("This live specialist has no configured role-specific numerical mapping. Any admitted downstream Bayesian model is evaluated separately; no specialist inverse result is claimed here.")
        else:
            limitations.append("This role has a qualitative state update; no numerical inverse model is configured for it.")
        method = "Qualitative observation and hypothesis state update; no numerical inverse is claimed."
    changed = bool(changes)
    return {"role": baseline["role"], "actor": baseline["actor"],
            "status": "updated" if changed else "unchanged", "before": before, "after": after,
            "evidence": deepcopy(assessment["observations"]), "changes": changes or ["No new supported specialist state was recorded."],
            "method": method, "limitations": limitations}
