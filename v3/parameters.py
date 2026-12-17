"""Separate named binary parameter elicitation; never reuses candidate ranks.

Snapshots are serializable experimental receipts, not scientific admission.
No default probabilities, current-case input or automatic provider retries.
"""
from copy import deepcopy
from itertools import product
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import tempfile

from .bayes import validate
from .model_contracts import ModelContractError, digest, validate_model_contract
from .probability_partition import conditional_partition


class ParameterError(ValueError):
    def __init__(self, message, partial=None):
        super().__init__(message)
        self.partial = partial


def _safe_runtime_path(value):
    """Reject redirected runtime storage, allowing macOS's system temp aliases."""
    path = Path(os.path.abspath(value))
    # tempfile commonly returns /var/folders on macOS. Canonicalize only these
    # known OS aliases; arbitrary user-created links must remain rejected.
    for alias, target in ((Path('/var'), Path('/private/var')), (Path('/tmp'), Path('/private/tmp'))):
        if (path == alias or alias in path.parents) and alias.is_symlink() and alias.resolve() == target:
            path = target / path.relative_to(alias)
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ParameterError('Model runtime storage cannot use symbolic links.')
    return path


def _require(condition, message):
    if not condition:
        raise ParameterError(message)


def probability(value):
    _require(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1,
             "A parameter must be a finite numeric probability in [0, 1].")
    return value


def _safe_json(value):
    digest(value)
    if type(value) is dict:
        _require(not ({str(k).lower() for k in value} &
                      {"api_key", "authorization", "password", "secret", "access_token"}),
                 "Provider receipts must not contain credential fields.")
        for child in value.values():
            _safe_json(child)
    elif type(value) is list:
        for child in value:
            _safe_json(child)


def parameter_context(value):
    keys = {"condition", "policy_sha256", "sources"}
    _require(type(value) is dict and set(value) == keys, "Parameter context requires condition, source policy and screened sources.")
    _require(type(value["condition"]) is str and value["condition"] in {"without_history", "with_history"}, "Unknown parameter condition.")
    _require(type(value["policy_sha256"]) is str and len(value["policy_sha256"]) == 64
             and all(c in "0123456789abcdef" for c in value["policy_sha256"]), "Source policy identity is required.")
    _require(type(value["sources"]) is list and len(value["sources"]) <= 100, "Too many parameter sources.")
    seen = set()
    total = 0
    for source in value["sources"]:
        _require(type(source) is dict and set(source) == {"source_id", "event_id", "kind", "text", "sha256", "screening"},
                 "A parameter source requires text, identities and a screening receipt.")
        _require(type(source["source_id"]) is str and source["source_id"].strip()
                 and source["source_id"] not in seen, "Parameter source IDs must be unique.")
        seen.add(source["source_id"])
        _require(type(source["kind"]) is str and source["kind"] in {"shared_background", "assigned_learning"},
                 "Current-case observations and evaluator answers cannot be parameter sources.")
        _require(value["condition"] == "with_history" or source["kind"] == "shared_background",
                 "Without-history parameters cannot use assigned historical learning.")
        _require(source["event_id"] is None or (type(source["event_id"]) is str and source["event_id"].strip()),
                 "Invalid source event identity.")
        _require(source["kind"] != "assigned_learning" or source["event_id"] is not None,
                 "Assigned learning must identify its event for later exclusion from counts.")
        _require(type(source["text"]) is str and bool(source["text"].strip()), "Source text is required.")
        total += len(source["text"].encode())
        _require(source["sha256"] == digest(source["text"]), "Parameter source text changed.")
        _require(source["screening"] == {"status": "allowed", "policy_sha256": value["policy_sha256"]},
                 "Only sources allowed by the frozen source policy can be used.")
    _require(total <= 250000, "Parameter source context exceeds capacity; nothing was truncated.")
    return deepcopy(value)


def parameter_questions(contract, context):
    contract = validate_model_contract(contract)
    context = parameter_context(context)
    by_id = {node["id"]: node for node in contract["nodes"]}
    questions = []
    for node in contract["nodes"]:
        combinations = product(*(by_id[p]["states"] for p in node["parents"]))
        for index, states in enumerate(combinations):
            when = dict(zip(node["parents"], states))
            for position in range(len(node["states"]) - 1):
                excluded = node["states"][:position]
                question_id = f'{node["id"]}:row-{index}:part-{position + 1}'
                questions.append({
                    "question_id": question_id, "model_contract_sha256": contract["sha256"],
                    "node_id": node["id"], "when": when, "partition_position": position,
                    "state": node["states"][position], "excluded_states": excluded,
                    "question": f'What is P({node["id"]}={node["states"][position]} | '
                                f'parent states {when}, excluding {excluded}, and the declared population/context)?',
                    "population": contract["population"], "model_context": deepcopy(contract["context"]),
                    "state_definitions": deepcopy(contract["nodes"]),
                    "conditioned_on": {"parents": when, "not_states": excluded},
                    "source_context_sha256": digest(context), "source_context": deepcopy(context),
                    "purpose": "initial_parameter_elicitation_not_current_case_prediction",
                    "required_return": "One probability for this exact conditional binary proposition; no rationale or candidate ranking."})
    return questions


def _model(contract, rows):
    model = {"model_id": contract["model_id"], "label": contract["label"],
             "invented": False, "parameters_source": "Experimental named binary elicitation; not empirically calibrated.",
             "assumptions": deepcopy(contract["assumptions"]), "nodes": []}
    for node in contract["nodes"]:
        model["nodes"].append({key: deepcopy(node[key]) for key in ("id", "label", "kind", "states", "parents")}
                             | {"cpt": [{"when": deepcopy(row["when"]), "probabilities": deepcopy(row["probabilities"])}
                                        for row in rows if row["node_id"] == node["id"]]})
    validate(model)
    return model


def build_parameter_snapshot(contract, context, estimates):
    """Compile binary receipts into complete rows using conditional partitions."""
    contract = validate_model_contract(contract)
    context = parameter_context(context)
    questions = parameter_questions(contract, context)
    _require(type(estimates) is dict, "Named parameter estimates are required.")
    used, rows, receipts = set(), [], []
    by_id = {node["id"]: node for node in contract["nodes"]}
    grouped = {}
    for question in questions:
        grouped.setdefault((question["node_id"], tuple(question["when"].items())), []).append(question)
    for (node_id, _), group in grouped.items():
        values, row_receipts = [], []
        for question in group:
            if values and values[0] == 1:
                break
            key = question["question_id"]
            _require(key in estimates, "A required named conditional estimate is missing: " + key)
            packet = estimates[key]
            _require(type(packet) is dict and set(packet) == {"probability", "request", "response"},
                     "A binary estimate needs its value, provider request and response receipt.")
            _safe_json(packet)
            value = probability(packet["probability"])
            used.add(key)
            values.append(value)
            receipt = {"question": deepcopy(question), "estimate": value,
                       "request": deepcopy(packet["request"]), "response": deepcopy(packet["response"]),
                       "estimate_actor": "Jev", "explanation_actor": None,
                       "scientifically_validated": False}
            receipts.append(receipt)
            row_receipts.append(key)
        states = by_id[node_id]["states"]
        if len(states) == 2:
            probabilities = {states[0]: values[0], states[1]: 1 - values[0]}
            arithmetic = {"method": "binary_complement", "first": values[0], "second": "1 - first"}
        else:
            arithmetic = conditional_partition(values[0], values[1] if len(values) > 1 else None, states)
            probabilities = arithmetic["probabilities"]
        rows.append({"row_id": node_id + ":" + digest(group[0]["when"])[:16], "node_id": node_id,
                     "when": deepcopy(group[0]["when"]), "probabilities": probabilities,
                     "parameter_question_ids": row_receipts, "arithmetic": arithmetic})
    _require(set(estimates) == used, "Unknown or unreachable estimates must not be silently consumed.")
    result = {"schema_version": 1, "status": "experimental_unreviewed_parameters",
              "model_contract_sha256": contract["sha256"], "model_contract": deepcopy(contract),
              "source_context_sha256": digest(context), "source_context": context,
              "condition": context["condition"], "rows": rows, "receipts": receipts,
              "model": _model(contract, rows), "parent_version": None, "counted_event_ids": [],
              "initial_source_event_ids": sorted({s["event_id"] for s in context["sources"] if s["event_id"]}),
              "scientifically_admitted": False, "update_receipt": None,
              "limitation": "Arithmetic and provenance checks only. Population, coding, elicitation quality and calibration require independent review."}
    result["sha256"] = digest(result)
    return result


def validate_parameter_snapshot(value):
    _require(type(value) is dict and "sha256" in value, "Parameter snapshot identity required.")
    base_keys = {"schema_version", "status", "model_contract_sha256", "model_contract", "source_context_sha256",
                 "source_context", "condition", "rows", "receipts", "model", "parent_version", "counted_event_ids",
                 "initial_source_event_ids", "scientifically_admitted", "update_receipt", "limitation", "sha256"}
    extra = {"concentrations", "counted_rows", "coded_events"} if value.get("parent_version") is not None else set()
    _require(set(value) == base_keys | extra and type(value["schema_version"]) is int and value["schema_version"] == 1,
             "Invalid parameter snapshot fields or version.")
    _require(value["sha256"] == digest({k: v for k, v in value.items() if k != "sha256"}),
             "Parameter snapshot content changed.")
    contract = validate_model_contract(value["model_contract"])
    _require(value["model_contract_sha256"] == contract["sha256"], "Parameter model identity differs.")
    _require(value["scientifically_admitted"] is False, "A parameter receipt cannot self-admit a scientific model.")
    context = parameter_context(value["source_context"])
    _require(value["source_context_sha256"] == digest(context) and value["condition"] == context["condition"],
             "Parameter source context changed.")
    _require(value["model"] == _model(contract, value["rows"]), "Parameter rows differ from the model.")
    rebuilt = build_parameter_snapshot(contract, context, {
            receipt["question"]["question_id"]: {"probability": receipt["estimate"],
                                                  "request": receipt["request"], "response": receipt["response"]}
            for receipt in value["receipts"]})
    _require(value["receipts"] == rebuilt["receipts"] and value["initial_source_event_ids"] == rebuilt["initial_source_event_ids"],
             "Initial parameter questions or source identities changed.")
    if value["parent_version"] is None:
        _require(value == rebuilt, "Initial parameter receipt does not reproduce its snapshot.")
    else:
        _require(type(value["parent_version"]) is str and len(value["parent_version"]) == 64
                 and all(c in "0123456789abcdef" for c in value["parent_version"]), "Invalid parent parameter version.")
        _require(value["status"] == "experimental_count_updated_parameters", "Invalid updated parameter status.")
        row_ids = {r["row_id"] for r in value["rows"]}
        _require([r["row_id"] for r in value["rows"]] == [r["row_id"] for r in rebuilt["rows"]],
                 "Updated parameter row identities changed.")
        _require(type(value["concentrations"]) is dict and set(value["concentrations"]) == row_ids,
                 "Updated concentration rows do not match the model.")
        events = value["coded_events"]
        _require(type(events) is dict and value["counted_event_ids"] == sorted(events), "Counted event identities differ.")
        _require(type(value["counted_rows"]) is dict and set(value["counted_rows"]) <= row_ids,
                 "Unknown counted row.")
        for ids in value["counted_rows"].values():
            _require(type(ids) is list and len(ids) == len(set(ids)) and set(ids) <= set(events),
                     "Counted event rows contain duplicates or missing identities.")
        update = value["update_receipt"]
        _require(type(update) is dict and set(update) == {"method", "prior_strengths", "coding_review", "accepted", "rejected", "arithmetic", "scientifically_admitted"}
                 and update["method"] == "beta_dirichlet_event_counts" and update["scientifically_admitted"] is False,
                 "Invalid count update receipt.")
        _require(type(update["arithmetic"]) is list and len(update["arithmetic"]) == len(row_ids),
                 "Missing update arithmetic.")
        arithmetic = {a["row_id"]: a for a in update["arithmetic"]}
        _require(set(arithmetic) == row_ids, "Update arithmetic row identities differ.")
        for row in value["rows"]:
            states = set(row["probabilities"])
            try:
                alpha = {s: Fraction(a) for s, a in value["concentrations"][row["row_id"]].items()}
            except (ValueError, TypeError, ZeroDivisionError):
                raise ParameterError("Invalid exact concentration.") from None
            _require(set(alpha) == states and all(a > 0 for a in alpha.values()), "A proper count update requires positive concentrations.")
            total = sum(alpha.values(), Fraction(0))
            _require(all(math.isclose(row["probabilities"][s], float(alpha[s] / total), rel_tol=0, abs_tol=1e-12) for s in states),
                     "Updated probabilities do not reproduce the saved concentrations.")
            a = arithmetic[row["row_id"]]
            _require(a["after"] == row["probabilities"] and a["after_concentrations_exact"] == value["concentrations"][row["row_id"]],
                     "Saved update arithmetic differs from the table.")
            _require(set(a["accepted_counts"]) == states and all(type(n) is int and n >= 0 for n in a["accepted_counts"].values()),
                     "Eligible counts must be nonnegative integers.")
            _require(all(Fraction(a["before_concentrations_exact"][s]) + a["accepted_counts"][s] == alpha[s] for s in states),
                     "Counts do not reproduce the concentration update.")
    return deepcopy(value)


def elicit_parameters(contract, context, provider, *, on_receipt=None):
    """Explicit caller-owned operation. Cancellation-safe receipts, no retries.

    Caller supplies an authorized/budgeted adapter with binary_probability(record).
    """
    from .progress import check_cancelled
    estimates, questions = {}, parameter_questions(contract, context)
    first_values = {}
    try:
        for question in questions:
            row_key = (question["node_id"], tuple(question["when"].items()))
            if question["partition_position"] and first_values.get(row_key) == 1:
                continue
            check_cancelled()
            packet = provider.binary_probability(deepcopy(question))
            # Validate before exposing the callback; returned work is retained
            # before a subsequent cancellation check.
            _require(type(packet) is dict and set(packet) == {"probability", "request", "response"},
                     "Binary provider returned an invalid receipt.")
            _safe_json(packet)
            value = probability(packet["probability"])
            estimates[question["question_id"]] = deepcopy(packet)
            if question["partition_position"] == 0:
                first_values[row_key] = value
            if on_receipt is not None:
                on_receipt(deepcopy(question), deepcopy(packet))
            check_cancelled()
        return build_parameter_snapshot(contract, context, estimates)
    except Exception as error:
        # Do not retry an unknown/billable call. The explicit caller persists
        # partial returned receipts and reconciles before any new request.
        from .progress import RunCancelled
        if isinstance(error, RunCancelled):
            error.partial = {"completed_estimates": estimates, "automatic_retry": False}
            raise
        if hasattr(error, "partial") and getattr(error, "partial", None) is not None:
            raise
        raise ParameterError(str(error), partial={"completed_estimates": estimates,
                             "source_context_sha256": digest(context), "automatic_retry": False}) from error


class ParameterStore:
    """Content-addressed immutable snapshots under a caller-selected runtime root.

    A save error may occur after atomic publication; callers must report an
    unconfirmed save and reconcile by hash, not claim that nothing was saved.
    """
    def __init__(self, root):
        self.root = _safe_runtime_path(root)

    def save(self, snapshot):
        value = validate_parameter_snapshot(snapshot)
        _safe_runtime_path(self.root).mkdir(parents=True, exist_ok=True)
        target = _safe_runtime_path(self.root / (value["sha256"] + ".json"))
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2).encode()
        if target.exists():
            _require(self.load(value["sha256"]) == value, "Saved parameter identity conflict.")
            return value["sha256"]
        name = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.root, prefix=".parameter-", delete=False) as stream:
                name = stream.name
                os.chmod(name, 0o600)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                # Atomic create-if-absent: concurrent writers never overwrite.
                os.link(name, target)
            except FileExistsError:
                _require(self.load(value["sha256"]) == value, "Saved parameter identity conflict.")
        finally:
            if name is not None:
                try:
                    os.unlink(name)
                except FileNotFoundError:
                    pass
        return value["sha256"]

    def load(self, identity):
        _require(type(identity) is str and len(identity) == 64
                 and all(c in "0123456789abcdef" for c in identity), "Invalid parameter version identity.")
        path = _safe_runtime_path(self.root / (identity + '.json'))
        try:
            value = json.loads(path.read_text(),
                               parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))
        except (UnicodeError, json.JSONDecodeError):
            raise ParameterError("Saved parameter snapshot is unreadable.") from None
        value = validate_parameter_snapshot(value)
        _require(value["sha256"] == identity, "Saved parameter identity mismatch.")
        return value
