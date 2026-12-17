"""Explicit, immutable instruction interventions for isolated experiments.

Absence of a profile preserves the original request instructions. A profile is
not an approval, a model change, a numerical parameter or an evaluation rubric.
"""
from copy import deepcopy

from .model_contracts import digest


class PromptProfileError(ValueError):
    pass


_SHARED = (
    "Explain what may have caused the event before explaining its downstream damage. "
    "For each candidate, explain the possible causal mechanism. Where relevant and supported by the supplied observations, "
    "identify the actor or system and its action or omission. Leave unsupported roles unknown; do not assign an actor merely "
    "to complete this structure. Cite the supplied evidence and distinguish observations, attributed reports, hypotheses, "
    "and missing information. Name conflicting reports and unknown facts that limit the account. If the mechanism is not "
    "supported, say it is unknown; do not invent blame, intent, responsibility, or certainty. Prioritize the best-supported "
    "causal account and retain all other candidates with their uncertainties."
)
_COORDINATOR = (
    "Preserve both routing decisions and every candidate for Jev evaluation and ranked forwarding. In synthesis, explain "
    "the leading causal account in plain English, including its actor/action/mechanism links and evidence limits. Keep "
    "compatible contributors and alternative explanations visible. Ranking does not verify a candidate, and a hypothesis "
    "must never become observed evidence in Bayesian encoding."
)


def causal_focus_profile():
    """Return a fresh copy of the one supported, development-only intervention."""
    result = {
        "schema_version": 1,
        "version": "causal_focus_v1",
        "scope": "development_instruction_comparison",
        "task_type": "diagnosis",
        "stages": ["specialist:*", "synthesize", "decode", "decode_revision"],
        "shared_instruction": _SHARED,
        "coordinator_instruction": _COORDINATOR,
    }
    result["sha256"] = digest(result)
    return result


def validate_prompt_profile(value):
    """Reject unknown profiles, altered wording, altered scope and false hashes."""
    expected = causal_focus_profile()
    if type(value) is not dict or set(value) != set(expected):
        raise PromptProfileError("The instruction profile is missing required fields or has unknown fields.")
    if type(value["schema_version"]) is not int or value != expected:
        raise PromptProfileError("The instruction profile is unknown or differs from its frozen wording and scope.")
    return deepcopy(expected)


def instruction_addition(profile, stage):
    """Return wording only for the declared intervention stages."""
    profile = validate_prompt_profile(profile)
    if type(stage) is not str:
        raise PromptProfileError("The instruction stage must be a string.")
    if stage.startswith("specialist:"):
        return profile["shared_instruction"]
    if stage in {"synthesize", "decode", "decode_revision"}:
        return profile["shared_instruction"] + " " + profile["coordinator_instruction"]
    return ""
