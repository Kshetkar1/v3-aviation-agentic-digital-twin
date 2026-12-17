from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from v3.model_cost_benchmark import _seal, _write
from v3.next_three_execution import NextThreeTrial, _single_phase


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        from hashlib import sha256
        def pin(name,body='fixture'):
            p=self.root/name;p.write_text(body)
            return {'path':str(p),'sha256':sha256(p.read_bytes()).hexdigest()}
        names={'next_three_execution.py','sol_pilot_execution.py','model_cost_adapter.py',
            'execution_budget.py','search_dollar_guard.py','search_budget.py','broad_research.py',
            'source_relevance.py','source_gateway.py','source_discovery.py','broad_query_planner.py',
            'providers.py','study_service.py','study_runner.py','engine.py','broad_method.py','paired_evaluation.py',
            'tavily_search.py','search_cache.py','discovery_cache.py','runtime_capabilities.py',
            'evaluation_protocol.py','source_pdf.py','search_settings.py'}
        config={'models':{'astra':{'model_id':'gpt-6.2-sol','provider':'openai'},'fable':{'model_id':'claude-fable-5-2','provider':'anthropic'},'jev':{'model_id':'jev-1.14.0','provider':'jev'}}}
        self.m={'kind':'next_three_relevance_preparation','status':'ready_for_authorization',
            'runtime_root':str(self.root),'selected_tasks':[{'task_id':str(x)} for x in range(3)],
            'selection_indices':[7,8,9],'outcomes_opened':False,'new_learning_calls':0,
            'candidate_configuration':config,'original_configuration':deepcopy(config),
            'evaluator_identity':{'model_id':'gpt-6.2-astra','prompt_version':'paired_semantic_review_v4_possible_causes'},
            'code':{n:pin(n) for n in names},'new_plan':pin('plan.json'), 'protected_inputs':[]}
        self.m['original_configuration']['models']['astra']['model_id']='gpt-6.2-astra'
        self.m['settings']={'shared_model_sha256':__import__('v3.model_contracts',fromlist=['digest']).digest(config['models']),'semantic_evaluator':self.m['evaluator_identity']}
        self.m['relevance_revision']={'method_id':'query_topic_body_gate_v1','code':self.m['code']['source_relevance.py']}
        self.a={'kind':'next_three_execution_authorization','approved':True,'max_incremental_usd':'4',
            'max_new_calls':200,'max_search_credits':20,'max_seconds':3600,'baseline_call_count':0,
            'baseline_reservations_sha256':'abc','acknowledged_holds':[],'approved_at_epoch':1,
            'search_usd_per_credit':'0.01','pricing':pin('pricing.json','{}')}
        self.mp=self.root/'manifest.json';self.ap=self.root/'auth.json'
    def write(self):
        _write(self.mp,_seal(self.m));self.a['manifest_sha256']=_seal(self.m)['sha256'];_write(self.ap,_seal(self.a))
    def trial(self):
        # Price validator is separately exercised by its own suite; fixture only
        # substitutes rates, never authorization or critical-file checks.
        with patch('v3.costs.validate_pricing',return_value={'rates':[{'model_id':i,'provider':p} for i,p in [('gpt-6.2-sol','openai'),('gpt-6.2-astra','openai'),('claude-fable-5-2','anthropic'),('jev-1.14.0','jev')]]}):
            return NextThreeTrial(self.mp,self.ap)
    def test_explicit_new_authority_accepts(self):
        self.write();self.assertEqual(self.trial().ledger_authorization_sha,_seal(self.a)['sha256'])
    def test_unapproved_rejected(self):
        self.a['approved']=False;self.write()
        with self.assertRaises(ValueError):self.trial()
    def test_old_authority_rejected(self):
        self.a['kind']='sol_budget_pilot_authorization';self.write()
        with self.assertRaises(ValueError):self.trial()
    def test_pending_manifest_rejected(self):
        self.m['status']='prepared_pending_relevance_identity_and_executor_review';self.write()
        with self.assertRaises(ValueError):self.trial()
    def test_changed_bound_rejected(self):
        self.a['max_incremental_usd']='5';self.write()
        with self.assertRaises(ValueError):self.trial()
    def test_omitted_critical_code_rejected(self):
        del self.m['code']['source_gateway.py'];self.write()
        with self.assertRaises(ValueError):self.trial()
    def test_changed_relevance_code_rejected(self):
        self.write();Path(self.m['relevance_revision']['code']['path']).write_text('changed')
        with self.assertRaises(ValueError):self.trial()
    def test_new_outcome_exposure_rejected(self):
        self.m['outcomes_opened']=True;self.write()
        with self.assertRaises(ValueError):self.trial()
    def test_pinned_manifest_change_rejected_after_admission(self):
        self.write();trial=self.trial();self.m['selection_indices']=[1,2,3];self.mp.write_text(__import__('json').dumps(_seal(self.m)))
        with self.assertRaises(ValueError):trial.check_static()


class PhaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
        self.state={'status':'ready','in_flight':False,'failures':[],'phase':0}
        class Runner:
            def status(inner,plan):return deepcopy(self.state)
        class Service:pass
        self.service=Service();self.service.runner=Runner()
    def test_three_separate_calls_cover_two_arms_then_grade(self):
        seen=[]
        def operation(state):
            seen.append(state['phase']);self.state['phase']+=1
            if self.state['phase']==3:self.state['status']='completed'
            return state['phase']
        for _ in range(3):_single_phase(self.service,'plan',self.root,operation)
        self.assertEqual(seen,[0,1,2]);self.assertEqual(len(list((self.root/'phases').glob('*.completed.json'))),3)
    def test_error_is_saved_and_no_retry(self):
        def fail(state):raise RuntimeError('fixture')
        with self.assertRaises(RuntimeError):_single_phase(self.service,'plan',self.root,fail)
        self.assertTrue((self.root/'failure.json').exists())
        with self.assertRaises(ValueError):_single_phase(self.service,'plan',self.root,lambda _:None)
    def test_failed_state_never_dispatches(self):
        self.state['failures']=['failure']
        with self.assertRaises(ValueError):_single_phase(self.service,'plan',self.root,lambda _:self.fail('dispatched'))
    def test_crash_marker_blocks_later_state(self):
        p=self.root/'phases'/'old.started.json';p.parent.mkdir();p.write_text('{}')
        self.state['phase']=1
        with self.assertRaises(ValueError):_single_phase(self.service,'plan',self.root,lambda _:self.fail('dispatched'))

class PersistentPlanningTests(unittest.TestCase):
    def test_exact_plan_reused_across_new_instances_without_duplicate_receipt(self):
        from v3.next_three_execution import PersistentQueryPlanner
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            class Provider:
                configuration={'models':{'astra':{'model_id':'fixture'}}}
                calls=0
                def complete(self,actor,stage,task):
                    self.calls+=1
                    return {'data':{'queries':['beam loading']},'request':task,
                            'response':{'model':'fixture','usage':{'input_tokens':1}}}
            p=Provider();ctx={'task':{'question':'fixture'},'current_narrative':'beam','condition':'without_history'}
            first=PersistentQueryPlanner(p,root)
            self.assertEqual(first('structures',ctx),['beam loading'])
            self.assertIsNotNone(first.last_planning_receipt)
            second=PersistentQueryPlanner(p,root)
            self.assertEqual(second('structures',{**ctx,'condition':'with_history'}),['beam loading'])
            self.assertIsNone(second.last_planning_receipt);self.assertEqual(p.calls,1)
            response=next((root/'responses').glob('*.json'));response.write_text('{}')
            with self.assertRaises(ValueError):second('structures',ctx)
            self.assertEqual(p.calls,1)

class WiringTests(unittest.TestCase):
    def test_single_phase_wires_service_with_no_retry_and_separate_evaluator(self):
        from contextlib import ExitStack, nullcontext
        from types import SimpleNamespace
        from unittest.mock import Mock
        from v3.next_three_execution import run_next_phase
        with tempfile.TemporaryDirectory() as tmp:
            runtime=Path(tmp).resolve(); tasks=[{'task_id':str(i)} for i in range(3)]
            settings={'frozen':'fixture'}
            manifest={'runtime_root':str(runtime),'study_id':'study','learning_plan_id':'learning',
                'plan_id':'plan','selected_tasks':tasks,'settings':settings,'candidate_configuration':{'candidate':1},
                'original_configuration':{'evaluator':1},'source_policy_sha256':'policy','screening_sha256':'screen',
                'broad_research_method':{'max_searches':2,'max_results':3,'max_sources':2,'passage_limit':12000}}
            auth={'acknowledged_holds':[],'search_usd_per_credit':'0.01'}
            trial=SimpleNamespace(manifest=manifest,auth=auth,pricing={},ledger_authorization_sha='auth',check=Mock())
            state={'status':'ready','in_flight':False,'failures':[],'learning_index':0,'task_index':0,'phase':'without_history'}
            service=Mock()
            service._validated_execution.return_value=({'study_id':'study','learning_plan_id':'learning'},
                {'tasks':tasks,'shared_settings':settings,'learning_reports':[]},settings,None,None,None,state)
            service.runner.status.side_effect=lambda _:deepcopy(state)
            def step(*args,**kwargs):
                state['phase']='with_history'
                return {'status':'prediction_saved'}
            service.run_step.side_effect=step
            server=SimpleNamespace(study_service=lambda:service,study_readiness=lambda _:{'gates':[], 'final_test_ready':True},
                parameter_source_guard=object())
            budget=Mock();budget.status.return_value={'accounting':{'committed_usd':'1'},'max_usd':'5','reserved_calls':0}
            gateway=SimpleNamespace(policy_sha256='policy',index_sha256='screen')
            with ExitStack() as stack:
                stack.enter_context(patch.dict('sys.modules',{'server':server}))
                mocks={
                    'v3.next_three_execution.NextThreeTrial':dict(return_value=trial),
                    'v3.next_three_execution.exclusive_runtime':dict(return_value=nullcontext()),
                    'v3.next_three_execution.ExecutionBudget':dict(return_value=budget),
                    'v3.next_three_execution.FrozenPricingBudget':{},
                    'v3.next_three_execution.SolLiveProviders':{},
                    'v3.next_three_execution.PersistentQueryPlanner':{},
                    'v3.next_three_execution.TrialSearchGuard':{},
                    'v3.next_three_execution.temporary_allowance':dict(side_effect=lambda *a:nullcontext()),
                    'v3.next_three_execution.preflight_broad_corpus':{},
                    'v3.next_three_execution._reconcile':dict(side_effect=lambda *a:deepcopy(state)),
                    'v3.next_three_execution._export':{},
                    'v3.next_three_execution.flat_billing_events':dict(return_value=[]),
                    'v3.study_admin.load_source_configuration':dict(return_value={'policy':{},'screening':{}}),
                    'v3.source_gateway.FrozenSourceGateway':dict(return_value=gateway),
                    'v3.source_discovery.RawSourceDiscovery':{},
                    'v3.broad_research.BroadResearch':{},
                    'v3.broad_method.method_record':dict(return_value=manifest['broad_research_method']),
                    'v3.discovery_cache.DiscoveryCache':{},
                    'v3.search_budget.SearchCreditBudget':{},
                    'v3.search_cache.CachedSearchBackend':{},
                    'v3.tavily_search.TavilySearchBackend':{},
                    'v3.runtime_capabilities.semantic_matcher':dict(return_value='separate-evaluator'),
                    'v3.runtime_capabilities.table_updater':dict(return_value=None)}
                for name,kw in mocks.items():stack.enter_context(patch(name,**kw))
                result=run_next_phase('manifest','authorization')
            self.assertEqual(result,{'status':'prediction_saved'})
            self.assertEqual(service.run_step.call_count,1)
            self.assertIs(service.run_step.call_args.kwargs['retry_unconfirmed'],False)
            self.assertEqual(service.run_step.call_args.kwargs['semantic_matcher'],'separate-evaluator')

if __name__=='__main__':unittest.main()
