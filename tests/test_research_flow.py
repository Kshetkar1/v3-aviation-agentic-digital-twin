from copy import deepcopy
import unittest

from v3.research import demo_dataset, learn_reports
from v3.research_flow import run_stage
from v3.research_model import default_model


class ResearchFlowTests(unittest.TestCase):
    def setUp(self):
        self.data = demo_dataset()
        self.learning = learn_reports(self.data)
        self.model = default_model()
        self.case = self.data["cases"][0]
        self.observations = self.case["stages"][0]["evidence"]

    def run_arm(self, condition, observations=None, previous_stage=None):
        return run_stage(self.model, self.observations if observations is None else observations,
                         self.learning[condition], condition, self.case["label"], previous_stage)

    def test_both_routes_and_shared_references_match_without_history_leak(self):
        a, b = self.run_arm("without_history"), self.run_arm("with_history")
        self.assertEqual(a["routing"], b["routing"])
        self.assertIn("general", a["routing"]["selected_roles"])
        self.assertEqual(a["learning_context"]["shared_references"], self.data["shared_references"])
        self.assertEqual(a["learning_context"]["shared_references"], b["learning_context"]["shared_references"])
        self.assertFalse(a["learning_context"]["sources"])
        self.assertTrue(b["learning_context"]["sources"])
        self.assertEqual(a["provider_calls"], 0)
        self.assertIn("tied", a["after"]["text"])
        self.assertEqual(len(a["rankings"]), 3)
        self.assertEqual(a["selected"], a["rankings"])
        self.assertEqual(a["candidate_handoff"]["forwarded_count"], 3)
        encoder = next(event for event in a["events"] if event["stage"] == "encode")
        self.assertEqual(encoder["input"]["selected_hypotheses"], a["rankings"])
        self.assertEqual(a["encoding"]["observed_hypotheses"], [])

    def test_previous_state_is_retained_but_prior_not_multiplied_again(self):
        first = self.run_arm("with_history")
        evidence = self.observations + self.case["stages"][1]["evidence"]
        second = self.run_arm("with_history", evidence, first)
        independent = self.run_arm("with_history", evidence)
        self.assertEqual(second["inference"]["posterior"], independent["inference"]["posterior"])
        first_electrical = next(u for u in first["specialist_updates"] if u["role"] == "electrical")
        second_electrical = next(u for u in second["specialist_updates"] if u["role"] == "electrical")
        self.assertEqual(second_electrical["before"], first_electrical["after"])
        wrong = deepcopy(first)
        wrong["case_label"] = "Different case"
        with self.assertRaises(ValueError):
            self.run_arm("with_history", evidence, wrong)

    def test_history_cannot_be_passed_to_control(self):
        with self.assertRaises(ValueError):
            run_stage(self.model, self.observations, self.learning["with_history"], "without_history", self.case["label"])


if __name__ == "__main__":
    unittest.main()
