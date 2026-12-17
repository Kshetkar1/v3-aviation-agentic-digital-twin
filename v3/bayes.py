"""Small exact discrete Bayesian inference, with explicit model validation."""

from itertools import product
from fractions import Fraction
import math


class BayesianError(ValueError):
    """A model or evidence packet cannot be calculated as supplied."""


def _require(condition, message):
    if not condition:
        raise BayesianError(message)


def validate(model):
    """Return topological nodes; reject incomplete tables and unknown fields."""
    _require(type(model) is dict, "The Bayesian model must be an object.")
    _require(set(model) <= {"model_id", "label", "parameters_source", "invented", "assumptions", "nodes"},
             "Unknown Bayesian model fields.")
    _require(isinstance(model.get("model_id"), str) and bool(model["model_id"]), "Missing model identifier.")
    nodes = model.get("nodes")
    _require(type(nodes) is list and 1 <= len(nodes) <= 12, "A model needs 1–12 nodes.")
    names = [n.get("id") for n in nodes if type(n) is dict]
    _require(len(names) == len(nodes) and all(type(n) is str and n for n in names)
             and len(set(names)) == len(names), "Node identifiers must be unique strings.")
    by_id = dict(zip(names, nodes))
    assignments = 1
    for node in nodes:
        _require(set(node) == {"id", "label", "kind", "states", "parents", "cpt"}, "Unknown or missing node fields.")
        states, parents = node["states"], node["parents"]
        _require(type(states) is list and 2 <= len(states) <= 8 and all(type(s) is str and s for s in states)
                 and len(states) == len(set(states)), "Node states must be unique strings.")
        _require(node["kind"] in {"cause", "observation", "outcome"}, "Unknown node kind.")
        _require(type(parents) is list and all(type(p) is str for p in parents)
                 and len(parents) == len(set(parents)) and all(p in by_id and p != node["id"] for p in parents),
                 "Invalid parent inventory.")
        assignments *= len(states)
    _require(assignments <= 65536, "The model exceeds the exact enumeration limit.")
    ordered, remaining = [], list(nodes)
    while remaining:
        ready = [n for n in remaining if set(n["parents"]) <= {p["id"] for p in ordered}]
        _require(bool(ready), "The Bayesian graph contains a cycle.")
        for node in ready:
            ordered.append(node)
            remaining.remove(node)
    for node in ordered:
        expected = set(product(*(by_id[p]["states"] for p in node["parents"])))
        rows, seen = node["cpt"], set()
        _require(type(rows) is list and len(rows) == len(expected), "A conditional table is incomplete.")
        for row in rows:
            _require(type(row) is dict and set(row) == {"when", "probabilities"}, "Invalid conditional row fields.")
            when, probabilities = row["when"], row["probabilities"]
            _require(type(when) is dict and set(when) == set(node["parents"]), "Wrong parent-state mapping.")
            key = tuple(when[p] for p in node["parents"])
            _require(all(type(v) is str for v in key) and key in expected and key not in seen,
                     "Invalid or duplicate conditional row.")
            seen.add(key)
            _require(type(probabilities) is dict and set(probabilities) == set(node["states"]), "Incomplete state probabilities.")
            values = list(probabilities.values())
            _require(all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in values),
                     "Probabilities must be finite numbers from zero to one.")
            _require(math.isclose(math.fsum(values), 1.0, rel_tol=0, abs_tol=1e-10), "Each probability row must sum to one.")
        _require(seen == expected, "Missing parent combinations.")
    return ordered


def infer(model, evidence, targets=None):
    """Enumerate all joint assignments; evidence is admitted only once."""
    nodes = validate(model)
    by_id = {n["id"]: n for n in nodes}
    _require(type(evidence) is dict and set(evidence) <= set(by_id), "Unknown evidence node.")
    _require(all(type(state) is str and state in by_id[name]["states"] for name, state in evidence.items()),
             "Unknown evidence state.")
    targets = list(by_id) if targets is None else targets
    _require(type(targets) is list and bool(targets) and all(type(name) is str for name in targets) and len(targets) == len(set(targets))
             and all(name in by_id for name in targets), "Unknown target node.")
    weights = {name: {state: Fraction(0) for state in by_id[name]["states"]} for name in targets}
    exact_total = Fraction(0)
    best_exact_weight = None
    best_assignment, best_key, tie_count = None, None, 0
    # Compare complete joint products exactly as finite decimal inputs. This
    # avoids declaring near-but-distinct probabilities tied by a tolerance, or
    # breaking a true product tie merely because multiplication order differs.
    exact_rows = {id(row): {state: Fraction(str(probability))
                            for state, probability in row["probabilities"].items()}
                  for node in nodes for row in node["cpt"]}
    for states in product(*(n["states"] for n in nodes)):
        assignment = dict(zip(by_id, states))
        if any(assignment[name] != state for name, state in evidence.items()):
            continue
        exact_weight = Fraction(1)
        for node in nodes:
            row = next(r for r in node["cpt"] if all(assignment[p] == state for p, state in r["when"].items()))
            exact_weight *= exact_rows[id(row)][assignment[node["id"]]]
        canonical_key = tuple(sorted(assignment.items()))
        if best_exact_weight is None or exact_weight > best_exact_weight:
            best_exact_weight = exact_weight
            best_assignment, best_key, tie_count = dict(assignment), canonical_key, 1
        elif exact_weight == best_exact_weight:
            tie_count += 1
            if canonical_key < best_key:
                best_assignment, best_key = dict(assignment), canonical_key
        exact_total += exact_weight
        for name in targets:
            weights[name][assignment[name]] += exact_weight
    total = float(exact_total)
    _require(math.isfinite(total) and total > 0, "The admitted evidence has zero probability under this model.")
    best_weight = float(best_exact_weight)
    scenario = {
        "status": "computed", "states": best_assignment,
        "joint_probability": best_weight,
        "posterior_probability": float(best_exact_weight / exact_total),
        "evidence_probability": total, "tie_count": tie_count, "unique": tie_count == 1,
        "tie_breaker": "Lexicographically first sorted (node ID, state) assignment among exactly tied joint products.",
        "tie_comparison": "Exact rational products of the supplied finite decimal probabilities.",
        "method": "exact_joint_enumeration",
        "meaning": "Most likely complete modeled assignment conditional on evidence; not a safest action or a chronological event path.",
    }
    unnormalized = {name: {state: float(weight) for state, weight in values.items()}
                    for name, values in weights.items()}
    return {"marginals": {name: {state: float(weight / exact_total) for state, weight in values.items()}
                           for name, values in weights.items()},
            "unnormalized_marginals": unnormalized,
            "arithmetic": {"normalizer_exact": str(exact_total),
                           "state_weights_exact": {name: {state: str(weight) for state, weight in values.items()}
                                                   for name, values in weights.items()},
                           "posterior_exact": {name: {state: str(weight / exact_total) for state, weight in values.items()}
                                               for name, values in weights.items()},
                           "rule": "For each state, sum compatible complete-assignment CPT products, then divide by the evidence normalizer."},
            "evidence_probability": total, "evidence": dict(evidence),
            "method": "exact_joint_enumeration", "most_likely_scenario": scenario}


def graph_projection(model, prior, posterior, evidence, state_labels=None):
    """Expose the complete configured graph from the same inference receipts."""
    from copy import deepcopy

    nodes = validate(model)
    names = {node["id"] for node in nodes}
    _require(set(prior.get("marginals", {})) == names
             and set(posterior.get("marginals", {})) == names,
             "Graph projection requires marginals for every configured node.")
    _require(posterior.get("evidence") == evidence and prior.get("evidence") == {},
             "Graph projection evidence does not match the calculation.")
    state_labels = state_labels or {}
    return {
        "status": "computed", "model_id": model["model_id"],
        "nodes": [{"id": node["id"], "label": node["label"], "kind": node["kind"],
                   "states": deepcopy(node["states"]), "parents": deepcopy(node["parents"]),
                   "state_labels": {state: state_labels.get(state, state.replace("_", " ")) for state in node["states"]},
                   "prior": deepcopy(prior["marginals"][node["id"]]),
                   "posterior": deepcopy(posterior["marginals"][node["id"]]),
                   "observed_state": evidence.get(node["id"]), "cpt": deepcopy(node["cpt"])}
                  for node in nodes],
        "edges": [{"source": parent, "target": node["id"]} for node in nodes for parent in node["parents"]],
        "assumptions": deepcopy(model.get("assumptions", [])),
        "parameters_source": model.get("parameters_source"),
        "most_likely_scenario": deepcopy(posterior.get("most_likely_scenario")),
        "highlight_states": deepcopy(posterior.get("most_likely_scenario", {}).get("states", {})),
        "invented": model.get("invented") is True,
        "limitations": [("The graph and probability tables are explicitly invented, uncalibrated demonstration inputs."
                         if model.get("invented") is True else
                         "The graph uses the supplied parameter sources and review; mathematical validity does not establish empirical calibration."),
                        ("This is the same calculation shown at the numerical specialists and downstream, not independent corroboration."
                         if model.get("invented") is True else
                         "This graph projects the same saved inference result as the answer; it is not independent corroboration."),
                        "A highlighted assignment is a complete joint scenario, not a chronological or safest-action path."],
    }
