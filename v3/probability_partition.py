"""Exact arithmetic for turning conditional binary estimates into one CPT row.

This module makes no provider calls, supplies no missing probabilities, and
does not establish calibration or admit a model for live use.
"""
from fractions import Fraction
import math


def _probability(value, label):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(label + " must be a finite probability from zero to one.")
    return Fraction(str(value))


def conditional_partition(first_probability, second_given_not_first, states):
    """Return a three-state row using the conditional probability chain rule.

    Ask P(first), then P(second | not first). The remaining state is everything
    else in the declared exhaustive partition. This is NOT normalization of
    three separately elicited marginal scores.

    The caller must justify the states, conditioning population and sources.
    Missing findings are not automatically a state in this partition.
    """
    if (type(states) not in (list, tuple) or len(states) != 3
            or any(type(s) is not str or not s.strip() for s in states)
            or len(set(states)) != 3):
        raise ValueError("Supply three distinct, nonempty states of an exhaustive partition.")
    first = _probability(first_probability, "First estimate")
    if first == 1 and second_given_not_first is not None:
        raise ValueError("The second estimate must be omitted when its conditioning event is impossible.")
    if second_given_not_first is None:
        if first != 1:
            raise ValueError("The conditional second estimate is required when not-first is possible.")
        second = None
    else:
        second = _probability(second_given_not_first, "Conditional second estimate")
    remainder = 1 - first
    second_joint = remainder * second if second is not None else Fraction(0)
    third_joint = remainder - second_joint
    values = [first, second_joint, third_joint]
    return {
        "method": "conditional_binary_partition",
        "states": list(states),
        "inputs": {"first_probability": first_probability,
                   "second_given_not_first": second_given_not_first},
        "probabilities": dict(zip(states, map(float, values))),
        "exact_probabilities": dict(zip(states, map(str, values))),
        "expressions": dict(zip(states, [
            "p_first", "(1 - p_first) * p_second_given_not_first",
            "(1 - p_first) * (1 - p_second_given_not_first)"])),
        "second_condition_possible": first != 1,
        "calibration_checked": False,
        "limitation": "Arithmetic only. The conditioning context, partition and probability sources require separate review.",
    }

