from copy import deepcopy
import unittest

from v3.engine import RunError, ScriptedProviders, demo, run


class SpecialistResponseLimitTests(unittest.TestCase):
    def setUp(self):
        self.fixture = demo()

    def test_actual_specialist_requests_explain_limits_in_both_conditions(self):
        captured = []

        class Inspect(ScriptedProviders):
            def complete(self, actor, stage, task):
                if stage.startswith("specialist:"):
                    captured.append(deepcopy(task))
                return super().complete(actor, stage, task)

        for condition in ("without_history", "with_history"):
            captured.clear()
            history = [self.fixture["historical_report"]] if condition == "with_history" else None
            result = run(self.fixture["narrative"], condition=condition,
                         historical_reports=history, providers=Inspect())
            self.assertEqual(result["status"], "completed")
            self.assertTrue(captured)
            for task in captured:
                self.assertIn("at most 12 exact current-narrative quotations", task["instructions"])
                self.assertIn("at most 8 clearly possible explanations", task["instructions"])
                self.assertIn("JSON lists of nonempty strings", task["instructions"])

    def test_exact_existing_boundaries_remain_accepted(self):
        class AtLimit(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage.startswith("specialist:"):
                    packet["data"]["observations"] = [packet["data"]["observations"][0]] * 12
                    packet["data"]["hypotheses"] = [packet["data"]["hypotheses"][0]] * 8
                return packet

        result = run(self.fixture["narrative"], providers=AtLimit())
        self.assertEqual(result["status"], "completed")
        self.assertTrue(all(len(a["observations"]) == 12 and len(a["hypotheses"]) == 8
                            for a in result["assessments"]))

    def test_oversized_observations_are_preserved_and_rejected_not_truncated(self):
        class TooMany(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage.startswith("specialist:"):
                    packet["data"]["observations"] = [packet["data"]["observations"][0]] * 16
                return packet

        with self.assertRaisesRegex(RunError, "Evidence quotations must be a bounded list") as caught:
            run(self.fixture["narrative"], providers=TooMany())
        partial = caught.exception.partial
        rejected = partial["events"][-1]
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(len(rejected["output"]["result"]["observations"]), 16)
        self.assertEqual(partial["assessments"], [])

    def test_oversized_hypotheses_remain_rejected(self):
        class TooMany(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage.startswith("specialist:"):
                    packet["data"]["hypotheses"] = [packet["data"]["hypotheses"][0]] * 9
                return packet

        with self.assertRaisesRegex(RunError, "Specialist hypotheses must be a bounded list"):
            run(self.fixture["narrative"], providers=TooMany())


if __name__ == "__main__":
    unittest.main()
