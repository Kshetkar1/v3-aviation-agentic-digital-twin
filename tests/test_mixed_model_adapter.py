"""Invented inputs only; no credentials or live provider calls."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch
from v3.mixed_model_adapter import StagePolicyProvider, MixedModelError, _ExactRequestProvider
from v3.stage_model_policy import SUPPORTED_BASELINE, stage_model_profile
from v3.providers import ProviderError
from v3.model_contracts import digest


class Budget:
    path = Path('/invented/private/budget.json')


class FakeProvider:
    def __init__(self, configuration, budget, binding):
        self.configuration, self.budget = configuration, budget
        self.binding = deepcopy(binding)
    def preflight(self): pass
    def complete(self, actor, stage, task):
        return {'request': deepcopy(self.binding['request']), 'response': {
            'model': self.binding['request']['model'], 'scripted': False, 'text': '{}', 'usage': {},
            'budget_receipt': {'reservation': {'reservation_id': 'fixture-reservation',
                'request_sha256': digest(self.binding['request']), 'model': self.binding['request']['model']},
                'reconciliation': {'status': 'settled', 'reservation_id': 'fixture-reservation'}}}, 'data': {}}
    def score(self, task):
        return self.complete('jev', 'score', task)


class MixedProviderTests(unittest.TestCase):
    def setUp(self):
        self.config = {'models': deepcopy(SUPPORTED_BASELINE)}
        self.profile = stage_model_profile(self.config, 'mixed_candidate_v1')
        self.task = {'instructions': 'Use only the invented facts.', 'context': {'fact': 'Invented test.'}}
        self.records, self.delegates = [], []
        self.gate = patch('v3.mixed_model_adapter._budget_gate');self.gate.start();self.addCleanup(self.gate.stop)
        self.provider = self.make()
    def factory(self, config, budget, binding):
        obj = FakeProvider(config, budget, binding);self.delegates.append(obj);return obj
    def make(self, **kw):
        return StagePolicyProvider(self.config, self.profile, Budget(), guard=lambda: None,
            recorder=lambda n,r:self.records.append((n,deepcopy(r))), provider_factory=kw.pop('provider_factory', self.factory), **kw)
    def test_preview_and_actual_request_match_at_every_known_stage(self):
        for key in self.profile['stages']:
            actor,stage=key.split('/',1)
            if actor=='jev':continue
            with self.subTest(key=key):
                p=self.make();preview=p.request_body_for_stage(actor,stage,self.task)
                packet=p.complete(actor,stage,self.task)
                self.assertEqual(preview,packet['request'])
                self.assertEqual(packet['response']['model'],self.profile['stages'][key]['model_id'])
    def test_mixed_selection_and_effort_are_explicit(self):
        routine=self.provider.request_body_for_stage('astra','coordinate',self.task)
        hard=self.provider.request_body_for_stage('astra','synthesize',self.task)
        self.assertEqual((routine['model'],routine['reasoning']['effort']),('gpt-6.2-sol','low'))
        self.assertEqual((hard['model'],hard['reasoning']['effort']),('gpt-6.2-astra','high'))
        self.assertEqual(self.provider.calls,0);self.assertEqual(self.delegates,[])
    def test_unknown_stage_rejected_before_factory(self):
        with self.assertRaises(ValueError):self.provider.complete('astra','unknown',self.task)
        self.assertEqual(self.delegates,[])
    def test_budget_blocks_before_provider_construction(self):
        with patch('v3.mixed_model_adapter._budget_gate',side_effect=ValueError('blocked')):
            with self.assertRaises(ValueError):self.provider.complete('astra','coordinate',self.task)
            with self.assertRaises(ValueError):self.provider.preflight()
        self.assertEqual(self.delegates,[])
    def test_changed_profile_or_configuration_rejected_before_factory(self):
        self.provider.configuration['models']['astra']['model_id']='changed'
        with self.assertRaises(MixedModelError):self.provider.complete('astra','coordinate',self.task)
        self.assertEqual(self.delegates,[])
    def test_wrong_return_model_saved_before_rejection(self):
        def factory(*args):
            d=self.factory(*args);old=d.complete
            def complete(*args):
                p=old(*args);p['response']['model']='wrong';return p
            d.complete=complete;return d
        with self.assertRaises(MixedModelError):self.make(provider_factory=factory).complete('astra','coordinate',self.task)
        self.assertEqual(self.records[-1][1]['packet']['response']['model'],'wrong')
    def test_changed_return_request_saved_before_rejection(self):
        def factory(*args):
            d=self.factory(*args);old=d.complete
            def complete(*args):
                p=old(*args);p['request']['reasoning']['effort']='high';return p
            d.complete=complete;return d
        with self.assertRaises(MixedModelError):self.make(provider_factory=factory).complete('astra','coordinate',self.task)
        self.assertEqual(len(self.records),1)
    def test_provider_task_mutation_rejected(self):
        def factory(*args):
            d=self.factory(*args);old=d.complete
            def complete(actor,stage,task):task['changed']=True;return old(actor,stage,task)
            d.complete=complete;return d
        original=deepcopy(self.task)
        with self.assertRaises(MixedModelError):self.make(provider_factory=factory).complete('astra','coordinate',self.task)
        self.assertEqual(self.task,original);self.assertEqual(len(self.records),1)
    def test_failed_response_is_kept_and_not_retried(self):
        def factory(*args):
            d=self.factory(*args)
            def complete(actor,stage,task):
                raise ProviderError('failure',d.binding['request'],{'model':d.binding['request']['model'],'text':'saved','usage':{}})
            d.complete=complete;return d
        p=self.make(provider_factory=factory)
        with self.assertRaises(ProviderError):p.complete('astra','coordinate',self.task)
        self.assertEqual(p.calls,1);self.assertEqual(self.records[-1][1]['packet']['response']['text'],'saved')
    def test_jev_all_candidates_preserved(self):
        task={'candidates':[{'id':'a','statement':'First invented proposition'},{'id':'b','statement':'Second invented proposition'}]}
        packet=self.provider.score(task)
        self.assertEqual(set(packet['request']['questions']),{'a','b'})
        self.assertEqual(packet['response']['model'],'jev-1.14.0')
    def test_explicit_call_limit(self):
        p=self.make(max_calls=1);p.complete('astra','coordinate',self.task)
        with self.assertRaises(MixedModelError):p.complete('astra','coordinate',self.task)
        self.assertEqual(len(self.records),1)
    def test_uncertain_or_mismatched_settlement_is_saved_and_stops_next_call(self):
        for defect in ('missing', 'unconfirmed', 'wrong_request', 'wrong_reservation', 'wrong_model'):
            with self.subTest(defect=defect):
                self.records.clear(); self.delegates.clear()
                def factory(*args):
                    d=self.factory(*args); old=d.complete
                    def complete(*args):
                        p=old(*args); receipt=p['response']['budget_receipt']
                        if defect=='missing': p['response'].pop('budget_receipt')
                        elif defect=='unconfirmed': receipt['reconciliation']['status']='unconfirmed'
                        elif defect=='wrong_request': receipt['reservation']['request_sha256']='wrong'
                        elif defect=='wrong_reservation': receipt['reconciliation']['reservation_id']='wrong'
                        elif defect=='wrong_model': receipt['reservation']['model']='wrong'
                        return p
                    d.complete=complete; return d
                p=self.make(provider_factory=factory)
                with self.assertRaises(MixedModelError): p.complete('astra','coordinate',self.task)
                self.assertEqual(len(self.records),1)
                self.assertIn('packet',self.records[0][1])
                with self.assertRaises(MixedModelError): p.complete('astra','coordinate',self.task)
                self.assertEqual(len(self.delegates),1)
    def test_real_sender_refuses_wrong_binding(self):
        d=object.__new__(_ExactRequestProvider);d._binding={'actor':'astra','task':self.task,'request':{'model':'expected'}}
        self.assertEqual(d.request_body('astra',self.task),{'model':'expected'})
        with self.assertRaises(MixedModelError):d.request_body('fable',self.task)
