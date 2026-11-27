"""Validate a supplied research review declaration without claiming calibration."""
from copy import deepcopy
import hashlib
import json
from .bayes import validate


def admit(package):
    if type(package) is not dict or set(package) != {"model", "review"}:
        raise ValueError("Supply a complete model and its review declaration.")
    model, review = package["model"], package["review"]
    nodes = validate(model)
    if model.get("invented") is not False:
        raise ValueError("Invented or unlabeled parameters cannot be admitted for live inputs.")
    if not isinstance(model.get("parameters_source"), str) or not model["parameters_source"].strip():
        raise ValueError("The model needs a parameter provenance statement.")
    if type(model.get("assumptions")) is not list or not model["assumptions"] or any(
            not isinstance(item, str) or not item.strip() for item in model["assumptions"]):
        raise ValueError("The model needs explicit applicability assumptions.")
    if type(review) is not dict or set(review) != {"status", "reviewer", "scope", "parameter_sources"}:
        raise ValueError("Review needs status, reviewer, scope and parameter_sources.")
    if review["status"] != "reviewed" or any(not isinstance(review.get(key), str) or not review[key].strip()
                                                for key in ("reviewer", "scope")):
        raise ValueError("An explicit research review and applicability scope are required.")
    sources = review["parameter_sources"]
    if type(sources) is not list or not sources or any(not isinstance(source, str) or not source.strip() for source in sources):
        raise ValueError("Review must identify parameter sources.")
    targets = [node["id"] for node in nodes if node["kind"] in ("cause", "outcome")]
    if not targets:
        raise ValueError("An admitted model must define a diagnostic or prognostic target.")
    digest = hashlib.sha256(json.dumps(package, sort_keys=True, allow_nan=False).encode()).hexdigest()
    return {"model": deepcopy(model), "review": deepcopy(review), "sha256": digest,
            "targets": targets, "status": "admitted_under_declared_review",
            "limitation": "Schema and declared review checked. Software cannot verify the truth of source claims or confer empirical calibration."}
