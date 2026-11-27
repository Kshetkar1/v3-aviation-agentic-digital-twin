from copy import deepcopy
import unittest

from v3.decisions import DecisionError, compare_decisions, demo_loss_model, expected_loss_decision, unavailable_decision


class DecisionTests(unittest.TestCase):
    def test_expected_loss_matches_independent_arithmetic(self):
        p = {"electrical_fault": 0.25, "indication_fault": 0.2, "other": 0.55}
        decision = expected_loss_decision(p, "toy", "original_prior")
        self.assertEqual(decision["expected_losses"]["review_supply_evidence"], 0.2 * 3 + 0.55 * 3)
        self.assertAlmostEqual(decision["expected_losses"]["review_indication_evidence"], 0.25 * 3 + 0.55 * 3)
        self.assertAlmostEqual(decision["expected_losses"]["collect_additional_evidence"], 0.25 * 1.2 + 0.2 * 1.2 + 0.55 * 0.2)
        self.assertEqual(decision["selected_action"], "collect_additional_evidence")
        self.assertEqual(decision["units"], "invented research loss units")

    def test_stage_evidence_changes_choice_under_same_explicit_loss_matrix(self):
        old_p = {"electrical_fault": 0.225 / 0.369, "indication_fault": 0.1 / 0.369, "other": 0.044 / 0.369}
        new_p = {"electrical_fault": 0.19125 / 0.27565, "indication_fault": 0.08 / 0.27565, "other": 0.0044 / 0.27565}
        old = expected_loss_decision(old_p, "toy", "case_posterior")
        new = expected_loss_decision(new_p, "toy", "case_posterior")
        comparison = compare_decisions(old, new, "prior-stage")
        self.assertEqual(old["selected_action"], "collect_additional_evidence")
        self.assertEqual(new["selected_action"], "review_supply_evidence")
        self.assertTrue(comparison["action_changed"])
        self.assertEqual(comparison["previous_stage_id"], "prior-stage")
        for action, delta in comparison["expected_loss_deltas"].items():
            self.assertAlmostEqual(delta, new["expected_losses"][action] - old["expected_losses"][action])

    def test_loss_ties_are_explicit_and_deterministic(self):
        model = demo_loss_model()
        for action in model["actions"]:
            action["losses"] = {state: 1 for state in model["states"]}
        decision = expected_loss_decision({"electrical_fault": 0.25, "indication_fault": 0.2, "other": 0.55}, "toy", "prior", model)
        self.assertEqual(decision["tie_count"], 3)
        self.assertEqual(decision["selected_action"], min(action["id"] for action in model["actions"]))

    def test_invalid_probabilities_and_changed_loss_basis_are_rejected(self):
        for probabilities in ({"electrical_fault": 1},
                              {"electrical_fault": 0.2, "indication_fault": 0.2, "other": 0.2},
                              {"electrical_fault": float("nan"), "indication_fault": 0.2, "other": 0.8},
                              {"electrical_fault": True, "indication_fault": 0, "other": 0}):
            with self.assertRaises(DecisionError):
                expected_loss_decision(probabilities, "toy", "prior")
        p = {"electrical_fault": 0.25, "indication_fault": 0.2, "other": 0.55}
        old = expected_loss_decision(p, "toy", "prior")
        changed = deepcopy(old)
        changed["loss_model"]["actions"][0]["losses"]["other"] = 900
        with self.assertRaises(DecisionError):
            compare_decisions(old, changed)

    def test_live_decision_is_unavailable_without_invented_substitution(self):
        decision = unavailable_decision()
        self.assertEqual(decision["status"], "unavailable")
        self.assertIsNone(decision["selected_action"])
        self.assertEqual(decision["probabilities"], {})
        self.assertEqual(compare_decisions(decision, decision)["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
