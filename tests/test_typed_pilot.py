"""Registered typed pilots with isolated invented data and fake providers."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError

from tests.test_evidence_eligibility import model,packet,rehash
from tests.test_model_parameters import snapshot,context
from v3.model_service import ModelService
from v3.model_contracts import digest
from v3.execution_budget import ExecutionBudget
from v3.typed_pilot import TypedPilotService,TypedPilotError
from v3 import progress
from v3.engine import RunError,demo


def save(path,value,field='sha256'):
    value=deepcopy(value);value[field]=digest({k:v for k,v in value.items() if k!=field})
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))
    return value


class TypedPilotTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.capacity=threading.Lock()
        self.factory_calls=[];self.engine_calls=[];self.saved=[];self.guard_calls=[]
        self.started=threading.Event();self.release=threading.Event();self.release.set()
        self.fail=False;self.wrong_state=False;self.omit_state=False
        self.policy={'schema_version':1,'sources':[],'max_bytes':10000,'timeout_seconds':1,
                     'mode':'frozen','discovery_hosts':[],'context_exclusions':{'identifiers':['invented-case']}}
        self.active={'record_sha256':'c'*64,'review':{'approved':True},'policy':self.policy,
                     'screening':{'coverage_status':'reviewed'}}
        self.models={'astra':{'provider':'invented','model_id':'invented-model'}}
        self.model=model();self.io=ModelService(self.root/'runtime/model_workbench');self.io.save_contract(self.model)
        ctx=context();ctx['policy_sha256']=digest(self.policy);ctx['sources'][0]['screening']['policy_sha256']=digest(self.policy)
        self.parameters=snapshot(c=self.model,source=ctx);self.io.snapshots.save(self.parameters)
        self.admission=self.io.save_admission(self.parameters['sha256'],{'status':'reviewed','reviewer':'Offline fixture',
            'scope':'Invented tests only','parameter_sources':['parameter-snapshot:'+self.parameters['sha256']]})
        artifact=self.root/'runtime/fixture-source.json';artifact.parent.mkdir(parents=True,exist_ok=True);artifact.write_text('{"invented":true}')
        source_hash=sha256(artifact.read_bytes()).hexdigest()
        plan_id='b'*32
        learning=save(self.root/f'runtime/study_learning/{plan_id}/plan.json',{'reports':[{'report_id':'old-report','source':{'ev_id':'old-event'}}]},'plan_sha256')
        version={'plan_id':plan_id,'plan_sha256':learning['plan_sha256'],'processed_report_ids':['old-report'],'role_states':{}}
        version['version_id']=digest(version)
        save(self.root/f"runtime/study_learning/{plan_id}/versions/{version['version_id']}.json",version,'version_id')
        history=save(self.root/'runtime/history.json',{'learning_plan_id':plan_id,'version_id':version['version_id'],
                 'source_report_ids':['old-report'],'source_event_ids':['old-event']})
        stages=[];packet_rows=[]
        for index,sid in enumerate(['initial','history_and_recorder','metallurgy']):
            narrative=demo()['narrative']+' Later invented clue.'*index
            stages.append({'stage_id':sid,'label':sid,'narrative':narrative,'narrative_sha256':sha256(narrative.encode()).hexdigest(),
                           'same_narrative_for_both_conditions':True,'physical_crack_truth':'unknown_to_predictor','purpose':'Invented cutoff','expected_evidence':{'examination':'indeterminate'} if index==2 else {}})
            p=packet(self.model,narrative);p['stage_id']=sid;p['source_plan_sha256']=source_hash;rehash(p)
            rel=f'runtime/packets/{sid}.json';save(self.root/rel,p)
            packet_rows.append({'stage_id':sid,'packet_path':rel,'packet_sha256':p['sha256'],
                                'independent_binding':{k:p[k] for k in ['case_id','stage_id','source_plan_sha256']}})
        source=save(self.root/'runtime/source-stages.json',{'stages':stages,'case_source':{'event_id':'invented-case','report_id':'current-report','source_plan_sha256':source_hash},
                'history_treatment':{'frozen_development_snapshot':{k:history[k] for k in ['learning_plan_id','version_id','source_report_ids','source_event_ids']}}})
        inventory=save(self.root/'runtime/packet-manifest.json',{'model_contract_sha256':self.model['sha256'],'pilot_plan_sha256':source['sha256'],
                       'source_artifact_path':'runtime/fixture-source.json','source_artifact_file_sha256':source_hash,'packets':packet_rows})
        save(self.root/'runtime/model.json',self.model)
        manifest=save(self.root/'runtime/manifest.json',{'schema_version':1,'kind':'typed_evidence_development_pilot','conditions':['without_history','with_history'],
                 'model':{'path':'runtime/model.json','sha256':self.model['sha256']},
                 'source_packet_manifest':{'path':'runtime/packet-manifest.json','sha256':inventory['sha256']},
                 'source_stage_plan':{'path':'runtime/source-stages.json','sha256':source['sha256']}})
        self.pilot_id=manifest['sha256']
        self.registered={'schema_version':1,'pilot_id':self.pilot_id,'manifest':{'path':'runtime/manifest.json','sha256':self.pilot_id},
            'history':{'path':'runtime/history.json','sha256':history['sha256']},'config':{
            'schema_version':1,'pilot_manifest_sha256':self.pilot_id,'model_contract_sha256':self.model['sha256'],
            'source_packet_manifest_sha256':inventory['sha256'],'baseline_snapshot_id':self.parameters['sha256'],
            'baseline_admission_id':self.admission['sha256'],'source_configuration_sha256':self.active['record_sha256'],
            'source_policy_sha256':digest(self.policy),'screening_sha256':digest(self.active['screening']),
            'shared_model_sha256':digest(self.models),'budget_path':'runtime/execution_budget.json'}}
        self.registration_path=self.root/f'runtime/typed_pilot/registered/{self.pilot_id}.json'
        self.registered=save(self.registration_path,self.registered)
        ExecutionBudget(self.root/'runtime/execution_budget.json').configure(30,100,3600)
        outer=self
        class Provider:
            configuration={'models':deepcopy(outer.models)}
            class Budget: path=outer.root/'runtime/execution_budget.json'
            budget=Budget()
            def preflight(self):pass
            def complete(self,*args):
                outer.started.set();outer.release.wait(3)
                if outer.fail:raise TimeoutError('invented unknown outcome')
                return {'response':{'usage':{'input_tokens':1}},'data':{}}
        def factory():self.factory_calls.append(True);return Provider()
        def engine(narrative,**kwargs):
            self.engine_calls.append(deepcopy({k:v for k,v in kwargs.items() if k not in ['providers','research','cancel_check']}))
            response=kwargs['providers'].complete('astra','coordinate',{})
            try:kwargs['cancel_check']()
            except Exception as error:
                raise RunError(str(error),partial={'run_id':uuid.uuid4().hex,'status':'cancelled' if isinstance(error,progress.RunCancelled) else 'failed','events':[response]})
            from v3.evidence_eligibility import gate_encoding
            original={'evidence':{},'mapping':[]}
            if self.wrong_state:
                original={'evidence':{'examination':'specified_features'},'mapping':[{'node':'examination','state':'specified_features','source_quote':narrative}]}
            elif kwargs['evidence_binding']['stage_id']=='metallurgy' and not self.omit_state:
                original={'evidence':{'examination':'indeterminate'},'mapping':[{'node':'examination','state':'indeterminate','source_quote':narrative}]}
            effective,receipt=gate_encoding(original,kwargs['model_contract'],narrative,kwargs['evidence_packet'],**kwargs['evidence_binding'])
            return {'run_id':uuid.uuid4().hex,'status':'completed','events':[response],'after':{'text':'Invented saved result'},
                    'encoding':{**effective,'eligibility':receipt},'bayesian':{'status':'computed'},
                    'parameter_service':{'snapshot':kwargs['parameter_snapshot']}}
        def saver(result):self.saved.append(deepcopy(result));return result
        self.service=TypedPilotService(self.root,self.capacity,saver,provider_factory=factory,engine_runner=engine,
            source_loader=lambda:deepcopy(self.active),models_loader=lambda:deepcopy(self.models),
            source_guard=lambda p:(self.guard_calls.append(True) or {'status':'allowed','configuration_sha256':self.active['record_sha256'],
            'policy_sha256':digest(self.policy),'screening_sha256':digest(self.active['screening'])}),gateway_factory=lambda a:object(),research_factory=lambda g,p:None)
        self.addCleanup(self.cleanup_jobs)

    def cleanup_jobs(self):
        self.release.set()
        for thread in list(self.service.active.values()):thread.join(5)

    def join(self):
        for thread in list(self.service.active.values()):thread.join(5);self.assertFalse(thread.is_alive())

    def test_readiness_reads_only_registered_records_and_no_calls(self):
        value=self.service.get(self.pilot_id)
        self.assertTrue(value['readiness']['ready'],value)
        self.assertTrue(value['stages'][0]['readiness']['ready'])
        self.assertFalse(value['stages'][1]['readiness']['ready'])
        self.assertEqual(self.factory_calls,[]);self.assertEqual(self.guard_calls,[])
        self.assertNotIn('current-narrative',json.dumps(value))
        self.assertFalse(value['full_study_ready'])

    def test_missing_new_snapshot_blocks_before_provider_or_attempt(self):
        self.registered['config']['baseline_snapshot_id']=None;save(self.registration_path,self.registered)
        with self.assertRaises(TypedPilotError):self.service.start(self.pilot_id,'initial')
        self.assertFalse(self.factory_calls);self.assertFalse(self.capacity.locked())
        self.assertEqual(self.service._attempts(self.pilot_id),[])

    def test_source_guard_failure_stops_before_provider_factory(self):
        self.service.source_guard=lambda prepared:{'status':'blocked'}
        state=self.service.start(self.pilot_id,'initial');self.join()
        done=self.service.status(self.pilot_id,state['attempt_id'])
        self.assertEqual(done['status'],'failed')
        self.assertEqual(self.factory_calls,[])
        self.assertFalse(self.capacity.locked())

    def test_completed_pair_keeps_same_initial_table_and_frozen_packets(self):
        state=self.service.start(self.pilot_id,'initial');self.join()
        done=self.service.status(self.pilot_id,state['attempt_id'])
        self.assertEqual(done['status'],'completed',done)
        self.assertEqual(len(done['history_run_ids']),2)
        self.assertFalse(done['reference_accessed']);self.assertFalse(done['active'])
        self.assertEqual(len(self.saved),2)
        a,b=self.engine_calls
        self.assertEqual(a['parameter_snapshot'],b['parameter_snapshot'])
        self.assertEqual(a['evidence_packet'],b['evidence_packet'])
        self.assertEqual(a['evidence_binding'],b['evidence_binding'])
        self.assertIsNone(a['historical_knowledge']);self.assertIsNotNone(b['historical_knowledge'])
        self.assertFalse(a['shared_initial_parameters']);self.assertTrue(b['shared_initial_parameters'])
        with self.assertRaises(TypedPilotError):self.service.start(self.pilot_id,'initial')
        self.assertTrue(self.service.get(self.pilot_id)['stages'][1]['readiness']['ready'])

    def test_wrong_encoding_is_retained_and_blocks_next_stage(self):
        self.wrong_state=True
        state=self.service.start(self.pilot_id,'initial');self.join()
        done=self.service.status(self.pilot_id,state['attempt_id'])
        self.assertEqual(done['status'],'completed')
        self.assertEqual(done['acceptance_status'],'failed')
        self.assertEqual(self.saved[0]['encoding']['evidence'],{'examination':'specified_features'})
        self.assertEqual(self.saved[0]['pilot_checks']['status'],'failed')
        self.assertFalse(self.service.get(self.pilot_id)['stages'][1]['readiness']['ready'])
        with self.assertRaises(TypedPilotError):self.service.start(self.pilot_id,'history_and_recorder')
        self.assertTrue(all('expected_evidence' not in kwargs for kwargs in self.engine_calls))

    def test_final_stage_must_record_excluded_state_not_silently_omit_it(self):
        for sid in ['initial','history_and_recorder']:
            state=self.service.start(self.pilot_id,sid);self.join()
            self.assertEqual(self.service.status(self.pilot_id,state['attempt_id'])['acceptance_status'],'passed')
        self.omit_state=True
        state=self.service.start(self.pilot_id,'metallurgy');self.join()
        final=self.service.status(self.pilot_id,state['attempt_id'])
        self.assertEqual(final['status'],'completed')
        self.assertEqual(final['acceptance_status'],'failed')
        checks=self.saved[-1]['pilot_checks']
        self.assertFalse(checks['original_matches'])
        self.assertTrue(checks['effective_matches'])
        self.assertEqual(checks['expected_original_evidence'],{'examination':'indeterminate'})
        self.assertEqual(checks['expected_effective_evidence'],{})
        self.assertEqual(self.saved[-1]['encoding']['evidence'],{})
        self.assertTrue(all('expected_evidence' not in c and 'expected_original' not in c for c in self.engine_calls))

    def test_stop_preserves_returned_partial_and_blocks_later_arm(self):
        self.release.clear();state=self.service.start(self.pilot_id,'initial');self.assertTrue(self.started.wait(2))
        self.service.stop(self.pilot_id,state['attempt_id']);self.release.set();self.join()
        done=self.service.status(self.pilot_id,state['attempt_id'])
        self.assertEqual(done['status'],'cancelled',done)
        self.assertEqual(len(self.engine_calls),1);self.assertEqual(len(self.saved),1)
        self.assertIn('usage',self.saved[0]['events'][0]['response']);self.assertFalse(self.capacity.locked())

    def test_unknown_call_never_retries_and_cross_pilot_status_rejected(self):
        self.fail=True;state=self.service.start(self.pilot_id,'initial');self.join()
        self.assertEqual(self.service.status(self.pilot_id,state['attempt_id'])['status'],'unconfirmed')
        with self.assertRaises(TypedPilotError):self.service.start(self.pilot_id,'initial')
        with self.assertRaises(TypedPilotError):self.service.status('e'*64,state['attempt_id'])
        self.assertEqual(len(self.factory_calls),1)

    def test_changed_source_stops_before_next_provider_call(self):
        self.release.clear();state=self.service.start(self.pilot_id,'initial');self.assertTrue(self.started.wait(2))
        self.active['record_sha256']='d'*64;self.release.set();self.join()
        done=self.service.status(self.pilot_id,state['attempt_id'])
        self.assertEqual(done['status'],'failed');self.assertEqual(len(self.engine_calls),1)
        self.assertFalse(self.capacity.locked())


    def test_explicit_retry_preserves_failure_and_rejects_stale_retry(self):
        original_guard=self.service.source_guard
        self.service.source_guard=lambda _: {'status':'blocked'}
        first=self.service.start(self.pilot_id,'initial');self.join()
        old_path=self.service.directory/'attempts'/self.pilot_id/(first['attempt_id']+'.json')
        old_bytes=old_path.read_bytes()
        self.assertTrue(self.service.status(self.pilot_id,first['attempt_id'])['retry_allowed'])
        self.service.source_guard=original_guard
        second=self.service.retry(self.pilot_id,first['attempt_id']);self.join()
        self.assertEqual(second['retry_of'],first['attempt_id'])
        self.assertEqual(old_path.read_bytes(),old_bytes)
        self.assertEqual(self.service.status(self.pilot_id,second['attempt_id'])['acceptance_status'],'passed')
        self.assertFalse(self.service.status(self.pilot_id,first['attempt_id'])['retry_allowed'])
        self.assertEqual(len(self.service._attempts(self.pilot_id)),2)
        with self.assertRaises(TypedPilotError):self.service.retry(self.pilot_id,first['attempt_id'])
        with self.assertRaises(TypedPilotError):self.service.retry(self.pilot_id,second['attempt_id'])


    def test_retry_after_check_failure_creates_new_pair_and_preserves_old_pair(self):
        self.wrong_state=True
        first=self.service.start(self.pilot_id,'initial');self.join()
        old=self.service.status(self.pilot_id,first['attempt_id'])
        self.assertEqual(old['acceptance_status'],'failed')
        folder=self.service.directory/'pairs'/old['pair_id']
        before={p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()}
        self.wrong_state=False
        second=self.service.retry(self.pilot_id,first['attempt_id']);self.join()
        new=self.service.status(self.pilot_id,second['attempt_id'])
        self.assertEqual(new['acceptance_status'],'passed')
        self.assertNotEqual(new['pair_id'],old['pair_id'])
        self.assertEqual(before,{p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()})

    def test_retry_after_one_saved_arm_uses_separate_pair(self):
        runner=self.service.engine_runner
        def fail_second(narrative,**kwargs):
            if kwargs['condition']=='with_history':raise RunError('Invented known local failure')
            return runner(narrative,**kwargs)
        self.service.engine_runner=fail_second
        first=self.service.start(self.pilot_id,'initial');self.join()
        old=self.service.status(self.pilot_id,first['attempt_id'])
        self.assertEqual(old['status'],'failed')
        self.assertEqual(old['arms']['without_history']['status'],'completed')
        folder=self.service.directory/'pairs'/old['pair_id']
        before={p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()}
        self.service.engine_runner=runner
        second=self.service.retry(self.pilot_id,first['attempt_id']);self.join()
        new=self.service.status(self.pilot_id,second['attempt_id'])
        self.assertEqual(new['acceptance_status'],'passed')
        self.assertNotEqual(new['pair_id'],old['pair_id'])
        self.assertEqual(before,{p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()})

    def test_unknown_outcome_cannot_use_confirmed_failure_retry(self):
        self.fail=True
        first=self.service.start(self.pilot_id,'initial');self.join()
        self.assertFalse(self.service.status(self.pilot_id,first['attempt_id'])['retry_allowed'])
        with self.assertRaises(TypedPilotError):self.service.retry(self.pilot_id,first['attempt_id'])
        self.assertEqual(len(self.factory_calls),1)

    def test_retry_rechecks_sources_before_any_new_provider_call(self):
        original_guard=self.service.source_guard
        self.service.source_guard=lambda _: {'status':'blocked'}
        first=self.service.start(self.pilot_id,'initial');self.join()
        self.service.source_guard=original_guard
        self.active['record_sha256']='d'*64
        with self.assertRaises(TypedPilotError):self.service.retry(self.pilot_id,first['attempt_id'])
        self.assertFalse(self.factory_calls)
        self.assertEqual(len(self.service._attempts(self.pilot_id)),1)


class TypedPilotAPITests(unittest.TestCase):
    def setUp(self):
        import server
        self.fixture=TypedPilotTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        p=patch('server.typed_pilot_service',return_value=self.fixture.service);p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
        self.base='http://127.0.0.1:'+str(self.http.server_port)
        self.path='/api/typed-pilots/'+self.fixture.pilot_id
    def close(self):self.fixture.cleanup_jobs();self.http.shutdown();self.http.server_close();self.thread.join(3)
    def request(self,path,body=None,origin=None):
        headers={} if body is None else {'Content-Type':'application/json'}
        if origin:headers['Origin']=origin
        req=Request(self.base+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
        try:
            with urlopen(req,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as response:return response.code,json.load(response)
    def test_explicit_start_poll_and_no_client_packet_admission(self):
        self.assertEqual(self.request('/api/typed-pilots')[0],200)
        self.assertEqual(self.request(self.path)[0],200)
        action=self.path+'/stages/initial/start'
        self.assertEqual(self.request(action,{'evidence_packet':{}})[0],400)
        self.assertEqual(self.request(action,{},origin='https://other.example')[0],403)
        code,state=self.request(action,{})
        self.assertEqual(code,202,state);self.fixture.join()
        code,done=self.request(self.path+'/attempts/'+state['attempt_id'])
        self.assertEqual(code,200);self.assertEqual(done['status'],'completed')
        self.assertEqual(len(done['history_run_ids']),2)

    def test_retry_api_requires_explicit_empty_action_and_keeps_failed_attempt(self):
        guard=self.fixture.service.source_guard
        self.fixture.service.source_guard=lambda _: {'status':'blocked'}
        code,first=self.request(self.path+'/stages/initial/start',{})
        self.assertEqual(code,202);self.fixture.join()
        retry=self.path+'/attempts/'+first['attempt_id']+'/retry'
        self.assertEqual(self.request(retry,{'override':True})[0],400)
        self.assertEqual(self.request(retry,{},origin='https://other.example')[0],403)
        self.fixture.service.source_guard=guard
        code,second=self.request(retry,{})
        self.assertEqual(code,202,second);self.fixture.join()
        self.assertEqual(second['retry_of'],first['attempt_id'])
        self.assertEqual(self.request(retry,{})[0],409)
        self.assertEqual(self.request(self.path+'/attempts/'+first['attempt_id'])[1]['status'],'failed')
