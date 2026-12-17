"""Independent QC uses invented locked records, no provider or real references."""
from copy import deepcopy
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from tests import test_evaluation_protocol as fixtures
REFERENCE, OBSERVATION = fixtures.REFERENCE, fixtures.OBSERVATION
from v3.paired_evaluation import PairedEvaluationError, ARMS, _sealed
from v3.study_reports import _pair, StudyReportError


class IndependentQCTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.RubricBoundEvaluationTests(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store=self.fixture.store;self.pair_id=self.fixture.pair['pair_id']
        self.reviewer={'kind':'human','identity':'Invented independent reviewer'}

    def ready(self, status='scorable'):
        def first(payload):
            response=self.fixture.response(payload,status)
            if status!='scorable':
                for score in response['scores'].values():score['category']=status
            return response
        self.fixture.evaluate(first)
        return self.store.export_qc_packet(self.pair_id)

    def response(self,packet,status='scorable'):
        value=self.fixture.response(packet,status)
        if status!='scorable':
            for score in value['scores'].values():score['category']=status
        return value

    def test_packet_blind_and_lock_required_and_no_loader(self):
        with self.assertRaises(PairedEvaluationError):self.store.export_qc_packet(self.pair_id)
        with self.assertRaises(PairedEvaluationError):self.store.qc_reviews(self.pair_id)
        packet=self.ready()
        encoded=json.dumps(packet)
        for sentinel in (*ARMS,'PRIVATE_NOTE','PRIVATE_REFERENCE_PATH','raw_output','probability_metrics','semantic_review_id'):
            self.assertNotIn(sentinel,encoded)
        self.assertEqual(set(packet['predictions']),{'answer_1','answer_2'})
        self.assertIn(OBSERVATION,encoded)
        self.assertIn(REFERENCE,encoded)
        self.assertEqual(packet,self.store.export_qc_packet(self.pair_id))

    def test_independent_record_does_not_change_scores_until_explicit_whole_pair_adjudication(self):
        packet=self.ready('pending_review')
        original=self.store.evaluation(self.pair_id)
        response=self.response(packet)
        review=self.store.save_qc_review(self.pair_id,packet['packet_sha256'],self.reviewer,response)
        pending=self.store.reviewed_evaluation(self.pair_id)
        self.assertEqual(pending['scores'],pending['effective_scores'])
        self.assertIsNone(pending['qc_adjudication_sha256'])
        adjudication=self.store.adjudicate_qc(self.pair_id,packet['packet_sha256'],
            {'kind':'human','identity':'Invented adjudicator'},response,[review['qc_sha256']],
            'The cited exact reference establishes the observed problem and supported cause.')
        current=self.store.reviewed_evaluation(self.pair_id)
        self.assertEqual(original,self.store.evaluation(self.pair_id))
        self.assertEqual(current['effective_reference_assessment']['status'],'scorable')
        self.assertTrue(all(s['category']=='correct' for s in current['effective_scores'].values()))
        self.assertEqual(current['qc_adjudication_sha256'],adjudication['qc_sha256'])
        with self.assertRaises(PairedEvaluationError):self.store.adjudicate(self.pair_id,ARMS[0],'incorrect','reason','reviewer')
        view=self.store.get(self.pair_id);view.update(lock_receipt=self.store._locked(self.pair_id)[1],
            evaluation=original,quality_control=current['quality_control'])
        projected=_pair(view,'fixture-study')
        self.assertEqual(projected['evaluation']['score_basis'],'verified_whole_pair_qc_applied')
        self.assertTrue(all(s['category']=='correct' for s in projected['evaluation']['effective_scores'].values()))
        self.assertEqual(self.store.summarize([self.pair_id])['categories'][ARMS[0]]['correct'],1)

    def test_reject_stale_wrong_ids_quotes_inconsistent_common_and_missing_review(self):
        packet=self.ready();response=self.response(packet)
        variants=[]
        wrong=deepcopy(response);wrong['scores']['without_history']=wrong['scores'].pop('answer_1');variants.append(wrong)
        wrong=deepcopy(response);wrong['scores']['answer_1']['evidence_quotes'][0]['quote']='invented quotation';variants.append(wrong)
        wrong=deepcopy(response);wrong['reference_assessment']['status']='pending_review';wrong['reference_assessment']['core_causes']=[];variants.append(wrong)
        wrong=deepcopy(response);wrong['scores']['answer_1']['status']='ambiguous';variants.append(wrong)
        for wrong in variants:
            with self.assertRaises(ValueError):self.store.save_qc_review(self.pair_id,packet['packet_sha256'],self.reviewer,wrong)
        with self.assertRaises(PairedEvaluationError):self.store.save_qc_review(self.pair_id,'0'*64,self.reviewer,response)
        with self.assertRaises(PairedEvaluationError):self.store.adjudicate_qc(self.pair_id,packet['packet_sha256'],self.reviewer,response,['f'*64],'unsupported')
        self.assertFalse(list((self.store._directory(self.pair_id)/'quality_control').glob('*.json')))

    def test_tamper_filename_and_report_receipts_rejected(self):
        packet=self.ready();review=self.store.save_qc_review(self.pair_id,packet['packet_sha256'],self.reviewer,self.response(packet))
        view=self.store.get(self.pair_id);view.update(lock_receipt=self.store._locked(self.pair_id)[1],
            evaluation=self.store.evaluation(self.pair_id),quality_control=[{**review,'packet_sha256':'0'*64}])
        with self.assertRaises(StudyReportError):_pair(view,'fixture-study')
        path=self.store._directory(self.pair_id)/'quality_control'/f"{review['qc_sha256']}.json"
        path.rename(path.with_name('0'*64+'.json'))
        with self.assertRaises(PairedEvaluationError):self.store.reviewed_evaluation(self.pair_id)

    def test_adjudication_chain_is_explicit_and_originals_unchanged(self):
        packet=self.ready();response=self.response(packet)
        review=self.store.save_qc_review(self.pair_id,packet['packet_sha256'],self.reviewer,response)
        first=self.store.adjudicate_qc(self.pair_id,packet['packet_sha256'],self.reviewer,response,[review['qc_sha256']],'agreement')
        changed=self.response(packet,'unscorable')
        second_review=self.store.save_qc_review(self.pair_id,packet['packet_sha256'],self.reviewer,changed)
        second=self.store.adjudicate_qc(self.pair_id,packet['packet_sha256'],self.reviewer,changed,[second_review['qc_sha256']],'new exact scope review')
        self.assertEqual(second['previous_adjudication_sha256'],first['qc_sha256'])
        result=self.store.reviewed_evaluation(self.pair_id)
        self.assertEqual(result['effective_reference_assessment']['status'],'unscorable')
        self.assertTrue(all(s['category']=='unscorable' for s in result['effective_scores'].values()))
        self.assertTrue(all(s['category']=='correct' for s in result['scores'].values()))

    def test_legacy_and_whole_pair_adjudication_share_exclusive_lock(self):
        import fcntl
        packet=self.ready()
        path=self.store._directory(self.pair_id)/'evaluation.lock'
        with path.open('a+') as stream:
            fcntl.flock(stream,fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(PairedEvaluationError):
                self.store.adjudicate(self.pair_id,ARMS[0],'incorrect','reason','reviewer')
            with self.assertRaises(PairedEvaluationError):
                self.store.save_qc_review(self.pair_id,packet['packet_sha256'],self.reviewer,self.response(packet))
        self.assertFalse(list((self.store._directory(self.pair_id)/'adjudications').glob('*.json')))

    def test_numerical_model_hash_is_optional_strict_and_changes_pair_identity(self):
        contract=deepcopy(self.fixture.contract)
        contract['numerical_model_contract_sha256']='2'*64
        first=self.store.create(contract)
        contract['numerical_model_contract_sha256']='3'*64
        self.assertNotEqual(first['pair_id'],self.store.create(contract)['pair_id'])
        contract['numerical_model_contract_sha256']=None
        with self.assertRaises(PairedEvaluationError):self.store.create(contract)

    def test_failed_answers_cannot_get_correct_when_common_scorable(self):
        from v3.evaluation_qc import validate_response
        packet=self.ready();response=self.response(packet)
        packet['predictions']['answer_1']['status']='failed'
        with self.assertRaises(PairedEvaluationError):validate_response(packet,response)
        response['scores']['answer_1'].update(category='unanswered',evidence_quotes=[])
        validate_response(packet,response)


class IndependentQCAPITests(unittest.TestCase):
    ready = IndependentQCTests.ready
    response = IndependentQCTests.response
    # Reuse the fixture, but keep API tests distinct from the storage test cases.
    def setUp(self):
        IndependentQCTests.setUp(self)
        import server
        from types import SimpleNamespace
        self.studies=SimpleNamespace(get=lambda _: {'study_id':'fixture-study'})
        for target,value in [('server.paired_evaluation_store',lambda:self.store),('server.study_store',lambda:self.studies)]:
            p=patch(target,value);p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)
        self.base='http://127.0.0.1:'+str(self.http.server_port)

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(timeout=3)

    def request(self,path,body=None):
        req=Request(self.base+path,data=None if body is None else json.dumps(body).encode(),
                    headers={} if body is None else {'Content-Type':'application/json'})
        try:
            with urlopen(req) as response:return response.status,json.load(response)
        except HTTPError as response:return response.code,json.load(response)

    def test_http_scope_blinding_save_and_no_provider(self):
        packet=self.ready()
        path='/api/studies/fixture-study/runs/'+self.pair_id
        with patch('v3.providers.LiveProviders',side_effect=AssertionError('No provider in QC')):
            with patch.object(self.store,'summarize',side_effect=AssertionError('No labelled scores in QC list')):
                status,listing=self.request('/api/studies/fixture-study/qc-pairs')
            self.assertEqual(status,200)
            self.assertEqual(set(listing),{'runs'})
            self.assertTrue(listing['runs'])
            for forbidden in ('without_history','with_history','reference','correct','scores','summary'):
                self.assertNotIn(forbidden,json.dumps(listing))
            status,body=self.request(path+'/qc-packet');self.assertEqual(status,200);self.assertEqual(body,packet)
            self.assertEqual(self.request('/api/studies/wrong-study/runs/'+self.pair_id+'/qc-packet')[0],404)
            self.assertEqual(self.request('/api/studies/wrong-study/runs/'+self.pair_id+'/qc-reviews')[0],404)
            body={'packet_sha256':packet['packet_sha256'],'reviewer':self.reviewer,'response':self.response(packet)}
            status,review=self.request(path+'/qc-reviews',body);self.assertEqual(status,201)
            status,record=self.request(path+'/qc-adjudications',{**body,'review_ids':[review['qc_sha256']],'reason':'Independent agreement'})
            self.assertEqual(status,201);self.assertEqual(record['kind'],'whole_pair_qc_adjudication')
            status,result=self.request(path);self.assertEqual(status,200)
            self.assertEqual(result['evaluation']['qc_adjudication_sha256'],record['qc_sha256'])
            status,opaque=self.request(path+'/qc-reviews');self.assertEqual(status,200)
            self.assertEqual(set(opaque),{'pair_id','packet_sha256','quality_control'})
            self.assertEqual(len(opaque['quality_control']),2)
            self.assertNotIn('without_history',json.dumps(opaque))
            self.assertNotIn('PRIVATE_NOTE',json.dumps(opaque))
