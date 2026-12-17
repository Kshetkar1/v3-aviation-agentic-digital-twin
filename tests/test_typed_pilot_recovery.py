"""Offline exact-prefix recovery; no real reports, credentials or requests."""
from copy import deepcopy
import json
import uuid
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from tests import test_typed_pilot as pilot_fixture
from v3.evidence_eligibility import gate_encoding
from v3.model_contracts import digest
from v3.typed_pilot import _RecoveryReplay, TypedPilotError
from v3.engine import run, demo, ScriptedProviders, RunError
from v3.providers import ProviderError
from v3.execution_budget import ExecutionBudget
from v3.paired_evaluation import PairedEvaluationStore


MODELS={a:{'model_id':a+'-invented'} for a in ('astra','fable','jev')}


def request(actor,task):
    return {'model':MODELS[actor]['model_id'],'input':json.dumps(task),'store':False}


def fixtures(narrative='An invented observation.'):
    coord={'instructions':'Route','context':{'current_narrative':narrative},'output_schema':{}}
    specialist={'instructions':'Assess','context':{'current_narrative':narrative},'output_schema':{}}
    encode={'instructions':'Encode','context':{'current_narrative':narrative},'output_schema':{}}
    score={'candidates':[],'current_narrative':narrative}
    planning={'context':{'role':'general','narrative':narrative,'task':{}},'instructions':'Choose sources'}
    packet={'request':request('astra',planning),'response':{'model':MODELS['astra']['model_id'],'usage':{'input_tokens':1}},'data':{'sources':[]}}
    def event(identifier,actor,stage,task):
        return {'id':identifier,'actor':actor.capitalize(),'stage':stage,'status':'completed','input':request(actor,task),
                'output':{'result':{},'provider':{'model':MODELS[actor]['model_id'],'usage':{'input_tokens':1}}}}
    events=[event('event-1','fable','coordinate',coord),
            {'id':'event-2','actor':'Astra','stage':'source_research_plan','status':'completed',
             'input':{'role':'general','request_sha256':digest(packet['request'])},
             'output':{'provider':{**packet['response'],'response_sha256':digest(packet['response'])}}},
            {'id':'event-3','actor':'general','stage':'source_research','status':'completed','input':{'role':'general'},
             'output':{'references':[],'receipts':[]}},
            event('event-4','astra','specialist',specialist),
            {'id':'event-5','actor':'Jev','stage':'score','status':'completed','input':{'model':MODELS['jev']['model_id'],'state':score},
             'output':{'result':{'rankings':[]},'provider':{'model':MODELS['jev']['model_id'],'usage':{'input_tokens':1}}}},
            {'id':'event-6','actor':'Astra','stage':'encode','status':'failed','input':request('astra',encode),
             'output':{'error':'The provider returned HTTP 429. The run stopped without retry.'}}]
    return {'events':events},packet,(coord,specialist,score,encode)


class Live:
    def __init__(self):self.calls=[]
    def preflight(self):pass
    def complete(self,*args):
        self.calls.append(deepcopy(args))
        return {'request':request(args[0],args[2]),'response':{'usage':{'input_tokens':1}},'data':{}}


class PrefixReplayTests(TestCase):
    def test_actual_engine_rebuilds_same_prefix_and_only_calls_downstream(self):
        packets=[]
        class Provider:
            def __init__(self,fail=False):self.script=ScriptedProviders();self.fail=fail;self.calls=[]
            def preflight(self):pass
            def complete(self,actor,stage,task):
                self.calls.append((actor,stage))
                if self.fail and stage=='encode':
                    raise ProviderError('The provider returned HTTP 429. The run stopped without retry.',request=request(actor,task))
                packet=self.script.complete(actor,stage,task)
                packet['request']=request(actor,task)
                packet['response']['model']=MODELS[actor]['model_id']
                return packet
            def score(self,task):
                self.calls.append(('jev','score'));packet=self.script.score(task)
                packet['request']={'model':MODELS['jev']['model_id'],'state':deepcopy(task)}
                packet['response']['model']=MODELS['jev']['model_id'];return packet
        def research(role,context):
            task={'context':{'role':role,'narrative':context['current_narrative'],'task':context.get('task')}}
            packet={'request':request('astra',task),'response':{'model':MODELS['astra']['model_id'],'usage':{'input_tokens':1}},'data':{'sources':[]}}
            packets.append(packet)
            return {'references':[],'receipts':[],'planning_receipt':{'request':{'role':role,'request_sha256':digest(packet['request'])},
                    'response':{**packet['response'],'response_sha256':digest(packet['response'])}}}
        with self.assertRaises(RunError) as caught:
            run(demo()['narrative'],mode='live',condition='with_history',historical_reports=[demo()['historical_report']],providers=Provider(True),research=research)
        partial=caught.exception.partial;original=deepcopy(partial)
        live=Provider();replay=_RecoveryReplay(partial,packets,live,MODELS)
        rebuilt=run(demo()['narrative'],mode='live',condition='with_history',historical_reports=[demo()['historical_report']],providers=replay,research=replay.research)
        replay.annotate(rebuilt)
        self.assertEqual(rebuilt['status'],'completed')
        self.assertEqual(live.calls,[('astra','encode'),('astra','decode'),('fable','final_review')])
        self.assertEqual(partial,original)
        self.assertEqual(len(replay.replayed_ids),len(replay.queue)+2*len(replay.sources))
        chained=deepcopy(partial)
        for event in chained['events'][:-1]:event['replayed']=True
        again=Provider();chained_replay=_RecoveryReplay(chained,packets,again,MODELS)
        rebuilt_again=run(demo()['narrative'],mode='live',condition='with_history',historical_reports=[demo()['historical_report']],
                          providers=chained_replay,research=chained_replay.research)
        chained_replay.annotate(rebuilt_again)
        self.assertEqual(again.calls,[('astra','encode'),('astra','decode'),('fable','final_review')])
        self.assertEqual(rebuilt_again['recovery_replay']['verification_status'],'matched')
        self.assertEqual(rebuilt_again['recovery_replay']['original_run_sha256'],digest(chained))

    def test_replay_is_exact_and_only_boundary_calls_live(self):
        partial,packet,tasks=fixtures();before=deepcopy(partial);live=Live()
        replay=_RecoveryReplay(partial,[packet],live,MODELS)
        replay.complete('fable','coordinate',tasks[0])
        replay.research('general',{'current_narrative':'An invented observation.','task':{}})
        replay.complete('astra','specialist',tasks[1]);replay.score(tasks[2])
        self.assertEqual(live.calls,[])
        replay.complete('astra','encode',tasks[3])
        self.assertEqual(len(live.calls),1)
        rebuilt=deepcopy(partial);rebuilt['events'][-1]['status']='completed'
        replay.annotate(rebuilt)
        self.assertTrue(all(e['replayed'] for e in rebuilt['events'][:-1]))
        self.assertNotIn('replayed',rebuilt['events'][-1])
        self.assertEqual(partial,before)

    def test_changed_prompt_model_source_or_replayed_output_fails(self):
        partial,packet,tasks=fixtures()
        for mutation in ('prompt','model','source','output'):
            with self.subTest(mutation=mutation):
                live=Live();models=deepcopy(MODELS)
                if mutation=='model':models['fable']['model_id']='changed'
                replay=_RecoveryReplay(partial,[packet],live,models)
                with self.assertRaises(TypedPilotError):
                    if mutation=='source':replay.research('general',{'current_narrative':'different','task':{}})
                    elif mutation=='output':
                        replay.complete('fable','coordinate',tasks[0]);changed=deepcopy(partial)
                        changed['events'][0]['output']['result']={'invented':'different'};replay.annotate(changed)
                    else:replay.complete('fable','coordinate',{} if mutation=='prompt' else tasks[0])
                self.assertEqual(live.calls,[])

    def test_missing_private_receipt_rejected_before_live(self):
        partial,_,_=fixtures();live=Live()
        with self.assertRaises(TypedPilotError):_RecoveryReplay(partial,[],live,MODELS)
        self.assertEqual(live.calls,[])

    def test_rejected_output_and_wrong_resume_boundary_are_not_replayed(self):
        partial,packet,tasks=fixtures()
        partial['events'][0]['status']='rejected'
        with self.assertRaises(TypedPilotError):_RecoveryReplay(partial,[packet],Live(),MODELS)
        partial['events'][0]['status']='completed';replay=_RecoveryReplay(partial,[packet],Live(),MODELS)
        replay.complete('fable','coordinate',tasks[0]);replay.research('general',{'current_narrative':'An invented observation.','task':{}})
        replay.complete('astra','specialist',tasks[1]);replay.score(tasks[2])
        with self.assertRaises(TypedPilotError):replay.complete('astra','decode',tasks[3])

    def test_matching_model_cannot_hide_wrong_actor_or_validation_failure(self):
        partial,packet,tasks=fixtures();models=deepcopy(MODELS)
        models['astra']['model_id']=models['fable']['model_id']
        replay=_RecoveryReplay(partial,[packet],Live(),models)
        with self.assertRaises(TypedPilotError):replay.complete('astra','coordinate',tasks[0])
        partial['events'][-1]['output']['error']='An encoding validation failed.'
        with self.assertRaises(TypedPilotError):_RecoveryReplay(partial,[packet],Live(),MODELS)

    def test_rejected_replayed_validation_remains_saved_as_failure_without_new_cost(self):
        partial,packet,tasks=fixtures();replay=_RecoveryReplay(partial,[packet],Live(),MODELS)
        replay.complete('fable','coordinate',tasks[0])
        failed={'status':'failed','events':[deepcopy(partial['events'][0])]}
        failed['events'][0].update(status='rejected',validation_error='Invented stricter validator')
        replay.annotate(failed,failed=True)
        self.assertEqual(failed['status'],'failed')
        self.assertEqual(failed['events'][0]['status'],'rejected')
        self.assertTrue(failed['events'][0]['replayed'])
        self.assertEqual(failed['recovery_replay']['verification_status'],'failed')
        self.assertEqual(replay.live_calls,0)

    def test_existing_replay_markers_are_the_only_ignored_difference(self):
        partial,packet,tasks=fixtures()
        for event in partial['events'][:-1]:event['replayed']=True
        live=Live();replay=_RecoveryReplay(partial,[packet],live,MODELS)
        replay.complete('fable','coordinate',tasks[0]);replay.research('general',{'current_narrative':'An invented observation.','task':{}})
        replay.complete('astra','specialist',tasks[1]);replay.score(tasks[2])
        rebuilt=deepcopy(partial)
        for event in rebuilt['events']:event.pop('replayed',None)
        replay.annotate(rebuilt)
        self.assertEqual(rebuilt['recovery_replay']['verification_status'],'matched')
        self.assertEqual(rebuilt['recovery_replay']['original_run_sha256'],digest(partial))
        rebuilt['events'][0]['output']['result']={'changed':True}
        with self.assertRaises(TypedPilotError):replay.annotate(rebuilt)

    def test_recovery_cannot_retry_encode_or_change_downstream_order(self):
        partial,packet,tasks=fixtures();live=Live();replay=_RecoveryReplay(partial,[packet],live,MODELS)
        replay.complete('fable','coordinate',tasks[0]);replay.research('general',{'current_narrative':'An invented observation.','task':{}})
        replay.complete('astra','specialist',tasks[1]);replay.score(tasks[2]);replay.complete('astra','encode',tasks[3])
        with self.assertRaises(TypedPilotError):replay.complete('astra','encode',tasks[3])
        self.assertEqual(len(live.calls),1)


class RecoveryServiceTests(TestCase):
    def setUp(self):
        self.fixture=pilot_fixture.TypedPilotTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.service=self.fixture.service;self.fixture.models=deepcopy(MODELS)
        self.fixture.registered['config']['shared_model_sha256']=digest(MODELS)
        self.fixture.registered=pilot_fixture.save(self.fixture.registration_path,self.fixture.registered)
        original_factory=self.service.provider_factory
        def factory():
            provider=original_factory();provider.configuration={'models':deepcopy(MODELS)}
            return provider
        self.service.provider_factory=factory
        code=self.fixture.root/'v3/engine.py';code.parent.mkdir();code.write_text('# invented runtime identity\n')
        first=self.service.start(self.fixture.pilot_id,'initial');self.fixture.join()
        state_path=self.service.directory/'attempts'/self.fixture.pilot_id/(first['attempt_id']+'.json')
        self.old=json.loads(state_path.read_text());self.old['status']='unconfirmed';self.old['in_flight']={'arm':'with_history','method':'complete'}
        self.old['arms']['with_history']['status']='unconfirmed'
        self.old=pilot_fixture.save(state_path,self.old)
        self.original_bytes=state_path.read_bytes();self.old_path=state_path
        base=deepcopy(self.fixture.saved[0]);partial=deepcopy(self.fixture.saved[1])
        partial_events,self.packet,self.tasks=fixtures(self.fixture.engine_calls[0]['evidence_packet']['spans'][0]['text'])
        partial.update(partial_events);partial['status']='failed'
        for result in (base,partial):result['model_contract']=deepcopy(self.fixture.model)
        self.records={base['run_id']:base,partial['run_id']:partial};self.service.run_loader=lambda rid:deepcopy(self.records[rid])
        def saver(result):
            result=deepcopy(result);result['run_id']=str(uuid.uuid4())
            self.records[result['run_id']]=deepcopy(result);self.fixture.saved.append(deepcopy(result))
            return result
        self.service.saver=saver
        p=self.fixture.root/'runtime/research_access/receipts/private_plans/offline.json';p.parent.mkdir(parents=True);p.write_text(json.dumps(self.packet))

    def test_preparation_is_no_call_and_binds_original_runtime_and_runs(self):
        count=len(self.fixture.factory_calls)
        plan=self.service.prepare_recovery(self.fixture.pilot_id,self.old['attempt_id'])
        self.assertTrue(plan['unknown_request_ack_required']);self.assertEqual(plan['resume_stage'],'encode')
        self.assertEqual(plan['max_new_provider_calls'],5)
        self.assertEqual(len(self.fixture.factory_calls),count)
        self.assertEqual(self.old_path.read_bytes(),self.original_bytes)
        with self.assertRaises(TypedPilotError):self.service.recover(self.fixture.pilot_id,plan['sha256'])
        (self.fixture.root/'v3/engine.py').write_text('# changed\n')
        with self.assertRaisesRegex(TypedPilotError,'installed code changed'):
            self.service.recover(self.fixture.pilot_id,plan['sha256'],acknowledge_unknown=True)
        self.assertEqual(len(self.fixture.factory_calls),count)

    def test_saved_run_change_blocks_recovery(self):
        plan=self.service.prepare_recovery(self.fixture.pilot_id,self.old['attempt_id'])
        self.records[plan['partial_run_id']]['events'][0]['output']['result']={'changed':True}
        with self.assertRaisesRegex(TypedPilotError,'recovery run changed'):
            self.service.recover(self.fixture.pilot_id,plan['sha256'],acknowledge_unknown=True)

    def test_different_valid_plan_cannot_be_copied_under_requested_id(self):
        plan=self.service.prepare_recovery(self.fixture.pilot_id,self.old['attempt_id'])
        path=self.service.directory/'recovery_plans'/(plan['sha256']+'.json')
        swapped=deepcopy(plan);swapped['created_at']='different valid plan'
        pilot_fixture.save(path,swapped)
        with self.assertRaisesRegex(TypedPilotError,'requested ID'):
            self.service.get_recovery(self.fixture.pilot_id,plan['sha256'])
        with self.assertRaisesRegex(TypedPilotError,'requested ID'):
            self.service.recover(self.fixture.pilot_id,plan['sha256'],acknowledge_unknown=True)

    def test_budget_reset_or_limit_change_blocks_recovery(self):
        plan=self.service.prepare_recovery(self.fixture.pilot_id,self.old['attempt_id'])
        path=self.fixture.root/'runtime/execution_budget.json';budget=json.loads(path.read_text())
        budget['max_usd']='999';path.write_text(json.dumps(budget))
        with self.assertRaisesRegex(TypedPilotError,'budget limits'):
            self.service.recover(self.fixture.pilot_id,plan['sha256'],acknowledge_unknown=True)

    def test_original_reservation_cannot_disappear(self):
        path=self.fixture.root/'runtime/execution_budget.json';before=path.read_bytes()
        ExecutionBudget(path).reserve({'model':'gpt-6.2-astra','input':'Invented','max_output_tokens':10})
        plan=self.service.prepare_recovery(self.fixture.pilot_id,self.old['attempt_id'])
        path.write_bytes(before)
        with self.assertRaisesRegex(TypedPilotError,'original reservations changed'):
            self.service.recover(self.fixture.pilot_id,plan['sha256'],acknowledge_unknown=True)

    def test_source_reuse_requires_current_cached_permitted_text(self):
        data,_=self.service._inputs(self.fixture.pilot_id)
        partial={'events':[{'stage':'source_research','output':{
            'receipts':[{'source_id':'manual','status':'allowed','policy_sha256':digest(self.fixture.policy)}],
            'references':[{'id':'manual','url':'https://manual.example/reference','text':'Invented engineering text'}]}}]}
        with patch('v3.source_gateway.FrozenSourceGateway') as gateway:
            gateway.return_value.retrieve.return_value={'decision':'allowed','content':{
                'source_id':'manual','url':'https://manual.example/reference','text':'Changed'}}
            with self.assertRaisesRegex(TypedPilotError,'cached source'):
                self.service._check_recovery_sources(data,partial)
            self.assertIs(gateway.call_args.kwargs['allow_network'],False)

    def test_repeated_sources_rescreen_once_but_every_receipt_still_checked(self):
        data,_=self.service._inputs(self.fixture.pilot_id)
        references=[{'id':name,'url':'https://manual.example/'+name,'text':'Invented '+name} for name in ('first','second')]
        event={'stage':'source_research','output':{'references':references,'receipts':[
            {'source_id':ref['id'],'status':'allowed','policy_sha256':digest(self.fixture.policy)} for ref in references]}}
        partial={'events':[deepcopy(event) for _ in range(4)]}
        by_url={ref['url']:ref for ref in references}
        def allowed(url,*args):
            ref=by_url[url]
            return {'decision':'allowed','content':{'source_id':ref['id'],'url':url,'text':ref['text']}}
        with patch('v3.source_gateway.FrozenSourceGateway') as gateway:
            gateway.return_value.retrieve.side_effect=allowed
            self.service._check_recovery_sources(data,partial)
            self.assertEqual(gateway.return_value.retrieve.call_count,2)
            self.service._check_recovery_sources(data,partial)
            self.assertEqual(gateway.return_value.retrieve.call_count,4)  # No cache crosses invocations.
            partial['events'][-1]['output']['references'][0]['text']='Changed text'
            with self.assertRaisesRegex(TypedPilotError,'cached source'):
                self.service._check_recovery_sources(data,partial)
            partial['events'][-1]['output']['references'][0]['text']=references[0]['text']
            partial['events'][-1]['output']['receipts'][0]['status']='withheld'
            with self.assertRaisesRegex(TypedPilotError,'allowed receipt'):
                self.service._check_recovery_sources(data,partial)

    def test_new_pair_reuses_control_and_successful_history_prefix(self):
        plan=self.service.prepare_recovery(self.fixture.pilot_id,self.old['attempt_id']);old_calls=len(self.fixture.factory_calls)
        coord,specialist,score,encode=self.tasks
        def engine(text,**kwargs):
            p=kwargs['providers'];p.complete('fable','coordinate',coord)
            kwargs['research']('general',{'current_narrative':coord['context']['current_narrative'],'task':{}})
            p.complete('astra','specialist',specialist);p.score(score)
            fresh=p.complete('astra','encode',encode)
            result=deepcopy(self.records[plan['partial_run_id']]);result['events'][-1].update(status='completed',output={'result':{},'provider':fresh['response']})
            effective,receipt=gate_encoding({'evidence':{},'mapping':[]},kwargs['model_contract'],text,kwargs['evidence_packet'],**kwargs['evidence_binding'])
            result.update(status='completed',encoding={**effective,'eligibility':receipt},bayesian={'status':'computed'})
            return result
        self.service.engine_runner=engine
        new=self.service.recover(self.fixture.pilot_id,plan['sha256'],acknowledge_unknown=True);self.fixture.join()
        done=self.service.status(self.fixture.pilot_id,new['attempt_id'])
        self.assertEqual(done['status'],'completed',done)
        self.assertEqual(done['acceptance_status'],'passed')
        self.assertEqual(done['provider_calls_started'],1)
        self.assertNotEqual(done['pair_id'],self.old['pair_id'])
        self.assertEqual(self.old_path.read_bytes(),self.original_bytes)
        self.assertEqual(len(self.fixture.factory_calls),old_calls+1)
        self.assertTrue(all(e['replayed'] for e in self.fixture.saved[-2]['events']))
        self.assertTrue(all(e['replayed'] for e in self.fixture.saved[-1]['events'][:-1]))
        self.assertNotIn('replayed',self.fixture.saved[-1]['events'][-1])
        pair=PairedEvaluationStore(self.service.directory/'pairs').get(done['pair_id'])
        self.assertEqual(pair['predictions']['without_history']['prediction']['provenance']['fresh_context_id'],plan['baseline_context_id'])
        self.assertTrue(pair['predictions']['with_history']['prediction']['provenance']['fresh_context_id'].startswith('continued:'))
        self.assertTrue(self.fixture.saved[-2]['recovery_reuse']['context_reused'])

    def test_chained_recovery_preserves_ancestry_and_original_call_count(self):
        original_baseline_id=self.old['arms']['without_history']['run_id']
        baseline=self.records[original_baseline_id]
        baseline['events']=deepcopy(self.records[self.old['arms']['with_history']['run_id']]['events'][:-1])
        baseline['cost_summary']={'provider_calls':4,'known_subtotal_usd':'0'}
        first_plan=self.service.prepare_recovery(self.fixture.pilot_id,self.old['attempt_id'])
        coord,specialist,score,encode=self.tasks
        def fail_engine(text,**kwargs):
            p=kwargs['providers'];p.complete('fable','coordinate',coord)
            kwargs['research']('general',{'current_narrative':coord['context']['current_narrative'],'task':{}})
            p.complete('astra','specialist',specialist);p.score(score)
            result=deepcopy(self.records[first_plan['partial_run_id']])
            for event in result['events']:event.pop('replayed',None)
            try:p.complete('astra','encode',encode)
            except TimeoutError:raise RunError('The provider returned HTTP 429. The run stopped without retry.',partial=result)
            raise AssertionError('Expected the invented timeout')
        self.service.engine_runner=fail_engine;self.fixture.fail=True
        first=self.service.recover(self.fixture.pilot_id,first_plan['sha256'],acknowledge_unknown=True);self.fixture.join()
        first_done=self.service.status(self.fixture.pilot_id,first['attempt_id'])
        self.assertEqual(first_done['status'],'unconfirmed')
        original_child=self.service.directory/'attempts'/self.fixture.pilot_id/(first['attempt_id']+'.json')
        old_bytes=original_child.read_bytes()
        parent_path=self.service.directory/'recovery_plans'/(first_plan['sha256']+'.json')
        parent_bytes=parent_path.read_bytes()
        swapped=deepcopy(first_plan);swapped['created_at']='different sealed parent'
        pilot_fixture.save(parent_path,swapped)
        with self.assertRaisesRegex(TypedPilotError,'previous recovery provenance'):
            self.service.prepare_recovery(self.fixture.pilot_id,first['attempt_id'])
        parent_path.write_bytes(parent_bytes)
        (self.fixture.root/'v3/engine.py').write_text('# New installed runtime; prompts in this fixture unchanged.\n')
        second_plan=self.service.prepare_recovery(self.fixture.pilot_id,first['attempt_id'])
        self.assertEqual(second_plan['baseline_reused_provider_calls'],4)
        self.assertEqual(second_plan['history_prefix_reused_provider_calls'],4)
        self.assertEqual(second_plan['reused_provider_calls'],8)
        self.assertEqual(second_plan['parent_recovery_plan_sha256'],first_plan['sha256'])
        self.assertEqual(second_plan['recovery_chain'],[self.old['attempt_id'],first['attempt_id']])
        self.assertEqual(second_plan['baseline_context_id'],first_plan['baseline_context_id'])
        self.assertNotEqual(second_plan['runtime_sha256'],first_plan['runtime_sha256'])
        self.assertEqual(second_plan['runtime_sha256'],self.service._runtime_hash())
        self.assertEqual(self.records[second_plan['baseline_run_id']]['cost_summary']['provider_calls'],0)
        self.assertEqual(second_plan['partial_sha256'],digest(self.records[second_plan['partial_run_id']]))
        self.assertEqual(original_child.read_bytes(),old_bytes)
        pilot_fixture.save(parent_path,swapped)
        with self.assertRaisesRegex(TypedPilotError,'previous recovery chain'):
            self.service.recover(self.fixture.pilot_id,second_plan['sha256'],acknowledge_unknown=True)
        parent_path.write_bytes(parent_bytes)
        def finish_engine(text,**kwargs):
            p=kwargs['providers'];p.complete('fable','coordinate',coord)
            kwargs['research']('general',{'current_narrative':coord['context']['current_narrative'],'task':{}})
            p.complete('astra','specialist',specialist);p.score(score)
            fresh=p.complete('astra','encode',encode)
            result=deepcopy(self.records[second_plan['partial_run_id']])
            for event in result['events']:event.pop('replayed',None)
            result['events'][-1].update(status='completed',output={'result':{},'provider':fresh['response']})
            effective,receipt=gate_encoding({'evidence':{},'mapping':[]},kwargs['model_contract'],text,kwargs['evidence_packet'],**kwargs['evidence_binding'])
            result.update(status='completed',encoding={**effective,'eligibility':receipt},bayesian={'status':'computed'})
            return result
        self.fixture.fail=False;self.service.engine_runner=finish_engine
        second=self.service.recover(self.fixture.pilot_id,second_plan['sha256'],acknowledge_unknown=True);self.fixture.join()
        second_done=self.service.status(self.fixture.pilot_id,second['attempt_id'])
        self.assertEqual(second_done['status'],'completed',second_done)
        self.assertEqual(second_done['acceptance_status'],'passed')
        self.assertEqual(second_done['provider_calls_started'],1)
        self.assertEqual(second_done['reused_provider_calls'],8)
        self.assertEqual(original_child.read_bytes(),old_bytes)
        self.assertEqual(self.fixture.saved[-1]['recovery_replay']['verification_status'],'matched')
        self.assertEqual(self.fixture.saved[-1]['recovery_replay']['original_run_sha256'],second_plan['partial_sha256'])
