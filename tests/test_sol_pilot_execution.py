from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from v3.execution_budget import ExecutionBudget
from v3.model_contracts import digest
from v3.sol_pilot_execution import BoundedTrial, PilotError, verify_practice_gate, TrialSearchGuard, temporary_allowance, search_smoke, export_predictions, flat_billing_events, preflight_broad_corpus


def seal(value): return dict(value, sha256=digest(value))
def write(path, value): path.write_text(json.dumps(value)); return value

def read_seal_sha(path): return json.loads(path.read_text())['sha256']

def pin(path): return {'path':str(path), 'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}

class SolPilotExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.budget=ExecutionBudget(self.root/'execution_budget.json'); self.budget.configure('80',1000,3600)
        self.pricing={'version':1,'rates':[{'provider':'openai','model_id':'fixture','currency':'USD',
            'billing_tier':'standard','source_kind':'user_provided','source':'Invented fixture','checked_at':'2026-11-29',
            'rates':{'input':'1','output':'1'}}]}
        self.prices=self.root/'pricing.json';write(self.prices,self.pricing)
        self.code=self.root/'module.py'; self.code.write_text('fixture')
        self.manifest=self.root/'manifest.json'
        self.m=write(self.manifest,seal({'kind':'sol_budget_bounded_pilot','runtime_root':str(self.root),
            'code':{'module':pin(self.code)},'preparation_script':pin(self.code),'protected_inputs':[],
            'plan_id':'plan','practice_task_id':'practice',
            'selected_tasks':[{'task_id':'task-'+str(i),'case_id':'case-'+str(i)} for i in range(4)],
            'fresh_task_ids':['task-1','task-2','task-3'],
            'candidate_configuration':{'models':{'astra':{'provider':'openai','model_id':'fixture'}}},
            'original_configuration':{'models':{'astra':{'provider':'openai','model_id':'fixture'}}}}))
        self.overlay=self.root/'execution.json';write(self.overlay,seal({'parent_manifest_sha256':self.m['sha256'],'code':[pin(self.code)]}))
        state=self.budget.status(); self.auth=self.root/'auth.json'
        self.a={'kind':'sol_budget_pilot_authorization','approved':True,'manifest_sha256':self.m['sha256'],
            'max_incremental_usd':'4','max_new_calls':200,'max_search_credits':20,'max_seconds':3600,
            'search_usd_per_credit':'.008','approved_at_epoch':time.time(),'baseline_call_count':0,
            'baseline_reservations_sha256':digest([]),'baseline_committed_usd':'0','acknowledged_holds':[],
            'original_limits':{k:state[k] for k in ('max_usd','max_calls','max_seconds')},
            'pricing':pin(self.prices),'execution_manifest':pin(self.overlay)}
        write(self.auth,seal(self.a))

    def test_valid_trial_checks_without_dispatch(self):
        trial=BoundedTrial(self.manifest,self.auth)
        before=self.budget.path.read_bytes()
        trial.check(self.budget,next_body={'model':'fixture','input':'x','max_tokens':20},pricing=self.pricing)
        self.assertEqual(before,self.budget.path.read_bytes())

    def test_unsigned_changed_or_unapproved_records_block(self):
        a=deepcopy(self.a);a['approved']=False;write(self.auth,seal(a))
        with self.assertRaises(PilotError):BoundedTrial(self.manifest,self.auth)
        write(self.auth,seal(self.a));trial=BoundedTrial(self.manifest,self.auth)
        self.code.write_text('changed')
        with self.assertRaises(PilotError):trial.check(self.budget)

    def test_oversized_next_model_call_cannot_fit(self):
        trial=BoundedTrial(self.manifest,self.auth)
        with self.assertRaises(PilotError):
            trial.check(self.budget,next_body={'model':'fixture','max_tokens':5000000},pricing=self.pricing)
        self.assertEqual(self.budget.status()['reserved_calls'],0)

    def test_new_unsettled_model_reservation_stops_next_request(self):
        trial=BoundedTrial(self.manifest,self.auth)
        self.budget.reserve({'model':'fixture','max_tokens':10},self.pricing)
        with self.assertRaisesRegex(PilotError,'unresolved usage'):
            trial.check(self.budget)

    def test_missing_sol_price_rejects_before_any_provider_or_search(self):
        self.m.pop('sha256')
        self.m['candidate_configuration']['models']['astra']['model_id']='gpt-6.2-sol'
        self.m=write(self.manifest,seal(self.m))
        write(self.overlay,seal({'parent_manifest_sha256':self.m['sha256'],'code':[pin(self.code)]}))
        self.a['manifest_sha256']=self.m['sha256']
        self.a['execution_manifest']=pin(self.overlay)
        write(self.auth,seal(self.a))
        from v3.sol_pilot_execution import run_pilot
        with patch('v3.sol_pilot_execution.SolLiveProviders') as provider, \
             patch('v3.sol_pilot_execution.search_smoke') as search:
            with self.assertRaisesRegex(PilotError,'unique frozen price'):
                run_pilot(self.manifest,self.auth)
            provider.assert_not_called();search.assert_not_called()

    def recovery_fixture(self):
        self.m.pop('sha256')
        self.m.update(source_policy_sha256='b'*64,screening_sha256='c'*64)
        self.m=write(self.manifest,seal(self.m))
        self.a['manifest_sha256']=self.m['sha256']
        parent_auth=self.root/'parent-auth.json';write(parent_auth,seal(self.a))
        smoke=self.root/'smoke.json'
        receipt={'policy_sha256':'b'*64,'screening_sha256':'c'*64,
                 'query_sha256':digest('aircraft engine cylinder fatigue inspection principles')}
        write(smoke,seal({'status':'passed','authorization_sha256':read_seal_sha(parent_auth),
                         'first_receipt':receipt,'repeat_receipt':receipt}))
        recovery=deepcopy(self.m);recovery.pop('sha256');recovery['plan_id']='new-plan'
        recovery['recovery']={'failed_plan_id':'plan','parent_manifest_sha256':self.m['sha256'],
            'original_authorization':pin(parent_auth),'parent_manifest':pin(self.manifest),'completed_smoke':pin(smoke)}
        recovered=self.root/'recovery.json';write(recovered,seal(recovery))
        self.a.update(manifest_sha256=read_seal_sha(recovered),parent_authorization=pin(parent_auth))
        write(self.overlay,seal({'parent_manifest_sha256':read_seal_sha(recovered),'code':[pin(self.code)]}))
        self.a['execution_manifest']=pin(self.overlay);write(self.auth,seal(self.a))
        return recovered,parent_auth

    def test_recovery_preserves_parent_credit_identity_and_blocks_reset(self):
        recovered,parent_auth=self.recovery_fixture()
        trial=BoundedTrial(recovered,self.auth)
        self.assertEqual(trial.ledger_authorization_sha,read_seal_sha(parent_auth))
        trial.check(self.budget)
        wrong=deepcopy(self.a);wrong['baseline_call_count']=2;write(self.auth,seal(wrong))
        with self.assertRaisesRegex(PilotError,'may not reset'):
            BoundedTrial(recovered,self.auth)

    def test_recovery_rejects_different_smoke_identity(self):
        recovered,parent_auth=self.recovery_fixture()
        path=self.root/'smoke.json';smoke=json.loads(path.read_text());smoke.pop('sha256')
        smoke['authorization_sha256']='wrong';write(path,seal(smoke))
        # Even if an editor repins the changed file, its parent identity fails.
        record=json.loads(recovered.read_text());record.pop('sha256')
        record['recovery']['completed_smoke']=pin(path);write(recovered,seal(record))
        self.a['manifest_sha256']=read_seal_sha(recovered)
        write(self.overlay,seal({'parent_manifest_sha256':read_seal_sha(recovered),'code':[pin(self.code)]}))
        self.a['execution_manifest']=pin(self.overlay);write(self.auth,seal(self.a))
        with self.assertRaisesRegex(PilotError,'original completed search'):
            BoundedTrial(recovered,self.auth)

    def test_expired_authority_blocks(self):
        a=deepcopy(self.a);a['approved_at_epoch']=time.time()-4000;write(self.auth,seal(a))
        with self.assertRaises(PilotError):BoundedTrial(self.manifest,self.auth).check(self.budget)

    def test_original_reservation_prefix_cannot_change(self):
        trial=BoundedTrial(self.manifest,self.auth)
        trial.auth['baseline_reservations_sha256']='bad'
        # Altering in-memory authority is caught before checking its fake baseline.
        with self.assertRaises(PilotError):trial.check(self.budget)

    def test_practice_gate_requires_same_plan_and_explicit_review(self):
        p=self.root/'gate.json'
        g={'kind':'sol_pilot_practice_gate','approved_for_fresh_tasks':True,'manifest_sha256':self.m['sha256'],
           'plan_id':'plan','practice_task_id':'practice',
            'selected_tasks':[{'task_id':'task-'+str(i),'case_id':'case-'+str(i)} for i in range(4)],
            'fresh_task_ids':['task-1','task-2','task-3'],'prediction_pair_id':'pair','source_checks':'passed',
           'quality_status':'passed','reviewer':'Independent test reviewer'}
        write(p,seal(g)); self.assertEqual(verify_practice_gate(p,self.m)['prediction_pair_id'],'pair')
        for field,value in [('quality_status','pending'),('plan_id','different'),('approved_for_fresh_tasks',False)]:
            wrong=dict(g);wrong[field]=value;write(p,seal(wrong))
            with self.assertRaises(PilotError):verify_practice_gate(p,self.m)

    def test_temporary_allowance_restores_limits_after_failure_keeps_receipts(self):
        self.budget.reserve({'model':'fixture','max_tokens':10},self.pricing)
        with self.assertRaisesRegex(RuntimeError, 'fixture stop'):
            with temporary_allowance(self.budget,self.a):
                self.budget.reserve({'model':'fixture','max_tokens':10},self.pricing)
                raise RuntimeError('fixture stop')
        state=self.budget.status()
        self.assertEqual({k:state[k] for k in self.a['original_limits']},self.a['original_limits'])
        self.assertEqual(state['reserved_calls'],2)
        self.assertEqual(len(state['reservations']),2)

    def test_old_elapsed_clock_and_overcap_history_restore_safely(self):
        from test_budget_settlement import prices, response, SOURCE
        body={'model':'fixture-model','max_output_tokens':100}
        with patch('v3.execution_budget.time.time',return_value=time.time()-7200):
            receipt=self.budget.reserve(body,prices())
        self.budget.settle(receipt,body,response(),source=SOURCE)
        state=json.loads(self.budget.path.read_text())
        state.update(max_usd='0.000001')
        self.budget.path.write_text(json.dumps(state))
        auth=deepcopy(self.a)
        auth['original_limits']['max_usd']='0.000001'
        with temporary_allowance(self.budget,auth):
            during=self.budget.status()
            self.assertIs(type(during['max_seconds']),int)
            self.assertGreater(during['max_seconds'],10000)
            self.budget.reserve({'model':'fixture','max_tokens':10},self.pricing)
        after=self.budget.status()
        self.assertEqual(after['max_usd'],'0.000001')
        self.assertEqual(after['max_seconds'],3600)
        self.assertEqual(after['reserved_calls'],2)

    def test_smoke_runs_once_reuses_cache_and_failed_start_prevents_retry(self):
        class Backend:
            last_receipt={'cache_hit':True}
        class Discovery:
            calls=0
            def search(self,*args):
                self.calls+=1
                return {'status':'completed','receipt':{'safe':'metadata'}}
        discovery=Discovery()
        search_smoke(self.root,'auth',discovery,Backend(),self.budget)
        self.assertEqual(discovery.calls,2)
        search_smoke(self.root,'auth',discovery,Backend(),self.budget)
        self.assertEqual(discovery.calls,2)
        other=self.root/'failed';other.mkdir()
        class Broken:
            def search(self,*args):raise RuntimeError('fixture search failure')
        with self.assertRaises(RuntimeError):search_smoke(other,'auth',Broken(),Backend(),self.budget)
        with self.assertRaises(PilotError):search_smoke(other,'auth',discovery,Backend(),self.budget)
        self.assertEqual(discovery.calls,2)

    def test_exports_raw_prediction_once_without_mutation_and_includes_failed(self):
        from types import SimpleNamespace
        raw={'events':[{'stage':'fixture'}],'status':'failed'}
        record={'prediction_sha256':'a'*64,'prediction':{'status':'failed','raw_output':raw}}
        pair={'pair':{'contract':{'case_id':'case'}},'predictions':{'without_history':record}}
        service=SimpleNamespace(runner=SimpleNamespace(pairs=SimpleNamespace(get=lambda _:pair)))
        state={'pair_ids':['pair']}
        runs=self.root/'runs';runs.mkdir()
        def save(value):
            value['run_id']='fixture-run';write(runs/'fixture-run.json',value);return value
        server=SimpleNamespace(RUNS=runs,save_run=unittest.mock.Mock(side_effect=save))
        manifest={'plan_id':'plan','selected_tasks':[{'case_id':'case'}]}
        original=deepcopy(raw)
        event={'stage':'web_search','response':{'budget_receipt':{'reservation':{'id':'fixture'}}}}
        export_predictions(service,state,server,self.root/'live',manifest,[event])
        export_predictions(service,state,server,self.root/'live',manifest)
        self.assertEqual(server.save_run.call_count,1)
        self.assertEqual(raw,original)
        saved=json.loads((runs/'fixture-run.json').read_text())
        self.assertEqual(saved['events'][-1],event)
        self.assertEqual(saved['label'],'Sol pilot practice')
        self.assertEqual(saved['condition'],'without_history')
        self.assertEqual(saved['pilot_export']['prediction_sha256'],'a'*64)
        # Losing only the completion marker recovers the existing export.
        (self.root/'live/exports'/('a'*64+'.json')).unlink()
        export_predictions(service,state,server,self.root/'live',manifest)
        self.assertEqual(server.save_run.call_count,1)

    def test_flat_billing_events_use_exact_receipts_only_for_new_search_rows(self):
        class Budget:
            def status(self):return {'reservations':[{'kind':'flat_tool'},{'model':'fixture'},{'kind':'flat_tool'}]}
            def receipt(self,index):return {'reservation_index':index,'binding':{'fixture':'exact'}}
        events=flat_billing_events(Budget(),1)
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['response']['budget_receipt']['reservation'],Budget().receipt(2))
        self.assertEqual(events[0]['stage'],'web_search')
        self.assertNotIn('usage',events[0]['response'])

    def test_actual_broad_child_gateway_receives_full_private_corpus_before_calls(self):
        from test_full_source_gateway import FullSourceGatewayTests
        from v3.broad_research import BroadResearch
        from v3.source_discovery import RawSourceDiscovery
        from v3.discovery_cache import DiscoveryCache
        fixture=FullSourceGatewayTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        gateway=fixture.gateway('General reference principles.')
        def no_call(*args,**kwargs):raise AssertionError('No network or model call in preflight')
        discovery=RawSourceDiscovery(gateway,no_call,'fixture')
        broken=BroadResearch(gateway,discovery,no_call,DiscoveryCache(self.root/'runtime/broken'))
        with self.assertRaisesRegex(ValueError,'private fingerprint corpus root'):
            broken._gateway('https://example.org/aviation-engineering-reference',None)
        with self.assertRaisesRegex(PilotError,'private corpus path'):
            preflight_broad_corpus(broken)
        good=BroadResearch(gateway,discovery,no_call,DiscoveryCache(self.root/'runtime/good'),corpus_root=fixture.corpus)
        child=preflight_broad_corpus(good)
        self.assertIsNotNone(child.full_fingerprints)
        self.assertEqual(child.index_sha256,gateway.index_sha256)
        self.assertEqual(fixture.calls,[])
        self.assertEqual(discovery.calls,0)

    def test_search_guard_checks_authority_before_delegate(self):
        trial=BoundedTrial(self.manifest,self.auth)
        guard=TrialSearchGuard(trial,self.budget)
        with patch.object(trial,'check',side_effect=PilotError('stopped')),patch.object(guard.delegate,'reserve') as reserve:
            with self.assertRaises(PilotError):guard.reserve({'max_usd':'.008'})
            reserve.assert_not_called()

if __name__=='__main__':unittest.main()
