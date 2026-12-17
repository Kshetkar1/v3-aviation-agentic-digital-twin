"""Invented-string adversarial checks for uncertainty and final-writer validation."""
from copy import deepcopy
import unittest

from v3.engine import _decode_summary
from v3.final_review import FinalReviewError, validate_writer, validate_review


def context():
    return {"bayesian_result": {"status": "unavailable"},
            "outcomes_contract": {"prognosis": {"status": "unavailable"}},
            "current_narrative": "A warning was reported.",
            "candidate_statements": [{"id": "hyp_a", "statement": "A supply fault is possible.",
                                      "evidence": ["A warning was reported."]}]}


def draft():
    return {"status": "unavailable", "summary": "Bayesian inference is unavailable. The cause remains uncertain.",
            "diagnosis": {"summary": "The warning supports a possible fault, with uncertainty.",
                          "observations": ["A warning was reported."],
                          "explanations": [{"candidate_id": "hyp_a", "reasoning": "The reported warning is consistent with a possible supply fault.",
                                            "evidence": ["A warning was reported."]}],
                          "limitations": ["An independent measurement is missing."]},
            "prognosis": {"status": "unavailable", "summary": "Prognosis is unavailable because no future event is modeled.",
                          "limitations": ["No future-event model was supplied."]}}


class DecoderNegationReviewTests(unittest.TestCase):
    def test_negated_certainty_with_article_preserves_qualitative_explanation(self):
        statements = [
            "The approved observations support tentative explanations, not a confirmed cause.",
            "This is not an independently confirmed explanation.",
            "This is not the proven cause.",
        ]
        for statement in statements:
            with self.subTest(statement=statement):
                result = _decode_summary({"status": "unavailable", "summary": statement}, "unavailable")
                self.assertIn(statement, result)
                self.assertIn("Bayesian inference is unavailable.", result)

        value = draft()
        value["summary"] = statements[0]
        value["diagnosis"]["summary"] = statements[1]
        value["diagnosis"]["explanations"][0]["reasoning"] = statements[2]
        validated = validate_writer(value, context(), _decode_summary)
        self.assertEqual(validated["diagnosis"], value["diagnosis"])
        self.assertEqual(validated["prognosis"], value["prognosis"])
        self.assertEqual(validated["status"], "unavailable")

    def test_article_negation_cannot_hide_affirmative_or_double_negated_certainty(self):
        statements = [
            "This is not a confirmed cause, but the model confirms the cause.",
            "This is not a confirmed cause and the fault is certain.",
            "Not only is this a confirmed cause, it is certain.",
            "No cause is not a confirmed cause.",
            "None of these explanations is not a confirmed explanation.",
            "This is not not a confirmed cause.",
            "This is not an unconfirmed cause.",
            "This is not a report that confirms the cause.",
        ]
        for statement in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(ValueError):
                    _decode_summary({"status": "unavailable", "summary": statement}, "unavailable")

    def test_ordinary_negative_confirmation_remains_negative(self):
        statements = [
            "No cause is confirmed.", "No fault has been confirmed.",
            "None of these explanations is confirmed.", "The cause is not confirmed.",
            "We cannot confirm a cause.", "The evidence does not prove a cause.",
            "No evidence confirms the cause.", "Neither possibility is confirmed.",
            "No cause is yet confirmed.", "There is no confirmed cause.",
            "A cause has not been independently confirmed.",
            "The cause remains unconfirmed.", "It is uncertain whether a fault exists.",
            "No cause is proven.", "There is no proof of a fault.",
            "A definite cause has not been established.", "The cause is not certain.",
        ]
        for statement in statements:
            with self.subTest(statement=statement):
                result = _decode_summary({"status": "unavailable", "summary": statement}, "unavailable")
                self.assertIn(statement, result)
                self.assertIn("unavailable", result.lower())

    def test_negation_does_not_hide_a_separate_affirmative_claim(self):
        statements = [
            "The cause is confirmed.", "The warning proves a supply fault.",
            "No evidence confirms the cause, but the cause is certain.",
            "Neither earlier result was confirmed, but the current result confirms the cause.",
            "Not only is the cause confirmed, it is certain.",
            "No doubt the fault is confirmed.",
            "The cause is not unconfirmed.",
            "The cause is proven.", "The warning is proof of a fault.",
            "The fault is definite.", "The fault is certainly present.",
            "There is no proof of a fault, but the fault is definitely present.",
            "Neither sensor failed so the cause is confirmed.",
            "No cause is not confirmed.", "None of the causes is not confirmed.",
        ]
        for statement in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(ValueError):
                    _decode_summary({"status": "unavailable", "summary": "Bayesian inference is unavailable. " + statement}, "unavailable")

    def test_claim_restrictions_apply_to_diagnosis_and_candidate_reasoning(self):
        for field in ("summary", "reasoning"):
            value = draft()
            if field == "summary":
                value["diagnosis"][field] = "The cause is confirmed."
            else:
                value["diagnosis"]["explanations"][0][field] = "The warning proves the supply fault."
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    validate_writer(value, context(), _decode_summary)

    def test_negated_future_certainty_is_not_a_prediction(self):
        for statement in ("Prognosis is unavailable; we cannot say what will happen.",
                          "Prognosis is unavailable; no future outcome is guaranteed.",
                          "Prognosis is unavailable; a worsening fault is not guaranteed."):
            value = draft()
            value["prognosis"]["summary"] = statement
            with self.subTest(statement=statement):
                self.assertEqual(validate_writer(value, context(), _decode_summary)["prognosis"]["summary"], statement)

    def test_unavailable_prognosis_cannot_hide_positive_future_certainty(self):
        for statement in ("Prognosis is unavailable, but a fault will occur.",
                          "No future outcome is guaranteed, but damage will occur.",
                          "Prognosis is unavailable. We cannot say what will happen so damage will occur."):
            value = draft()
            value["prognosis"]["summary"] = statement
            with self.subTest(statement=statement):
                with self.assertRaises(FinalReviewError):
                    validate_writer(value, context(), _decode_summary)

    def test_other_boundaries_remain_strict(self):
        value = draft()
        value["diagnosis"]["observations"] = ["An invented measurement was reported."]
        with self.assertRaises(FinalReviewError):
            validate_writer(value, context(), _decode_summary)
        value = draft()
        value["diagnosis"]["summary"] = "The probability is 90%."
        with self.assertRaises(FinalReviewError):
            validate_writer(value, context(), _decode_summary)
        review = {"verdict": "accept", "issues": [], "checks": {
            "evidence_supported": True, "contradictions_addressed": True,
            "uncertainty_preserved": False, "probabilities_unchanged": True, "forecast_supported": True}}
        with self.assertRaises(FinalReviewError):
            validate_review(deepcopy(review))


if __name__ == "__main__":
    unittest.main()
