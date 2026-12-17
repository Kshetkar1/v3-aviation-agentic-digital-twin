"""Bounded proposed causal explanations, separate from the numerical model."""

from .input_limits import MAX_NARRATIVE_CHARACTERS
from copy import deepcopy
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
MAX_NODES = 20
MAX_EDGES = 28


class ExplanationError(ValueError):
    pass


def demo_draft():
    return json.loads((ROOT / "config/explanation_demo.json").read_text())


def _require(condition, message):
    if not condition:
        raise ExplanationError(message)


def _text(value, name, maximum=3000):
    _require(type(value) is str and bool(value.strip()) and len(value) <= maximum,
             name + " must be nonempty bounded text.")


def validate_explanation_graph(draft, narrative, source):
    """Admit an acyclic, evidence-bound proposal without assigning probabilities.

    Arrows point from a possible cause to the effect it could explain. The UI
    starts its why-tree at reported observation roots and traverses arrows in
    reverse. Therefore every proposed node must have a forward path to a root.
    """
    _require(type(draft) is dict and set(draft) == {"nodes", "edges", "roots"},
             "An explanation draft must contain only nodes, edges and roots; numerical model fields are not allowed.")
    _text(narrative, "Current narrative", MAX_NARRATIVE_CHARACTERS)
    _text(source, "Explanation source", 3000)
    nodes, edges, roots = draft["nodes"], draft["edges"], draft["roots"]
    _require(type(nodes) is list and 1 <= len(nodes) <= MAX_NODES,
             "An explanation graph needs between one and twenty nodes.")
    _require(type(edges) is list and len(edges) <= MAX_EDGES,
             "An explanation graph may have at most twenty-eight edges.")
    _require(type(roots) is list and bool(roots) and all(type(root) is str for root in roots)
             and len(roots) == len(set(roots)), "Observation roots must be a nonempty unique ID list.")
    admitted, ids, observation_ids = [], set(), set()
    for node in nodes:
        required = {"id", "label", "kind", "evidence", "explanation"}
        _require(type(node) is dict and required <= set(node)
                 and set(node) <= required | {"probability", "status"},
                 "An explanation node has unknown or missing fields.")
        identifier = node["id"]
        _require(type(identifier) is str and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", identifier)
                 and identifier not in ids, "Explanation node IDs must be valid and unique.")
        ids.add(identifier)
        _text(node["label"], "Node label", 500)
        _text(node["explanation"], "Node explanation")
        _require(node["kind"] in {"observation", "hypothesis"}, "Unknown explanation node kind.")
        evidence = node["evidence"]
        _require(type(evidence) is list and len(evidence) <= 10
                 and all(type(quote) is str and bool(quote.strip()) and quote in narrative for quote in evidence),
                 "Explanation evidence must be exact nonempty quotes from the current narrative.")
        _require(node.get("probability") is None,
                 "Proposed explanation nodes cannot contain model-generated probabilities.")
        status = "observed" if node["kind"] == "observation" else "proposed"
        _require(node.get("status", status) == status,
                 "An explanation hypothesis cannot be labeled observed, verified or confirmed.")
        explanation = node["explanation"]
        if node["kind"] == "observation":
            # Exact labels prevent a generated physical-fault assertion from
            # being promoted to an observation by citing an indication nearby.
            _require(bool(evidence) and node["label"] in evidence,
                     "An observed node label must itself be an exact current-narrative quote.")
            observation_ids.add(identifier)
            explanation = "The current narrative reports: " + node["label"]
        admitted.append({"id": identifier, "label": node["label"], "kind": node["kind"],
                         "evidence": deepcopy(evidence), "explanation": explanation,
                         "status": status, "probability": None})
    _require(set(roots) == observation_ids,
             "Explanation roots must name all and only the reported observation nodes.")
    adjacency, incoming = {identifier: [] for identifier in ids}, {identifier: 0 for identifier in ids}
    admitted_edges, seen_edges = [], set()
    for edge in edges:
        required = {"source", "target", "rationale"}
        _require(type(edge) is dict and required <= set(edge) and set(edge) <= required | {"status"},
                 "An explanation edge has unknown or missing fields; probabilities and CPTs are not allowed.")
        start, end = edge["source"], edge["target"]
        _require(type(start) is str and type(end) is str and start in ids and end in ids and start != end,
                 "An explanation edge has an unknown endpoint or self-loop.")
        _require((start, end) not in seen_edges, "Duplicate explanation edges are not allowed.")
        _require(edge.get("status", "proposed") == "proposed", "Explanation relationships remain proposed.")
        _text(edge["rationale"], "Edge rationale")
        seen_edges.add((start, end))
        adjacency[start].append(end)
        incoming[end] += 1
        admitted_edges.append({"source": start, "target": end, "rationale": edge["rationale"], "status": "proposed"})
    _require(all(not adjacency[root] for root in roots),
             "Observed explanation roots must be terminal effects, not asserted causes.")
    ready = sorted(identifier for identifier in ids if incoming[identifier] == 0)
    ordered = []
    while ready:
        identifier = ready.pop(0)
        ordered.append(identifier)
        for end in adjacency[identifier]:
            incoming[end] -= 1
            if incoming[end] == 0:
                ready.append(end)
                ready.sort()
    _require(len(ordered) == len(ids), "The proposed explanation graph contains a cycle.")
    reachable, depth = {}, {}
    for identifier in reversed(ordered):
        reachable[identifier] = identifier in observation_ids or any(reachable[end] for end in adjacency[identifier])
        depth[identifier] = 0 if not adjacency[identifier] else 1 + max(depth[end] for end in adjacency[identifier])
    _require(all(reachable.values()), "Every explanation node must connect to a reported observation root.")
    return {"status": "proposed", "nodes": admitted, "edges": admitted_edges, "roots": list(roots),
            "source": source, "max_depth": max(depth.values()),
            "limitations": [
                "This is a proposed causal explanation graph, separate from the numerical Bayesian model.",
                "All hypothesis nodes and relationships are proposals. Their probabilities are unknown and remain null.",
                "Reported observation nodes preserve quoted narrative text; they do not independently verify the underlying physical state.",
                "No new node, edge, CPT, probability or selected winner enters Bayesian inference or Jev scoring from this graph.",
                "A branch without a supporting observation is a possible explanation, not an established fault or a reviewed mechanism.",
            ]}
