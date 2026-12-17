"""Unavailable inputs are explicit accounting, never model observations.

Invented fixtures only; the actual record-store integrity is tested separately.
"""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from v3.model_contracts import digest
from v3.execution_settings import ExecutionSettingsStore
from v3.study_service import StudyService, StudyServiceError
from v3.study_execution_jobs import StudyExecutionJobs
from v3.execution_budget import ExecutionBudget
from test_study_service import Studies, Source, Learning
from test_study_predictor_privacy import SpyProvider


REASON='PRIVATE_UNAVAILABLE_REASON_SENTINEL'
REVIEWER='PRIVATE_UNAVAILABLE_REVIEWER_SENTINEL'


class MixedSource(Source):
    def list_tasks(self):
        return super().list_tasks()+[{'task_id':'task-missing','review_status':'unreviewed','event_date':'2001-01-01'}]
    def latest_review(self,identity):
        if identity=='task-missing':raise ValueError('No approved observation')
        return super().latest_review(identity)


class Dispositions:
    def __init__(self):
        self.record={'sha256':'9'*64,'task_id':'task-missing','event_id':'unavailable-event',
                     'status':'input_unavailable','approved':True,'reason_code':'no_usable_observations',
                     'reason':REASON,'reviewer':REVIEWER,'source_material_sha256':'a'*64}
        self.stale=False
    def get(self,study_id,identity):
        if self.stale:raise ValueError('Source material changed')
        if identity!=self.record['sha256']:raise ValueError('Unknown record')
        return deepcopy(self.record)


class StudyInputDispositionConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.source,self.learning,self.dispositions=MixedSource(),Learning(),Dispositions()
        self.service=StudyService(self.root/'service',Studies(),self.learning,self.source,
                                  input_dispositions=self.dispositions)
        self.settings={'mode':'offline','task_scope':'full_study','shared_references':[],
                       'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64,
                       'input_disposition_ids':{'task-missing':'9'*64}}
    def prepare(self):return self.service.prepare('study','learn-id',self.settings)
    def step(self,identity,provider):
        budget={'currency':'USD','limit':30,'spent':0,'next_operation_maximum':0.1,'authorized':True} if self.settings['mode']=='live' else None
        return self.service.run_step(identity,provider,budget=budget,readiness=lambda *args:{'ready':True,'reasons':[]},
                                     research=getattr(self,'research',None))

    def test_full_plan_accounts_unavailable_without_pair_or_private_prompt_leak(self):
        prepared=self.prepare();identity=prepared['plan']['sha256']
        plan=prepared['plan']['plan']
        self.assertEqual(len(plan['tasks']),2);self.assertEqual(len(plan['learning_reports']),1)
        negative=plan['tasks'][1]
        self.assertEqual(negative['narrative'],'');self.assertEqual(negative['observations_sha256'],digest(''))
        self.assertEqual(prepared['binding']['blocked_tasks'],[])
        self.assertEqual(prepared['status']['scope'],'All selected cases reviewed, including any marked input unavailable')
        self.assertEqual(prepared['binding']['input_dispositions']['task-missing']['reviewer'],REVIEWER)
        provider=SpyProvider()
        original_learning=self.learning.run_next
        def learning_with_request(identity,call,**kwargs):
            call('astra','coordinate',{'context':{'current_narrative':'An invented historical source only.'}})
            return original_learning(identity,call,**kwargs)
        self.learning.run_next=learning_with_request
        self.assertIsNone(self.service.run_local_step(identity),'Configured learning must not be silently skipped')
        for _ in range(4):self.step(identity,provider)
        before=deepcopy(provider.requests)
        result=self.service.run_local_step(identity)
        self.assertEqual(result['state']['status'],'completed')
        self.assertEqual(provider.requests,before)
        self.assertEqual(len(result['state']['pair_ids']),1)
        self.assertEqual(result['state']['input_dispositions'][0]['status'],'not_run_input_unavailable')
        self.assertEqual(result['state']['task_index'],2)
        self.assertEqual(self.learning.calls,1)
        self.assertIn('An invented historical source only.',json.dumps(provider.requests))
        for marker in (REASON,REVIEWER):self.assertNotIn(marker,json.dumps(provider.requests))
        self.assertEqual(self.source.reference_reads,1,'Only the real positive pair reaches its invented reference')

    def test_unavailable_input_keeps_its_original_middle_position(self):
        previous=self.source.list_tasks
        self.source.list_tasks=lambda:previous()+[{'task_id':'task-last','review_status':'approved'}]
        prepared=self.prepare()
        self.assertEqual([t['task_id'] for t in prepared['plan']['plan']['tasks']],
                         ['task-example','task-missing','task-last'])

    def test_no_implicit_missing_or_positive_overlap(self):
        del self.settings['input_disposition_ids']
        with self.assertRaisesRegex(ValueError,'unreviewed observation'):self.prepare()
        self.settings['task_scope']='reviewed_tasks_only'
        partial=self.prepare()
        self.assertEqual(len(partial['plan']['plan']['tasks']),1)
        self.assertEqual(len(partial['binding']['blocked_tasks']),1)
        self.settings['input_disposition_ids']={'task-example':'9'*64}
        with self.assertRaisesRegex(ValueError,'cannot both'):self.prepare()
        self.settings['input_disposition_ids']={'task-outsider':'9'*64}
        with self.assertRaisesRegex(ValueError,'out-of-group'):self.prepare()

    def test_stale_or_wrong_task_record_fails_before_any_call(self):
        self.dispositions.record['task_id']='task-wrong'
        with self.assertRaisesRegex(ValueError,'selected task'):self.prepare()
        self.dispositions.record['task_id']='task-missing'
        prepared=self.prepare();identity=prepared['plan']['sha256']
        self.dispositions.stale=True
        provider=SpyProvider()
        with self.assertRaisesRegex(ValueError,'Source material changed'):self.step(identity,provider)
        with self.assertRaisesRegex(ValueError,'Source material changed'):self.service.run_local_step(identity)
        self.assertEqual(provider.requests,[]);self.assertEqual(self.learning.calls,0)
        self.assertEqual(self.source.reference_reads,0)

    def test_changed_record_is_rechecked_and_no_local_step_for_active_operation(self):
        identity=self.prepare()['plan']['sha256']
        self.dispositions.record['reason']='Changed private decision'
        with self.assertRaisesRegex(ValueError,'review changed'):self.service.run_local_step(identity)
        self.dispositions.record['reason']=REASON
        # Learning is not complete; even an unavailable task cannot be dispatched locally.
        self.assertIsNone(self.service.run_local_step(identity))

    def test_all_unavailable_is_not_a_live_comparison_but_offline_accounting_is_possible(self):
        self.source.list_tasks=lambda:[{'task_id':'task-missing','review_status':'unreviewed'}]
        self.settings['mode']='live'
        with self.assertRaisesRegex(ValueError,'Live studies need runnable'):self.prepare()
        self.settings['mode']='offline'
        # Explicitly use an already-finished learning plan, not silently discarded learning.
        self.learning.run_next('learn-id',None,max_reports=1)
        identity=self.prepare()['plan']['sha256']
        result=self.service.run_local_step(identity)
        self.assertEqual(result['state']['status'],'completed')
        self.assertEqual(result['state']['pair_ids'],[])
        self.assertEqual(self.source.reference_reads,0)

    def test_settings_shape_accepts_ids_and_rejects_invented_or_traversal_values(self):
        models=Mock();settings=ExecutionSettingsStore(self.root/'settings',Studies(),models)
        self.assertEqual(settings._resolve(self.settings)['input_disposition_ids'],{'task-missing':'9'*64})
        for value in ([],{'../task':'9'*64},{'task-missing':'../file'},{'task-missing':True}):
            with self.subTest(value=value),self.assertRaises(ValueError):
                settings._resolve({**self.settings,'input_disposition_ids':value})

    def test_http_worker_checkpoints_local_task_with_exhausted_budget_no_provider(self):
        # Use a real mixed plan and checkpoint its paid prefix with offline fixture callbacks.
        from test_study_execution_api import FixtureResearch
        provider=SpyProvider();provider.configuration={'models':{'astra':{'model_id':'fixture'}}}
        self.research=FixtureResearch()
        self.settings.update(mode='live',shared_model_sha256=digest(provider.configuration['models']),screening_sha256='3'*64)
        identity=self.prepare()['plan']['sha256']
        for _ in range(4):self.step(identity,provider)
        budget=self.root/'budget.json';ExecutionBudget(budget).configure('1',1,60)
        ExecutionBudget(budget).reserve({'model':'fixture','max_output_tokens':1}, {'rates':[{'model_id':'fixture','rates':{'input':0,'output':1000000}}]})
        lock=threading.Lock();lock.acquire()
        jobs=StudyExecutionJobs(lambda:self.service,lock,budget,Mock(side_effect=AssertionError('No readiness needed for local accounting')))
        with patch('v3.study_execution_jobs.LiveProviders',side_effect=AssertionError('No provider for unavailable input')):
            jobs._work('study',identity,False,True)
        result=self.service.status(identity)
        self.assertEqual(result['state']['status'],'completed')
        self.assertEqual(len(result['state']['input_dispositions']),1)
        self.assertEqual(jobs.errors,{})
        self.assertEqual(float(ExecutionBudget(budget).status()['reserved_usd']),1.0)
        self.assertFalse(lock.locked())

    def test_local_middle_receipt_does_not_bypass_budget_for_following_prediction(self):
        from test_study_execution_api import FixtureResearch
        previous=self.source.list_tasks
        self.source.list_tasks=lambda:previous()+[{'task_id':'task-last','review_status':'approved'}]
        provider=SpyProvider();provider.configuration={'models':{'astra':{'model_id':'fixture'}}}
        self.research=FixtureResearch()
        self.settings.update(mode='live',shared_model_sha256=digest(provider.configuration['models']),screening_sha256='3'*64)
        identity=self.prepare()['plan']['sha256']
        for _ in range(4):self.step(identity,provider)
        before=deepcopy(provider.requests)
        budget=self.root/'budget.json';ExecutionBudget(budget).configure('1',1,60)
        ExecutionBudget(budget).reserve({'model':'fixture','max_output_tokens':1},
                                       {'rates':[{'model_id':'fixture','rates':{'input':0,'output':1000000}}]})
        lock=threading.Lock();lock.acquire()
        jobs=StudyExecutionJobs(lambda:self.service,lock,budget,Mock())
        with patch('v3.study_execution_jobs.LiveProviders',side_effect=AssertionError('Exhausted budget')):
            jobs._work('study',identity,False,True)
        state=self.service.runner.status(identity)
        self.assertEqual(state['task_index'],2)
        self.assertEqual(len(state['input_dispositions']),1)
        self.assertEqual(len(state['pair_ids']),1,'Following prediction must remain unstarted')
        self.assertIn(identity,jobs.errors)
        self.assertEqual(provider.requests,before)

    def test_start_can_resume_only_local_bookkeeping_when_live_gates_are_blocked(self):
        from test_study_execution_api import FixtureResearch
        provider=SpyProvider();provider.configuration={'models':{'astra':{'model_id':'fixture'}}}
        self.research=FixtureResearch()
        self.settings.update(mode='live',shared_model_sha256=digest(provider.configuration['models']),screening_sha256='3'*64)
        identity=self.prepare()['plan']['sha256']
        for _ in range(4):self.step(identity,provider)
        self.service.request_pause(identity)
        gates=lambda _: {'final_test_ready':False,'gates':[{'id':'budget','ready':False,'reason':'Exhausted'}]}
        jobs=StudyExecutionJobs(lambda:self.service,threading.Lock(),self.root/'no-budget-access.json',gates)
        with patch('v3.study_execution_jobs.LiveProviders',side_effect=AssertionError('No provider')),\
             patch('v3.study_execution_jobs.ExecutionBudget',side_effect=AssertionError('No budget access')):
            jobs.start('study',identity,resume=True)
            for thread in list(jobs.active.values()):thread.join(timeout=5)
        self.assertEqual(self.service.runner.status(identity)['status'],'completed')
        self.assertEqual(jobs.status('study',identity)['progress']['not_run_input_unavailable'],1)
        self.assertEqual(jobs.status('study',identity)['progress']['completed_pairs'],1)
        self.assertEqual(jobs.errors,{})

    def test_local_only_start_stops_at_next_paid_task_without_budget_or_provider(self):
        from test_study_execution_api import FixtureResearch
        previous=self.source.list_tasks
        self.source.list_tasks=lambda:previous()+[{'task_id':'task-last','review_status':'approved'}]
        provider=SpyProvider();provider.configuration={'models':{'astra':{'model_id':'fixture'}}}
        self.research=FixtureResearch()
        self.settings.update(mode='live',shared_model_sha256=digest(provider.configuration['models']),screening_sha256='3'*64)
        identity=self.prepare()['plan']['sha256']
        for _ in range(4):self.step(identity,provider)
        jobs=StudyExecutionJobs(lambda:self.service,threading.Lock(),self.root/'absent-budget.json',
            lambda _:{'final_test_ready':False,'gates':[{'id':'budget','ready':False,'reason':'Exhausted'}]})
        with patch('v3.study_execution_jobs.LiveProviders',side_effect=AssertionError('No provider')),\
             patch('v3.study_execution_jobs.ExecutionBudget',side_effect=AssertionError('No budget access')):
            jobs.start('study',identity)
            for thread in list(jobs.active.values()):thread.join(timeout=5)
            with self.assertRaisesRegex(ValueError,'readiness gates'):jobs.start('study',identity)
        state=self.service.runner.status(identity)
        self.assertEqual(state['task_index'],2)
        self.assertEqual(len(state['pair_ids']),1)
        self.assertIn(identity,jobs.errors)

    def test_created_but_unstarted_pair_is_not_completed_comparison(self):
        identity=self.prepare()['plan']['sha256'];provider=SpyProvider()
        self.step(identity,provider)
        self.service.run_step(identity,provider,budget=None,
                              readiness=lambda *args:{'ready':False,'reasons':['fixture pause before prediction']})
        jobs=StudyExecutionJobs(lambda:self.service,threading.Lock(),self.root/'unused-budget',Mock())
        status=jobs.status('study',identity)
        self.assertEqual(len(status['pairs']),1)
        self.assertEqual(status['pairs'][0]['predictions'],{})
        self.assertEqual(status['progress']['completed_pairs'],0)

    def test_completed_comparisons_count_only_evaluated_pairs(self):
        identity=self.prepare()['plan']['sha256']
        jobs=StudyExecutionJobs(lambda:self.service,threading.Lock(),self.root/'unused-budget',Mock())
        provider=SpyProvider()
        # No pair, learning done, one arm, both arms, evaluated, then unavailable.
        expected=[0,0,0,0,1,1]
        for index,count in enumerate(expected):
            status=jobs.status('study',identity)
            self.assertEqual(status['progress']['completed_pairs'],count)
            self.assertEqual(status['progress']['not_run_input_unavailable'],int(index==5))
            if index<5:self.step(identity,provider)

    def test_http_worker_still_blocks_next_runnable_task_at_exhausted_budget(self):
        self.settings['mode']='live'
        identity=self.prepare()['plan']['sha256']
        # This plan still requires its configured learning callback.
        budget=self.root/'budget.json';ExecutionBudget(budget).configure('1',1,60)
        ExecutionBudget(budget).reserve({'model':'fixture','max_output_tokens':1}, {'rates':[{'model_id':'fixture','rates':{'input':0,'output':1000000}}]})
        lock=threading.Lock();lock.acquire()
        jobs=StudyExecutionJobs(lambda:self.service,lock,budget,Mock())
        with patch('v3.study_execution_jobs.LiveProviders',side_effect=AssertionError('Budget must fail first')):
            jobs._work('study',identity,False,True)
        self.assertIn(identity,jobs.errors)
        self.assertEqual(self.learning.calls,0)
        self.assertEqual(self.service.runner.status(identity)['input_dispositions'],[])
        self.assertEqual(self.source.reference_reads,0)


class TypedUnavailableConnectionTests(unittest.TestCase):
    def test_unavailable_task_requires_no_typed_packet_and_never_calls_model(self):
        from test_study_evidence import StudyTypedConnectionTests
        fixture=StudyTypedConnectionTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        original=fixture.source.list_tasks
        fixture.source.list_tasks=lambda:original()+[{'task_id':'task-missing','review_status':'unreviewed'}]
        dispositions=Dispositions();fixture.service.input_dispositions=dispositions
        settings={**fixture.settings,'evidence_review_ids':{'task-example':fixture.record['sha256']},
                  'input_disposition_ids':{'task-missing':'9'*64}}
        prepared=fixture.service.prepare(fixture.study['study_id'],'learn-id',settings)
        self.assertEqual(set(prepared['binding']['evidence_reviews']),{'task-example'})
        provider=Mock()
        for _ in range(4):
            fixture.service.run_step(prepared['plan']['sha256'],provider,budget=None,
                                     readiness=lambda *args:{'ready':True,'reasons':[]})
        final=fixture.service.run_local_step(prepared['plan']['sha256'])
        self.assertEqual(final['state']['status'],'completed')
        self.assertEqual(len(fixture.engine_calls),2)
        self.assertEqual(len(final['state']['pair_ids']),1)
        self.assertEqual(len(final['state']['input_dispositions']),1)


if __name__=='__main__':unittest.main()
