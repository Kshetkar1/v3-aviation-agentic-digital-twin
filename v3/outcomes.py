"""Plain-language outcomes derived only from saved observations and calculations.

This module never calls a provider, invents a causal label for a statement score,
or interprets an unspecified outcome node as a future forecast.
"""
from copy import deepcopy
import math


def _probability(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1


def _distribution(value):
    return (type(value) is dict and bool(value) and all(type(k) is str and _probability(p) for k, p in value.items())
            and math.isclose(sum(value.values()), 1, abs_tol=1e-9))


def _number(value):
    rendered = format(value, ".12g")
    return "less than 1" if 0 < value < 1 and rendered == "1" else rendered


def _strings(value):
    return [item for item in value if type(item) is str and item.strip()] if type(value) is list else []


def _dict(value):
    return value if type(value) is dict else {}


def _observations(run):
    observations = []
    assessments = run.get("assessments", [])
    for assessment in assessments if type(assessments) is list else []:
        if type(assessment) is dict:
            observations.extend(_strings(assessment.get("observations")))
    saved = run.get("observations", [])
    for item in saved if type(saved) is list else []:
        if type(item) is str:
            observations.append(item)
        elif type(item) is dict:
            if type(item.get("text")) is str:
                observations.append(item["text"])
            elif all(key in item for key in ("kind", "value", "unit")) and type(item["kind"]) is str:
                observations.append(f"{item['kind'].replace('_', ' ')}: {item['value']} {item['unit']}")
    return list(dict.fromkeys(observations))


def _candidates(run):
    """Retain every scored statement, including statements that are not causes."""
    synthesis = _dict(run.get("synthesis"))
    candidates = synthesis.get("candidates", [])
    rankings = run.get("rankings", [])
    if type(rankings) is not list:
        rankings = []
    if type(candidates) is not list:
        candidates = []
    by_id = {item.get("id"): item for item in rankings if type(item) is dict and type(item.get("id")) is str}
    source = candidates or rankings or run.get("selected", [])
    result = []
    if type(source) is not list:
        return result
    for item in source:
        if type(item) is not dict or type(item.get("statement")) is not str:
            continue
        ranked = by_id.get(item.get("id"), item)
        score = ranked.get("score")
        result.append({"id": item.get("id"), "statement": item["statement"],
                       "evidence": _strings(item.get("evidence")),
                       "jev_estimate": score if _probability(score) else None,
                       "status": "tentative_statement"})
    return result


def _cause_nodes(calculation):
    nodes = _dict(calculation.get("graph")).get("nodes", [])
    if type(nodes) is not list:
        return []
    return [node for node in nodes if type(node) is dict and node.get("kind") == "cause"
            and _distribution(node.get("posterior"))]


def _discrete_forecast(calculation, task=None):
    """Validate explicit numeric or event-defined horizon without inventing one."""
    contract = _dict(calculation.get("forecast_contract"))
    horizon, description = contract.get("horizon_seconds"), contract.get("horizon_text")
    origin, targets = contract.get("origin"), contract.get("targets")
    numeric = type(horizon) in (int, float) and math.isfinite(horizon) and horizon > 0
    event_defined = type(description) is str and bool(description.strip()) and len(description) <= 10000
    # Two competing horizon definitions are not silently resolved.
    if (numeric == event_defined or (event_defined and "horizon_seconds" in contract)
            or type(origin) is not str or not origin.strip() or len(origin) > 10000
            or type(targets) is not list or not targets):
        return None
    if event_defined and type(task) is dict:
        if (task.get("task_type") != "prognosis" or task.get("observation_cutoff") != origin
                or task.get("forecast_horizon") != description):
            return None
    marginals = _dict(calculation.get("target_marginals"))
    nodes = _dict(calculation.get("graph")).get("nodes", [])
    graph = {node.get("id"): node for node in nodes if type(node) is dict} if type(nodes) is list else {}
    values, statements = {}, []
    for target in targets:
        if type(target) is not dict or set(target) != {"node_id", "state", "event"}:
            return None
        node, state, event = target.get("node_id"), target.get("state"), target.get("event")
        distribution = marginals.get(node) if type(node) is str else None
        if (not _distribution(distribution) or type(state) is not str or state not in distribution
                or type(event) is not str or not event.strip() or len(event) > 10000):
            return None
        # New event-defined contracts must identify an actual outcome node.
        # Legacy numeric contracts remain readable without a saved projection.
        if event_defined and (node not in graph or graph[node].get("kind") != "outcome"
                              or graph[node].get("posterior") != distribution):
            return None
        key = node + ":" + state
        if key in values:
            return None
        values[key] = distribution[state]
        when = (" during the declared horizon (" + description + "), from " + origin
                if event_defined else " at " + _number(horizon) + " seconds from " + origin)
        statements.append(event + when + " has modeled probability " + _number(distribution[state]) + ".")
    return {"probabilities": values, "statements": statements,
            "horizon": ({"kind": "event_defined", "description": description, "origin": origin}
                        if event_defined else {"seconds": horizon, "origin": origin})}


def _with_final_explanation(outcomes, run):
    """Enrich prose only after the saved bounded review accepted the draft."""
    review = _dict(run.get("final_review"))
    draft = _dict(run.get("final_explanation"))
    if review.get("status") != "accepted" or run.get("status") != "completed":
        return outcomes
    for section in ("diagnosis", "prognosis"):
        prose = _dict(draft.get(section))
        summary = prose.get("summary")
        if type(summary) is not str or not summary.strip():
            continue
        extra = []
        if section == "diagnosis":
            explanations = prose.get("explanations", [])
            for item in explanations if type(explanations) is list else []:
                if type(item) is dict and type(item.get("reasoning")) is str:
                    extra.append(item["reasoning"])
        outcomes[section]["statements"] = list(dict.fromkeys([summary, *extra, *outcomes[section]["statements"]]))
        outcomes[section]["explanation_source"] = "Astra final writer; Fable bounded review accepted"
        outcomes[section]["review_status"] = "accepted"
        outcomes[section]["limitations"] = list(dict.fromkeys(outcomes[section]["limitations"] + _strings(prose.get("limitations"))))
    return outcomes


def summarize_outcomes(run):
    """Return diagnosis and prognosis summaries without modifying a saved run.

    An optional discrete-model forecast contract must explicitly declare
    ``horizon_seconds``, ``origin``, and ``targets`` (node_id/state/event), and
    the target probabilities must exist in the computed target_marginals.
    A generic ``kind=outcome`` node alone never satisfies that contract.
    """
    if type(run) is not dict:
        run = {}
    candidates = _candidates(run)
    diagnosis = {"status": "tentative" if candidates else "unavailable",
                 "label": "Tentative explanations and statement estimates" if candidates else "Diagnosis unavailable",
                 "statements": ["The saved candidate statements are possible explanations or reported statements, not confirmed causes."] if candidates else ["No completed diagnostic calculation or candidate assessment is available."],
                 "observations": _observations(run), "candidates": candidates,
                 "probabilities": {}, "basis": "Saved specialist observations, synthesis candidates and Jev statement estimates only.",
                 "limitations": ["Jev estimates score statements; the highest-scored statement is not automatically a diagnosis.",
                                 "Reported observations, proposed causes and numerical model probabilities are distinct."]}
    prognosis = {"status": "unavailable", "label": "Prognosis not calculated",
                 "statements": ["No saved calculation defines both a future event and a forecast time horizon."],
                 "probabilities": {}, "horizon": None,
                 "basis": "An explicit future-event model and time horizon are required.",
                 "limitations": ["A current fault hypothesis, a Jev score or a generic outcome node does not establish what happens next."]}
    calculation = _dict(run.get("inference")) or _dict(run.get("bayesian"))
    complete = run.get("status") in (None, "completed") and calculation.get("status") == "computed"
    invented = run.get("synthetic") is True or run.get("mode") == "demo" or calculation.get("invented") is True
    if invented:
        warning = "Invented demonstration: these results are conditional on synthetic data/model assumptions, not validated aircraft results."
        diagnosis["limitations"].append(warning)
        prognosis["limitations"].append(warning)
    elif calculation.get("status") == "computed":
        warning = "Calculated under the supplied model and declared review; software does not establish empirical calibration or physical validity."
        diagnosis["limitations"].append(warning)
        prognosis["limitations"].append(warning)
    if not complete:
        if run.get("status") not in (None, "completed"):
            diagnosis["limitations"].append("The saved run did not complete; these are partial assessments only.")
            prognosis["limitations"].append("The saved run did not complete.")
        if calculation.get("reason"):
            prognosis["limitations"].append(str(calculation["reason"]))
        return _with_final_explanation({"diagnosis": diagnosis, "prognosis": prognosis}, run)

    nodes = _cause_nodes(calculation)
    # Older saved toy runs retain the cause posterior and explicit state labels
    # even if a graph projection was not stored.
    if not nodes and calculation.get("model_id") == "invented-electrical-v1" and _distribution(calculation.get("posterior")):
        nodes = [{"id": "cause", "label": "Toy explanatory category", "posterior": calculation["posterior"],
                  "state_labels": calculation.get("state_labels", {})}]
    if nodes:
        probabilities, statements = {}, []
        for node in nodes:
            labels = _dict(node.get("state_labels"))
            for state, probability in node["posterior"].items():
                key = state if len(nodes) == 1 else str(node.get("id")) + ":" + state
                probabilities[key] = probability
            maximum = max(node["posterior"].values())
            leaders = [str(labels.get(state, state.replace("_", " "))) for state, p in node["posterior"].items() if p == maximum]
            prefix = "Leading modeled explanation" if len(leaders) == 1 else "Tied leading modeled explanations"
            statements.append(prefix + ": " + ", ".join(leaders) + "; probability " + _number(maximum) + " under the saved model.")
        diagnosis.update(status="computed", label="Diagnosis under the saved model", statements=statements,
                         probabilities=probabilities,
                         basis="Saved Bayesian cause-node posterior marginals; not Jev estimates or independent confirmation.")

    predictions = _dict(calculation.get("predictions"))
    risk, horizon = predictions.get("future_low_voltage_probability"), predictions.get("horizon_seconds")
    threshold = predictions.get("threshold_volts")
    origin = predictions.get("forecast_origin_seconds")
    has_bench_contract = (type(calculation.get("model_contract")) is dict
                          and _probability(risk) and type(horizon) in (int, float)
                          and math.isfinite(horizon) and horizon > 0
                          and type(threshold) in (int, float) and math.isfinite(threshold)
                          and type(origin) in (int, float) and math.isfinite(origin))
    if has_bench_contract:
        event = "Bus voltage below " + _number(threshold) + " V"
        prognosis.update(status="computed", label="Prognosis under the saved model",
                         statements=[event + " at " + _number(horizon) + " seconds after the latest observation has modeled probability " + _number(risk) + "."],
                         probabilities={"future_low_voltage": risk},
                         horizon={"seconds": horizon, "origin": "latest admitted observation", "origin_seconds": origin,
                                  "forecast_time_seconds": predictions.get("forecast_time_seconds")},
                         basis="Saved physical-model future-voltage calculation, integrated over the diagnostic posterior.")
        assumption = predictions.get("assumption")
        if type(assumption) is str and assumption:
            prognosis["limitations"].append(assumption)
    else:
        forecast = _discrete_forecast(calculation, run.get("task"))
        if forecast is not None:
            prognosis.update(status="computed", label="Prognosis under the saved model", **forecast,
                             basis="Explicit saved future-event contract and computed target marginals under the supplied model.")
    return deepcopy(_with_final_explanation({"diagnosis": diagnosis, "prognosis": prognosis}, run))
