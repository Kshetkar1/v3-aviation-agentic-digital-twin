"""Candidate execution uses fake calls and private temporary artifacts only."""
from copy import deepcopy
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from tests import test_learning_cost_benchmark as fixtures
from scripts.prepare_learning_cost_benchmark import prepare_benchmark
from v3.learning_cost_benchmark import LearningCostBenchmarkRunner, LearningCostBenchmarkError, validate_manifest
from v3.model_contracts import digest


class CandidateBenchmarkRunTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LearningCostBenchmarkTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        for case in self.f.cases:
            p=Path(case['request_path']);req=json.loads(p.read_text())
            req['task']['context']['complete_historical_reports'][0]['narratives'].update(narr_accf='',narr_cause='')
            p.write_text(json.dumps(req))
            p=Path(case['response_path']);response=json.loads(p.read_text())
            response['request']['input']=json.dumps(req['task'],sort_keys=True)
            p.write_text(json.dumps(response))
        self.manifest=prepare_benchmark(self.f.cases,self.f.output)
        self.runner=LearningCostBenchmarkRunner(self.f.root/'runtime'/'candidate-runs')
        self.calls=[]

    def caller(self,body,meta):
        self.calls.append((deepcopy(body),deepcopy(meta)))
        row=next(r for r in self.manifest['cases'] if r['provider_wire']['candidate_proposed_body']==body)
        path=self.runner.root/self.manifest['sha256']/row['label']/'request.json'
        self.assertTrue(path.exists(),'The exact request must be durable before caller entry')
        self.assertEqual(json.loads(path.read_text())['body'],body)
        return {'request':deepcopy(body),'response':{'model':row['baseline_served_model'],'scripted':False,
                'usage':{'input_tokens':100,'output_tokens':10}},'data':deepcopy(row['baseline_saved_response']['data'])}

    def test_exact_manifest_source_body_and_valid_call_remain_review_pending(self):
        self.assertEqual(validate_manifest(self.f.output)[0],self.manifest)
        before={c['request_path']:Path(c['request_path']).read_bytes() for c in self.f.cases}
        result=self.runner.run_candidate(self.f.output,'short',self.caller)
        self.assertEqual(len(self.calls),1);body,meta=self.calls[0]
        self.assertEqual(body,self.manifest['cases'][0]['provider_wire']['candidate_proposed_body'])
        self.assertEqual(meta['source_reports'],self.manifest['cases'][0]['source_reports'])
        self.assertEqual(result['status'],'completed_candidate');self.assertEqual(result['acceptance_status'],'accepted')
        self.assertEqual(result['quality_review_status'],'pending_independent_review')
        self.assertEqual(result['cost_review_status'],'pending_usage_and_cost_review')
        self.assertFalse(result['approved_for_production']);self.assertFalse(result['active_plan_changed'])
        self.assertEqual(self.runner.status(self.f.output,'short'),result)
        self.assertEqual(before,{p:Path(p).read_bytes() for p in before})

    def test_reuse_requires_explicit_choice_and_does_not_call_again(self):
        self.runner.run_candidate(self.f.output,'short',self.caller)
        with self.assertRaises(LearningCostBenchmarkError):self.runner.run_candidate(self.f.output,'short',self.caller)
        result=self.runner.run_candidate(self.f.output,'short',self.caller,reuse_completed=True)
        self.assertTrue(result['reused']);self.assertEqual(len(self.calls),1)

    def test_invalid_quote_or_note_id_keeps_raw_response_and_stops_other_candidates(self):
        for kind in ('quote','revision'):
            runner=LearningCostBenchmarkRunner(self.f.root/'runtime'/kind)
            def bad(body,meta):
                response=self.caller(body,meta)
                if kind=='quote':response['data']['notes'][0]['quote']='Not present in the original report.'
                else:response['data']['revisions']=[{'previous_note_id':'0'*64,'replacement_note_index':0,'reason':'Not a supplied note'}]
                return response
            # caller checks only the primary runner path; create request check for this runner separately.
            def direct(body,meta):
                row=self.manifest['cases'][0];response={'request':body,'response':{'model':row['baseline_served_model'],'scripted':False},'data':deepcopy(row['baseline_saved_response']['data'])}
                if kind=='quote':response['data']['notes'][0]['quote']='Not in source'
                else:response['data']['revisions']=[{'previous_note_id':'0'*64,'replacement_note_index':0,'reason':'Unknown ID'}]
                return response
            result=runner.run_candidate(self.f.output,'short',direct)
            self.assertEqual(result['transport_status'],'returned');self.assertEqual(result['acceptance_status'],'rejected')
            self.assertTrue((runner.root/self.manifest['sha256']/'short'/'response.json').exists())
            with self.assertRaises(LearningCostBenchmarkError):runner.run_candidate(self.f.output,'long',lambda *_:self.fail('No next call after rejection'))

    def test_missing_or_wrong_sent_body_and_model_cannot_pass(self):
        for kind in ('missing','body','model'):
            runner=LearningCostBenchmarkRunner(self.f.root/'runtime'/kind)
            def call(body,meta):
                response={'request':deepcopy(body),'response':{'model':meta['expected_served_model'],'scripted':False},'data':deepcopy(self.manifest['cases'][0]['baseline_saved_response']['data'])}
                if kind=='missing':response.pop('request')
                elif kind=='body':response['request']['model']='other'
                else:response['response']['model']='other'
                return response
            result=runner.run_candidate(self.f.output,'short',call)
            self.assertNotEqual(result['acceptance_status'],'accepted')

    def test_transport_exception_is_recorded_and_not_retried(self):
        def failed(*args):raise RuntimeError('PRIVATE_ERROR_MUST_NOT_LEAK')
        result=self.runner.run_candidate(self.f.output,'short',failed)
        self.assertEqual(result['transport_status'],'unconfirmed')
        self.assertNotIn('PRIVATE_ERROR_MUST_NOT_LEAK',Path(result['failure_path']).read_text())
        with self.assertRaises(LearningCostBenchmarkError):self.runner.run_candidate(self.f.output,'short',failed,reuse_completed=True)

    def test_tampered_source_or_prepared_body_fails_before_request_or_call(self):
        source=Path(self.f.cases[0]['request_path']);source.write_text(source.read_text()+' ')
        with self.assertRaises(LearningCostBenchmarkError):self.runner.run_candidate(self.f.output,'short',lambda *_:self.fail('No call'))
        self.assertFalse(list(self.runner.root.glob('*/short/request.json')))
        # Restore exact original source bytes from embedded manifest, then corrupt body and reseal.
        source.write_text(json.dumps(self.manifest['cases'][0]['original_request'],indent=2))
        # Source JSON formatting differs intentionally, so still invalid even if semantically equal.
        with self.assertRaises(LearningCostBenchmarkError):validate_manifest(self.f.output)

    def test_resealed_body_change_rejected_even_with_new_manifest_hash(self):
        changed=deepcopy(self.manifest);changed['cases'][0]['provider_wire']['candidate_proposed_body']['model']='other'
        changed['sha256']=digest({k:v for k,v in changed.items() if k!='sha256'})
        p=self.f.root/'runtime'/'changed.json';p.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):self.runner.run_candidate(p,'short',lambda *_:self.fail('No call'))

    def test_failure_cannot_be_bypassed_by_resealing_manifest_at_same_root(self):
        def failed(*args):raise RuntimeError('failed')
        self.runner.run_candidate(self.f.output,'short',failed)
        changed=deepcopy(self.manifest);changed['created_at']='2026-11-29T00:00:00+00:00'
        changed['sha256']=digest({k:v for k,v in changed.items() if k!='sha256'})
        other=self.f.root/'runtime'/'resealed.json';other.write_text(json.dumps(changed))
        with self.assertRaisesRegex(LearningCostBenchmarkError,'different immutable'):
            self.runner.run_candidate(other,'long',lambda *_:self.fail('No call after reseal'))
        with self.assertRaisesRegex(LearningCostBenchmarkError,'different immutable'):
            self.runner.status(other,'short')

    def test_caller_cannot_mutate_sent_body_and_claim_acceptance(self):
        def mutate(body,meta):
            body['model']='changed-by-caller'
            return {'request':body,'response':{'model':meta['expected_served_model'],'scripted':False},
                    'data':deepcopy(self.manifest['cases'][0]['baseline_saved_response']['data'])}
        result=self.runner.run_candidate(self.f.output,'short',mutate)
        self.assertEqual(result['acceptance_status'],'rejected')
        folder=self.runner.root/self.manifest['sha256']/'short'
        self.assertTrue((folder/'response.json').exists())
        self.assertEqual(json.loads((folder/'request.json').read_text())['body']['model'],'test-model')
        with self.assertRaises(ValueError):self.runner.run_candidate(self.f.output,'long',self.caller)

    def test_caller_cannot_reseal_manifest_before_acceptance(self):
        def mutate(body,meta):
            response=self.caller(body,meta)
            changed=deepcopy(self.manifest);changed['created_at']='2026-11-29T00:00:00+00:00'
            changed['sha256']=digest({k:v for k,v in changed.items() if k!='sha256'})
            self.f.output.write_text(json.dumps(changed))
            return response
        result=self.runner.run_candidate(self.f.output,'short',mutate)
        self.assertEqual(result['acceptance_status'],'rejected')
        folder=self.runner.root/self.manifest['sha256']/'short'
        self.assertTrue((folder/'response.json').exists())
        self.assertFalse((folder/'acceptance.json').exists())
        self.assertEqual(len(self.calls),1)
        with self.assertRaisesRegex(LearningCostBenchmarkError,'different immutable'):
            self.runner.run_candidate(self.f.output,'long',self.caller)
        self.assertEqual(len(self.calls),1)

    def test_single_candidate_lock_and_crash_after_saved_response(self):
        started=threading.Event();release=threading.Event();results=[]
        def waiting(body,meta):started.set();release.wait(3);return self.caller(body,meta)
        thread=threading.Thread(target=lambda:results.append(self.runner.run_candidate(self.f.output,'short',waiting)))
        thread.start();self.assertTrue(started.wait(2))
        try:
            with self.assertRaisesRegex(LearningCostBenchmarkError,'already active'):
                self.runner.run_candidate(self.f.output,'long',self.caller)
        finally:release.set();thread.join(4)
        self.assertFalse(thread.is_alive());self.assertEqual(results[0]['acceptance_status'],'accepted')
        other=LearningCostBenchmarkRunner(self.f.root/'runtime'/'crash')
        from v3 import learning_cost_benchmark as module
        original=module._write
        def write(path,value):
            if Path(path).name=='acceptance.json':raise OSError('simulated crash')
            return original(path,value)
        def call(body,meta):return {'request':body,'response':{'model':meta['expected_served_model'],'scripted':False},'data':deepcopy(self.manifest['cases'][0]['baseline_saved_response']['data'])}
        with patch.object(module,'_write',side_effect=write):result=other.run_candidate(self.f.output,'short',call)
        self.assertTrue((other.root/self.manifest['sha256']/'short'/'response.json').exists())
        self.assertNotEqual(result['acceptance_status'],'accepted')
        with self.assertRaises(ValueError):other.run_candidate(self.f.output,'long',call)
