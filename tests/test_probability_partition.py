"""Invented arithmetic checks, never aviation probability fixtures."""
import math
import unittest
from v3.probability_partition import conditional_partition
from v3.bayes import infer


class ConditionalPartitionTests(unittest.TestCase):
    states = ["first", "second", "remaining"]

    def test_conditional_probability_is_not_an_independent_marginal(self):
        row = conditional_partition(.2, .5, self.states)
        self.assertEqual(row["probabilities"], {"first": .2, "second": .4, "remaining": .4})
        self.assertEqual(row["exact_probabilities"]["second"], "2/5")
        self.assertFalse(row["calibration_checked"])

    def test_impossible_condition_needs_no_invented_estimate(self):
        row = conditional_partition(1, None, self.states)
        self.assertEqual(row["probabilities"], {"first": 1., "second": 0., "remaining": 0.})
        self.assertFalse(row["second_condition_possible"])

    def test_missing_possible_condition_is_rejected(self):
        with self.assertRaises(ValueError):
            conditional_partition(.5, None, self.states)

    def test_unreachable_conditional_estimate_is_rejected(self):
        with self.assertRaises(ValueError):
            conditional_partition(1, .5, self.states)

    def test_invalid_probabilities_are_rejected(self):
        for bad in [True, False, -0.1, 1.1, float("nan"), float("inf"), "0.5"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                conditional_partition(bad, .4, self.states)
            with self.subTest(second=bad), self.assertRaises(ValueError):
                conditional_partition(.4, bad, self.states)

    def test_partition_must_have_three_distinct_states(self):
        for states in [[], ["a", "b"], ["a", "a", "b"], ["a", "", "c"], "abc"]:
            with self.subTest(states=states), self.assertRaises(ValueError):
                conditional_partition(.2, .3, states)

    def test_zero_first_and_boundary_second(self):
        self.assertEqual(conditional_partition(0, 1, self.states)["probabilities"],
                         {"first": 0., "second": 1., "remaining": 0.})
        self.assertEqual(conditional_partition(0, 0, self.states)["probabilities"],
                         {"first": 0., "second": 0., "remaining": 1.})

    def test_invented_rows_preserve_mass_across_grid(self):
        for a in [0, .01, .2, .5, .99, 1]:
            for b in [0, .01, .2, .5, .99, 1]:
                row = conditional_partition(a, None if a == 1 else b, self.states)["probabilities"]
                self.assertAlmostEqual(math.fsum(row.values()), 1, places=14)
                self.assertTrue(all(0 <= x <= 1 for x in row.values()))

    def test_rows_feed_existing_bayesian_engine_without_reusing_a_posterior(self):
        yes = conditional_partition(.8, .5, self.states)["probabilities"]
        no = conditional_partition(.1, .5, self.states)["probabilities"]
        model = {"model_id": "invented-partition-arithmetic", "invented": True,
                 "parameters_source": "Invented offline arithmetic only",
                 "assumptions": ["No real-world applicability"],
                 "nodes": [
                     {"id": "h", "label": "Invented hypothesis", "kind": "cause",
                      "states": ["yes", "no"], "parents": [],
                      "cpt": [{"when": {}, "probabilities": {"yes": .25, "no": .75}}]},
                     {"id": "e", "label": "Invented observation", "kind": "observation",
                      "states": self.states, "parents": ["h"],
                      "cpt": [{"when": {"h": "yes"}, "probabilities": yes},
                              {"when": {"h": "no"}, "probabilities": no}]}]}
        result = infer(model, {"e": "first"})
        # Bayes by hand: (.25 * .8) / ((.25 * .8) + (.75 * .1)) = 8/11.
        self.assertAlmostEqual(result["marginals"]["h"]["yes"], 8/11)
        self.assertAlmostEqual(infer(model, {})["marginals"]["h"]["yes"], .25)

    def test_impossible_evidence_is_not_smoothed_into_a_result(self):
        model = {"model_id": "invented-impossible-event", "nodes": [
            {"id": "x", "label": "Invented state", "kind": "observation",
             "states": ["possible", "impossible"], "parents": [],
             "cpt": [{"when": {}, "probabilities": {"possible": 1, "impossible": 0}}]}]}
        with self.assertRaisesRegex(ValueError, "zero probability"):
            infer(model, {"x": "impossible"})


if __name__ == "__main__":
    unittest.main()

