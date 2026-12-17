"""Forecast QC stays blinded and preserves raw review plus normalized results."""
from copy import deepcopy
import json
import unittest
from tests import test_prognosis_semantic_integration as fixtures
from v3.paired_evaluation import ARMS, _sealed
from v3.evaluation_qc import apply_records, validate_response
from v3.study_reports import _pair

class ForecastQCTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ForecastSemanticIntegrationTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.store=self.f.store;self.pid=self.f.pair['pair_id'];self.reviewer={'kind':'human','identity':'Invented independent reviewer'}

    def ready(self):
        self.store.lock(self.pid)
        self.original=self.store.evaluate(self.pid,lambda _:self.f.ref,self.f.response)
        return self.store.export_qc_packet(self.pid)

    def response(self,packet,status='scorable',kind='probabilistic_only'):
        return self.f.response(packet,status,kind)

    def test_packet_is_postlock_opaque_exact_and_reproducible(self):
        with self.assertRaises(ValueError):self.store.export_qc_packet(self.pid)
        packet=self.ready()
        self.assertEqual(packet['kind'],'blinded_prognosis_qc_packet')
        self.assertEqual(packet['evaluation_context']['task'],fixtures.TASK)
        for private in (*ARMS,'PRIVATE_NOTES','PRIVATE_SOURCE','probability_metrics','semantic_review_id','raw_output'):
            self.assertNotIn(private,json.dumps(packet))
        self.assertEqual(packet,self.store.export_qc_packet(self.pid))

    def test_raw_review_saved_normalized_and_only_explicit_adjudication_applies(self):
        packet=self.ready();response=self.response(packet)
        # Reviewer wrongly calls 45% categorical-correct; normalize, retain submitted verdict.
        review=self.store.save_qc_review(self.pid,packet['packet_sha256'],self.reviewer,response)
        self.assertEqual(review['schema_version'],2)
        self.assertEqual(review['submitted_response'],response)
        self.assertTrue(all(v['category']=='pending_review' for v in review['response']['scores'].values()))
        before=self.store.reviewed_evaluation(self.pid)
        self.assertIsNone(before['qc_adjudication_sha256'])
        adjudication=self.store.adjudicate_qc(self.pid,packet['packet_sha256'],self.reviewer,response,[review['qc_sha256']],'Keep probability separate.')
        after=self.store.reviewed_evaluation(self.pid)
        self.assertEqual(after['qc_adjudication_sha256'],adjudication['qc_sha256'])
        self.assertEqual(self.original,self.store.evaluation(self.pid))
        for arm in ARMS:
            self.assertEqual(after['effective_scores'][arm]['claim_kind'],'probabilistic_only')
            self.assertEqual(after['effective_scores'][arm]['probability_metrics'],self.original['scores'][arm]['probability_metrics'])

    def test_reclassification_requires_cited_independent_support_and_explicit_adjudication(self):
        # The first judge misclassifies an explicit forecast with a confidence value.
        contract=deepcopy(self.f.contract);contract['case_id']='explicit-categorical-invented-case'
        self.f.pair=self.f.f.pair=self.store.create(contract);self.pid=self.f.pair['pair_id']
        for arm in ARMS:
            self.store.save_prediction(self.pid,arm,self.f.f.prediction(arm,leading=None,candidates=[],
                probabilities={'fault':.45},text='The cart will veer before stopping; confidence 45%.'))
        packet=self.ready()
        original_review=self.store.save_qc_review(self.pid,packet['packet_sha256'],self.reviewer,self.response(packet))
        changed=self.response(packet,kind='categorical')
        # Automatic claim type is not ground truth: a second reviewer may disagree.
        review=self.store.save_qc_review(self.pid,packet['packet_sha256'],self.reviewer,changed)
        self.assertTrue(all(v['category']=='pending_review' for v in self.store.reviewed_evaluation(self.pid)['effective_scores'].values()))
        with self.assertRaisesRegex(ValueError,'cited independent'):
            self.store.adjudicate_qc(self.pid,packet['packet_sha256'],self.reviewer,changed,[original_review['qc_sha256']],'Unsupported reclassification')
        self.store.adjudicate_qc(self.pid,packet['packet_sha256'],self.reviewer,changed,[review['qc_sha256']],'Independent review identifies an explicit claim in the saved text.')
        result=self.store.reviewed_evaluation(self.pid)
        self.assertTrue(all(v['claim_kind']=='categorical' for v in result['effective_scores'].values()))
        self.assertTrue(all(v['claim_kind']=='probabilistic_only' for v in result['scores'].values()))
        # Returning to the first classification is still a new effective change.
        with self.assertRaisesRegex(ValueError,'cited independent'):
            self.store.adjudicate_qc(self.pid,packet['packet_sha256'],self.reviewer,self.response(packet),[review['qc_sha256']],'Unsupported reversal')
        self.store.adjudicate_qc(self.pid,packet['packet_sha256'],self.reviewer,self.response(packet),[original_review['qc_sha256']],'Supported reversal')
        self.assertTrue(all(v['claim_kind']=='probabilistic_only' for v in self.store.reviewed_evaluation(self.pid)['effective_scores'].values()))

    def test_wrong_identity_quote_scope_or_normalized_tamper_rejected(self):
        packet=self.ready();response=self.response(packet)
        with self.assertRaises(ValueError):self.store.save_qc_review(self.pid,'0'*64,self.reviewer,response)
        for mutate in ('quote','outcome','opaque'):
            bad=deepcopy(response)
            if mutate=='quote':bad['scores']['answer_1']['evidence_quotes'][0]['quote']='Absent invented quote.'
            elif mutate=='outcome':bad['reference_assessment']['evidence_quotes'].pop()
            else:bad['scores']['with_history']=bad['scores'].pop('answer_1')
            with self.subTest(mutate=mutate),self.assertRaises(ValueError):self.store.save_qc_review(self.pid,packet['packet_sha256'],self.reviewer,bad)
        review=self.store.save_qc_review(self.pid,packet['packet_sha256'],self.reviewer,response)
        pair,lock,predictions=self.store._locked(self.pid)
        tampered=deepcopy(review);tampered['response']['scores']['answer_1']['reason']='Resealed lie'
        tampered=_sealed({k:v for k,v in tampered.items() if k!='qc_sha256'},'qc_sha256')
        with self.assertRaisesRegex(ValueError,'normalization'):
            apply_records(pair,lock,predictions,self.original,[tampered])

    def test_common_uncertainty_and_abstention_normalization(self):
        packet=self.ready()
        for status in ('pending_review','unscorable'):
            normalized=validate_response(packet,self.response(packet,status))
            self.assertTrue(all(s['category']==status for s in normalized['scores'].values()))
        normalized=validate_response(packet,self.response(packet,kind='abstention'))
        self.assertTrue(all(s['category']=='unanswered' for s in normalized['scores'].values()))
        normalized=validate_response(packet,self.response(packet,kind='unclear'))
        self.assertTrue(all(s['category']=='pending_review' for s in normalized['scores'].values()))

    def test_forecast_context_rehash_does_not_accept_other_task_type(self):
        packet=self.ready();packet['evaluation_context']['task']['task_type']='diagnosis'
        with self.assertRaises(ValueError):validate_response(packet,self.response(packet))

    def test_no_or_null_evaluator_rejects_qc_cleanly(self):
        from v3.evaluation_qc import packet_for
        pair=deepcopy(self.f.pair)
        for identity in (None, [], 'invalid'):
            pair['contract']['semantic_evaluator']=identity
            with self.subTest(identity=identity),self.assertRaisesRegex(ValueError,'explicit frozen'):
                packet_for(pair,{}, {}, {})
        pair['contract'].pop('semantic_evaluator')
        with self.assertRaisesRegex(ValueError,'explicit frozen'):
            packet_for(pair,{}, {}, {})
