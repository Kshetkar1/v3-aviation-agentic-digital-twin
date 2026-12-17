"""Narrow prose guard regression; invented text only, no case answers."""
import unittest
from v3.final_review import has_numerical_claim


class QualitativeContributorTests(unittest.TestCase):
    def test_uncertain_causal_plurality_is_not_an_added_measurement(self):
        text=('For this retrospective diagnosis, the reported proximity establishes the outcome, '
              'and tower service provides context for hypotheses about sequencing, recognition, '
              'and communication. The observations do not directly conflict with any supplied '
              'hypothesis, but they do not distinguish among them or show whether more than one contributed.')
        self.assertFalse(has_numerical_claim(text))
        for noun in ('cause','factor','mechanism'):
            with self.subTest(noun=noun):
                self.assertFalse(has_numerical_claim(f'The report does not show whether more than one {noun} contributed.'))

    def test_real_counts_probabilities_and_measurements_still_rejected(self):
        for text in ('More than one aircraft failed.', 'More than one engine failed.',
                     'It is unknown whether more than one aircraft contributed.',
                     'The probability is one.', 'There is one percent probability.',
                     'The chance is one in three.', 'The probability is 0.4.',
                     'Clearance was 750 feet.', 'More than one cause contributed.'):
            with self.subTest(text=text):self.assertTrue(has_numerical_claim(text))

    def test_exception_never_hides_another_number_in_same_sentence(self):
        for text in ('It is unclear whether more than one contributed, with probability one.',
                     'It is unclear whether more than one cause contributed, at one percent.',
                     'It is unclear whether more than one factor contributed within 2 seconds.',
                     'It is unclear whether more than one mechanism contributed to one collision.',
                     'It is unclear whether more than one contributed, but two engines failed.'):
            with self.subTest(text=text):self.assertTrue(has_numerical_claim(text))

if __name__=='__main__':unittest.main()
