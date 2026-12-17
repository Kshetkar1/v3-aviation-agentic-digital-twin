"""Offline cross-component safety checks; fixtures are invented, no provider calls."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.request import urlopen
from urllib.error import HTTPError

from v3.execution_budget import ExecutionBudget, BudgetError
from v3.research_tools import SpecialistResearch
from v3.source_gateway import FrozenSourceGateway, SourceGatewayError
from v3.paired_evaluation import PairedEvaluationStore, PairedEvaluationError, ARMS


class ResearchBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.text = 'Invented general engineering reference.'
        self.policy = {'schema_version':1, 'max_bytes':10000, 'timeout_seconds':2, 'sources':[
            {'source_id':'shared-reference', 'url':'https://example.org/general', 'kind':'background',
             'content_sha256':sha256(self.text.encode()).hexdigest()},
            {'source_id':'PRIVATE_HISTORY_METADATA', 'url':'https://example.org/private-training', 'kind':'assigned_history',
             'content_sha256':sha256(b'private training').hexdigest()}]}
        self.index = {'schema_version':1, 'coverage_status':'reviewed', 'held_out':[], 'assigned_history':[], 'ambiguous_patterns':[]}
        self.fetch = Mock(return_value={'url':'https://example.org/general','content_type':'text/plain','body':self.text.encode()})
        self.gateway = FrozenSourceGateway(self.policy, self.index, root=self.root, fetcher=self.fetch)
        self.provider = Mock()
        self.provider.complete.return_value = {'data':{'sources':[]},'request':{},'response':{}}

    def test_no_history_planner_receives_only_screened_inventory(self):
        research = SpecialistResearch(self.gateway,self.provider)
        research('mechanical', {'condition':'without_history','current_narrative':'Invented clue'})
        packet = self.provider.complete.call_args.args[2]
        self.assertNotIn('PRIVATE_HISTORY_METADATA',json.dumps(packet))
        self.assertEqual(len(packet['context']['available_sources']),1)
        research('mechanical', {'condition':'with_history','current_narrative':'Invented clue'})
        packet = self.provider.complete.call_args.args[2]
        self.assertEqual(len(packet['context']['available_sources']),2)

    def test_unknown_condition_rejected_before_planning(self):
        with self.assertRaises(SourceGatewayError):
            SpecialistResearch(self.gateway,self.provider)('mechanical', {'condition':'history-maybe'})
        self.provider.complete.assert_not_called()
        self.fetch.assert_not_called()

    def test_generated_private_query_cannot_reach_transport_or_result(self):
        self.index['held_out'] = [{'identifiers':['PRIVATECASE123'], 'aliases':[], 'urls':[], 'text_fragments':[], 'text_fingerprints':[]}]
        gateway = FrozenSourceGateway(self.policy,self.index,root=self.root,fetcher=self.fetch)
        self.provider.complete.return_value['data']['sources'] = [{'url':'https://example.org/general','query':'PRIVATECASE123 cause'}]
        self.provider.complete.return_value['response'] = {'output':[{'text':'PRIVATECASE123 cause'}],
                                                         'usage':{'input_tokens':4,'output_tokens':3}}
        result = SpecialistResearch(gateway,self.provider)('general',{'condition':'without_history'})
        self.fetch.assert_not_called()
        self.assertEqual(result['references'],[])
        self.assertNotIn('PRIVATECASE123',json.dumps(result))
        self.assertEqual(result['receipts'][0]['status'],'blocked')


class BudgetBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name).resolve()/'budget.json'
        self.pricing={'rates':[{'model_id':'fixture','rates':{'input':'10','output':'20'}}]}

    def test_deadline_survives_provider_and_server_reconstruction(self):
        with patch('v3.execution_budget.time.time',return_value=1000):
            first=ExecutionBudget(self.path)
            first.configure('1',10,10)
            first.reserve({'model':'fixture','max_tokens':1},self.pricing)
        with patch('v3.execution_budget.time.time',return_value=1011):
            recreated=ExecutionBudget(self.path)
            with self.assertRaises(BudgetError):
                recreated.reserve({'model':'fixture','max_tokens':1},self.pricing)
        self.assertEqual(recreated.status()['reserved_calls'],1)

    def test_zero_cost_reservation_cannot_reset_call_limit(self):
        budget=ExecutionBudget(self.path);budget.configure('1',1,30)
        free={'rates':[{'model_id':'fixture','rates':{'input':'0','output':'0'}}]}
        budget.reserve({'model':'fixture','max_tokens':1},free)
        with self.assertRaises(BudgetError):
            ExecutionBudget(self.path).configure('1',1,30)

    def test_invalid_rates_fail_before_persisted_reservation(self):
        budget=ExecutionBudget(self.path);budget.configure('1',10,30)
        for value in ('-10','NaN','Infinity','invalid'):
            with self.subTest(rate=value):
                pricing={'rates':[{'model_id':'fixture','rates':{'input':value,'output':'20'}}]}
                with self.assertRaises(BudgetError):budget.reserve({'model':'fixture','max_tokens':1},pricing)
                self.assertEqual(budget.status()['reserved_calls'],0)


class PairedHTTPBoundaryTests(unittest.TestCase):
    def setUp(self):
        import server
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=PairedEvaluationStore(Path(self.temp.name).resolve())
        self.study='fixture-study'
        self.contract={'study_id':self.study,'case_id':'event-one','task_type':'diagnosis','target_id':'fault','horizon':None,
            'observations_sha256':'a'*64,'shared_settings_sha256':'b'*64,'source_policy_sha256':'c'*64,
            'shared_model_sha256':'d'*64,'history_knowledge_sha256':'e'*64,'baseline_table_sha256':None,'history_table_sha256':None}
        self.pair=self.store.create(self.contract)
        for name,value in [('paired_evaluation_store',self.store),('study_store',Mock(get=Mock(return_value={'study_id':self.study})))]:
            p=patch.object(server,name,return_value=value);p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)
        self.base='http://127.0.0.1:'+str(self.http.server_port)

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(timeout=3)

    def get(self,path):
        try:
            with urlopen(self.base+path) as response:return response.status,json.load(response)
        except HTTPError as response:return response.code,json.load(response)

    def finish(self, contract):
        pair=self.store.create(contract)
        for arm in ARMS:
            prediction={'status':'completed','leading':None,'candidates':[], 'probabilities':{},'probability_kind':'none',
                'provenance':{'contract_sha256':pair['contract_sha256'],
                    **{key:contract[key] for key in ['observations_sha256','shared_settings_sha256','source_policy_sha256','shared_model_sha256']},
                    'knowledge_sha256':None if arm=='without_history' else contract['history_knowledge_sha256'],
                    'table_sha256':None,'fresh_context_id':arm}}
            self.store.save_prediction(pair['pair_id'],arm,prediction)
        self.store.lock(pair['pair_id'])
        self.store.evaluate(pair['pair_id'],lambda _: {'task_type':contract['task_type'],'reviewed':True,'scorable':True,
            'accepted_targets':['fault'],'contradicted_targets':[],'answer_space_complete':False,
            'binary_labels':{},'categorical_target':None,'horizon':contract['horizon'],
            'source_receipt':{'source':'invented-only'},'text':'PRIVATE_REFERENCE_SENTINEL'})
        return pair

    def test_pending_pair_remains_visible_without_evaluation_summary(self):
        status,value=self.get('/api/studies/'+self.study+'/runs')
        self.assertEqual(status,200)
        self.assertEqual(value['runs'][0]['pair_id'],self.pair['pair_id'])
        self.assertFalse(value['runs'][0]['locked'])
        self.assertNotIn('reference',json.dumps(value))

    def test_other_study_cannot_open_pair(self):
        status,value=self.get('/api/studies/different-study/runs/'+self.pair['pair_id'])
        self.assertEqual(status,404)
        self.assertNotIn(self.pair['pair_id'],json.dumps(value))

    def test_pending_and_different_forecast_horizons_stay_separate_in_summary(self):
        first=self.finish({**self.contract,'case_id':'event-two','task_type':'prognosis',
            'horizon':{'kind':'time','value':1,'unit':'hours'}})
        second=self.finish({**self.contract,'case_id':'event-three','task_type':'prognosis',
            'horizon':{'kind':'time','value':24,'unit':'hours'}})
        status,value=self.get('/api/studies/'+self.study+'/runs')
        self.assertEqual(status,200)
        self.assertEqual(len(value['runs']),3)
        self.assertNotIn('PRIVATE_REFERENCE_SENTINEL',json.dumps(value))
        self.assertEqual(value['summary']['pending_pairs'],1)
        self.assertEqual(len(value['summary']['groups']),2)
        with self.assertRaises(PairedEvaluationError):
            self.store.summarize([first['pair_id'],second['pair_id']])


if __name__=='__main__':unittest.main()
