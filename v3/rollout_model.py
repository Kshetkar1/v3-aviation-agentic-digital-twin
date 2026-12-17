"""A deterministic effective-deceleration inverse for reviewed rollout samples.

This model estimates an average over each measured segment. Extrapolation is
conditional on that average continuing; it is not certified stopping performance,
a mechanical root-cause diagnosis, an operational action, or a probability model.
"""
from __future__ import annotations

from .input_limits import MAX_NARRATIVE_CHARACTERS
from copy import deepcopy
from fractions import Fraction
from itertools import product
import math


KNOT_TO_MPS = Fraction(1852, 3600)
FOOT_TO_METRE = Fraction(3048, 10000)
MODEL_ID = "constant-effective-deceleration-v1"
MEASUREMENT_KEYS = {"id", "speed_knots", "remaining_feet", "source_quote", "source_span_id"}
ASSUMPTIONS = [
    "Groundspeed and remaining runway distance refer to the same aircraft and sample location.",
    "The inverse estimates average effective longitudinal deceleration between samples, not brake force or a component fault.",
    "Each forecast conditionally holds the selected segment's effective deceleration constant beyond the observed segment.",
    "Surface, configuration, control inputs and deceleration can change; later observed samples must test rather than be inserted into an earlier forecast.",
    "Reported values can be approximate. No measurement-error distribution or probability has been inferred from their displayed precision.",
]


class RolloutModelError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise RolloutModelError(message)


def _number(value, name, *, nonnegative=False):
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except (OverflowError, ValueError):
        finite = False
    _require(finite, name + " must be a finite number.")
    _require(not nonnegative or value >= 0, name + " must be nonnegative.")
    return Fraction(str(value))


def _float(value):
    try:
        result = float(value)
    except (OverflowError, ValueError):
        raise RolloutModelError("The supplied values exceed the calculation's finite numeric range.") from None
    _require(math.isfinite(result) and (value == 0 or result != 0),
             "The supplied values exceed the calculation's finite numeric range.")
    return result


def _measurement(value):
    _require(type(value) is dict and set(value) == MEASUREMENT_KEYS, "Each sample needs identity, speed, runway distance and source references.")
    for key in ("id", "source_span_id", "source_quote"):
        _require(type(value[key]) is str and bool(value[key].strip()) and len(value[key]) <= (MAX_NARRATIVE_CHARACTERS if key == "source_quote" else 200),
                 "Every sample needs a nonempty bounded identity and source reference.")
    _number(value["speed_knots"], "Groundspeed", nonnegative=True)
    _number(value["remaining_feet"], "Remaining distance", nonnegative=True)
    return deepcopy(value)


def _projection(measurement, deceleration):
    speed = _number(measurement["speed_knots"], "Groundspeed", nonnegative=True) * KNOT_TO_MPS
    remaining = _number(measurement["remaining_feet"], "Remaining distance", nonnegative=True) * FOOT_TO_METRE
    base = {"sample_id": measurement["id"], "speed_knots": measurement["speed_knots"],
            "remaining_feet": measurement["remaining_feet"], "deceleration_m_s2": _float(deceleration),
            "formula": "stopping_distance_m = speed_m_s^2 / (2 * deceleration_m_s2); margin = remaining_distance - stopping_distance",
            "conditional": True}
    if speed == 0:
        return {**base, "status": "already_stopped", "stopping_distance_metres": 0.0,
                "stopping_distance_feet": 0.0, "margin_metres": _float(remaining),
                "margin_feet": measurement["remaining_feet"]}
    if deceleration <= 0:
        return {**base, "status": "no_finite_stop_under_model", "stopping_distance_metres": None,
                "stopping_distance_feet": None, "margin_metres": None, "margin_feet": None,
                "reason": "Constant or increasing groundspeed does not produce a finite stopping distance under this extrapolation."}
    stop = speed * speed / (2 * deceleration)
    return {**base, "status": "computed_conditional", "stopping_distance_metres": _float(stop),
            "stopping_distance_feet": _float(stop / FOOT_TO_METRE),
            "margin_metres": _float(remaining - stop), "margin_feet": _float((remaining - stop) / FOOT_TO_METRE)}


def _forecast(measurement, deceleration, boundary_remaining_feet):
    boundary = _number(boundary_remaining_feet, "Forecast boundary", nonnegative=True)
    remaining = _number(measurement["remaining_feet"], "Remaining distance", nonnegative=True)
    _require(boundary <= remaining, "The forecast boundary must be at or beyond the current sample along the runway.")
    distance = (remaining - boundary) * FOOT_TO_METRE
    speed = _number(measurement["speed_knots"], "Groundspeed", nonnegative=True) * KNOT_TO_MPS
    radicand = speed * speed - 2 * deceleration * distance
    stationary = speed == 0 and deceleration >= 0
    stopped_before = distance > 0 and (stationary or radicand < 0)
    stopped_at = not stationary and radicand == 0
    value = 0.0 if stationary or radicand <= 0 else math.sqrt(_float(radicand))
    return {"status": "computed_conditional", "origin_sample_id": measurement["id"],
            "boundary_remaining_feet": boundary_remaining_feet, "distance_ahead_metres": _float(distance),
            "horizon_type": "explicit_runway_distance_boundary", "conditional": True,
            "speed_at_boundary_m_s": value, "speed_at_boundary_knots": value / _float(KNOT_TO_MPS),
            "squared_speed_expression_m2_s2": _float(radicand),
            "stops_before_boundary": stopped_before, "stops_at_boundary": stopped_at,
            "boundary_reached_under_model": not stopped_before,
            "formula": "v_boundary^2 = v_current^2 - 2 * deceleration * distance_to_boundary",
            "interpretation": "Zero is the model's stopped state, not a claim that the aircraft reaches a more distant boundary at zero speed."}


def forecast_boundary(measurement, deceleration_m_s2, boundary_remaining_feet):
    """Forecast to an explicitly supplied downstream distance, never a guessed time."""
    sample = _measurement(measurement)
    deceleration = _number(deceleration_m_s2, "Effective deceleration")
    return _forecast(sample, deceleration, boundary_remaining_feet)


def _segment(previous, current):
    v0 = _number(previous["speed_knots"], "Groundspeed", nonnegative=True) * KNOT_TO_MPS
    v1 = _number(current["speed_knots"], "Groundspeed", nonnegative=True) * KNOT_TO_MPS
    distance = (_number(previous["remaining_feet"], "Remaining distance", nonnegative=True)
                - _number(current["remaining_feet"], "Remaining distance", nonnegative=True)) * FOOT_TO_METRE
    _require(distance > 0, "Samples must have strictly decreasing remaining runway distance.")
    deceleration = (v0 * v0 - v1 * v1) / (2 * distance)
    receipt = {"from_sample_id": previous["id"], "to_sample_id": current["id"],
               "speed_from_m_s": _float(v0), "speed_to_m_s": _float(v1),
               "distance_metres": _float(distance), "squared_speed_difference_m2_s2": _float(v0*v0-v1*v1),
               "denominator_metres": _float(2*distance), "effective_deceleration_m_s2": _float(deceleration),
               "signed_acceleration_m_s2": _float(-deceleration),
               "speed_trend": "slowing" if deceleration > 0 else "speeding_up" if deceleration < 0 else "constant_speed",
               "exact_deceleration_fraction": str(deceleration),
               "formula": "effective_deceleration = (previous_speed^2 - current_speed^2) / (2 * travelled_distance)",
               "source_span_ids": [previous["source_span_id"], current["source_span_id"]],
               "stopping_projection": _projection(current, deceleration)}
    return receipt, deceleration


def _sensitivity(previous, current, values):
    _require(type(values) is dict and set(values) == {"speed_delta_knots", "distance_delta_feet"},
             "Sensitivity requires explicit speed and distance perturbations.")
    dv = _number(values["speed_delta_knots"], "Speed perturbation", nonnegative=True)
    dr = _number(values["distance_delta_feet"], "Distance perturbation", nonnegative=True)
    valid, rejected = [], 0
    for signs in product((-1, 1), repeat=4):
        a, b = deepcopy(previous), deepcopy(current)
        a["speed_knots"] = _float(Fraction(str(a["speed_knots"])) + signs[0]*dv)
        b["speed_knots"] = _float(Fraction(str(b["speed_knots"])) + signs[1]*dv)
        a["remaining_feet"] = _float(Fraction(str(a["remaining_feet"])) + signs[2]*dr)
        b["remaining_feet"] = _float(Fraction(str(b["remaining_feet"])) + signs[3]*dr)
        if min(a["speed_knots"], b["speed_knots"], a["remaining_feet"], b["remaining_feet"]) < 0 or a["remaining_feet"] <= b["remaining_feet"]:
            rejected += 1; continue
        receipt, _ = _segment(a, b)
        valid.append({"signs": list(signs), "deceleration_m_s2": receipt["effective_deceleration_m_s2"],
                      "stopping_projection": receipt["stopping_projection"]})
    return {"status": "user_assumed_perturbation_sensitivity", "assumptions": deepcopy(values),
            "scope": "Independent signed perturbations of the last two samples only.",
            "is_confidence_interval": False, "is_measured_uncertainty": False,
            "valid_scenarios": valid, "rejected_nonphysical_scenarios": rejected,
            "limitations": ["Perturbation sizes are supplied assumptions, not inferred sensor accuracy.",
                            "Rejected nonphysical combinations are counted explicitly; the valid combinations are not a probability distribution."]}


def analyze_rollout(measurements, *, boundary_remaining_feet=None, sensitivity=None):
    """Estimate consecutive segment decelerations using only supplied samples."""
    _require(type(measurements) is list and 2 <= len(measurements) <= 1000,
             "Provide two to one thousand ordered rollout samples.")
    samples = [_measurement(value) for value in measurements]
    _require(len({sample["id"] for sample in samples}) == len(samples), "Repeated sample IDs are not additional evidence.")
    receipts, rates = [], []
    for a, b in zip(samples, samples[1:]):
        receipt, rate = _segment(a, b); receipts.append(receipt); rates.append(rate)
    current = samples[-1]
    initial_at_current = _projection(current, rates[0])
    updated_at_current = _projection(current, rates[-1])
    result = {"model_id": MODEL_ID, "status": "computed_deterministic", "method": "piecewise_constant_effective_deceleration",
              "measurements": samples, "sample_count": len(samples), "segments": receipts,
              "units": {"input_speed": "knots", "input_distance": "feet", "calculation_speed": "m/s",
                        "calculation_distance": "metres", "deceleration": "m/s^2",
                        "knot_to_m_s_exact": str(KNOT_TO_MPS), "foot_to_metre_exact": str(FOOT_TO_METRE)},
              "estimated_quantity": "Average effective longitudinal deceleration over the latest supplied segment.",
              "latest_effective_deceleration_m_s2": _float(rates[-1]),
              "initial_effective_deceleration_m_s2": _float(rates[0]),
              "parameter_change_m_s2": _float(rates[-1]-rates[0]),
              "observed_range": {"start_remaining_feet": samples[0]["remaining_feet"],
                                 "end_remaining_feet": current["remaining_feet"],
                                 "minimum_speed_knots": min(s["speed_knots"] for s in samples),
                                 "maximum_speed_knots": max(s["speed_knots"] for s in samples)},
              "comparison": {"basis": "Same latest observed position and speed; only the estimated deceleration changes.",
                             "initial_model_at_current_state": initial_at_current,
                             "updated_model_at_current_state": updated_at_current},
              "latest_stopping_projection": updated_at_current, "boundary_forecast": None,
              "sensitivity": None, "assumptions": deepcopy(ASSUMPTIONS),
              "uncertainty_status": "No measurement-error distribution or calibrated probability supplied.",
              "causal_diagnosis_status": "not_computed", "bayesian_probability_status": "not_computed",
              "decision_status": "No operational action or loss-optimal decision is calculated.",
              "limitations": ["This deterministic inverse does not identify the mechanical or human cause of the deceleration.",
                              "Conditional extrapolations are not validated aircraft stopping performance or operational guidance.",
                              "The caller must verify source quotations and stage availability before admitting observations."]}
    if boundary_remaining_feet is not None:
        result["boundary_forecast"] = _forecast(current, rates[-1], boundary_remaining_feet)
        result["comparison"]["initial_boundary_forecast_at_current_state"] = _forecast(current, rates[0], boundary_remaining_feet)
    if sensitivity is not None:
        result["sensitivity"] = _sensitivity(samples[-2], samples[-1], sensitivity)
    return result
