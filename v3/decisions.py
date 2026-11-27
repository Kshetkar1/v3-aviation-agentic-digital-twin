"""Explicit invented-loss decisions; no operational aviation recommendations."""

from copy import deepcopy
from fractions import Fraction
import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class DecisionError(ValueError):
    pass


def demo_loss_model():
    return json.loads((ROOT / "config/demo_decision.json").read_text())


def unavailable_decision():
    return {"status": "unavailable", "selected_action": None, "selected_label": None,
            "expected_losses": {}, "probabilities": {}, "basis": None, "units": None,
            "model_id": None, "loss_model_id": None, "method": None, "tie_count": None,
            "limitations": ["A reviewed numerical model and an applicable reviewed loss matrix are required for live decisions.",
                            "No operational flight instruction is produced."]}


def expected_loss_decision(probabilities, model_id, basis, loss_model=None):
    losses = demo_loss_model() if loss_model is None else loss_model
    if type(losses) is not dict or losses.get("invented") is not True:
        raise DecisionError("This path accepts only the explicitly invented research loss model.")
    states = losses.get("states")
    if type(states) is not list or not states or len(states) != len(set(states)):
        raise DecisionError("Decision states must be explicit and unique.")
    if type(probabilities) is not dict or set(probabilities) != set(states):
        raise DecisionError("Decision probabilities must cover exactly the declared model states.")
    values = list(probabilities.values())
    if not all(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1 for value in values):
        raise DecisionError("Decision probabilities must be finite and bounded.")
    if not math.isclose(math.fsum(values), 1, rel_tol=0, abs_tol=1e-10):
        raise DecisionError("Decision probabilities must sum to one.")
    actions = losses.get("actions")
    if type(actions) is not list or not actions:
        raise DecisionError("Decision alternatives are missing.")
    exact, labels = {}, {}
    for action in actions:
        if type(action) is not dict or set(action) != {"id", "label", "losses"}:
            raise DecisionError("Decision actions need an ID, label and complete loss row.")
        aid = action["id"]
        if type(aid) is not str or not aid or aid in exact or type(action["label"]) is not str:
            raise DecisionError("Decision action IDs must be unique.")
        row = action["losses"]
        if type(row) is not dict or set(row) != set(states) or not all(
                type(value) in (int, float) and math.isfinite(value) and value >= 0 for value in row.values()):
            raise DecisionError("Every action requires a finite nonnegative loss for every state.")
        exact[aid] = sum((Fraction(str(probabilities[state])) * Fraction(str(row[state])) for state in states), Fraction(0))
        labels[aid] = action["label"]
    minimum = min(exact.values())
    tied = sorted(aid for aid, loss in exact.items() if loss == minimum)
    selected = tied[0]
    return {"status": "computed", "selected_action": selected, "selected_label": labels[selected],
            "expected_losses": {aid: float(value) for aid, value in exact.items()},
            "probabilities": deepcopy(probabilities), "basis": basis, "units": losses["units"],
            "model_id": model_id, "loss_model_id": losses["model_id"], "loss_model": deepcopy(losses),
            "method": "minimum_expected_loss", "tie_count": len(tied),
            "tied_actions": tied, "tie_breaker": "Lexicographically first action ID among exact expected-loss ties.",
            "limitations": [losses["source"], "These are research evidence-review alternatives, not operational flight instructions.",
                            "A different loss matrix can change the selected alternative even with the same probabilities."]}


def compare_decisions(previous, updated, previous_stage_id=None):
    if previous.get("status") != "computed" or updated.get("status") != "computed":
        return {"status": "unavailable", "previous_stage_id": previous_stage_id,
                "previous_decision": deepcopy(previous), "updated_decision": deepcopy(updated),
                "action_changed": None, "expected_loss_deltas": {}, "probability_changes": [],
                "summary": "A numerical decision comparison is unavailable because a reviewed live decision model is absent."}
    if (previous.get("loss_model_id") != updated.get("loss_model_id")
            or previous.get("loss_model") != updated.get("loss_model")
            or set(previous["expected_losses"]) != set(updated["expected_losses"])):
        raise DecisionError("Decision comparisons must use the same alternatives and loss model.")
    states = list(previous["probabilities"])
    if set(states) != set(updated["probabilities"]):
        raise DecisionError("Decision comparisons must use the same model states.")
    changed = previous["selected_action"] != updated["selected_action"]
    return {"status": "compared", "previous_stage_id": previous_stage_id,
            "previous_decision": deepcopy(previous), "updated_decision": deepcopy(updated),
            "action_changed": changed,
            "expected_loss_deltas": {aid: updated["expected_losses"][aid] - previous["expected_losses"][aid]
                                     for aid in previous["expected_losses"]},
            "probability_changes": [{"state": state, "previous": previous["probabilities"][state],
                                     "updated": updated["probabilities"][state],
                                     "delta": updated["probabilities"][state] - previous["probabilities"][state]} for state in states],
            "summary": ("The invented-loss research choice changed from " + previous["selected_label"] + " to " + updated["selected_label"] + ".")
                       if changed else "The invented-loss research choice remains " + updated["selected_label"] + "."}
