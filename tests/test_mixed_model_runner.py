"""Offline invented-fixture tests; no credentials, real cases or provider calls."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from v3.model_contracts import task_contract

from v3.execution_budget import ExecutionBudget
from v3.model_cost_benchmark import _seal, _write, ModelCostBenchmarkError
from v3.model_cost_adapter import _entry
from v3.mixed_model_runner import MixedAllowance, prepare_mixed, validate_mixed, run_mixed
from v3.stage_model_policy import stage_model_profile, SUPPORTED_BASELINE


class MixedRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name).resolve(); self.rt = self.app/'runtime'; self.rt.mkdir()
        self.root=self.rt/'mixed'; self.root.mkdir(); self.config={'models':deepcopy(SUPPORTED_BASELINE)}
        self.profile=stage_model_profile(self.config,'mixed_candidate_v1')
        self.budget=ExecutionBudget(self.rt/'execution_budget.json');self.budget.configure(10,100,1000)
        code={}
        for name in ('engine.py','mixed_model_adapter.py','mixed_model_runner.py','stage_model_policy.py'):
            p=self.app/'v3'/name;p.parent.mkdir(exist_ok=True);p.write_text('invented '+name);code[name]=_entry(p)
        old=self.root/'old-engine.py';old.write_text('invented historical engine')
        self.base={'sha256':'a'*64,'case_id':'invented','original_configuration':self.config,
            'inputs':{'task':task_contract({'task_type':'diagnosis','question':'Invented question?', 'observation_cutoff':'Invented clues only','forecast_event':None,'forecast_horizon':None}), 'narrative':'Invented observations.', 'shared_references':[], 'historical_knowledge':{'invented':True}},'dependencies':{'engine':code['engine.py']}}
        price=self.root/'pricing.json';price.write_text('{}');self.base['dependencies']['pricing']=_entry(price)
        self.anchor=deepcopy(self.base);self.anchor['dependencies']['engine']=_entry(old)
        self.anchor=_seal({k:v for k,v in self.anchor.items() if k!='sha256'})
        anchor_path=self.root/'anchor.json';_write(anchor_path,self.anchor)
        self.adapter={'manifest_path':str(self.root/'base.json'),'runtime_files':[],
            'original_admission':{'original_configuration_sha256':__import__('v3.model_contracts',fromlist=['digest']).digest(self.config)}}
        adapter_path=self.root/'adapter.json';_write(adapter_path,_seal(self.adapter))
        self.value=_seal({'schema_version':1,'kind':'mixed_stage_development_screen','runtime_root':str(self.rt),
            'source_adapter':_entry(adapter_path),'base_manifest_sha256':self.base['sha256'],'profile':self.profile,
            'historical_anchor':_entry(anchor_path),'historical_engine_sha256':self.anchor['dependencies']['engine']['sha256'],
            'historical_engine_backup':_entry(old),'executed_code':code,'max_calls_per_arm':40,'scope':'Invented fixture'})
        self.path=self.root/'mixed-manifest.json';_write(self.path,self.value)
        self.auth=self.root/'auth.json';_write(self.auth,_seal({'schema_version':1,'kind':'mixed_stage_trial',
            'approved':True,'budget_path':str(self.budget.path),'manifest_sha256':self.value['sha256'],
            'baseline_reservation_count':0,'max_new_calls':80,'incremental_cap_usd':'3'}))

    def test_manifest_revalidates_source_and_profile(self):
        with patch('v3.mixed_model_runner.preflight_screen',return_value=(self.adapter,self.base)) as check:
            value,_,_=validate_mixed(self.path,self.rt)
        self.assertEqual(value,self.value);check.assert_called_once()

    def test_changed_code_rejected_before_source_admission(self):
        Path(self.value['executed_code']['engine.py']['path']).write_text('changed')
        with patch('v3.mixed_model_runner.preflight_screen') as check:
            with self.assertRaisesRegex(ModelCostBenchmarkError,'dependency changed'):validate_mixed(self.path,self.rt)
        check.assert_not_called()

    def test_changed_historical_backup_rejected(self):
        Path(self.value['historical_engine_backup']['path']).write_text('changed old code')
        with self.assertRaisesRegex(ModelCostBenchmarkError,'dependency changed'):validate_mixed(self.path,self.rt)

    def test_resealed_profile_cannot_change_stage(self):
        v=deepcopy(self.value);v['profile']['stages']['astra/synthesize']['model_id']='gpt-6.2-sol'
        from v3.model_contracts import digest
        v['profile']['sha256']=digest({k:x for k,x in v['profile'].items() if k!='sha256'})
        v=_seal({k:x for k,x in v.items() if k!='sha256'});self.path.unlink();_write(self.path,v)
        with self.assertRaisesRegex(ValueError,'profile differs'):validate_mixed(self.path,self.rt)

    def test_allowance_counts_new_unsettled_holds(self):
        allowance=MixedAllowance(self.auth,self.rt,self.value)
        pricing={'rates':[{'model_id':'invented','rates':{'input':'0','output':'1000000'}}]}
        with self.assertRaisesRegex(ModelCostBenchmarkError,'allowance'):
            allowance.check(self.budget,next_body={'model':'invented','input':'x','max_output_tokens':4},pricing=pricing)
        self.assertEqual(self.budget.status()['reserved_calls'],0)

    def test_changed_authorization_rejected(self):
        allowance=MixedAllowance(self.auth,self.rt,self.value)
        self.auth.write_text('{}')
        with self.assertRaisesRegex(ModelCostBenchmarkError,'authorization changed'):allowance.check(self.budget)

    def test_wrong_manifest_authorization_rejected(self):
        v=deepcopy(self.value);v['sha256']='f'*64
        with self.assertRaisesRegex(ModelCostBenchmarkError,'does not match'):MixedAllowance(self.auth,self.rt,v)

    def execute_fixture(self, failure=False, mutate_after=False):
        outer=self
        class Provider:
            def __init__(self, *args, **kwargs): self.calls=0; self.recorder=kwargs['recorder']
        def execute(narrative, **kwargs):
            provider=kwargs['providers']; provider.calls=1;provider.recorder(1, {'invented':'saved'})
            if failure:
                error=ValueError('invented failure');error.partial={'status':'failed','invented':'partial'};raise error
            if mutate_after: Path(outer.value['executed_code']['engine.py']['path']).write_text('changed after return')
            return {'status':'completed','condition':kwargs['condition'],'narrative':narrative,'task':outer.base['inputs']['task']}
        self.adapter['original_admission'].update(source_policy_sha256='p',screening_sha256='s')
        with ExitStack() as stack:
            for name, value in [('validate_mixed',(self.value,self.adapter,self.base)),
                ('configuration_from_runtime',self.config),('app_is_listening',False),('validate_manifest',(self.base,None))]:
                stack.enter_context(patch('v3.mixed_model_runner.'+name,return_value=value))
            stack.enter_context(patch('v3.mixed_model_runner.exclusive_runtime',return_value=nullcontext()))
            stack.enter_context(patch('v3.mixed_model_adapter.StagePolicyProvider',Provider))
            stack.enter_context(patch('v3.research_tools.from_runtime',return_value=SimpleNamespace(gateway=SimpleNamespace(policy_sha256='p',index_sha256='s'))))
            stack.enter_context(patch('v3.engine.__file__',self.value['executed_code']['engine.py']['path']))
            stack.enter_context(patch('v3.engine.run',side_effect=execute))
            return run_mixed(self.path,'without_history',self.rt,self.auth)

    def test_completed_fixture_is_saved_and_cannot_repeat(self):
        result=self.execute_fixture();self.assertEqual(result['status'],'transport_checks_passed')
        self.assertTrue((self.root/'runs/without_history/result.json').exists())
        with self.assertRaisesRegex(ModelCostBenchmarkError,'automatic retry'): self.execute_fixture()

    def test_failed_fixture_retains_partial_and_blocks_repeat(self):
        with self.assertRaisesRegex(ValueError,'invented failure'): self.execute_fixture(True)
        directory=self.root/'runs/without_history'
        self.assertTrue((directory/'partial-result.json').exists());self.assertTrue((directory/'failure.json').exists())
        self.assertFalse((directory/'acceptance.json').exists())
        with self.assertRaisesRegex(ModelCostBenchmarkError,'automatic retry'): self.execute_fixture()

    def test_return_is_preserved_when_final_code_check_fails(self):
        with self.assertRaisesRegex(ModelCostBenchmarkError,'Executed code changed'): self.execute_fixture(mutate_after=True)
        directory=self.root/'runs/without_history'
        self.assertTrue((directory/'result.json').exists());self.assertTrue((directory/'failure.json').exists())
        self.assertFalse((directory/'acceptance.json').exists())

    def test_resealed_omitted_code_identity_rejected(self):
        v=deepcopy(self.value);del v['executed_code']['stage_model_policy.py']
        self.path.unlink();_write(self.path,_seal({k:x for k,x in v.items() if k!='sha256'}))
        with self.assertRaisesRegex(ModelCostBenchmarkError,'complete executed-code'):validate_mixed(self.path,self.rt)

    def test_exhausted_budget_blocks_before_manifest_provider(self):
        value=json.loads(self.budget.path.read_text());value['max_usd']='0.01';self.budget.path.write_text(json.dumps(value))
        self.budget.reserve({'model':'invented','input':'','max_output_tokens':1},pricing={'rates':[{'model_id':'invented','rates':{'input':'0','output':'10000'}}]})
        with patch('v3.mixed_model_runner.validate_mixed') as validate:
            with self.assertRaisesRegex(ModelCostBenchmarkError,'budget blocks'):
                run_mixed(self.path,'without_history',self.rt,self.auth)
        validate.assert_not_called()

if __name__=='__main__': unittest.main()
