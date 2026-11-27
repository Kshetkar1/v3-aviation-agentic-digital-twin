"""Independent arithmetic tests use invented rollout samples only."""
from copy import deepcopy
from decimal import Decimal, localcontext
import json
import math
import unittest

from v3.rollout_model import RolloutModelError, analyze_rollout, forecast_boundary


def sample(identifier, speed, remaining):
    return {"id": identifier, "speed_knots": speed, "remaining_feet": remaining,
            "source_quote": "Invented test measurement only.", "source_span_id": "test-span-" + identifier}


class RolloutModelTests(unittest.TestCase):
    def setUp(self):
        self.points = [sample("one", 40, 1000), sample("two", 30, 900), sample("three", 10, 700)]

    def test_inverse_matches_independent_decimal_arithmetic_and_energy(self):
        result = analyze_rollout(self.points[:2])
        with localcontext() as context:
            context.prec = 45
            conversion = Decimal(1852) / Decimal(3600)
            previous, current = Decimal(40)*conversion, Decimal(30)*conversion
            distance = Decimal(100)*Decimal("0.3048")
            expected = (previous**2-current**2)/(2*distance)
        segment = result["segments"][0]
        self.assertAlmostEqual(segment["effective_deceleration_m_s2"], float(expected), places=12)
        self.assertAlmostEqual(segment["speed_to_m_s"]**2,
            segment["speed_from_m_s"]**2-2*segment["effective_deceleration_m_s2"]*segment["distance_metres"], places=10)
        # Unit factors cancel in v1²/(v0²-v1²)*travelled feet.
        self.assertAlmostEqual(result["latest_stopping_projection"]["stopping_distance_feet"], 900/7, places=12)
        self.assertAlmostEqual(result["latest_stopping_projection"]["margin_feet"], 900-900/7, places=12)
        self.assertEqual(result["units"]["knot_to_m_s_exact"], "463/900")
        self.assertEqual(result["units"]["foot_to_metre_exact"], "381/1250")

    def test_parameter_comparison_uses_same_current_state_and_latest_adjacent_segment(self):
        result = analyze_rollout(self.points)
        self.assertEqual(len(result["segments"]), 2)
        self.assertEqual(result["latest_effective_deceleration_m_s2"], result["segments"][-1]["effective_deceleration_m_s2"])
        earlier, updated = (result["comparison"][key] for key in
                            ("initial_model_at_current_state", "updated_model_at_current_state"))
        self.assertEqual(earlier["sample_id"], "three")
        self.assertEqual(updated["sample_id"], "three")
        self.assertEqual(earlier["remaining_feet"], updated["remaining_feet"])
        self.assertNotEqual(earlier["deceleration_m_s2"], updated["deceleration_m_s2"])
        self.assertAlmostEqual(result["parameter_change_m_s2"],
                               updated["deceleration_m_s2"]-earlier["deceleration_m_s2"], places=12)

    def test_prefix_cannot_contain_later_measurements_and_inputs_are_not_mutated(self):
        original = deepcopy(self.points)
        early = analyze_rollout(self.points[:2], boundary_remaining_feet=800)
        later = analyze_rollout(self.points, boundary_remaining_feet=600)
        self.assertEqual(self.points, original)
        self.assertEqual(early["sample_count"], 2)
        self.assertNotIn("three", json.dumps(early))
        self.assertEqual(later["sample_count"], 3)
        self.assertEqual(early, analyze_rollout(self.points[:2], boundary_remaining_feet=800))

    def test_boundary_forecast_agrees_with_known_later_sample(self):
        result = analyze_rollout(self.points[:2], boundary_remaining_feet=800)
        forecast = result["boundary_forecast"]
        # First segment loses 700 knots² per 100ft; another100ft gives v²=200 knots².
        self.assertAlmostEqual(forecast["speed_at_boundary_knots"], math.sqrt(200), places=10)
        self.assertFalse(forecast["stops_before_boundary"])
        self.assertTrue(forecast["boundary_reached_under_model"])
        self.assertEqual(forecast["horizon_type"], "explicit_runway_distance_boundary")
        projected = forecast_boundary(self.points[1], result["latest_effective_deceleration_m_s2"], 800)
        self.assertAlmostEqual(projected["speed_at_boundary_knots"], math.sqrt(200), places=10)

    def test_stop_before_boundary_does_not_claim_boundary_was_reached(self):
        result = analyze_rollout(self.points[:2], boundary_remaining_feet=0)
        forecast = result["boundary_forecast"]
        self.assertEqual(forecast["speed_at_boundary_knots"], 0)
        self.assertTrue(forecast["stops_before_boundary"])
        self.assertFalse(forecast["boundary_reached_under_model"])
        self.assertLess(forecast["squared_speed_expression_m2_s2"], 0)

    def test_exact_stop_at_boundary_and_current_boundary_are_distinct(self):
        result = analyze_rollout([sample("one", 40, 1600), sample("two", 30, 900)], boundary_remaining_feet=0)
        self.assertTrue(result["boundary_forecast"]["stops_at_boundary"])
        self.assertFalse(result["boundary_forecast"]["stops_before_boundary"])
        self.assertTrue(result["boundary_forecast"]["boundary_reached_under_model"])
        current = analyze_rollout(self.points[:2], boundary_remaining_feet=900)["boundary_forecast"]
        self.assertAlmostEqual(current["speed_at_boundary_knots"], 30)
        self.assertFalse(current["stops_at_boundary"])

    def test_constant_speed_acceleration_and_stopped_states_are_explicit(self):
        steady = analyze_rollout([sample("one", 10, 100), sample("two", 10, 50)], boundary_remaining_feet=0)
        self.assertEqual(steady["latest_stopping_projection"]["status"], "no_finite_stop_under_model")
        self.assertIsNone(steady["latest_stopping_projection"]["stopping_distance_feet"])
        self.assertAlmostEqual(steady["boundary_forecast"]["speed_at_boundary_knots"], 10)
        faster = analyze_rollout([sample("one", 10, 100), sample("two", 20, 50)], boundary_remaining_feet=0)
        self.assertLess(faster["latest_effective_deceleration_m_s2"], 0)
        self.assertEqual(faster["latest_stopping_projection"]["status"], "no_finite_stop_under_model")
        self.assertGreater(faster["boundary_forecast"]["speed_at_boundary_knots"], 20)
        stopped = analyze_rollout([sample("one", 10, 100), sample("two", 0, 50)], boundary_remaining_feet=0)
        self.assertEqual(stopped["latest_stopping_projection"]["status"], "already_stopped")
        self.assertEqual(stopped["latest_stopping_projection"]["stopping_distance_metres"], 0)
        self.assertTrue(stopped["boundary_forecast"]["stops_before_boundary"])

    def test_invalid_samples_and_upstream_boundaries_fail(self):
        bad_inputs = [[], self.points[:1], [self.points[0], deepcopy(self.points[0])],
                      [sample("one", 1, 100), sample("two", 1, 100)],
                      [sample("one", 1, 100), sample("two", 1, 200)]]
        for value in (-1, math.nan, math.inf, True, "30", 10**400):
            bad_inputs.append([sample("one", 40, 1000), sample("two", value, 900)])
        bad_inputs.append([sample("one", 40, 1000), sample("two", 30, -1)])
        for records in bad_inputs:
            with self.subTest(records=records):
                with self.assertRaises(RolloutModelError): analyze_rollout(records)
        for boundary in (-1, 901, math.nan):
            with self.assertRaises(RolloutModelError): analyze_rollout(self.points[:2], boundary_remaining_feet=boundary)

    def test_unit_scaling_preserves_speed_loss_and_distance_margin_relationship(self):
        result = analyze_rollout(self.points[:2])
        doubled_distances = [{**point, "remaining_feet": point["remaining_feet"]*2} for point in self.points[:2]]
        scaled = analyze_rollout(doubled_distances)
        self.assertAlmostEqual(scaled["latest_effective_deceleration_m_s2"], result["latest_effective_deceleration_m_s2"]/2)
        self.assertAlmostEqual(scaled["latest_stopping_projection"]["stopping_distance_feet"], result["latest_stopping_projection"]["stopping_distance_feet"]*2)
        self.assertAlmostEqual(scaled["latest_stopping_projection"]["margin_feet"], result["latest_stopping_projection"]["margin_feet"]*2)

    def test_sensitivity_requires_explicit_assumptions_and_never_claims_confidence(self):
        without = analyze_rollout(self.points[:2])
        self.assertIsNone(without["sensitivity"])
        with self.assertRaises(RolloutModelError): analyze_rollout(self.points[:2], sensitivity={})
        result = analyze_rollout(self.points[:2], sensitivity={"speed_delta_knots": 1, "distance_delta_feet": 5})
        sensitivity = result["sensitivity"]
        self.assertFalse(sensitivity["is_confidence_interval"])
        self.assertFalse(sensitivity["is_measured_uncertainty"])
        self.assertEqual(len(sensitivity["valid_scenarios"]), 16)
        self.assertEqual(sensitivity["rejected_nonphysical_scenarios"], 0)
        nonphysical = analyze_rollout(self.points[:2], sensitivity={"speed_delta_knots": 100, "distance_delta_feet": 100})["sensitivity"]
        self.assertGreater(nonphysical["rejected_nonphysical_scenarios"], 0)


if __name__ == "__main__": unittest.main()
