"""Bounded writer/reviewer flow without paid calls or real answers."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from v3.engine import RunError, ScriptedProviders, demo, run
from v3.providers import ProviderError


class FinalReviewTests(unittest.TestCase):
    def execute(self, provider=None, mode="demo"):
        with patch("v3.providers.urlopen", side_effect=AssertionError("No provider calls in offline tests")):
            return run(demo()["narrative"], mode=mode, providers=provider or ScriptedProviders())

    def test_astra_writes_and_fable_reviews_without_changing_calculation(self):
        result = self.execute()
        self.assertEqual(result["final_review"]["status"], "accepted")
        self.assertEqual(result["final_review"]["revision_count"], 0)
        self.assertEqual(result["final_explanation"], result["final_review"]["accepted_draft"])
        self.assertEqual(result["events"][-1]["stage"], "final_review")
        self.assertIn("Fable", result["events"][-1]["actor"])
        bayesian = next(event for event in result["events"] if event["stage"] == "bayesian")
        self.assertEqual(result["bayesian"], bayesian["output"])
        self.assertIn(result["final_explanation"]["diagnosis"]["summary"], result["outcomes"]["diagnosis"]["statements"])
        self.assertIn(result["final_explanation"]["diagnosis"]["summary"], result["after"]["text"])
        self.assertIn(result["final_explanation"]["prognosis"]["summary"], result["after"]["text"])
        self.assertEqual(result["outcomes"]["prognosis"]["status"], "unavailable")
        self.assertEqual(result["outcomes"]["diagnosis"]["probabilities"], result["bayesian"]["posterior"])

    def test_one_revision_is_logged_then_reviewed_again(self):
        class ReviseOnce(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "final_review":
                    packet["data"]["verdict"] = "revise"
                    packet["data"]["checks"]["uncertainty_preserved"] = False
                    packet["data"]["issues"] = [{"section": "diagnosis", "problem": "Clarify missing inspection.", "correction": "State that inspection is unavailable."}]
                elif stage == "decode_revision":
                    packet["data"]["diagnosis"]["summary"] = "Inspection is unavailable, so the reported indications support tentative alternatives without establishing a physical cause."
                return packet
        result = self.execute(ReviseOnce())
        self.assertEqual(result["final_review"]["status"], "accepted")
        self.assertEqual(result["final_review"]["revision_count"], 1)
        self.assertEqual([event["stage"] for event in result["events"][-4:]], ["decode", "final_review", "decode_revision", "final_review_recheck"])
        self.assertIn("Inspection is unavailable", result["outcomes"]["diagnosis"]["statements"][0])
        self.assertEqual(len(result["final_review"]["reviews"]), 2)
        self.assertEqual(result["progress_plan"]["revision_steps_added"], 2)
        self.assertEqual(result["progress_plan"]["total_steps"], len(result["events"]))

    def test_unresolved_second_review_rejects_without_loop_or_fake_success(self):
        class AlwaysRevise(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage.startswith("final_review"):
                    packet["data"]["verdict"] = "revise"
                    packet["data"]["issues"] = [{"section": "diagnosis", "problem": "Unresolved uncertainty.", "correction": "Retain the limitation."}]
                return packet
        with self.assertRaises(RunError) as caught:
            self.execute(AlwaysRevise())
        result = caught.exception.partial
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["final_review"]["status"], "rejected")
        self.assertEqual(result["final_review"]["revision_count"], 1)
        self.assertNotIn("accepted_draft", result["final_review"])
        self.assertEqual(sum(event["stage"] == "decode_revision" for event in result["events"]), 1)
        self.assertEqual(result["after"]["text"], "")
        self.assertEqual(result["bayesian"]["status"], "computed")

    def test_direct_rejection_stops_without_revision(self):
        class Reject(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "final_review":
                    packet["data"]["verdict"] = "reject"
                    packet["data"]["issues"] = [{"section": "diagnosis", "problem": "Unsupported explanation.", "correction": "Do not accept."}]
                return packet
        with self.assertRaises(RunError) as caught:
            self.execute(Reject())
        self.assertEqual(caught.exception.partial["final_review"]["status"], "rejected")
        self.assertFalse(any(event["stage"] == "decode_revision" for event in caught.exception.partial["events"]))

    def test_writer_cannot_invent_forecast_probability_or_evidence(self):
        for mutation in ("forecast", "numeric", "evidence"):
            class BadWriter(ScriptedProviders):
                def complete(self, actor, stage, task):
                    packet = super().complete(actor, stage, task)
                    if stage == "decode":
                        if mutation == "forecast": packet["data"]["prognosis"]["status"] = "computed"
                        if mutation == "numeric": packet["data"]["diagnosis"]["summary"] = "The fault probability is 99%."
                        if mutation == "evidence": packet["data"]["diagnosis"]["observations"] = ["An inspection established a fault."]
                    return packet
            with self.subTest(mutation=mutation), self.assertRaises(RunError) as caught:
                self.execute(BadWriter())
            self.assertEqual(caught.exception.partial["final_review"]["status"], "failed")
            self.assertFalse(any(event["stage"].startswith("final_review") for event in caught.exception.partial["events"]))

    def test_live_unavailable_remains_unavailable_after_review(self):
        result = self.execute(mode="live")
        self.assertEqual(result["bayesian"]["status"], "unavailable")
        self.assertEqual(result["final_explanation"]["prognosis"]["status"], "unavailable")
        self.assertEqual(result["outcomes"]["diagnosis"]["status"], "tentative")
        self.assertEqual(result["outcomes"]["prognosis"]["status"], "unavailable")

    def test_missing_status_phrase_is_added_before_fable_reviews_writer(self):
        class MissingPhrase(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "decode":
                    packet["data"]["summary"] = "The reported warning supports alternative explanations; the physical cause remains unresolved."
                if stage == "final_review":
                    self.reviewed_summary = task["context"]["draft"]["summary"]
                return packet
        provider = MissingPhrase()
        result = self.execute(provider, mode="live")
        self.assertIn("Bayesian inference is unavailable.", provider.reviewed_summary)
        self.assertEqual(result["final_explanation"]["summary"], provider.reviewed_summary)
        self.assertEqual(result["bayesian"]["posterior"], {})

    def test_accept_requires_all_checks_pass_and_no_issues(self):
        class BadReviewer(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "final_review":
                    packet["data"]["checks"]["evidence_supported"] = False
                return packet
        with self.assertRaisesRegex(RunError, "cannot accept") as caught:
            self.execute(BadReviewer())
        self.assertEqual(caught.exception.partial["final_review"]["status"], "failed")

    def test_progress_events_include_writer_review_and_actual_completed_count(self):
        calls = []
        with patch("v3.progress.publish", side_effect=lambda *args, **kwargs: calls.append((args, kwargs))):
            result = self.execute()
        review = [item for item in calls if item[0][0] == "final_review"]
        self.assertEqual([item[0][2] for item in review], ["running", "completed"])
        self.assertEqual(review[-1][1]["completed_steps"], len(result["events"]))
        self.assertIsNone(calls[0][1]["total_steps"])
        self.assertEqual(review[-1][1]["total_steps"], len(result["events"]))
        self.assertEqual(result["progress_plan"]["total_steps"], len(result["events"]))

    def test_reviewer_transport_failure_is_not_accepted_or_retried(self):
        class FailedReview(ScriptedProviders):
            def complete(self, actor, stage, task):
                if stage == "final_review":
                    raise ProviderError("The reviewer could not be reached.")
                return super().complete(actor, stage, task)
        with self.assertRaises(RunError) as caught:
            self.execute(FailedReview())
        result = caught.exception.partial
        self.assertEqual(result["final_review"]["status"], "failed")
        self.assertEqual(result["events"][-1]["status"], "failed")
        self.assertEqual(result["bayesian"]["status"], "computed")
        self.assertNotIn("accepted_draft", result["final_review"])
        self.assertFalse(any(event["stage"] == "decode_revision" for event in result["events"]))


if __name__ == "__main__":
    unittest.main()
