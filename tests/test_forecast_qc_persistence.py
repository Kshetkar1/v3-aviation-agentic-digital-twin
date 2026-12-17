"""Forecast QC persistence/reporting uses invented locked outcomes only."""
from copy import deepcopy
import json
import unittest

from tests import test_prognosis_semantic_integration as fixture
from tests import test_evaluation_qc as diagnosis_fixture
from v3.model_contracts import digest
from v3.paired_evaluation import ARMS, PairedEvaluationError
from v3.prognosis_evaluation_protocol import VERSION
from v3.study_reports import _pair, _counts, StudyReportError


class ForecastQCPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ForecastSemanticIntegrationTests()
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.store, self.pair_id = self.f.store, self.f.pair['pair_id']
        self.reviewer = {'kind': 'human', 'identity': 'Independent invented reviewer'}

    def ready(self):
        self.store.lock(self.pair_id)
        self.original = self.store.evaluate(self.pair_id, lambda _: self.f.ref, self.f.response)
        return self.store.export_qc_packet(self.pair_id)

    def projection(self):
        value = self.store.get(self.pair_id)
        value.update(lock_receipt=self.store._locked(self.pair_id)[1],
                     evaluation=self.store.evaluation(self.pair_id),
                     quality_control=self.store.reviewed_evaluation(self.pair_id)['quality_control'])
        return _pair(value, self.f.contract['study_id'])

    def test_safe_qc_metadata_and_packet_still_require_saved_lock(self):
        with self.assertRaises(PairedEvaluationError): self.store.export_qc_packet(self.pair_id)
        row = next(r for r in self.store.list_pairs() if r['pair_id'] == self.pair_id)
        self.assertTrue(row['qc_supported']); self.assertEqual(row['qc_protocol'], VERSION)
        for secret in ('PRIVATE_NOTES', 'PRIVATE_SOURCE', 'There is a 45%', 'scores', 'reference'):
            self.assertNotIn(secret, json.dumps(row))
        packet = self.ready()
        self.assertEqual(packet['kind'], 'blinded_prognosis_qc_packet')
        for secret in (*ARMS, 'PRIVATE_NOTES', 'PRIVATE_SOURCE', 'probability_metrics', 'semantic_review_id'):
            self.assertNotIn(secret, json.dumps(packet))

    def test_submitted_and_normalized_response_are_separately_preserved(self):
        packet = self.ready(); submitted = self.f.response(packet)
        self.assertTrue(all(v['category'] == 'correct' for v in submitted['scores'].values()))
        review = self.store.save_qc_review(self.pair_id, packet['packet_sha256'], self.reviewer, submitted)
        self.assertEqual(review['schema_version'], 2)
        self.assertEqual(review['submitted_response'], submitted)
        self.assertTrue(all(v['category'] == 'pending_review' for v in review['response']['scores'].values()))
        pending = self.store.reviewed_evaluation(self.pair_id)
        self.assertEqual(pending['scores'], pending['effective_scores'])
        self.assertIsNone(pending['qc_adjudication_sha256'])
        verdict = self.store.adjudicate_qc(self.pair_id, packet['packet_sha256'], self.reviewer,
            submitted, [review['qc_sha256']], 'Review both probability-only answers without imposing a threshold.')
        final = self.store.reviewed_evaluation(self.pair_id)
        self.assertEqual(final['qc_adjudication_sha256'], verdict['qc_sha256'])
        self.assertEqual(self.original, self.store.evaluation(self.pair_id))
        for arm in ARMS:
            self.assertEqual(final['effective_scores'][arm]['category'], 'pending_review')
            self.assertEqual(final['effective_scores'][arm]['claim_kind'], 'probabilistic_only')
            self.assertEqual(final['effective_scores'][arm]['probability_metrics'], self.original['scores'][arm]['probability_metrics'])

    def test_resealed_normalized_response_cannot_drift_from_submitted_response(self):
        packet = self.ready()
        review = self.store.save_qc_review(self.pair_id, packet['packet_sha256'], self.reviewer, self.f.response(packet))
        path = self.store._directory(self.pair_id)/'quality_control'/(review['qc_sha256']+'.json')
        changed = deepcopy(review)
        changed['response']['scores']['answer_1']['reason'] = 'Forged normalized explanation.'
        changed['qc_sha256'] = digest({k:v for k,v in changed.items() if k != 'qc_sha256'})
        path.unlink(); path.with_name(changed['qc_sha256']+'.json').write_text(json.dumps(changed))
        with self.assertRaises(ValueError): self.store.reviewed_evaluation(self.pair_id)

    def test_explicit_whole_pair_review_can_correct_automatic_claim_kind(self):
        # The original classifier mistakes an explicit categorical sentence for
        # probability-only wording. Its mistake must not become ground truth.
        contract = deepcopy(self.f.contract); contract['case_id'] = 'different-invented-case'
        pair = self.store.create(contract); self.pair_id = pair['pair_id']
        self.f.f.pair = pair
        for arm in ARMS:
            self.store.save_prediction(self.pair_id, arm, self.f.f.prediction(arm, leading=None, candidates=[],
                probabilities={'fault': .45}, text='The cart will veer before it stops.'))
        packet = self.ready()
        original_kind = self.f.response(packet)
        old_review = self.store.save_qc_review(self.pair_id, packet['packet_sha256'], self.reviewer, original_kind)
        corrected = self.f.response(packet, kind='categorical')
        new_review = self.store.save_qc_review(self.pair_id, packet['packet_sha256'], self.reviewer, corrected)
        interim = self.store.reviewed_evaluation(self.pair_id)
        self.assertTrue(all(v['category'] == 'pending_review' for v in interim['effective_scores'].values()))
        with self.assertRaises(ValueError):
            self.store.adjudicate_qc(self.pair_id, packet['packet_sha256'], self.reviewer, corrected,
                [old_review['qc_sha256']], 'This citation does not support the classification change.')
        self.store.adjudicate_qc(self.pair_id, packet['packet_sha256'], self.reviewer, corrected,
            [new_review['qc_sha256']], 'The exact answer explicitly predicts a veer before stopping.')
        final = self.store.reviewed_evaluation(self.pair_id)
        self.assertTrue(all(v['claim_kind'] == 'categorical' and v['category'] == 'correct'
                            for v in final['effective_scores'].values()))
        self.assertTrue(all(v['claim_kind'] == 'probabilistic_only' and v['category'] == 'pending_review'
                            for v in final['scores'].values()))
        self.assertEqual(final['scores'], self.original['scores'])

    def test_report_counts_supported_forecasts_and_preserves_original_scores(self):
        packet = self.ready()
        before = _counts([self.projection()])['quality_control']
        self.assertEqual(before['forecast_qc_applicable_pairs'], 1)
        self.assertEqual(before['pending_qc_pairs'], 1)
        self.assertEqual(before['forecast_independent_qc_unsupported_pairs'], 0)
        review = self.store.save_qc_review(self.pair_id, packet['packet_sha256'], self.reviewer, self.f.response(packet))
        middle = _counts([self.projection()])['quality_control']
        self.assertEqual(middle['independent_review_pairs'], 1)
        self.assertEqual(middle['pending_qc_pairs'], 1)
        self.store.adjudicate_qc(self.pair_id, packet['packet_sha256'], self.reviewer, self.f.response(packet),
                                 [review['qc_sha256']], 'Reviewed exact forecast wording.')
        projected = self.projection()
        after = _counts([projected])['quality_control']
        self.assertEqual(after['whole_pair_adjudicated_pairs'], 1)
        self.assertEqual(after['pending_qc_pairs'], 0)
        self.assertEqual(after['unresolved_review_pairs'], 1)
        self.assertEqual(projected['evaluation']['scores'], self.original['scores'])
        legacy = deepcopy(projected); legacy['contract']['semantic_evaluator']['prompt_version'] = 'paired_semantic_review_v2_blinded'
        unsupported = _counts([legacy])['quality_control']
        self.assertEqual(unsupported['forecast_independent_qc_unsupported_pairs'], 1)
        self.assertEqual(unsupported['qc_applicable_pairs'], 0)


class DiagnosisReceiptCompatibilityTests(unittest.TestCase):
    def test_diagnosis_qc_schema_and_submitted_response_remain_unchanged(self):
        f = diagnosis_fixture.IndependentQCTests(); f.setUp(); self.addCleanup(f.doCleanups)
        packet = f.ready(); response = f.response(packet)
        record = f.store.save_qc_review(f.pair_id, packet['packet_sha256'], f.reviewer, response)
        self.assertEqual(record['schema_version'], 1)
        self.assertNotIn('submitted_response', record)
        self.assertEqual(record['response'], response)
