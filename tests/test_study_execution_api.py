"""HTTP/background execution integration with invented fixtures only.

The actual service, replay runner, persistence and engine are exercised; provider
transport and reference contents are local fixtures, never real aviation data.
"""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from v3.engine import ScriptedProviders
from v3.execution_budget import ExecutionBudget
from v3.study_service import StudyService
from v3.study_execution_jobs import StudyExecutionJobs
from v3.model_contracts import digest
from test_study_service import Studies, Source, Learning


class FixtureResearch:
    """Metadata-only fixture; no source transport or real records."""
    def __init__(self):
        self.gateway=SimpleNamespace(policy_sha256='1'*64,index_sha256='3'*64)
        self.calls=0

    def __call__(self,role,context):
        self.calls+=1
        return {'references':[],'receipts':[]}


class StudyExecutionAPITests(unittest.TestCase):
    def setUp(self):
        import server
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.source,self.learning=Source(),Learning()
        self.service=StudyService(self.root/'service',Studies(),self.learning,self.source)
        self.settings={'mode':'offline','task_scope':'full_study','shared_references':[],
            'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64}
        self.budget=self.root/'budget.json';ExecutionBudget(self.budget).configure('30',100,600)
        self.ready=True
        def readiness(study):
            return {'final_test_ready':self.ready,'gates':[{'id':'models','ready':self.ready,'reason':'Fixture gate'}]}
        self.jobs=StudyExecutionJobs(lambda:self.service,threading.Lock(),self.budget,readiness)
        self.provider=ScriptedProviders()
        self.research=None
        self.provider_factory=Mock(side_effect=lambda **kwargs:self.provider)
        for target,value in [('server.runtime_identities',lambda:{
                                 'source_policy_sha256':self.research.gateway.policy_sha256 if self.research else None,
                                 'screening_sha256':self.research.gateway.index_sha256 if self.research else None,
                                 'shared_model_sha256':digest(self.provider.configuration['models'])}),
                             ('server.study_service',lambda:self.service),
                             ('server.study_execution_jobs',lambda:self.jobs),
                             ('server.study_store',lambda:Studies()),
                             ('v3.study_execution_jobs.LiveProviders',self.provider_factory),
                             ('v3.research_tools.from_runtime',lambda root,provider:self.research)]:
            p=patch(target,value);p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)
        self.base='http://127.0.0.1:'+str(self.http.server_port)

    def freeze_live_fixture(self):
        self.provider.configuration={'models':{'astra':{'model_id':'fixture'}}}
        self.settings.update(mode='live',shared_model_sha256=digest(self.provider.configuration['models']),
                             screening_sha256='3'*64)
        self.research=FixtureResearch()

    def close(self):
        for thread in list(self.jobs.active.values()):thread.join(timeout=5)
        self.http.shutdown();self.http.server_close();self.thread.join(timeout=3)

    def request(self,path,body=None):
        request=Request(self.base+path,data=None if body is None else json.dumps(body).encode(),
            headers={} if body is None else {'Content-Type':'application/json'})
        try:
            with urlopen(request) as response:return response.status,json.load(response)
        except HTTPError as response:return response.code,json.load(response)

    def prepare(self):
        code,result=self.request('/api/studies/study/execution/plans',
            {'learning_plan_id':'learn-id','execution_settings':self.settings})
        self.assertEqual(code,201)
        self.plan=result['plan_id'];self.path='/api/studies/study/execution/'+self.plan
        return result

    def test_missing_saved_configuration_is_not_an_unknown_paid_call(self):
        missing=Mock()
        missing.get.side_effect=FileNotFoundError('not configured')
        with patch('server.execution_settings_store',return_value=missing):
            code,result=self.request('/api/studies/study/execution/plans',
                {'learning_plan_id':'learn-id','execution_settings':{}})
        self.assertEqual(code,400)
        self.assertEqual(result['execution_status'],'not_started')
        self.assertIn('Save the execution configuration',result['error'])
        self.provider_factory.assert_not_called()
        self.assertFalse(self.jobs.active)

    def wait(self):
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            code,result=self.request(self.path)
            self.assertEqual(code,200)
            if not result['execution']['active']:return result
            time.sleep(.01)
        self.fail('Offline background execution did not settle within five seconds.')

    def test_prepare_lists_and_status_are_answer_blind_and_do_not_create_provider(self):
        result=self.prepare()
        self.assertEqual(result['progress']['status'],'ready')
        self.assertEqual(self.source.reference_reads,0)
        self.provider_factory.assert_not_called()
        self.assertEqual(self.request('/api/studies/study/execution/plans')[0],200)
        self.assertEqual(self.request(self.path)[0],200)
        self.assertEqual(self.source.reference_reads,0)
        self.provider_factory.assert_not_called()

    def test_readiness_and_cross_study_scope_block_provider_execution(self):
        self.freeze_live_fixture()
        self.prepare();self.ready=False
        self.assertEqual(self.request(self.path+'/start',{})[0],400)
        self.assertEqual(self.request(self.path.replace('/study/','/other/'))[0],404)
        self.assertEqual(self.request(self.path.replace('/study/','/other/')+'/start',{})[0],400)
        self.assertEqual(self.source.reference_reads,0)
        self.provider_factory.assert_not_called()

    def test_offline_http_start_is_rejected_before_worker_budget_or_provider(self):
        self.prepare()
        before=self.service.runner.status(self.plan)
        budget_before=self.budget.read_bytes()
        self.jobs.readiness=Mock(side_effect=AssertionError('Readiness must not run for an offline job'))
        with patch('v3.study_execution_jobs.ExecutionBudget.status',side_effect=AssertionError('No budget access')):
            code,result=self.request(self.path+'/start',{'resume':True,'retry_unconfirmed':True})
        self.assertEqual(code,400)
        self.assertIn('Offline plans cannot start live study jobs',result['error'])
        self.jobs.readiness.assert_not_called()
        self.provider_factory.assert_not_called()
        self.assertEqual(self.source.reference_reads,0)
        self.assertEqual(self.learning.calls,0)
        self.assertFalse(self.jobs.active)
        self.assertTrue(self.jobs.capacity.acquire(blocking=False))
        self.jobs.capacity.release()
        self.assertEqual(self.service.runner.status(self.plan),before)
        self.assertEqual(self.budget.read_bytes(),budget_before)

    def test_background_runs_actual_engine_and_locks_before_reference(self):
        self.freeze_live_fixture()
        self.prepare()
        self.assertEqual(self.request(self.path+'/start',{})[0],202)
        result=self.wait()
        self.assertEqual(result['progress']['status'],'completed')
        self.assertEqual(result['progress']['completed_reports'],1)
        self.assertEqual(result['progress']['completed_cases'],1)
        self.assertEqual(self.source.reference_reads,1)
        self.assertEqual(len(result['raw_runs']),2)
        self.assertTrue(result['pairs'][0]['locked'])
        self.assertTrue(result['pairs'][0]['evaluated'])
        self.assertNotIn('Invented reference, not a real cause.',json.dumps(result))
        # The injected scripted fixture cannot spend any actual money.
        self.assertEqual(ExecutionBudget(self.budget).status()['reserved_calls'],0)

    def test_pause_stop_and_resume_preserve_completed_learning(self):
        self.freeze_live_fixture()
        self.prepare()
        self.assertEqual(self.request(self.path+'/start',{'continuous':False})[0],202)
        first=self.wait();self.assertEqual(first['progress']['learning_index'],1)
        self.assertEqual(self.request(self.path+'/pause',{})[0],200)
        self.request(self.path+'/start',{'continuous':False})
        self.assertEqual(self.wait()['progress']['status'],'paused')
        self.request(self.path+'/start',{'resume':True,'continuous':False})
        self.assertEqual(len(self.wait()['raw_runs']),1)
        self.assertEqual(self.request(self.path+'/stop',{})[0],200)
        self.request(self.path+'/start',{'resume':True})
        self.assertEqual(self.wait()['progress']['status'],'completed')
        self.assertEqual(self.learning.calls,1)
        self.assertEqual(self.source.reference_reads,1)

    def test_unknown_call_needs_explicit_retry_acknowledgement(self):
        # Exercise durable budget reconciliation despite using local scripted
        # responses: a failed live-mode operation must not reserve the full
        # remaining cap forever and prevent an explicitly acknowledged retry.
        self.freeze_live_fixture()
        self.prepare()
        class FailOnce(ScriptedProviders):
            configuration={'models':{'astra':{'model_id':'fixture'}}}
            calls=0
            failed=False
            def complete(self,actor,stage,task):
                self.calls+=1
                if not self.failed:
                    self.failed=True
                    raise TimeoutError('Invented unknown transport outcome')
                return super().complete(actor,stage,task)
        self.provider=FailOnce()
        self.request(self.path+'/start',{})
        first=self.wait();self.assertEqual(first['progress']['status'],'failed')
        count=self.provider.calls
        self.assertIsNotNone(first['progress']['in_flight'])
        self.assertEqual(first['progress']['unconfirmed_calls'],1)
        self.assertFalse(first['progress']['unconfirmed_call_count_exact'])
        self.assertEqual(first['progress']['confirmation_status'],'needs_confirmation')
        self.assertEqual(first['progress']['unconfirmed_operation']['phase'],'predict')
        before=self.service.runner.status(self.plan)
        restarted=StudyExecutionJobs(lambda:self.service,threading.Lock(),self.budget,self.jobs.readiness)
        self.assertEqual(restarted.status('study',self.plan)['progress']['unconfirmed_calls'],1)
        self.assertEqual(before,self.service.runner.status(self.plan),'Status projection must not clear persisted in-flight work')
        self.request(self.path+'/start',{'resume':True})
        waiting=self.wait();self.assertEqual(self.provider.calls,count)
        self.assertEqual(waiting['progress']['unconfirmed_calls'],1)
        self.assertEqual(self.source.reference_reads,0)
        self.request(self.path+'/start',{'resume':True,'retry_unconfirmed':True})
        completed=self.wait()
        self.assertEqual(completed['progress']['status'],'completed')
        self.assertEqual(completed['progress']['unconfirmed_calls'],0)
        self.assertEqual(self.source.reference_reads,1)

    def test_active_provider_is_not_reported_as_unconfirmed_after_restart_projection(self):
        self.freeze_live_fixture()
        self.prepare()
        entered,released=threading.Event(),threading.Event()
        self.addCleanup(released.set)
        class WaitingProvider(ScriptedProviders):
            configuration={'models':{'astra':{'model_id':'fixture'}}}
            def complete(self,actor,stage,task):
                entered.set()
                if not released.wait(timeout=3):raise TimeoutError('Fixture wait exceeded')
                return super().complete(actor,stage,task)
        self.provider=WaitingProvider()
        self.request(self.path+'/start',{})
        self.assertTrue(entered.wait(timeout=2))
        code,running=self.request(self.path)
        self.assertEqual(code,200)
        self.assertTrue(running['execution']['active'])
        self.assertEqual(running['progress']['unconfirmed_calls'],0)
        self.assertEqual(running['progress']['confirmation_status'],'in_progress')
        released.set()
        self.assertEqual(self.wait()['progress']['unconfirmed_calls'],0)

    def test_published_results_waiting_for_checkpoint_do_not_request_paid_retry(self):
        self.freeze_live_fixture()
        self.prepare()
        self.request(self.path+'/start',{})
        complete=self.wait()
        pair_id=complete['progress']['pair_ids'][0]
        for operation in ({'phase':'predict','pair_id':pair_id,'arm':'with_history'},
                          {'phase':'evaluate','pair_id':pair_id},
                          {'phase':'learning','report_id':self.learning.knowledge['report_receipt']['report_id'],'index':0}):
            with self.subTest(phase=operation['phase']):
                state=self.service.runner.status(self.plan)
                state.update(status='failed',in_flight=operation)
                self.service.runner._persist(state)
                projected=self.jobs.status('study',self.plan)['progress']
                self.assertEqual(projected['unconfirmed_calls'],0)
                self.assertEqual(projected['confirmation_status'],'saved_result_pending_checkpoint')
                self.assertEqual(self.service.runner.status(self.plan)['in_flight'],operation)
        self.assertEqual(self.learning.calls,1)
        self.assertEqual(self.source.reference_reads,1)

    def test_frozen_runtime_identity_mismatch_stops_before_paid_callbacks(self):
        self.freeze_live_fixture()
        self.prepare()
        self.provider.complete=Mock(wraps=self.provider.complete)
        for mismatch in ('models','source_policy','screening','missing_research'):
            with self.subTest(mismatch=mismatch):
                self.provider.configuration={'models':{'astra':{'model_id':'fixture'}}}
                self.research=FixtureResearch()
                if mismatch=='models':self.provider.configuration['models']['fable']={'model_id':'different'}
                elif mismatch=='source_policy':self.research.gateway.policy_sha256='4'*64
                elif mismatch=='screening':self.research.gateway.index_sha256='4'*64
                else:self.research=None
                self.assertEqual(self.request(self.path+'/start',{})[0],202)
                result=self.wait()
                self.assertIsNotNone(result['execution']['error'])
                self.assertEqual(self.learning.calls,0)
                self.assertEqual(self.source.reference_reads,0)
                self.provider.complete.assert_not_called()
                if self.research:self.assertEqual(self.research.calls,0)

    def test_live_preparation_rejects_stale_identity_before_persistence(self):
        self.freeze_live_fixture()
        for field in ('source_policy_sha256','screening_sha256','shared_model_sha256'):
            settings=dict(self.settings);settings[field]='f'*64
            with patch.object(self.service,'prepare',side_effect=AssertionError('No plan writes')):
                code,response=self.request('/api/studies/study/execution/plans',
                    {'learning_plan_id':'learn-id','execution_settings':settings})
            self.assertEqual(code,400)
            self.assertIn('current source, screening and model identities',response['error'])
        self.provider_factory.assert_not_called()
        self.assertFalse(list((self.service.runner.io.root/'study_plans').glob('*.json')))

    def test_parameter_source_rejection_precedes_provider_and_checkpoint_mutation(self):
        self.freeze_live_fixture()
        self.prepare()
        before=self.service.runner.status(self.plan)
        with patch.object(self.service,'validate_parameter_sources',
                          side_effect=ValueError('Fixture parameter source rejected')) as guard:
            self.assertEqual(self.request(self.path+'/start',{})[0],202)
            result=self.wait()
        guard.assert_called_once_with(self.plan,None)
        self.assertIsNotNone(result['execution']['error'])
        self.provider_factory.assert_not_called()
        self.assertEqual(self.service.runner.status(self.plan),before)
        self.assertEqual(self.learning.calls,0)
        self.assertEqual(self.source.reference_reads,0)

    def test_storage_failure_is_safe_unconfirmed_response(self):
        self.prepare()
        with patch.object(self.service,'prepare',side_effect=OSError('PRIVATE_STORAGE_PATH')):
            code,response=self.request('/api/studies/study/execution/plans',
                {'learning_plan_id':'learn-id','execution_settings':self.settings})
        self.assertEqual(code,503)
        self.assertEqual(response['execution_status'],'unconfirmed')
        self.assertNotIn('PRIVATE_STORAGE_PATH',json.dumps(response))


if __name__=='__main__':unittest.main()
