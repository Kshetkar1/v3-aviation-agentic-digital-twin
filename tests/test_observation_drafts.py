"""Invented narrative overlays; all drafting callbacks and budgets are offline."""
from copy import deepcopy
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import MagicMock, patch

from v3.model_contracts import digest
from v3.observation_drafts import (ObservationDraftStore, ObservationDraftError,
    _seal, _read, _write, _wire_request, validate_selection)
from v3.providers import ProviderError


class ObservationDraftTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.calls=[]
        self.identity={'actor':'astra','provider':'openai','model_id':'gpt-6.2-astra'}
        self.study=_seal({'study_id':'a'*32,'package_id':'b'*32,'task_type':'diagnosis',
            'question':'What explains the observed warning?','forecast_horizon':None,
            'dataset':{'manifest_sha256':'c'*64}})
        self.study['config_sha256']=self.study.pop('sha256')
        self.source=MagicMock();self.source.manifest={'package_id':'b'*32,'manifest_sha256':'c'*64}
        self.source.list_tasks.return_value=[{'task_id':t,'event_date':d,'review_status':'unreviewed'} for t,d in [('task-b','2001-01-01'),('task-a','2000-01-01')]]
        self.materials={}
        for task in ('task-a','task-b'):
            fields={'narr_accp':'✈️ A warning appeared. Later conclusions are separate.','narr_accf':'Reported inspection finding.'}
            self.materials[task]=_seal({'schema_version':1,'package_id':'b'*32,'package_manifest_sha256':'c'*64,
                'task_id':task,'fields':fields,'field_sha256':{k:digest(v) for k,v in fields.items()}})
        self.store=ObservationDraftStore(self.root/'drafts',self.source,material_loader=lambda _,task:deepcopy(self.materials[task]))

    def prepare(self,**kwargs):return self.store.prepare_batch(self.study,self.identity,**kwargs)
    def approval(self,plan):
        return _seal({'schema_version':1,'batch_sha256':plan['sha256'],'model_sha256':plan['model_sha256'],
            'max_calls':10,'budget_path':'runtime/execution_budget.json','approved':True,'reviewer':'Offline authorization',
            'scope':'observation_drafts_only'})
    def callback(self,actor,stage,task):
        self.calls.append(deepcopy(task))
        text=task['context']['source_fields']['narr_accp'];start=text.index('A warning');end=text.index(' Later')
        data={'status':'draft','source_field':'narr_accp','spans':[{'quote':text[start:end]}],
            'timing_basis':'Reported observation; final conclusions excluded.','reason':'Candidate for reviewer only.'}
        return {'request':_wire_request(task,self.identity),'data':data,
            'response':{'model':self.identity['model_id'],'usage':{'input_tokens':30,'output_tokens':20}}}
    def execute(self,batch,callback=None,**kwargs):
        return self.store.execute_batch(batch['plan']['sha256'],callback or self.callback,execute=True,
            approval=self.approval(batch['plan']),model_identity=self.identity,budget_check=lambda *_:True,**kwargs)

    def test_default_dryrun_deterministic_selection_and_no_approval(self):
        batch=self.prepare(eligible_task_ids=['task-b','task-a']);again=self.prepare(eligible_task_ids=['task-a','task-b'])
        self.assertEqual(batch['plan']['sha256'],again['plan']['sha256'])
        self.assertEqual([r['task_id'] for r in batch['plan']['items']],['task-a','task-b'])
        self.assertEqual(batch['model_calls_started'],0)
        self.store.execute_batch(batch['plan']['sha256'],self.callback)
        self.assertEqual(self.calls,[]);self.source.approve_task.assert_not_called()
        self.source._source.assert_not_called();self.source.evaluate_pair.assert_not_called()
        request=_read(self.store._directory(batch['plan']['sha256'])/'requests'/(batch['plan']['items'][0]['request_sha256']+'.json'))
        self.assertEqual(set(request['context']['source_fields']),{'narr_accp','narr_accf'})
        self.assertNotIn('narr_cause',json.dumps(request))
        self.assertIn('retrospective reported findings',request['context']['task']['cutoff_policy'])
        self.assertTrue(all(r['provider_request_bytes']>0 for r in batch['plan']['items']))

    def test_unicode_offsets_preview_and_raw_receipt_saved_before_validation(self):
        batch=self.prepare(max_tasks=1);folder=self.store._directory(batch['plan']['sha256'])
        original=validate_selection
        def validate(value,material,**kwargs):
            self.assertTrue(list((folder/'returned').glob('*.json')))
            self.assertTrue(list((folder/'authorizations').glob('*.json')))
            return original(value,material,**kwargs)
        with patch('v3.observation_drafts.validate_selection',side_effect=validate):result=self.execute(batch)
        self.assertEqual(result['state']['status'],'completed');self.assertEqual(len(self.calls),1)
        record=_read(folder/'results'/(next(iter(result['state']['results'].values()))+'.json'))
        self.assertEqual(record['selection']['observation_preview'],'A warning appeared.')
        self.assertEqual(record['selection']['spans'][0]['start'],self.materials['task-a']['fields']['narr_accp'].index('A warning'))
        self.assertIn('quote',json.loads(record['raw_packet_json'])['data']['spans'][0])
        self.assertEqual(set(record['selection']['spans'][0]),{'start','end'})
        self.assertEqual(record['approval_status'],'draft_not_approved')
        self.assertIn('input_tokens',record['raw_packet_json'])
        self.execute(batch);self.assertEqual(len(self.calls),1)

    def test_invalid_offsets_or_unbound_request_keep_raw_response_and_stop(self):
        for kind in ('offset','request','answer'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory(dir=self.root) as temp:
                store=ObservationDraftStore(Path(temp),self.source,material_loader=self.store.loader)
                batch=store.prepare_batch(self.study,self.identity,max_tasks=1)
                def bad(*args):
                    packet=self.callback(*args)
                    if kind=='offset':packet['data']['spans'][0]['end']=999999
                    if kind=='request':packet['request']['model']='different'
                    if kind=='answer':packet['data']['expected_states']={'cause':'known'}
                    return packet
                result=store.execute_batch(batch['plan']['sha256'],bad,execute=True,approval=self.approval(batch['plan']),model_identity=self.identity,budget_check=lambda *_:True)
                self.assertEqual(result['state']['status'],'failed')
                record=_read(store._directory(batch['plan']['sha256'])/'results'/(next(iter(result['state']['results'].values()))+'.json'))
                self.assertEqual(record['status'],'invalid_response');self.assertTrue(record['raw_packet_json'])

    def test_unknown_call_never_retries_and_retains_pending_identity(self):
        batch=self.prepare(max_tasks=1);calls=[]
        def fail(*args):calls.append(True);raise ProviderError('Sensitive upstream diagnostic')
        result=self.execute(batch,fail)
        self.assertEqual(result['state']['status'],'unconfirmed');self.assertTrue(result['state']['in_flight'])
        with self.assertRaises(ObservationDraftError):self.execute(batch,fail,resume=True)
        self.assertEqual(len(calls),1)

    def test_confirmed_return_can_be_reconciled_then_remaining_tasks_resumed(self):
        batch=self.prepare()
        with patch.object(self.store,'_save_outcome',side_effect=RuntimeError('Simulated interruption after durable return')):
            with self.assertRaises(RuntimeError):self.execute(batch)
        self.assertEqual(len(self.calls),1)
        fixed=self.store.reconcile_returned(batch['plan']['sha256'])
        self.assertEqual(fixed['state']['status'],'paused')
        result=self.execute(batch,resume=True)
        self.assertEqual(result['state']['status'],'completed');self.assertEqual(len(self.calls),2)
        self.assertEqual(result['model_calls_started'],2)

    def test_source_hash_change_and_lock_symlink_stop_before_call(self):
        batch=self.prepare(max_tasks=1);material=self.materials['task-a'];material['fields']['narr_accp']='Changed'
        material['field_sha256']['narr_accp']=digest('Changed');material.pop('sha256');self.materials['task-a']=_seal(material)
        result=self.execute(batch);self.assertEqual(result['state']['status'],'failed');self.assertEqual(self.calls,[])
        self.store=ObservationDraftStore(self.root/'other',self.source,material_loader=self.store.loader)
        batch=self.prepare(max_tasks=1);target=self.root/'untouched';target.write_text('original')
        (self.store._directory(batch['plan']['sha256'])/'execution.lock').symlink_to(target)
        with self.assertRaises(ObservationDraftError):self.execute(batch)
        self.assertEqual(target.read_text(),'original');self.assertEqual(self.calls,[])

    def test_oversize_is_preserved_as_blocked_and_not_counted_as_model_call(self):
        m=self.materials['task-a'];m['fields']['narr_accp']='x'*400000;m['field_sha256']['narr_accp']=digest(m['fields']['narr_accp']);m.pop('sha256');self.materials['task-a']=_seal(m)
        batch=self.prepare(max_tasks=1)
        self.assertEqual(batch['plan']['items'][0]['status'],'blocked_input_capacity')
        result=self.execute(batch)
        self.assertEqual(result['model_calls_started'],0);self.assertEqual(self.calls,[])
        self.assertEqual(len(result['state']['results']),1)

    def test_ambiguous_draft_and_prognosis_remain_unapproved(self):
        value={'status':'ambiguous','source_field':None,'spans':[],'timing_basis':'Timing is unknown.','reason':'Cannot choose a defensible cutoff.'}
        self.assertIsNone(validate_selection(value,self.materials['task-a'])['observation_preview'])
        study=deepcopy(self.study);study['task_type']='prognosis';study['forecast_horizon']={'kind':'event','description':'next landing'}
        study.pop('config_sha256');study['config_sha256']=digest(study)
        batch=self.store.prepare_batch(study,self.identity,max_tasks=1)
        self.assertIn('before the forecast target',batch['plan']['task']['cutoff_policy'])

    def test_v2_requires_unique_exact_ordered_nonoverlapping_quotes(self):
        def selection(quotes):return {'status':'draft','source_field':'narr_accp','spans':[{'quote':q} for q in quotes],
            'timing_basis':'Unreviewed timing rationale.','reason':'Draft only.'}
        material={'fields':{'narr_accp':'first phrase; repeated repeated; abc def ghi; last phrase; café'}}
        for quotes in (['repeated'],['FIRST phrase'],['first  phrase'],['last phrase','first phrase'],['abc def','def ghi'],['not in source'],['cafe\u0301']):
            with self.subTest(quotes=quotes),self.assertRaises(ObservationDraftError):validate_selection(selection(quotes),material)
        accepted=validate_selection(selection(['first phrase','last phrase']),material)
        self.assertEqual(accepted['observation_preview'],'first phrase\n\nlast phrase')

    def test_v1_frozen_offset_selection_remains_compatible(self):
        text=self.materials['task-a']['fields']['narr_accp'];start=text.index('A warning');end=text.index(' Later')
        value={'status':'draft','source_field':'narr_accp','spans':[{'start':start,'end':end}],
            'timing_basis':'Historical draft timing.','reason':'Existing v1 draft.'}
        legacy=validate_selection(value,self.materials['task-a'],prompt_version='observation_selection_draft_v1')
        self.assertEqual(legacy['spans'],value['spans']);self.assertEqual(legacy['observation_preview'],'A warning appeared.')
        with self.assertRaises(ObservationDraftError):validate_selection(value,self.materials['task-a'])

    def test_frozen_v1_returned_packet_reconciles_without_new_request(self):
        current=self.prepare(max_tasks=1);plan=deepcopy(current['plan']);plan.pop('sha256')
        plan['prompt_version']='observation_selection_draft_v1'
        old_task={'instructions':'Select exact numeric offsets. Existing v1 request.',
            'context':{'source_fields':deepcopy(self.materials['task-a']['fields'])},
            'output_schema':{'spans':[{'start':'offset','end':'offset'}]}}
        request_id=digest(old_task);plan['items'][0]['request_sha256']=request_id;plan=_seal(plan)
        folder=self.store._directory(plan['sha256']);_write(folder/'plan.json',plan,immutable=True)
        _write(folder/'requests'/(request_id+'.json'),old_task,immutable=True)
        _write(folder/'state.json',_seal({'batch_sha256':plan['sha256'],'status':'prepared','next_index':0,'provider_calls_started':0,'in_flight':None,'results':{}}))
        batch=self.store.get_batch(plan['sha256']);calls=[]
        def legacy(actor,stage,task):
            calls.append(task);text=task['context']['source_fields']['narr_accp'];start=text.index('A warning');end=text.index(' Later')
            return {'request':_wire_request(task,self.identity),'response':{'model':self.identity['model_id'],'usage':{}},
                'data':{'status':'draft','source_field':'narr_accp','spans':[{'start':start,'end':end}],
                        'timing_basis':'Existing v1 timing.','reason':'Draft only.'}}
        with patch.object(self.store,'_save_outcome',side_effect=RuntimeError('Interrupted after return')):
            with self.assertRaises(RuntimeError):self.execute(batch,legacy)
        reconciled=self.store.reconcile_returned(plan['sha256'])
        self.assertEqual(reconciled['state']['status'],'completed');self.assertEqual(len(calls),1)
        self.assertEqual(calls[0],old_task)

    def test_bounds_source_integrity_and_batch_specific_authorization(self):
        with self.assertRaises(ObservationDraftError):self.prepare(max_tasks=11)
        batch=self.prepare(max_tasks=1);approval=self.approval(batch['plan'])
        approval['batch_sha256']='f'*64;approval.pop('sha256');approval=_seal(approval)
        with self.assertRaises(ObservationDraftError):self.store.execute_batch(batch['plan']['sha256'],self.callback,
            execute=True,approval=approval,model_identity=self.identity,budget_check=lambda *_:True)
        self.assertEqual(self.calls,[])
        self.materials['task-a']['fields']['narr_accf']='Tampered without updating field hash'
        with self.assertRaises(ObservationDraftError):self.prepare(max_tasks=1)

    def test_cli_default_is_primary_cohort_dryrun_without_provider(self):
        script=Path(__file__).resolve().parents[1]/'scripts/draft_observation_reviews.py'
        spec=importlib.util.spec_from_file_location('offline_draft_cli',script)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        selection={'package_id':self.study['package_id'],'analysis_group':'primary',
            'cohort_disposition_id':'d'*64,'task_ids':['task-a']}
        selection['selection_sha256']=digest(selection)
        studies=MagicMock();studies.get.return_value=self.study
        cohorts=MagicMock();cohorts.list.return_value=[{'sha256':'d'*64}];cohorts.selection.return_value=selection
        def store(root,source):return ObservationDraftStore(root,source,material_loader=self.store.loader)
        output=io.StringIO()
        with patch.object(module,'ROOT',self.root),patch.object(module,'StudyStore',return_value=studies),\
                patch.object(module,'RealResearchStore',return_value=self.source),patch.object(module,'StudyCohortStore',return_value=cohorts),\
                patch.object(module,'model_configuration',return_value={'models':{'astra':self.identity}}),\
                patch.object(module,'ObservationDraftStore',side_effect=store),\
                patch.object(module,'LiveProviders',side_effect=AssertionError('No provider construction in dryrun')),redirect_stdout(output):
            self.assertEqual(module.main(['--study-id',self.study['study_id']]),0)
        summary=json.loads(output.getvalue())
        self.assertEqual(summary['task_count'],1);self.assertEqual(summary['model_calls_started'],0)
        self.assertEqual(summary['approval_status'],'draft_not_approved')
        cohorts.selection.assert_called_once_with('d'*64,self.study,'primary')
