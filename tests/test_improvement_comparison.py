"""Actual engine comparison with invented evidence and no external I/O."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from v3 import improvement_comparison as mod
from v3.engine import ScriptedProviders, demo, run
from v3.evaluation_protocol import builtin_protocol, evaluation_context, POSSIBLE_CAUSES_VERSION
from v3.execution_budget import ExecutionBudget
from v3.model_contracts import digest
from v3.model_cost_benchmark import _jev_body
from v3.paired_evaluation import PairedEvaluationStore
from v3.prompt_profiles import causal_focus_profile
from v3.providers import completion_request_body
from v3.source_gateway import FrozenSourceGateway
from v3.study_service import history_context


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return value


def seal(value):return dict(value, sha256=digest(value))


class DataProvider(ScriptedProviders):
    def complete(self, actor, stage, task):
        packet=super().complete(actor,stage,task)
        if stage in ('decode','decode_revision'):
            packet['data']['summary']='The cause remains uncertain; no reviewed numerical model is available.'
        return packet


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.runtime=Path(self.temp.name).resolve()/'app/runtime';self.runtime.mkdir(parents=True)
        self.base=self.runtime/'full_study_prep/improvement-comparison-v1'
        self.config={'models':{'astra':{'provider':'openai','model_id':'gpt-6.2-sol'},
            'fable':{'provider':'anthropic','model_id':'claude-fable-5-2'},'jev':{'provider':'jev','model_id':'jev-1.14.0'}}}
        self.identity={'provider':'openai','model_id':'gpt-6.2-astra','prompt_version':POSSIBLE_CAUSES_VERSION}
        policy={'schema_version':1,'sources':[],'max_bytes':10000,'timeout_seconds':2}
        index={'schema_version':1,'coverage_status':'reviewed','held_out':[], 'assigned_history':[], 'ambiguous_patterns':[]}
        save(self.runtime/'research_access/policy.json',policy);save(self.runtime/'research_access/screening.json',index)
        gateway=FrozenSourceGateway(policy,index,root=self.runtime/'test-sources')
        child=deepcopy(gateway.policy);child.update(mode='development',discovery_hosts=[])
        self.policy_sha=gateway.policy_sha256;self.screen_sha=gateway.index_sha256
        report='report-'+'a'*24
        version={'status':'completed','processed_report_ids':['report-'+format(i,'024x') for i in range(100)],
            'role_states':{'general':{'status':'updated','before':{'notes':[]},'after':{'notes':[
                {'text':'An invented historical lesson.','report_id':report,'quote':'Historical fixture quote',
                 'quote_fields':['narr_accp'],'status':'model_interpretation_not_independently_verified'}]},'limitations':[]}}}
        version['processed_report_ids'][0]=report;version['version_id']=digest(version)
        self.version=version
        source_plan='1'*32
        lineage=seal({'mode':'frozen_snapshot','source_plan_id':source_plan,'starting_version_id':version['version_id']})
        save(self.runtime/'learning_reuse'/(lineage['sha256']+'.json'),lineage)
        save(self.runtime/'study_learning'/source_plan/'versions'/(version['version_id']+'.json'),version)
        history,_=history_context(version,demo()['narrative']);self.history=history
        task={'task_type':'diagnosis','question':'Which explanation is supported?', 'observation_cutoff':'Initial reported observations',
              'forecast_event':None,'forecast_horizon':None}
        provider=DataProvider()
        with patch('socket.create_connection',side_effect=AssertionError('No network')):
            self.raws={c:run(demo()['narrative'],mode='live',condition=c,providers=provider,task=task,
                       historical_knowledge=history if c=='with_history' else None) for c in mod.CONDITIONS}
        self.store=PairedEvaluationStore(self.runtime/'study_execution/runner/pairs')
        contract={'study_id':'fixture','case_id':'case-fixture','task_type':'diagnosis','target_id':'fault','horizon':None,
                  'observations_sha256':digest(demo()['narrative']),'shared_settings_sha256':'2'*64,
                  'source_policy_sha256':self.policy_sha,'shared_model_sha256':digest(self.config['models']),
                  'history_knowledge_sha256':version['version_id'],'baseline_table_sha256':None,'history_table_sha256':None,
                  'semantic_evaluator':self.identity,'task_sha256':digest(task),
                  'evaluation_protocol':builtin_protocol(POSSIBLE_CAUSES_VERSION),'evaluation_context':evaluation_context(task,demo()['narrative'])}
        pair=self.store.create(contract);self.pair_id=pair['pair_id']
        for c,raw in self.raws.items():self.store.save_prediction(self.pair_id,c,mod._prediction(raw,pair,c))
        self.store.lock(self.pair_id)
        reference={'task_type':'diagnosis','reviewed':True,'scorable':True,'accepted_targets':[],
                   'contradicted_targets':[],'answer_space_complete':False,'binary_labels':{},'categorical_target':None,
                   'horizon':None,'source_receipt':{'fixture':True},'text':'PRIVATE_REFERENCE_ONLY_AFTER_LOCK'}
        self.store.evaluate(self.pair_id,lambda _:reference)
        body='Engineering reference text.';body_path=self.base/'body.json'
        save(body_path,{'body':body,'body_encoding':'utf8','content_type':'text/html'})
        self.refs=[{'id':'source-0-'+str(len(body)),'title':'Engineering reference','url':'https://example.org/reference','text':body}]
        source_receipts={}
        for c in mod.CONDITIONS:
            p=self.base/(c+'-source.json');save(p,dict({'decision':'allowed','condition':c,'content_sha256':hashlib.sha256(body.encode()).hexdigest(),
                 'policy_sha256':digest(child),'screening_sha256':self.screen_sha,'raw_blocked_material_released':False},
                 receipt_sha256=digest({'decision':'allowed','condition':c,'content_sha256':hashlib.sha256(body.encode()).hexdigest(),
                 'policy_sha256':digest(child),'screening_sha256':self.screen_sha,'raw_blocked_material_released':False})))
            source_receipts[c]={'receipt_path':str(p)}
        roles=self.raws['without_history']['routing']['selected_roles']
        inventory=seal({'baseline_pair_id':self.pair_id,'files':[mod.pin(body_path),*[mod.pin(x['receipt_path']) for x in source_receipts.values()]],
            'role_packets':{role:{c:deepcopy(self.refs if role=='general' else []) for c in mod.CONDITIONS} for role in roles},
            'source_provenance':{'role':'general','body_cache_path':str(body_path),'content_sha256':hashlib.sha256(body.encode()).hexdigest(),
                'visible_text_sha256':hashlib.sha256(body.encode()).hexdigest(),'source_id':'source','source_url':'https://example.org/reference',
                'policy_sha256':digest(child),'screening_sha256':self.screen_sha,'condition_receipts':source_receipts}})
        inventory_path=self.base/'source-inventory.json';save(inventory_path,inventory)
        deps=[mod.pin(self.store.root/self.pair_id/name) for name in ['pair.json','lock.json','without_history.json','with_history.json','evaluation.json']]
        deps.append(mod.pin(inventory_path))
        flp={'completed_reports':100,'predictor_models':self.config['models'],'semantic_evaluator':self.identity,
             'learning_lineage_id':lineage['sha256'],'knowledge_version':version['version_id']}
        self.manifest=seal({'kind':'offline_improvement_comparison_design','status':'prepared_not_authorized','baseline_pair_id':self.pair_id,
            'dependencies':deps,'constants':{'new_web_search_allowed':False,'new_source_downloads_allowed':False,
                'candidate_configuration':self.config,'task':{'case_id':'case-fixture','observations_sha256':digest(demo()['narrative'])},
                'frozen_coordinator_decisions':{c:r['routing']['decisions'] for c,r in self.raws.items()},
                'source_policy_sha256':self.policy_sha,'screening_sha256':self.screen_sha,'frozen_learning_predictor':flp,
                'evaluator_identity':self.identity,'frozen_source_inventory':inventory,'frozen_source_artifacts':inventory['files']},
            'arms':[{'id':'saved_baseline'},{'id':'retrieval_only','prompt_profile':None,'retrieval':mod.pin(Path(mod.__file__))},
                    {'id':'retrieval_and_causal_focus','prompt_profile':causal_focus_profile(),'retrieval':mod.pin(Path(mod.__file__))}]})
        self.manifest_path=self.base/'comparison-manifest.json';save(self.manifest_path,self.manifest)
        self.budget=ExecutionBudget(self.runtime/'execution_budget.json');self.budget.configure('80',1000,86400)
        parent=seal({'kind':'sol_budget_pilot_authorization','approved':True,'max_incremental_usd':'4','baseline_call_count':0,
            'max_new_calls':200,
            'baseline_committed_usd':'0','baseline_reservations_sha256':digest([]),'acknowledged_holds':[],
            'original_limits':{'max_usd':'80','max_calls':1000,'max_seconds':86400}})
        parent_path=self.runtime/'full_study_prep/sol-budget-pilot-v1/authorization-v2.json';save(parent_path,parent)
        prices={'version':1,'rates':[{'provider':p,'model_id':m,'currency':'USD','billing_tier':'standard','source_kind':'user_provided',
             'source':'Invented test prices','checked_at':'2026-11-29','rates':{'input':'0.01','output':'0.01'}}
             for p,m in [('openai','gpt-6.2-sol'),('openai','gpt-6.2-astra'),('anthropic','claude-fable-5-2'),('jev','jev-1.14.0')]]}
        self.price_path=self.base/'prices.json';save(self.price_path,prices)
        self.auth=seal({'schema_version':1,'kind':'improvement_comparison_authorization','approved':True,
            'manifest_sha256':self.manifest['sha256'],'runtime_root':str(self.runtime),'parent_authorization':mod.pin(parent_path),
            'original_trial_baseline_reservation_count':0,'original_trial_baseline_committed_usd':'0',
            'original_limits':parent['original_limits'],'acknowledged_holds':[],'incremental_cap_usd':'1.5',
            'max_new_calls':120,'max_seconds':3600,'approved_at_epoch':time.time(),'baseline_reservation_count':0,
            'baseline_reservations_sha256':digest([]),'baseline_committed_usd':'0','pricing':mod.pin(self.price_path),
            'code':[mod.pin(p) for p in mod.required_code()]})
        self.auth_path=self.base/'auth.json';save(self.auth_path,self.auth)
        self.calls=[];self.fail_stage=None;self.invalid_stage=None

    def provider(self,configuration,budget):
        owner=self
        class Fake(DataProvider):
            def __init__(self):self.configuration=deepcopy(configuration)
            def preflight(self):pass
            def request_body(self,actor,task):return completion_request_body(self.configuration,actor,task)
            def billed(self,actor,stage,task,data):
                owner.calls.append((actor,stage,deepcopy(task)))
                if owner.fail_stage==stage:raise ValueError('Controlled synthetic failure')
                body=_jev_body(self.configuration,task) if actor=='jev' else self.request_body(actor,task)
                receipt=budget.reserve(body)
                response={'model':body['model'],'scripted':False,'service_tier':'default','usage':{'input_tokens':10,'output_tokens':5,'input_tokens_details':{'cached_tokens':0}}}
                if actor=='jev':response['usage']['output_tokens']=0
                if actor=='fable':response['usage']={'input_tokens':10,'output_tokens':5,'cache_read_input_tokens':0,'cache_creation_input_tokens':0}
                settlement=budget.settle(receipt,body,response,source={'kind':'live_provider_response',
                    'provider':self.configuration['models'][actor]['provider'],'response_id':receipt['reservation_id']})
                response['budget_receipt']={'reservation':receipt,'settlement':settlement}
                if owner.invalid_stage==stage:response['model']='invalid-returned-model'
                return {'request':body,'response':response,'data':data}
            def complete(self,actor,stage,task):
                if stage=='coordinate':raise AssertionError('Routing must be replayed')
                if stage=='semantic_evaluation':
                    payload=task['context'];text=payload['reference']['text']
                    data={'scores':{key:{'status':'reviewed','category':'partly_correct','reason':'Synthetic judge',
                        'evidence_quotes':[{'source':'prediction','quote':value['text'][:20]},{'source':'reference','quote':text}]}
                        for key,value in payload['predictions'].items()},
                        'reference_assessment':{'status':'scorable','reason':'Synthetic reference',
                        'evidence_quotes':[{'source':'reference','quote':text},{'source':'observation','quote':payload['evaluation_context']['observation_text'][:20]}],
                        'core_causes':[{'claim':'Synthetic cause','reference_quotes':[text]}]}}
                else:data=super().complete(actor,stage,task)['data']
                return self.billed(actor,stage,task,data)
            def score(self,task):return self.billed('jev','score',task,super().score(task)['data'])
        return Fake()

    def invoke(self,variant='retrieval_only',condition='without_history'):
        with patch.object(mod,'make_provider',side_effect=self.provider),patch('v3.model_cost_adapter.app_is_listening',return_value=False), \
             patch('socket.create_connection',side_effect=AssertionError('Network forbidden')), \
             patch('v3.providers._credential',side_effect=AssertionError('Credentials forbidden')), \
             patch('v3.costs.PRICING_PATH',self.price_path):
            return mod.run_operation(self.manifest_path,self.auth_path,self.runtime,variant,condition)

    def test_actual_engine_all_variants_then_locked_grading_and_exports(self):
        before={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.store.root.rglob('*.json')}
        for variant in mod.VARIANTS:
            for condition in mod.CONDITIONS:
                result=self.invoke(variant,condition);self.assertEqual(result['status'],'completed')
            result=self.invoke(variant,None)
            store=PairedEvaluationStore(self.base/'live/pairs');self.assertTrue(store.get(result['pair_id'])['evaluated'])
        self.assertEqual({p:hashlib.sha256(p.read_bytes()).hexdigest() for p in before},before)
        self.assertEqual(len(list((self.runtime/'runs').glob('*.json'))),4)
        self.assertFalse(any(stage=='coordinate' for _,stage,_ in self.calls))
        self.assertEqual(sum(stage=='score' for _,stage,_ in self.calls),4)
        for actor,stage,task in self.calls:
            if stage!='semantic_evaluation':self.assertNotIn('PRIVATE_REFERENCE_ONLY_AFTER_LOCK',json.dumps(task))
        exports=[json.loads(p.read_text()) for p in (self.runtime/'runs').glob('*.json')]
        for raw in exports:
            for event in raw['events']:
                if event['stage']=='coordinate':
                    self.assertNotIn('budget_receipt',event['output']['provider'])
                    self.assertTrue(event['replayed']);self.assertEqual(event['provider_calls'],0)
            self.assertEqual(raw['cost_summary']['status'],'complete')
        for path in (self.base/'live/pairs').glob('*/without_history.json'):
            raw=json.loads(path.read_text())['prediction']['raw_output']
            self.assertEqual(raw['cost_summary']['status'],'complete')
        self.assertEqual(self.budget.status()['max_usd'],'80')

    def test_missing_wrong_authority_blocks_before_provider_and_outputs(self):
        self.auth_path.unlink()
        with patch.object(mod,'make_provider') as create,self.assertRaises(ValueError):self.invoke()
        create.assert_not_called();self.assertFalse((self.base/'live').exists())
        value=deepcopy(self.auth);value.pop('sha256');value['manifest_sha256']='0'*64;save(self.auth_path,seal(value))
        with self.assertRaises(ValueError):self.invoke()
        self.assertEqual(self.calls,[])

    def test_invalid_return_is_saved_and_blocks_next_operation(self):
        self.invalid_stage='specialist:electrical'
        with self.assertRaises(ValueError):self.invoke()
        directory=self.base/'live/retrieval_only/without_history'
        self.assertTrue((directory/'calls/0001.json').exists());self.assertTrue((directory/'failure.json').exists())
        self.assertTrue((directory/'partial-result.json').exists())
        count=len(self.calls)
        with self.assertRaises(ValueError):self.invoke(condition='with_history')
        self.assertEqual(len(self.calls),count);self.assertEqual(self.budget.status()['max_usd'],'80')

    def test_reference_waits_for_both_arms_and_completion_evidence_is_required(self):
        with self.assertRaises(ValueError):self.invoke(condition=None)
        self.assertEqual(self.calls,[])
        self.invoke()
        (self.base/'live/retrieval_only/without_history/result.json').unlink()
        count=len(self.calls)
        with self.assertRaises(ValueError):self.invoke(condition='with_history')
        self.assertEqual(len(self.calls),count)

    def test_source_text_tampering_rejected_even_with_resealed_manifest(self):
        v=deepcopy(self.manifest);v.pop('sha256');inventory=v['constants']['frozen_source_inventory'];inventory.pop('sha256')
        inventory['role_packets']['general']['without_history'][0]['text']='Invented new source text'
        inventory['role_packets']['general']['with_history'][0]['text']='Invented new source text'
        inventory['sha256']=digest(inventory)
        save(self.base/'source-inventory.json',inventory)
        v['dependencies'][-1]=mod.pin(self.base/'source-inventory.json');save(self.manifest_path,seal(v))
        with self.assertRaises(ValueError):mod.load_design(self.manifest_path,self.runtime)

    def test_unsettled_call_blocks_and_new_cap_cannot_exceed_original_trial(self):
        self.budget.reserve({'model':'gpt-6.2-sol','max_output_tokens':10},json.loads(self.price_path.read_text()))
        with self.assertRaisesRegex(ValueError,'unresolved usage'):self.invoke()
        self.assertEqual(self.calls,[])
        bad=deepcopy(self.auth);bad.pop('sha256');bad['baseline_committed_usd']='3.0'
        save(self.auth_path,seal(bad))
        with self.assertRaisesRegex(ValueError,'remaining original trial'):self.invoke()

    def test_call_cap_stops_without_reset_between_variants(self):
        a=deepcopy(self.auth);a.pop('sha256');a['max_new_calls']=1;save(self.auth_path,seal(a))
        with self.assertRaises(ValueError):self.invoke()
        self.assertEqual(self.budget.status()['reserved_calls'],1)
        with self.assertRaises(ValueError):self.invoke('retrieval_and_causal_focus','without_history')
        self.assertEqual(self.budget.status()['reserved_calls'],1)
        self.assertEqual(self.budget.status()['max_usd'],'80')

    def test_export_failure_preserves_result_and_blocks_continuation(self):
        with patch('server.save_run',side_effect=ValueError('Synthetic failed export')):
            with self.assertRaises(ValueError):self.invoke()
        directory=self.base/'live/retrieval_only/without_history'
        self.assertTrue((directory/'result.json').exists());self.assertTrue((directory/'failure.json').exists())
        self.assertFalse((directory/'completed.json').exists())
        count=len(self.calls)
        with self.assertRaises(ValueError):self.invoke(condition='with_history')
        self.assertEqual(len(self.calls),count);self.assertEqual(self.budget.status()['max_usd'],'80')

    def test_original_parent_call_limit_cannot_be_reset_by_new_authorization(self):
        parent_path=Path(self.auth['parent_authorization']['path'])
        parent=json.loads(parent_path.read_text());parent.pop('sha256');parent['max_new_calls']=1
        save(parent_path,seal(parent))
        auth=deepcopy(self.auth);auth.pop('sha256');auth['parent_authorization']=mod.pin(parent_path)
        save(self.auth_path,seal(auth))
        with self.assertRaises(ValueError):self.invoke()
        self.assertEqual(self.budget.status()['reserved_calls'],1)
        self.assertEqual(self.budget.status()['max_calls'],1000)

    def test_app_starting_during_operation_stops_before_another_call(self):
        with patch.object(mod,'make_provider',side_effect=self.provider), \
             patch('v3.model_cost_adapter.app_is_listening',side_effect=lambda _:bool(self.calls)), \
             patch('socket.create_connection',side_effect=AssertionError('Network forbidden')), \
             patch('v3.costs.PRICING_PATH',self.price_path):
            with self.assertRaisesRegex(ValueError,'local app started'):
                mod.run_operation(self.manifest_path,self.auth_path,self.runtime,'retrieval_only','without_history')
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.budget.status()['reserved_calls'],1)
        self.assertEqual(self.budget.status()['max_usd'],'80')

if __name__=='__main__':unittest.main()
