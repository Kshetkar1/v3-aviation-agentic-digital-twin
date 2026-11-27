import unittest

from v3.engine import RunError, _decode_summary


class DecoderUncertaintyTests(unittest.TestCase):
    def test_explicit_neither_nor_uncertainty_is_retained(self):
        summary = "Bayesian inference is unavailable. Neither reduced generator output nor a wiring fault was confirmed."
        self.assertEqual(_decode_summary({"status": "unavailable", "summary": summary}, "unavailable"), summary)

    def test_direct_negation_is_retained(self):
        summary = "Bayesian inference is unavailable; the evidence cannot confirm the cause."
        self.assertEqual(_decode_summary({"status": "unavailable", "summary": summary}, "unavailable"), summary)

    def test_no_bayesian_posterior_available_preserves_meaning(self):
        summary = "The cause remains uncertain, and no Bayesian posterior is available."
        self.assertEqual(_decode_summary({"status": "unavailable", "summary": summary}, "unavailable"), summary)

    def test_explicitly_not_calculated_is_not_a_positive_claim(self):
        summary = "Bayesian inference is not calculated because the required model is missing."
        self.assertEqual(_decode_summary({"status": "unavailable", "summary": summary}, "unavailable"), summary)

    def test_missing_phrase_gets_authoritative_status_without_fabricated_result(self):
        summary = "A reported warning supports alternative explanations; the physical cause remains unresolved."
        result = _decode_summary({"status": "unavailable", "summary": summary}, "unavailable")
        self.assertEqual(result, summary + " Bayesian inference is unavailable.")

    def test_missing_phrase_does_not_relax_false_certainty_or_numeric_rejection(self):
        for summary in ("The cause is certain.", "The fault has probability 99%."):
            with self.assertRaises(RunError):
                _decode_summary({"status": "unavailable", "summary": summary}, "unavailable")

    def test_no_independent_measurement_is_not_a_confirmation_claim(self):
        summary = "No independent measurement confirms that the voltage itself was low. Bayesian inference is unavailable."
        self.assertEqual(_decode_summary({"status": "unavailable", "summary": summary}, "unavailable"), summary)

    def test_negative_subject_does_not_hide_a_later_positive_claim(self):
        summary = "No independent measurement confirms low voltage; the cause is certain. Bayesian inference is unavailable."
        with self.assertRaises(RunError):
            _decode_summary({"status": "unavailable", "summary": summary}, "unavailable")

    def test_positive_claim_after_negated_sentence_is_rejected(self):
        summary = "Bayesian inference is unavailable. Neither explanation was confirmed. The physical cause is certain."
        with self.assertRaises(RunError):
            _decode_summary({"status": "unavailable", "summary": summary}, "unavailable")


if __name__ == "__main__":
    unittest.main()
