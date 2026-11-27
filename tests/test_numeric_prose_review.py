"""Pronoun-one is not a probability; quantities still require computed values."""
import unittest

from v3.engine import _decode_summary
from v3.final_review import validate_writer


def writer_case(reasoning):
    context = {"bayesian_result": {"status": "unavailable"},
               "outcomes_contract": {"prognosis": {"status": "unavailable"}},
               "current_narrative": "A warning was reported.",
               "candidate_statements": [{"id": "candidate", "statement": "A fault is possible.", "evidence": ["A warning was reported."]}]}
    draft = {"status": "unavailable", "summary": "The cause remains uncertain. Bayesian inference is unavailable.",
             "diagnosis": {"summary": "A fault is possible.", "observations": ["A warning was reported."],
                           "explanations": [{"candidate_id": "candidate", "reasoning": reasoning, "evidence": ["A warning was reported."]}],
                           "limitations": ["An independent measurement is missing."]},
             "prognosis": {"status": "unavailable", "summary": "Prognosis is unavailable.",
                           "limitations": ["No future model was supplied."]}}
    return draft, context


class NumericProseReviewTests(unittest.TestCase):
    def test_terminal_object_pronouns_are_allowed_in_decoder_and_reasoning(self):
        for sentence in (
            "The report does not describe one.",
            "The report does not identify one.",
            "The report does not mention one.",
            "A different mechanism is possible, but the report does not describe another one.",
            "The evidence does not distinguish either one.",
        ):
            with self.subTest(sentence=sentence):
                decoded = _decode_summary({"status": "unavailable", "summary": sentence}, "unavailable")
                self.assertIn(sentence, decoded)
                draft, context = writer_case(sentence)
                self.assertEqual(validate_writer(draft, context, _decode_summary)["diagnosis"]["explanations"][0]["reasoning"], sentence)

    def test_actual_quantities_remain_rejected(self):
        for sentence in (
            "The probability is one.", "The likelihood equals one.",
            "The estimate is one percent.", "The posterior is half.",
            "The posterior is 0.5.", "The posterior is 50%.",
            "There is one possible cause.", "Only one cause remains.",
            "At least one fault is present.", "One of the causes is possible.",
            "The probability is another one.", "The numerical value is either one.",
            "One.",
        ):
            with self.subTest(sentence=sentence):
                with self.assertRaises(ValueError):
                    _decode_summary({"status": "unavailable", "summary": sentence}, "unavailable")
                draft, context = writer_case(sentence)
                with self.assertRaises(ValueError):
                    validate_writer(draft, context, _decode_summary)

    def test_pronoun_exception_cannot_swallow_a_later_numeric_claim(self):
        for sentence in (
            "The report does not identify one; its probability is one.",
            "The report does not identify one fault.",
            "The report does not describe another one percent.",
            "The evidence does not distinguish either one percent or half.",
            "The report does not describe one, but the probability is 0.8.",
        ):
            with self.subTest(sentence=sentence):
                with self.assertRaises(ValueError):
                    _decode_summary({"status": "unavailable", "summary": sentence}, "unavailable")
                draft, context = writer_case(sentence)
                with self.assertRaises(ValueError):
                    validate_writer(draft, context, _decode_summary)


if __name__ == "__main__":
    unittest.main()
