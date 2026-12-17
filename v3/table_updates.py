"""Reviewed, event-count Beta/Dirichlet updates, separate from case inference.

No prior strength is guessed. Saved concentrations, not a previous mean given
the original strength again, are carried forward between learning stages.
"""
from copy import deepcopy
from fractions import Fraction
import math

from .model_contracts import digest, model_readiness
from .parameters import ParameterError, validate_parameter_snapshot, _model
from .admission import admit


def _require(condition, message):
    if not condition:
        raise ParameterError(message)


def population_identity(contract):
    return digest({"population": contract["population"], "context": contract["context"]})


def freeze_update_policy(value):
    """Seal an explicit prior approval; no policy or strength is supplied here."""
    fields = {"approved", "reviewer", "scope", "model_contract_sha256", "initial_snapshot_sha256",
              "population_sha256", "source_policy_sha256", "formula", "prior_strengths", "coding_method"}
    _require(type(value) is dict and set(value) in (fields, fields | {"sha256"}), "Invalid update-policy fields.")
    policy = {k: deepcopy(v) for k, v in value.items() if k != "sha256"}
    _require(policy["approved"] is True and policy["formula"] == "beta_dirichlet_event_counts",
             "An approved, supported count-update policy is required.")
    _require(all(type(policy[k]) is str and policy[k].strip() for k in ("reviewer", "scope", "coding_method")),
             "Policy reviewer and scope are required.")
    for key in ("model_contract_sha256", "initial_snapshot_sha256", "population_sha256", "source_policy_sha256"):
        _require(type(policy[key]) is str and len(policy[key]) == 64 and all(c in "0123456789abcdef" for c in policy[key]),
                 "Update policy requires exact source/model identities.")
    strengths = policy["prior_strengths"]
    _require(type(strengths) is dict and strengths and all(type(k) is str and type(s) in (int, float)
             and math.isfinite(s) and s > 0 for k, s in strengths.items()), "Explicit positive policy strengths are required.")
    policy["sha256"] = digest(policy)
    _require("sha256" not in value or value["sha256"] == policy["sha256"], "Update policy content changed.")
    return policy


def policy_admission(snapshot, prior_admission, policy):
    """Create a new declaration under an already approved fixed update policy.

    Transition verification against the actual parent is required separately.
    This does not create empirical calibration or new human approval.
    """
    snapshot = validate_parameter_snapshot(snapshot)
    policy = freeze_update_policy(policy)
    prior = admit(prior_admission)
    _require(model_readiness(snapshot["model_contract"])["status"] == "ready_for_parameter_review",
             "An update policy cannot bypass model-definition review.")
    _require(snapshot["model_contract_sha256"] == policy["model_contract_sha256"]
             and population_identity(snapshot["model_contract"]) == policy["population_sha256"]
             and snapshot["source_context"]["policy_sha256"] == policy["source_policy_sha256"],
             "Updated model, population or source policy differs from the frozen approval.")
    update = snapshot["update_receipt"]
    _require(update is not None and update["method"] == policy["formula"]
             and update["prior_strengths"] == policy["prior_strengths"]
             and update["coding_review"]["method"] == policy["coding_method"],
             "Update rule, coding method or strength changed.")
    parent_id = snapshot["parent_version"]
    sources = prior["review"]["parameter_sources"]
    _require("parameter-snapshot:" + parent_id in sources, "Prior admission does not identify the actual parent snapshot.")
    _require(parent_id == policy["initial_snapshot_sha256"] or
             ("approved-update-policy:" + policy["sha256"] in sources and
              "initial-parameter-snapshot:" + policy["initial_snapshot_sha256"] in sources),
             "Prior admission does not descend from this approved update policy.")
    # The complete graph/state schema is invariant; only reviewed CPT rows change.
    strip = lambda model: [{k: v for k, v in node.items() if k != "cpt"} for node in model["nodes"]]
    _require(strip(prior["model"]) == strip(snapshot["model"]), "An update policy cannot change the model graph or states.")
    package = {"model": deepcopy(snapshot["model"]),
               "review": {"status": "reviewed", "reviewer": "Automated validator under policy approved by " + policy["reviewer"],
                          "scope": policy["scope"] + "; automated policy conformance, not a new human review or empirical calibration.",
                          "parameter_sources": ["parameter-snapshot:" + snapshot["sha256"],
                                                "parent-parameter-snapshot:" + parent_id,
                                                "initial-parameter-snapshot:" + policy["initial_snapshot_sha256"],
                                                "approved-update-policy:" + policy["sha256"]]}}
    admit(package)
    return package


def validate_update_transition(previous, current, eligible_event_ids):
    """Verify an injected updater's child receipt against its actual parent."""
    previous, current = validate_parameter_snapshot(previous), validate_parameter_snapshot(current)
    _require(current["parent_version"] == previous["sha256"] and current["condition"] == "with_history",
             "A learning table update must be a direct child in the history condition.")
    _require(all(current[k] == previous[k] for k in ("model_contract_sha256", "source_context_sha256",
                                                    "initial_source_event_ids", "receipts")),
             "Table update changed the model or initial probability provenance.")
    if previous["update_receipt"] is not None:
        _require(current["update_receipt"]["prior_strengths"] == previous["update_receipt"]["prior_strengths"],
                 "Frozen prior strength changed during an update transition.")
    allowed = set(eligible_event_ids) - set(previous["initial_source_event_ids"])
    old_rows = {r["row_id"]: r for r in previous["rows"]}
    audit = {r["row_id"]: r for r in current["update_receipt"]["arithmetic"]}
    for row in current["rows"]:
        key, states = row["row_id"], set(row["probabilities"])
        prior = old_rows[key]
        old_ids = set(previous.get("counted_rows", {}).get(key, []))
        new_ids = set(current["counted_rows"].get(key, []))
        _require(old_ids <= new_ids and new_ids - old_ids <= allowed,
                 "Table update removed previous events or counted an ineligible event.")
        _require(audit[key]["before"] == prior["probabilities"], "Table update used a different prior row.")
        strength = current["update_receipt"]["prior_strengths"][key]
        expected_alpha = (previous["concentrations"][key] if previous.get("concentrations") else
                          {s: str(Fraction(str(strength)) * Fraction(str(q))) for s, q in prior["probabilities"].items()})
        _require(audit[key]["before_concentrations_exact"] == expected_alpha,
                 "Table update reset or changed prior concentration.")
        counts = dict.fromkeys(states, 0)
        for event_id in new_ids - old_ids:
            assignments = current["coded_events"][event_id]
            _require(all(assignments.get(k) == v for k, v in row["when"].items())
                     and assignments.get(row["node_id"]) in states,
                     "Counted labels do not match their conditional row.")
            counts[assignments[row["node_id"]]] += 1
        _require(counts == audit[key]["accepted_counts"], "Count changes do not match eligible event identities.")
    for event_id, assignments in previous.get("coded_events", {}).items():
        _require(event_id in current["coded_events"] and all(current["coded_events"][event_id].get(k) == v for k, v in assignments.items()),
                 "A table update rewrote a previous event's labels.")
    _require(set(current["coded_events"]) - set(previous.get("coded_events", {})) <= allowed,
             "Unexpected event added to table provenance.")
    return current


def update_parameter_snapshot(snapshot, records, *, prior_strengths, coding_review):
    """Return a new immutable receipt; records contain reviewed learning labels.

    Records: event_id, report_id, partition, population_sha256, reviewed,
    independent_event, assignments. Unknown assignment values are None. The
    same event may contribute at most once to each applicable CPT row, even
    through duplicate reports or later batches. Conflicting revisions require
    explicit recoding/rebuild rather than subtracting or silently replacing.
    """
    snapshot = validate_parameter_snapshot(snapshot)
    contract = snapshot["model_contract"]
    _require(model_readiness(contract)["status"] == "ready_for_parameter_review",
             "Population, observation coding and applicability must be reviewed before count updates.")
    review_keys = {"reviewer", "population_sha256", "method", "prior_strength_basis", "sensitivity_review"}
    _require(type(coding_review) is dict and set(coding_review) == review_keys
             and all(type(v) is str and v.strip() for v in coding_review.values()),
             "Coding review, prior-strength justification and sensitivity review are required.")
    identity = population_identity(contract)
    _require(coding_review["population_sha256"] == identity, "Count population differs from the elicited population.")
    rows = snapshot["rows"]
    row_ids = {r["row_id"] for r in rows}
    _require(type(prior_strengths) is dict and set(prior_strengths) == row_ids,
             "An explicit prior strength is required for every row.")
    _require(all(type(s) in (int, float) and math.isfinite(s) and s > 0 for s in prior_strengths.values()),
             "Prior strengths must be explicit, finite and positive; they are not Jev confidence.")
    previous = snapshot.get("update_receipt")
    if previous is not None:
        _require(previous["prior_strengths"] == prior_strengths,
                 "Frozen prior strengths cannot be reset or changed between batches.")
    concentrations = deepcopy(snapshot.get("concentrations", {}))
    if not concentrations:
        for row in rows:
            _require(all(0 < q < 1 for q in row["probabilities"].values()),
                     "A proper Beta/Dirichlet update requires positive initial concentrations; edge estimates need review, not smoothing.")
            strength = Fraction(str(prior_strengths[row["row_id"]]))
            concentrations[row["row_id"]] = {state: str(strength * Fraction(str(q)))
                                             for state, q in row["probabilities"].items()}
    _require(type(records) is list and len(records) <= 100000, "Learning labels must be a bounded list.")
    nodes = {n["id"]: n for n in contract["nodes"]}
    allowed = set(nodes)
    seen_rows = {key: set(values) for key, values in snapshot.get("counted_rows", {}).items()}
    coded_events = deepcopy(snapshot.get("coded_events", {}))
    initial = set(snapshot["initial_source_event_ids"])
    accepted, rejected = [], []
    counts = {r["row_id"]: {s: 0 for s in r["probabilities"]} for r in rows}
    required = {"event_id", "report_id", "partition", "population_sha256", "reviewed", "independent_event", "assignments"}
    grouped = {}
    for record in records:
        _require(type(record) is dict and set(record) == required, "Invalid learning-label record.")
        _require(all(type(record[k]) is str and bool(record[k].strip()) for k in ("event_id", "report_id", "partition", "population_sha256")),
                 "Learning labels need source and population identities.")
        _require(type(record["reviewed"]) is bool and type(record["independent_event"]) is bool,
                 "Learning-label review flags must be explicit booleans.")
        assignments = record["assignments"]
        _require(type(assignments) is dict and set(assignments) <= allowed,
                 "Unknown variables in the reviewed learning labels.")
        _require(all(v is None or (type(v) is str and v in nodes[k]["states"]) for k, v in assignments.items()),
                 "Unknown learning state; use None for an unavailable observation.")
        grouped.setdefault(record["event_id"], []).append(record)
    for event_id, event_records in grouped.items():
        # Consolidate aliases/reports before counting so order cannot choose a
        # preferred label when two reports of one event conflict.
        merged = {}
        conflict = False
        for record in event_records:
            for node, state in record["assignments"].items():
                if state is not None:
                    if node in merged and merged[node] != state:
                        conflict = True
                    merged[node] = state
        previous_assignments = coded_events.get(event_id, {})
        conflict |= any(node in previous_assignments and previous_assignments[node] != state
                        for node, state in merged.items())
        reason = None
        if conflict:
            reason = "conflicting_event_labels_require_rebuild"
        elif event_id in initial:
            reason = "already_used_in_initial_elicitation"
        elif any(r["partition"] != "learning" for r in event_records):
            reason = "not_learning_partition"
        elif any(r["population_sha256"] != identity for r in event_records):
            reason = "population_mismatch"
        elif any(not r["reviewed"] or not r["independent_event"] for r in event_records):
            reason = "unreviewed_or_not_independent"
        if reason:
            rejected.append({"event_id": event_id, "reason": reason,
                             "report_ids": [r["report_id"] for r in event_records]})
            continue
        row_hits = []
        for row in rows:
            row_id = row["row_id"]
            if event_id in seen_rows.get(row_id, set()):
                continue
            if row["node_id"] not in merged or any(merged.get(k) != v for k, v in row["when"].items()):
                continue
            state = merged[row["node_id"]]
            counts[row_id][state] += 1
            seen_rows.setdefault(row_id, set()).add(event_id)
            row_hits.append({"row_id": row_id, "state": state})
        if row_hits:
            coded_events[event_id] = {**previous_assignments, **merged}
            accepted.append({"event_id": event_id, "report_ids": sorted({r["report_id"] for r in event_records}),
                             "rows": row_hits, "duplicate_reports_collapsed": len(event_records) - 1})
        else:
            rejected.append({"event_id": event_id, "reason": "no_new_complete_row_labels"})
    result = deepcopy(snapshot)
    arithmetic = []
    for row in result["rows"]:
        row_id = row["row_id"]
        before = dict(row["probabilities"])
        old_alpha = {s: Fraction(a) for s, a in concentrations[row_id].items()}
        new_alpha = {s: a + counts[row_id][s] for s, a in old_alpha.items()}
        denominator = sum(new_alpha.values(), Fraction(0))
        if sum(counts[row_id].values()):
            row["probabilities"] = {s: float(a / denominator) for s, a in new_alpha.items()}
        concentrations[row_id] = {s: str(a) for s, a in new_alpha.items()}
        arithmetic.append({"row_id": row_id, "before": before, "accepted_counts": counts[row_id],
                           "before_concentrations_exact": {s: str(a) for s, a in old_alpha.items()},
                           "after_concentrations_exact": concentrations[row_id],
                           "denominator_exact": str(denominator), "after": deepcopy(row["probabilities"]),
                           "expression": "(previous concentration[state] + eligible unique-event count[state]) / sum(new concentrations)",
                           "changed": bool(sum(counts[row_id].values()))})
    result.update({"status": "experimental_count_updated_parameters", "parent_version": snapshot["sha256"],
                   "concentrations": concentrations,
                   "counted_rows": {k: sorted(v) for k, v in seen_rows.items()},
                   "coded_events": coded_events, "counted_event_ids": sorted(coded_events),
                   "update_receipt": {"method": "beta_dirichlet_event_counts", "prior_strengths": deepcopy(prior_strengths),
                                      "coding_review": deepcopy(coding_review), "accepted": accepted,
                                      "rejected": rejected, "arithmetic": arithmetic,
                                      "scientifically_admitted": False}})
    result["model"] = _model(contract, result["rows"])
    limitation = ("Count updates use reviewed conditional-row Beta/Dirichlet priors. "
                  "Inference with table means does not integrate full parameter uncertainty.")
    if limitation not in result["limitation"]:
        result["limitation"] += " " + limitation
    result.pop("sha256")
    result["sha256"] = digest(result)
    validate_parameter_snapshot(result)
    return result
