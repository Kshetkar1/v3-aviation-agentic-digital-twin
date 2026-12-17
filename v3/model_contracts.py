"""Explicit development-model and task definitions; definitions are not admission.

These contracts contain no probability defaults and read no case or answer files.
"""
from copy import deepcopy
import hashlib
import json


class ModelContractError(ValueError):
    pass


def digest(value):
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False).encode()
    except (TypeError, ValueError):
        raise ModelContractError("Contracts must contain finite JSON data.") from None
    return hashlib.sha256(encoded).hexdigest()


def _require(condition, message):
    if not condition:
        raise ModelContractError(message)


def _text(value):
    return type(value) is str and bool(value.strip()) and len(value) <= 10000


def task_contract(value):
    """Validate exact requested task; never infer a prognosis horizon from prose."""
    keys = {"task_type", "question", "observation_cutoff", "forecast_event", "forecast_horizon"}
    _require(type(value) is dict and set(value) == keys, "Supply the complete task contract.")
    _require(type(value["task_type"]) is str and value["task_type"] in {"diagnosis", "prognosis"}, "Unknown task type.")
    _require(_text(value["question"]) and _text(value["observation_cutoff"]),
             "The exact question and observation cutoff are required.")
    if value["task_type"] == "prognosis":
        _require(_text(value["forecast_event"]) and _text(value["forecast_horizon"]),
                 "Prognosis requires an explicit future event and horizon.")
    else:
        _require(value["forecast_event"] is None and value["forecast_horizon"] is None,
                 "Diagnosis cannot silently include a prognosis target.")
    result = deepcopy(value)
    result["schema_version"] = 1
    result["sha256"] = digest(value)
    return result


def validate_model_contract(value):
    required = {"schema_version", "model_id", "label", "task_type", "question", "target",
                "nodes", "population", "context", "horizon", "assumptions", "readiness",
                "review", "source", "sha256"}
    _require(type(value) is dict and set(value) == required, "Invalid model-contract fields.")
    _require(type(value["schema_version"]) is int and value["schema_version"] == 1,
             "Unsupported model-contract version.")
    _require(value["sha256"] == digest({k: v for k, v in value.items() if k != "sha256"}),
             "Model-contract identity does not match its content.")
    _require(all(_text(value[k]) for k in ("model_id", "label", "question", "population", "source")),
             "Model identity, question, population and source are required.")
    _require(type(value["task_type"]) is str and value["task_type"] in {"diagnosis", "prognosis"}, "Unknown model task.")
    _require(type(value["context"]) is dict and bool(value["context"]), "Model context is required.")
    _require(type(value["assumptions"]) is list and bool(value["assumptions"])
             and all(_text(x) for x in value["assumptions"]), "Model assumptions are required.")
    _require((value["horizon"] is None if value["task_type"] == "diagnosis" else _text(value["horizon"])),
             "A prognosis model requires a horizon; diagnosis does not have one.")
    nodes = value["nodes"]
    _require(type(nodes) is list and 1 <= len(nodes) <= 12, "Model needs defined nodes.")
    names = [n.get("id") for n in nodes if type(n) is dict]
    _require(len(names) == len(nodes) and all(_text(x) for x in names)
             and len(set(names)) == len(names), "Node IDs must be unique.")
    visited = set()
    for node in nodes:
        _require(set(node) == {"id", "label", "kind", "states", "parents", "coding"}, "Invalid node fields.")
        _require(_text(node["label"]) and _text(node["coding"]), "Node meaning and coding rule required.")
        _require(type(node["kind"]) is str and node["kind"] in {"cause", "observation", "outcome"}, "Unknown node kind.")
        states = node["states"]
        _require(type(states) is list and 2 <= len(states) <= 3 and all(_text(s) for s in states)
                 and len(set(states)) == len(states), "Binary service requires two or three exclusive states.")
        _require(type(node["parents"]) is list and all(type(p) is str for p in node["parents"])
                 and len(node["parents"]) == len(set(node["parents"]))
                 and set(node["parents"]) <= visited, "Nodes must be in acyclic parent-first order.")
        visited.add(node["id"])
    _require(value["target"] in names, "Model target is missing.")
    target = next(n for n in nodes if n["id"] == value["target"])
    _require(target["kind"] == ("cause" if value["task_type"] == "diagnosis" else "outcome"),
             "Target kind differs from the declared task.")
    readiness = value["readiness"]
    _require(type(readiness) is dict and set(readiness) == {"population", "coding", "applicability"}
             and all(type(v) is str and v in {"reviewed", "unreviewed"} for v in readiness.values()), "Invalid readiness declaration.")
    review = value["review"]
    _require(type(review) is dict and set(review) == {"reviewer", "scope"}, "Review declaration required.")
    _require(all(v is None or _text(v) for v in review.values()), "Invalid model review.")
    if all(v == "reviewed" for v in readiness.values()):
        _require(all(_text(v) for v in review.values()), "Reviewed definitions need reviewer and scope.")
    if "evidence_policy" in value["context"]:
        from .evidence_eligibility import validate_policy
        try:
            validate_policy(value)
        except ValueError as error:
            raise ModelContractError(str(error)) from None
    return deepcopy(value)


def model_readiness(contract):
    contract = validate_model_contract(contract)
    missing = sorted(key for key, value in contract["readiness"].items() if value != "reviewed")
    return {"status": "ready_for_parameter_review" if not missing else "unavailable",
            "unresolved": missing, "scientifically_admitted": False,
            "reason": "Definition review does not establish calibrated probability parameters."}


def development_model_contracts():
    common = {
        "schema_version": 1,
        "readiness": {"population": "unreviewed", "coding": "unreviewed", "applicability": "unreviewed"},
        "review": {"reviewer": None, "scope": None},
        "source": "User-approved Final Build Checklist and Final Implementation Plan; development definitions only.",
        "assumptions": ["No probabilities are supplied by this definition.",
                        "Missing observations are omitted, never coded absent.",
                        "Current-case evidence and final reference answers are excluded from initial parameter elicitation."]}
    diagnosis = {**deepcopy(common), "model_id": "cylinder-crack-diagnosis-v1",
                 "label": "Current cylinder: pre-existing cracking (development)", "task_type": "diagnosis",
                 "question": "Given the evidence available at this stage, is pre-existing cracking of the right main shock-strut cylinder a supported explanation, and what remains uncertain?",
                 "target": "cylinder_crack", "horizon": None,
                 "population": "UNREVIEWED: comparable already-failed shock-strut cylinders; not fleet-wide crack prevalence.",
                 "context": {"component": "current failed cylinder, not earlier torque links",
                             "quality_policy": "Quality and morphology form one joint examination result, not independent evidence."},
                 "nodes": [
                     {"id": "cylinder_crack", "label": "Pre-existing cracking in this cylinder", "kind": "cause",
                      "states": ["present", "absent"], "parents": [],
                      "coding": "Latent target; source-specific timing, physical feature definition and reference adequacy require review. Unknown is not absent; prior torque-link fatigue is not this target."},
                     {"id": "examination", "label": "Joint cylinder examination result", "kind": "observation",
                      "states": ["specified_features", "adequate_no_features", "indeterminate"], "parents": ["cylinder_crack"],
                      "coding": "DRAFT: mutually exclusive feature/quality rubric requires domain review. Indeterminate means an examination was performed but cannot classify; no examination is omitted. Final investigator conclusions are not morphology observations."}]}
    prognosis = {**deepcopy(common), "model_id": "landing-roll-veer-prognosis-v1",
                 "label": "Later rightward veer in the same landing roll (provisional)", "task_type": "prognosis",
                 "question": "Will rightward veering occur later in the remaining landing roll, given only observations available at the prediction point?",
                 "target": "rightward_veer", "horizon": "From the declared prediction point until the aircraft stops in the same landing roll.",
                 "population": "UNREVIEWED: comparable landing rolls with documented early vibration status and later directional outcome.",
                 "context": {"cutoff": "Before worsening vibration, rightward veer and final stop are revealed.",
                             "interpretation": "Statistical association, not a mechanical explanation of every cause."},
                 "nodes": [
                     {"id": "early_vibration", "label": "Early landing-roll vibration", "kind": "observation",
                      "states": ["present", "absent"], "parents": [],
                      "coding": "DRAFT: present needs a permitted early observation; absent needs explicit absence. Silence is omitted. Timing and comparable population require review."},
                     {"id": "rightward_veer", "label": "Later rightward veer before stopping", "kind": "outcome",
                      "states": ["present", "absent"], "parents": ["early_vibration"],
                      "coding": "Future target, never input evidence. Absence requires documented observation to the horizon; unavailable follow-up is unknown."}]}
    for value in (diagnosis, prognosis):
        value["sha256"] = digest(value)
        validate_model_contract(value)
    return [diagnosis, prognosis]


def encode_reviewed_observations(contract, records, narrative):
    """Admit reviewed current observations, keeping source/claim identity explicit.

    This is an internal review contract, not a claim that an LLM quote is true.
    """
    contract = validate_model_contract(contract)
    _require(type(records) is list and type(narrative) is str, "Invalid observation packet.")
    nodes = {n["id"]: n for n in contract["nodes"]}
    evidence, sources = {}, set()
    retained = []
    for item in records:
        _require(type(item) is dict and set(item) == {"node", "state", "source_id", "quote", "kind", "reviewed"},
                 "Observation needs exact identity, kind and review fields.")
        _require(item["node"] in nodes and nodes[item["node"]]["kind"] == "observation",
                 "Hypotheses and future outcomes cannot be input evidence.")
        _require(item["kind"] == "current_observation" and item["reviewed"] is True,
                 "Only reviewed current observations can be encoded.")
        _require(_text(item["source_id"]) and _text(item["quote"]) and item["quote"] in narrative,
                 "Every observation requires its permitted exact source quote.")
        if item["state"] is None:
            continue
        _require(item["state"] in nodes[item["node"]]["states"], "Unknown observation state.")
        _require(item["node"] not in evidence and item["source_id"] not in sources,
                 "Repeated nodes or sources require review; no independent duplicate evidence.")
        evidence[item["node"]] = item["state"]
        sources.add(item["source_id"])
        retained.append(deepcopy(item))
    return {"model_contract_sha256": contract["sha256"], "evidence": evidence,
            "observations": retained, "sha256": digest(retained)}
