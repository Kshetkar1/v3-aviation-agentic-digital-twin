"""Synthetic full controller rehearsal; transport and source stores are fixtures.

Uses real run_pilot, StudyService, StudyRunner, engine, budget, source gateways,
search cache and exports. No real cases, account credentials or network access.
"""
from copy import deepcopy
import hashlib
from collections import Counter
import json
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_full_source_gateway as full_source_fixture
from test_study_service import Source, Learning, Studies
from v3.engine import ScriptedProviders, demo
from v3.model_contracts import digest, task_contract
from v3.evaluation_protocol import POSSIBLE_CAUSES_VERSION
from v3.model_cost_benchmark import _seal
from v3.execution_budget import ExecutionBudget
from v3.study_service import StudyService
from v3.source_gateway import FrozenSourceGateway
from v3.source_discovery import RawSourceDiscovery
from v3.broad_query_planner import BroadQueryPlanner
from v3.broad_research import BroadResearch
from v3.broad_method import method_record
from v3.discovery_cache import DiscoveryCache
from v3.tavily_search import TavilySearchBackend
from v3.sol_pilot_execution import run_pilot, PilotError


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value));return value

def pin(path):return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


class MultiSource(Source):
    def list_tasks(self):
        return [{'task_id':'task-'+str(i),'review_status':'approved','event_date':'2000-01-0'+str(i+1)} for i in range(4)]
    def latest_review(self,identity):
        value=super().latest_review(identity);value['source']={'ev_id':identity+'-event'};value['observation_text'] += ' Synthetic case ' + identity + '.';return value
    def _source(self,relative):
        if relative!='evaluator/references.json':raise AssertionError(relative)
        if hasattr(self,'assert_locked'):self.assert_locked()
        self.reference_reads+=1
        return [{'task_id':'task-'+str(i),'narr_cause':'Invented electrical fault.',
                 'cause_sha256':digest('Invented electrical fault.')} for i in range(4)]


class RehearsalStudies(Studies):
    def get(self,identity):
        value=super().get(identity);value['dataset']['counts']={'learning_reports':1};return value


class SolPilotRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.runtime=Path(self.temp.name).resolve()/'app/runtime';self.runtime.mkdir(parents=True)
        fixture=full_source_fixture.FullSourceGatewayTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        shutil.copytree(fixture.corpus,self.runtime/'source_screening/full_corpus')
        self.policy={'schema_version':1,'sources':[],'max_bytes':10000,'timeout_seconds':2}
        self.index=deepcopy(fixture.index);self.index['coverage_status']='reviewed'
        save(self.runtime/'research_access/policy.json',self.policy)
        save(self.runtime/'research_access/screening.json',self.index)
        self.configuration={'models':{'astra':{'provider':'openai','model_id':'gpt-6.2-sol'},
                                       'fable':{'provider':'anthropic','model_id':'claude-fable-5-2'},
                                       'jev':{'provider':'jev','model_id':'jev-1.14.0'}}}
        self.original={'models':{'astra':{'provider':'openai','model_id':'gpt-6.2-astra'},
                                'fable':{'provider':'anthropic','model_id':'claude-fable-5-2'},
                                       'jev':{'provider':'jev','model_id':'jev-1.14.0'}}}
        self.learning=Learning();self.learning.run_next('learn-id',None,max_reports=1)
        self.learning.plan['model_identity']['model_id']='gpt-6.2-astra'
        self.learning.plan['reports']=[{'report_id':'report-'+format(i,'024x'),'source':{'ev_id':'learn-'+str(i)},
            'report_sha256':'8'*64,'event_date':'1999-01-01'} for i in range(100)]
        self.learning.knowledge['parent_version_id']=None
        self.learning.knowledge['processed_report_ids']=[r['report_id'] for r in self.learning.plan['reports']]
        self.learning.knowledge['role_states']['general'].update(status='updated',before={'notes':[]})
        original_status=self.learning.status
        def status(identity):
            value=original_status(identity);value['progress']['completed_reports']=100;return value
        self.learning.status=status
        owner=self
        self.lineage={'mode':'frozen_snapshot','source_study_id':'study','source_plan_id':'learn-id','starting_completed_reports':100,
                      'starting_version_id':self.learning.knowledge['version_id'],'sha256':'9'*64}
        class Reuse:
            def resolve(self,*args):
                return dict(owner.learning.status('learn-id'),binding=deepcopy(owner.lineage))
        self.reuse=Reuse()
        self.source=MultiSource();self.studies=RehearsalStudies()
        self.service_calls=0;self.provider_calls=[];self.provider_trace=[];self.search_calls=[];self.fetch_calls=[];self.fail_stage=None
        self.budget=ExecutionBudget(self.runtime/'execution_budget.json');self.budget.configure('80',1000,3600)
        self.pricing={'version':1,'rates':[{'provider':provider,'model_id':model,'currency':'USD','billing_tier':'standard',
            'source_kind':'user_provided','source':'Invented rehearsal rates','checked_at':'2026-11-29',
            'rates':{'input':'0.01','output':'0.01'}} for provider,model in
            [('openai','gpt-6.2-sol'),('openai','gpt-6.2-astra'),('anthropic','claude-fable-5-2'),('jev','jev-1.14.0')]]}
        self.price_path=self.runtime/'prices.json';save(self.price_path,self.pricing)
        gateway=FrozenSourceGateway(self.policy,self.index,root=self.runtime/'prep',corpus_root=self.runtime/'source_screening/full_corpus')
        placeholder=SimpleNamespace(configuration=self.configuration)
        research=BroadResearch(gateway,RawSourceDiscovery(gateway,lambda _:None,'tavily-basic-general-v1',max_searches=100,max_results=3),
            BroadQueryPlanner(placeholder,self.runtime/'prep-planner'),DiscoveryCache(self.runtime/'prep-cache'),
            corpus_root=self.runtime/'source_screening/full_corpus',max_sources=2,passage_limit=12000)
        settings={'mode':'live','task_scope':'reviewed_tasks_only','pilot_task_ids':['task-'+str(i) for i in range(4)],'shared_references':[],
                  'source_policy_sha256':gateway.policy_sha256,'screening_sha256':gateway.index_sha256,
                  'shared_model_sha256':digest(self.configuration['models']),'task_model_bindings':{},'broad_research_method':method_record(research),
                  'semantic_evaluator':{'provider':'openai','model_id':'gpt-6.2-astra','prompt_version':POSSIBLE_CAUSES_VERSION},
                  'semantic_reference_review':{'approved':True,'reviewer':'Synthetic rehearsal','scope':'Invented sources and results only'}}
        settings['learning_lineage_id']=self.lineage['sha256']
        settings['frozen_learning_predictor']={'schema_version':1,'learning_lineage_id':self.lineage['sha256'],
            'knowledge_version':self.learning.knowledge['version_id'],'completed_reports':100,
            'source_model_identity':deepcopy(self.learning.plan['model_identity']),
            'original_models':deepcopy(self.original['models']),'predictor_models':deepcopy(self.configuration['models']),
            'semantic_evaluator':deepcopy(settings['semantic_evaluator'])}
        prepared=self.service().prepare('study','learn-id',settings);self.plan_id=prepared['plan']['sha256']
        def assert_locked():
            svc=self.service();state=svc.runner.status(self.plan_id)
            self.assertTrue(all(svc.runner.pairs.get(pid)['locked'] for pid in state['pair_ids']))
        self.source.assert_locked=assert_locked
        plan=self.service().runner.get_plan(self.plan_id)['plan'];tasks=plan['tasks']
        self.manifest_path=self.runtime/'manifest.json'
        self.manifest=save(self.manifest_path,_seal({'kind':'sol_budget_bounded_pilot','runtime_root':str(self.runtime),
            'plan_id':self.plan_id,'study_id':'study','learning_plan_id':'learn-id','base_plan_id':'fixture',
            'practice_task_id':tasks[0]['task_id'],'fresh_task_ids':[t['task_id'] for t in tasks[1:]],
            'selected_tasks':[{k:t[k] for k in ('case_id','task_id','observations_sha256')} for t in tasks],
            'candidate_configuration':self.configuration,'original_configuration':self.original,
            'evaluator_identity':settings['semantic_evaluator'],'frozen_learning_predictor':settings['frozen_learning_predictor'],
            'source_policy_sha256':gateway.policy_sha256,'screening_sha256':gateway.index_sha256,
            'broad_research_method':method_record(research),'code':{},'preparation_script':pin(Path(__file__)),
            'protected_inputs':[]}))
        self.overlay=self.runtime/'overlay.json';save(self.overlay,_seal({'parent_manifest_sha256':self.manifest['sha256'],'code':[]}))
        self.auth_path=self.runtime/'authorization.json';self.auth=save(self.auth_path,_seal({
            'kind':'sol_budget_pilot_authorization','approved':True,'manifest_sha256':self.manifest['sha256'],
            'max_incremental_usd':'4','max_new_calls':200,'max_search_credits':20,'max_seconds':3600,
            'search_usd_per_credit':'.008','approved_at_epoch':time.time(),'baseline_call_count':0,
            'baseline_reservations_sha256':digest([]),'baseline_committed_usd':'0','acknowledged_holds':[],
            'original_limits':{'max_usd':'80','max_calls':1000,'max_seconds':3600},
            'pricing':pin(self.price_path),'execution_manifest':pin(self.overlay)}))
        save(self.runtime/'study_readiness/study.json',self.readiness())

    def readiness(self):
        from v3.study_readiness import GATES
        value={'study_id':'study','config_sha256':'c'*64,
               'gates':{key:{'ready':True,'evidence':'Synthetic rehearsal evidence'} for key in GATES}}
        return dict(value,record_sha256=digest(value))

    def service(self):
        self.service_calls+=1
        return StudyService(self.runtime/'study_execution',self.studies,self.learning,self.source,learning_reuse=self.reuse)

    def provider(self,configuration,budget):
        owner=self
        class Deterministic(ScriptedProviders):
            def __init__(self):self.configuration=deepcopy(configuration)
            def preflight(self):pass
            def billed(self,actor,stage,task,data):
                if owner.fail_stage==stage:raise ValueError('Synthetic controlled failure')
                if actor=='jev':
                    body={'model':'jev-1.14.0','input':'Synthetic scoring input','max_output_tokens':10}
                else:body=self.request_body(actor,task)
                receipt=budget.reserve(body)
                billing_provider=self.configuration['models'][actor]['provider']
                response={'model':body['model'],'scripted':False,'service_tier':'default',
                          'usage':{'input_tokens':10,'output_tokens':5,'input_tokens_details':{'cached_tokens':0}}}
                if billing_provider=='anthropic':response['usage']={'input_tokens':10,'output_tokens':5,'cache_read_input_tokens':0,'cache_creation_input_tokens':0}
                settlement=budget.settle(receipt,body,response,source={'kind':'live_provider_response','provider':billing_provider,
                    'response_id':'synthetic-'+receipt['reservation_id']})
                response['budget_receipt']={'reservation':receipt,'settlement':settlement}
                owner.provider_calls.append(stage)
                owner.provider_trace.append((stage,body['model']))
                return {'request':body,'response':response,'data':data}
            def complete(self,actor,stage,task):
                if stage=='research_plan':data={'queries':['generic beam engineering principles']}
                elif stage=='semantic_evaluation':
                    context=task['context']
                    data={'scores':{arm:{'status':'reviewed','category':'partly_correct','reason':'Synthetic fixed judgment',
                        'evidence_quotes':[{'source':'prediction','quote':value['text'][:30]},
                                           {'source':'reference','quote':context['reference']['text']}]}
                        for arm,value in context['predictions'].items()}}
                    data['reference_assessment']={'status':'scorable','reason':'Synthetic reference matches synthetic observation',
                        'evidence_quotes':[{'source':'reference','quote':context['reference']['text']},
                                           {'source':'observation','quote':context['evaluation_context']['observation_text'][:30]}],
                        'core_causes':[{'claim':'Invented electrical fault','reference_quotes':[context['reference']['text']]}]}
                else:data=super().complete(actor,stage,task)['data']
                return self.billed(actor,stage,task,data)
            def score(self,task):return self.billed('jev','score',task,super().score(task)['data'])
        return Deterministic()

    def backend(self,credit,**kwargs):
        def send(body,key):
            self.search_calls.append(body['query'])
            return {'request_id':'synthetic-search-'+str(len(self.search_calls)),'usage':{'credits':1},
                'results':[{'url':'https://engineering.example.org/reference','title':'Engineering principles',
                            'content':'General beam engineering principles.'}]}
        return TavilySearchBackend(credit,sender=send,key_loader=lambda:'synthetic-local-fixture')

    def invoke(self,gate=None):
        import server
        def fetch(gateway,url,max_bytes,timeout):
            self.fetch_calls.append(url)
            return {'url':url,'content_type':'text/plain','body':b'General beam engineering principles. Use stated assumptions.'}
        # Only external stores/transport construction are injected. The controller,
        # service validation, runner, engine, source checks and ledgers are real.
        with patch('v3.sol_pilot_execution.SolLiveProviders',side_effect=self.provider), \
             patch('v3.model_cost_adapter.app_is_listening',return_value=False), \
             patch('v3.tavily_search.TavilySearchBackend',side_effect=self.backend), \
             patch('v3.source_gateway.FrozenSourceGateway._network_fetch',fetch), \
             patch('v3.providers._keychain_password',side_effect=AssertionError('Keychain forbidden')), \
             patch('socket.create_connection',side_effect=AssertionError('Network forbidden')), \
             patch('v3.costs.PRICING_PATH',self.price_path), \
             patch.object(server,'study_service',side_effect=self.service), \
             patch.object(server,'study_store',return_value=self.studies), \
             patch.object(server,'ROOT',self.runtime.parent),patch.object(server,'RUNS',self.runtime/'runs'):
            return run_pilot(self.manifest_path,self.auth_path,practice_gate=gate)

    def test_both_arms_lock_evaluate_export_then_restart_for_next_case(self):
        result=self.invoke();self.assertTrue(result['practice'])
        service=self.service();state=service.runner.status(self.plan_id)
        pair_id=state['pair_ids'][0];pair=service.runner.pairs.get(pair_id)
        self.assertTrue(pair['locked'] and pair['evaluated'])
        self.assertEqual(self.source.reference_reads,1)
        self.assertNotIn('historical_learning',pair['predictions']['without_history']['prediction']['raw_output'])
        self.assertEqual(pair['predictions']['with_history']['prediction']['raw_output']['historical_learning']['knowledge_version'],'e'*64)
        for record in pair['predictions'].values():
            self.assertEqual(record['prediction']['status'],'completed')
            self.assertEqual(record['prediction']['probabilities'],{})
            self.assertEqual(record['prediction']['raw_output']['bayesian']['status'],'unavailable')
        self.assertEqual(len(list((self.runtime/'runs').glob('*.json'))),2)
        before=len(self.provider_calls)
        with self.assertRaises(PilotError):self.invoke()
        self.assertEqual(before,len(self.provider_calls),'No fresh case without reviewed practice gate')
        gate=self.runtime/'practice-gate.json';save(gate,_seal({'kind':'sol_pilot_practice_gate','approved_for_fresh_tasks':True,
            'manifest_sha256':self.manifest['sha256'],'plan_id':self.plan_id,'practice_task_id':'task-0',
            'prediction_pair_id':pair_id,'source_checks':'passed','quality_status':'passed','reviewer':'Synthetic fixture'}))
        for expected in (2,3,4):
            result=self.invoke(gate);self.assertFalse(result['practice'])
            self.assertEqual(self.service().runner.status(self.plan_id)['task_index'],expected)
        self.assertEqual(len(list((self.runtime/'runs').glob('*.json'))),8)
        self.assertEqual(self.learning.calls,1,'No learning repeated during either pair')
        self.assertEqual(self.budget.status()['max_usd'],'80')
        final=self.service().runner.status(self.plan_id)
        self.assertEqual(len(final['pair_ids']),4)
        for identity in final['pair_ids']:
            saved_pair=self.service().runner.pairs.get(identity)
            self.assertTrue(saved_pair['locked'] and saved_pair['evaluated'])
        accounting=self.budget.status()['accounting']
        self.assertEqual(accounting['held_calls'],0)
        self.assertLessEqual(float(accounting['committed_usd']),4)
        self.assertLessEqual(self.budget.status()['reserved_calls'],200)
        self.assertEqual(self.source.reference_reads,4)
        self.assertEqual(Counter(self.provider_calls)['semantic_evaluation'],4)
        self.assertEqual(Counter(self.provider_calls)['score'],8)
        import v3.engine,v3.study_runner
        print('Rehearsal module paths:',v3.engine.__file__,v3.study_runner.__file__)
        print('Synthetic rehearsal phase trace:',dict(Counter(self.provider_calls)))
        print('Synthetic model trace:',dict(Counter(model for _,model in self.provider_trace)))

    def test_two_case_continuation_preserves_parent_results_and_original_budget(self):
        import importlib.util
        spec=importlib.util.spec_from_file_location('remaining_prep',Path(__file__).parents[1]/'scripts/prepare_sol_remaining.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        self.invoke()
        old_plan=self.plan_id;old_manifest_path=self.manifest_path;old_manifest=deepcopy(self.manifest)
        old_auth_path=self.auth_path;old_auth=deepcopy(self.auth)
        first=self.service().runner.status(old_plan)['pair_ids'][0]
        gate=self.runtime/'continuation-practice.json'
        save(gate,_seal({'kind':'sol_pilot_practice_gate','approved_for_fresh_tasks':True,
            'manifest_sha256':old_manifest['sha256'],'plan_id':old_plan,'practice_task_id':'task-0',
            'prediction_pair_id':first,'source_checks':'passed','quality_status':'passed','reviewer':'Synthetic fixture'}))
        self.invoke(gate)
        self.fail_stage='synthesize'
        with self.assertRaises(Exception):self.invoke(gate)
        self.fail_stage=None
        service=self.service();parent_state=service.runner.status(old_plan)
        self.assertEqual(parent_state['task_index'],2)
        self.assertEqual(parent_state['status'],'failed')
        state_path=self.runtime/'study_execution/runner/study_states'/(old_plan+'.json')
        old_state_bytes=state_path.read_bytes()
        old_pairs={str(path):path.read_bytes() for pid in parent_state['pair_ids']
                   for path in (service.runner.pairs.root/pid).glob('*.json')}
        plan=service.runner.get_plan(old_plan)['plan']
        settings=module.remaining_settings(plan['shared_settings'],plan['tasks'],old_plan)
        prepared=service.prepare('study','learn-id',settings)
        self.plan_id=prepared['plan']['sha256']
        new=deepcopy(old_manifest);new.pop('sha256');new.update(plan_id=self.plan_id,
            selected_tasks=old_manifest['selected_tasks'][2:],fresh_task_ids=['task-3'],
            recovery={'original_authorization':pin(old_auth_path),'parent_manifest':pin(old_manifest_path),
                      'parent_manifest_sha256':old_manifest['sha256'],'failed_plan_id':old_plan,
                      'completed_smoke':pin(self.runtime/'full_study_prep/sol-budget-pilot-v1/live/smoke-passed.json')},
            continuation={'original_indices':[2,3],'parent_manifest':pin(old_manifest_path),
                          'parent_state':pin(state_path),'practice_gate':pin(gate),
                          'exposed_retry_task_id':'task-2','fresh_task_id':'task-3'})
        self.manifest_path=self.runtime/'remaining.json';self.manifest=save(self.manifest_path,_seal(new))
        overlay=self.runtime/'remaining-overlay.json';save(overlay,_seal({'parent_manifest_sha256':self.manifest['sha256'],'code':[]}))
        new_auth=deepcopy(old_auth);new_auth.pop('sha256')
        new_auth.update(manifest_sha256=self.manifest['sha256'],parent_authorization=pin(old_auth_path),execution_manifest=pin(overlay))
        self.auth_path=self.runtime/'remaining-auth.json';self.auth=save(self.auth_path,_seal(new_auth))
        self.assertEqual(self.auth['baseline_call_count'],old_auth['baseline_call_count'])
        self.assertEqual(self.auth['baseline_committed_usd'],old_auth['baseline_committed_usd'])
        for expected in (1,2):
            self.invoke(gate)
            self.assertEqual(self.service().runner.status(self.plan_id)['task_index'],expected)
        self.assertEqual(old_state_bytes,state_path.read_bytes())
        self.assertEqual(old_pairs,{str(Path(path)):Path(path).read_bytes() for path in old_pairs})
        labels=[json.loads(path.read_text()).get('label') for path in (self.runtime/'runs').glob('*.json')]
        self.assertEqual(labels.count('Sol pilot case 2 retry (exposed)'),2)
        self.assertEqual(self.budget.status()['max_usd'],'80')

    def test_existing_planner_packet_stops_before_new_planning_call(self):
        task=self.service().runner.get_plan(self.plan_id)['plan']['tasks'][0]
        root=self.runtime/'full_study_prep/sol-budget-pilot-v1/live/planner'/self.plan_id
        seed=SimpleNamespace(configuration=self.configuration,
            complete=lambda *args:{'data':{'queries':['generic beam engineering principles']},'response':{'model':'gpt-6.2-sol'}})
        planner=BroadQueryPlanner(seed,root)
        planner('electrical',{'task':task_contract(task['task']),'current_narrative':task['narrative']})
        before={p.name:p.read_bytes() for p in root.glob('*.json')}
        with self.assertRaises(Exception):self.invoke()
        self.assertEqual(Counter(self.provider_calls)['research_plan'],0)
        self.assertEqual(before,{p.name:p.read_bytes() for p in root.glob('*.json')})
        state=self.service().runner.status(self.plan_id)
        self.assertEqual(state['status'],'failed')

    def test_failed_phase_persists_and_never_retries_on_restart(self):
        self.fail_stage='synthesize'
        with self.assertRaises(Exception):self.invoke()
        state=self.service().runner.status(self.plan_id)
        self.assertEqual(state['status'],'failed')
        self.assertTrue(state['failures'])
        before=len(self.provider_calls)
        with self.assertRaises(PilotError):self.invoke()
        self.assertEqual(before,len(self.provider_calls))
        self.assertEqual(self.budget.status()['max_usd'],'80')
