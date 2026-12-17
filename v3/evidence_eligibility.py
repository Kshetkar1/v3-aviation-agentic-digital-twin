"""Reviewed evidence eligibility, independent of state prediction or inference.

Hashes bind content; they do not establish the authority of a reviewer. These
APIs require a trusted internal caller to load the reviewed policy and packet.
They must not turn a client-supplied `reviewed` flag into an approval. A rule
answers whether a quoted span may support an observation node. It does not
prove that the model's proposed state is scientifically correct.
"""
from __future__ import annotations
from .input_limits import MAX_NARRATIVE_CHARACTERS
from copy import deepcopy
from hashlib import sha256
import re

from .model_contracts import digest


class EvidenceEligibilityError(ValueError):
    """Bounded public-safe eligibility failure; no source text is echoed."""


def _require(condition, message):
    if not condition:
        raise EvidenceEligibilityError(message)


def _identifier(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value) is not None


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _text(value, maximum=MAX_NARRATIVE_CHARACTERS):
    return type(value) is str and bool(value.strip()) and len(value) <= maximum


def _raw_text_hash(value):
    try:
        return sha256(value.encode("utf-8")).hexdigest()
    except UnicodeError:
        raise EvidenceEligibilityError("Evidence text must contain valid Unicode.") from None


def _content_hash(value, field):
    expected = value.get(field)
    _require(_hash(expected), "A complete content fingerprint is required.")
    try:
        actual = digest({k: v for k, v in value.items() if k != field})
    except (TypeError, ValueError):
        raise EvidenceEligibilityError("The reviewed content is not finite JSON.") from None
    _require(actual == expected, "The reviewed content fingerprint does not match.")


def _occurrences(text, quote):
    found, start = [], 0
    while True:
        index = text.find(quote, start)
        if index < 0:
            return found
        found.append(index)
        start = index + 1


def validate_policy(model_contract):
    """Validate an opt-in policy; every observation node needs exactly one rule."""
    _require(type(model_contract) is dict, "A reviewed model contract is required.")
    _content_hash(model_contract, "sha256")
    context, nodes = model_contract.get("context"), model_contract.get("nodes")
    _require(type(context) is dict and type(nodes) is list and 1 <= len(nodes) <= 12,
             "The model observation schema is required.")
    observed = {}
    node_ids = set()
    for node in nodes:
        _require(type(node) is dict and _identifier(node.get("id")) and node["id"] not in node_ids,
                 "Model node identities must be unique.")
        node_ids.add(node["id"])
        if node.get("kind") == "observation":
            states = node.get("states")
            _require(type(states) is list and 1 <= len(states) <= 3
                     and all(_text(state, 1000) for state in states) and len(states) == len(set(states)),
                     "An observation needs unique known states.")
            observed[node["id"]] = states
    policy = context.get("evidence_policy")
    _require(type(policy) is dict and set(policy) == {"schema_version", "rules"}
             and type(policy["schema_version"]) is int and policy["schema_version"] == 1,
             "A versioned reviewed evidence policy is required.")
    rules = policy["rules"]
    _require(type(rules) is list and len(rules) == len(observed),
             "Every observation node needs one eligibility rule.")
    covered = set()
    for rule in rules:
        fields = {"node_id", "eligible_evidence_types", "component_id", "excluded_states"}
        _require(type(rule) is dict and set(rule) in (fields, fields | {"required_for_inference"}),
                 "An evidence rule has unknown or missing fields.")
        _require("required_for_inference" not in rule or type(rule["required_for_inference"]) is bool,
                 "Required-observation declarations must be explicit booleans.")
        node = rule["node_id"]
        _require(type(node) is str and node in observed and node not in covered,
                 "Eligibility rules must name unique observation nodes.")
        covered.add(node)
        types = rule["eligible_evidence_types"]
        _require(type(types) is list and 1 <= len(types) <= 30 and all(_identifier(kind) for kind in types)
                 and len(types) == len(set(types)), "Evidence types must be bounded and unique.")
        _require(_identifier(rule["component_id"]), "An explicit component identity is required.")
        excluded = rule["excluded_states"]
        _require(type(excluded) is list and all(type(state) is str and state in observed[node] for state in excluded)
                 and len(excluded) == len(set(excluded)), "Excluded states must be unique known observation states.")
    _require(covered == set(observed), "Every observation node needs one eligibility rule.")
    return deepcopy(policy)


def validate_packet(packet, model_contract, narrative, *, case_id=None, stage_id=None, source_plan_sha256=None):
    """Verify a trusted reviewed release packet before any provider execution.

    Offsets are Unicode code-point indices. This first version requires each
    full span text to occur once in the narrative, because it carries no
    independent narrative offset for disambiguating repeated identical spans.
    """
    validate_policy(model_contract)
    _require(_text(narrative), "A bounded current narrative is required.")
    keys = {"schema_version", "model_contract_sha256", "case_id", "stage_id", "narrative_sha256",
            "source_plan_sha256", "spans", "review", "sha256"}
    _require(type(packet) is dict and set(packet) == keys, "The evidence packet has unknown or missing fields.")
    _content_hash(packet, "sha256")
    _require(type(packet["schema_version"]) is int and packet["schema_version"] == 1,
             "Unsupported evidence packet version.")
    _require(packet["model_contract_sha256"] == model_contract["sha256"],
             "The evidence packet belongs to a different model contract.")
    _require(packet["narrative_sha256"] == _raw_text_hash(narrative),
             "The evidence packet belongs to a different narrative.")
    _require(_identifier(packet["case_id"]) and _identifier(packet["stage_id"])
             and _hash(packet["source_plan_sha256"]), "The evidence packet needs bound case, stage and source identities.")
    for expected, actual, message in (
        (case_id, packet["case_id"], "The evidence packet belongs to a different case."),
        (stage_id, packet["stage_id"], "The evidence packet belongs to a different release stage."),
        (source_plan_sha256, packet["source_plan_sha256"], "The evidence source plan changed."),
    ):
        if expected is not None:
            _require(expected == actual, message)
    review = packet["review"]
    _require(type(review) is dict and set(review) == {"status", "reviewer", "scope"}
             and review["status"] == "reviewed" and _text(review["reviewer"], 1000) and _text(review["scope"], 3000),
             "The evidence packet requires an explicit review record.")
    spans = packet["spans"]
    _require(type(spans) is list and len(spans) <= 100, "The evidence packet exceeds its span capacity.")
    ids, texts = set(), set()
    for span in spans:
        _require(type(span) is dict and set(span) == {"span_id", "text", "text_sha256", "evidence_type", "component_id"},
                 "An evidence span has unknown or missing fields.")
        _require(_identifier(span["span_id"]) and span["span_id"] not in ids,
                 "Evidence span identities must be unique.")
        ids.add(span["span_id"])
        text = span["text"]
        _require(_text(text) and text not in texts, "Evidence spans must contain unique bounded text.")
        texts.add(text)
        _require(_hash(span["text_sha256"]) and span["text_sha256"] == _raw_text_hash(text),
                 "An evidence span fingerprint does not match its text.")
        _require(len(_occurrences(narrative, text)) == 1,
                 "An evidence span must occur exactly once in the current narrative.")
        _require(_identifier(span["evidence_type"]) and _identifier(span["component_id"]),
                 "Evidence spans need typed source and component identities.")
    return deepcopy(packet)


def gate_encoding(encoding, model_contract, narrative, packet, *, case_id=None, stage_id=None, source_plan_sha256=None):
    """Return effective numerical evidence and an immutable-by-hash audit receipt.

    Explicit policy exclusions apply only after eligibility and quote validation.
    Proposed states remain in the receipt; no expected state or probability is
    consulted, and this function performs no inference or provider execution.
    """
    policy = validate_policy(model_contract)
    packet = validate_packet(packet, model_contract, narrative, case_id=case_id, stage_id=stage_id,
                             source_plan_sha256=source_plan_sha256)
    _require(type(encoding) is dict and set(encoding) == {"evidence", "mapping"},
             "Encoded evidence must contain only evidence and mappings.")
    evidence, mappings = encoding["evidence"], encoding["mapping"]
    _require(type(evidence) is dict and type(mappings) is list and len(mappings) == len(evidence),
             "Encoded evidence and mappings must agree.")
    rules = {rule["node_id"]: rule for rule in policy["rules"]}
    states = {node["id"]: node["states"] for node in model_contract["nodes"] if node["kind"] == "observation"}
    _require(all(type(node) is str and node in rules for node in evidence),
             "Only observation nodes with reviewed rules may receive evidence.")
    effective = {"evidence": {}, "mapping": []}
    decisions, seen = [], set()
    for mapping in mappings:
        _require(type(mapping) is dict and set(mapping) == {"node", "state", "source_quote"},
                 "An evidence mapping has unknown or missing fields.")
        node, state, quote = mapping["node"], mapping["state"], mapping["source_quote"]
        _require(type(node) is str and node in evidence and node not in seen and type(state) is str
                 and state == evidence[node] and state in states[node],
                 "An evidence mapping has an unknown, duplicate or inconsistent node/state.")
        seen.add(node)
        _require(_text(quote) and quote in narrative, "An evidence quote is absent from the current narrative.")
        _require(len(_occurrences(narrative, quote)) == 1,
                 "An evidence quote must occur exactly once in the current narrative.")
        matching = [span for span in packet["spans"] if quote in span["text"]]
        _require(len(matching) == 1, "An evidence quote must identify exactly one released span.")
        span = matching[0]
        rule = rules[node]
        _require(span["component_id"] == rule["component_id"]
                 and span["evidence_type"] in rule["eligible_evidence_types"],
                 "The quoted span is not eligible for this observation node.")
        offsets = _occurrences(span["text"], quote)
        _require(len(offsets) == 1, "The quoted evidence has ambiguous offsets within its span.")
        excluded = state in rule["excluded_states"]
        decisions.append({"node": node, "state": state, "disposition": "excluded" if excluded else "included",
                          "reason": "excluded_by_reviewed_policy" if excluded else "eligible_reviewed_span",
                          "span_id": span["span_id"], "source_quote": quote, "quote_start": offsets[0],
                          "quote_end": offsets[0]+len(quote), "evidence_type": span["evidence_type"],
                          "component_id": span["component_id"]})
        if not excluded:
            effective["evidence"][node] = state
            effective["mapping"].append(deepcopy(mapping))
    receipt = {"schema_version": 1, "model_contract_sha256": model_contract["sha256"],
               "policy_sha256": digest(policy), "packet_sha256": packet["sha256"],
               "case_id": packet["case_id"], "stage_id": packet["stage_id"],
               "source_plan_sha256": packet["source_plan_sha256"],
               "original_evidence": deepcopy(evidence), "original_mapping": deepcopy(mappings),
               "effective_evidence": deepcopy(effective["evidence"]), "effective_mapping": deepcopy(effective["mapping"]),
               "decisions": decisions}
    required = sorted(node for node, rule in rules.items() if rule.get("required_for_inference", False))
    if required:
        missing = [node for node in required if node not in effective["evidence"]]
        receipt["inference_availability"] = {
            "status": "unavailable" if missing else "available",
            "reason_code": "required_observation_unavailable" if missing else None,
            "required_nodes": required, "missing_nodes": missing}
    receipt["sha256"] = digest(receipt)
    return effective, receipt
