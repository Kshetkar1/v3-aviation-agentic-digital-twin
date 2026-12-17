"""Completed prose is not an absent answer; use invented locked fixtures only."""
import unittest
from unittest.mock import patch

from tests import test_paired_evaluation as fixtures
from v3.paired_evaluation import ARMS


class UnmappedAnswerScoringTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PairedEvaluationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store = self.fixture.store

    def test_completed_unmapped_text_stays_pending_with_probability_metrics(self):
        self.fixture.lock(leading=None, candidates=[], text='An invented forecast. ' * 200)
        result = self.fixture.evaluate()
        for score in result['scores'].values():
            self.assertEqual(score['category'], 'pending_review')
            self.assertEqual(score['execution_status'], 'completed')
            self.assertIn('meaning has not been assessed', score['reason'])
            self.assertIsNone(score['candidate_coverage'])
            self.assertAlmostEqual(score['probability_metrics']['items'][0]['brier'], .04)

    def test_missing_text_failed_and_explicit_unanswered_remain_unanswered(self):
        for status, text in [('completed', None), ('completed', ''), ('completed', ' \n '),
                             ('failed', 'Retained partial text.'),
                             ('unanswered', 'I explicitly abstain.')]:
            with self.subTest(status=status, text=text):
                prediction = self.fixture.prediction(ARMS[0], status=status,
                    leading=None, candidates=[], text=text)
                score = self.store._score(prediction, self.fixture.reference, self.fixture.contract)
                self.assertEqual(score['category'], 'unanswered')
        prediction = self.fixture.prediction(ARMS[0],
            leading={'target_id': 'fault', 'role': 'cause', 'polarity': 'uncertain'})
        self.assertEqual(self.store._score(prediction, self.fixture.reference,
                                         self.fixture.contract)['category'], 'unanswered')

    def test_reference_unsuitability_and_candidate_coverage_are_separate(self):
        prediction = self.fixture.prediction(ARMS[0], leading=None)
        score = self.store._score(prediction, self.fixture.reference, self.fixture.contract)
        self.assertEqual(score['category'], 'pending_review')
        self.assertTrue(score['candidate_coverage'])
        reference = {**self.fixture.reference, 'scorable': False}
        self.assertEqual(self.store._score(prediction, reference,
                                         self.fixture.contract)['category'], 'unscorable')
        reference = {**self.fixture.reference, 'reviewed': False}
        self.assertEqual(self.store._score(prediction, reference,
                                         self.fixture.contract)['category'], 'pending_review')

    def test_legacy_evaluation_requires_explicit_adjudication_and_stays_immutable(self):
        self.fixture.lock(leading=None, candidates=[], text='An invented forecast.')
        score_now = self.store._score
        def old_score(*args):
            score = score_now(*args)
            score.update(category='unanswered', reason='No completed leading answer was provided.')
            return score
        with patch.object(self.store, '_score', side_effect=old_score):
            old = self.fixture.evaluate()
        path = self.fixture.root / self.fixture.pair['pair_id'] / 'evaluation.json'
        old_bytes = path.read_bytes()
        self.assertEqual(self.store.evaluation(self.fixture.pair['pair_id']), old)
        self.assertEqual(self.store.reviewed_evaluation(self.fixture.pair['pair_id'])['scores'],
                         self.store.reviewed_evaluation(self.fixture.pair['pair_id'])['effective_scores'])
        self.store.adjudicate(self.fixture.pair['pair_id'], ARMS[0], 'pending_review',
                             'Completed text lacks a structured target mapping.', 'Fixture reviewer')
        reviewed = self.store.reviewed_evaluation(self.fixture.pair['pair_id'])
        self.assertEqual(reviewed['scores'][ARMS[0]]['category'], 'unanswered')
        self.assertEqual(reviewed['effective_scores'][ARMS[0]]['category'], 'pending_review')
        self.assertEqual(reviewed['scores'][ARMS[0]]['probability_metrics'],
                         reviewed['effective_scores'][ARMS[0]]['probability_metrics'])
        self.assertEqual(path.read_bytes(), old_bytes)


if __name__ == '__main__':
    unittest.main()
