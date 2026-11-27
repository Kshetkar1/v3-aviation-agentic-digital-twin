"""Independent checks of the synthetic electrical-bench inverse and decision model."""
import copy
import json
import math
import unittest

from v3.research_model import (ResearchModelError, default_model, validate_model,
                              forward_voltage, infer_observations,
                              decision_analysis, realized_loss)


def observation(identifier, kind, value, sigma=0.3, time=0):
    return {"id": identifier, "kind": kind, "value": value, "unit": "V",
            "source": "Invented bench observation", "time_seconds": time,
            "uncertainty": {"distribution": "normal", "stddev": sigma,
                            "source": "Invented standard uncertainty"}}


class ResearchModelTests(unittest.TestCase):
    def setUp(self):
        self.model = default_model()

    def test_forward_equations_match_hand_calculation(self):
        self.assertAlmostEqual(forward_voltage(self.model, "healthy")["actual_voltage"], 14 * 6 / 6.1)
        self.assertAlmostEqual(forward_voltage(self.model, "indication_fault")["indicated_voltage"], 12)
        self.assertEqual(forward_voltage(self.model, "supply_fault")["actual_voltage"], 12)
        expected = 12 * math.exp(-120 / (6 * 60))
        self.assertAlmostEqual(forward_voltage(self.model, "supply_fault", 120)["actual_voltage"], expected)

    def test_inverse_matches_direct_independent_density_calculation(self):
        records = [observation("g", "indicated_voltage", 12), observation("r", "reference_voltage", 13.77)]
        result = infer_observations(self.model, records)
        means = {"healthy": (14 * 6 / 6.1, 14 * 6 / 6.1), "supply_fault": (12, 12), "indication_fault": (12, 14 * 6 / 6.1)}
        weights = {state: (1/3) * math.prod(math.exp(-0.5 * ((value - mean) / 0.3)**2) / (0.3 * math.sqrt(2 * math.pi))
                                                 for value, mean in zip((12, 13.77), state_means))
                   for state, state_means in means.items()}
        for state, weight in weights.items():
            self.assertAlmostEqual(result["posterior"][state], weight / sum(weights.values()), places=12)
        self.assertEqual(result["graph"]["most_likely_scenario"]["states"]["condition"], "indication_fault")
        self.assertGreater(result["posterior"]["indication_fault"], 0.999)
        json.dumps(result, allow_nan=False)

    def test_prior_and_cumulative_updates_do_not_double_count(self):
        gauge = observation("g", "indicated_voltage", 12)
        ref = observation("r", "reference_voltage", 13.77)
        first = infer_observations(self.model, [gauge])
        second = infer_observations(self.model, [gauge, ref])
        repeated = infer_observations(self.model, [gauge, gauge, ref])
        self.assertEqual(second["posterior"], repeated["posterior"])
        self.assertEqual(repeated["duplicate_ids_ignored"], ["g"])
        self.assertEqual(second["prior"], self.model["prior"])
        self.assertLess(first["posterior"]["indication_fault"], second["posterior"]["indication_fault"])
        conflicting = copy.deepcopy(gauge)
        conflicting["value"] = 11
        with self.assertRaises(ResearchModelError):
            infer_observations(self.model, [gauge, conflicting])

    def test_historical_prior_is_explicit_and_changes_ambiguous_case(self):
        data = [observation("g", "indicated_voltage", 12)]
        learned_prior = {"healthy": 0.2, "supply_fault": 0.6, "indication_fault": 0.2}
        before = infer_observations(self.model, data)
        after = infer_observations(self.model, data, learned_prior)
        self.assertAlmostEqual(before["posterior"]["supply_fault"], 0.5, places=6)
        self.assertAlmostEqual(after["posterior"]["supply_fault"], 0.75, places=6)
        self.assertEqual(after["prior"], learned_prior)

    def test_forecast_uses_explicit_horizon_and_condition_mixture(self):
        records = [observation("g", "indicated_voltage", 12)]
        result = infer_observations(self.model, records)
        pred = result["predictions"]
        expected = sum(result["posterior"][h] * 0.5 * math.erfc((forward_voltage(self.model, h, 120)["actual_voltage"] - 10) / (0.3 * math.sqrt(2))) for h in result["posterior"])
        self.assertAlmostEqual(pred["future_low_voltage_probability"], expected)
        self.assertEqual(pred["horizon_seconds"], 120)
        joint = result["graph"]["alternatives"]
        self.assertAlmostEqual(sum(item["posterior_probability"] for item in joint), 1)
        self.assertEqual(result["graph"]["most_likely_scenario"]["posterior_probability"], max(item["posterior_probability"] for item in joint))

    def test_decision_and_sensitivity_use_declared_loss_matrix(self):
        result = infer_observations(self.model, [observation("r", "reference_voltage", 12)])
        decision = decision_analysis(self.model, result)
        self.assertEqual(decision["selected_action"], "review_supply")
        for action in self.model["decision"]["actions"]:
            expected = sum(result["posterior"][state] * loss for state, loss in action["losses"].items())
            self.assertAlmostEqual(decision["expected_losses"][action["id"]], expected)
        self.assertEqual(len(decision["sensitivity"]), 9)
        self.assertEqual(realized_loss(self.model, "review_supply", "indication_fault"), 3)
        changed_model = copy.deepcopy(self.model)
        changed_model["parameters"]["horizon_seconds"] = 150
        with self.assertRaises(ResearchModelError):
            decision_analysis(changed_model, result)

    def test_admission_rejects_invented_real_use_and_bad_metadata(self):
        with self.assertRaises(ResearchModelError):
            validate_model(self.model, "real")
        reviewed = copy.deepcopy(self.model)
        reviewed.update({"invented": False, "scope": "reviewed_electrical_bench"})
        reviewed["provenance"]["parameter_status"] = "published"
        reviewed["provenance"]["source"] = "Explicit test-only review declaration; not an actual published model."
        reviewed["review"].update({"status": "reviewed", "evidence_kind": "real"})
        self.assertEqual(validate_model(reviewed, "real"), reviewed)
        bad = copy.deepcopy(self.model)
        bad["parameters"]["capacitance_farads"] = 0
        with self.assertRaises(ResearchModelError):
            validate_model(bad)
        malformed = observation("x", "reference_voltage", 13)
        malformed["unit"] = "mV"
        with self.assertRaises(ResearchModelError):
            infer_observations(self.model, [malformed])
        del malformed["uncertainty"]
        with self.assertRaises(ResearchModelError):
            infer_observations(self.model, [malformed])

    def test_extreme_likelihood_uses_log_sum_exp_without_nan(self):
        result = infer_observations(self.model, [observation("extreme", "reference_voltage", 100, sigma=1e-6)])
        self.assertAlmostEqual(sum(result["posterior"].values()), 1)
        self.assertTrue(all(math.isfinite(p) for p in result["posterior"].values()))
        json.dumps(result, allow_nan=False)

    def test_empty_evidence_is_the_case_free_prior_and_inputs_not_mutated(self):
        original = copy.deepcopy(self.model)
        result = infer_observations(self.model, [])
        self.assertEqual(result["posterior"], self.model["prior"])
        self.assertEqual(result["observations"], [])
        self.assertEqual(self.model, original)


if __name__ == "__main__":
    unittest.main()
