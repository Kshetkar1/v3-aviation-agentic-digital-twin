"""Invented fixtures for durable five-stage receipts; no real data or API calls."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_study_learning as learning_fixture
from test_study_service import Source
from test_model_parameters import contract, context, snapshot, event, update_args
from v3.engine import ScriptedProviders
from v3.model_contracts import digest
from v3.study_learning import StudyLearningStore, StudyLearningError
from v3.study_service import StudyService
from v3.study_runner import StudyRunnerError
from v3.table_updates import update_parameter_snapshot


class LearningStageCheckpointTests(unittest.TestCase):
    setUp = learning_fixture.StudyLearningTests.setUp
    plan = learning_fixture.StudyLearningTests.plan
    call = learning_fixture.StudyLearningTests.call

    def test_only_whole_stage_boundaries_receive_immutable_receipts(self):
        plan = self.plan()
        first = self.store.run_next(plan['plan_id'], self.call)
        self.assertEqual(self.store.list_stage_checkpoints(plan['plan_id']), [])
        second = self.store.run_next(plan['plan_id'], self.call)
        receipt = self.store.list_stage_checkpoints(plan['plan_id'])[0]
        self.assertEqual(receipt['stage']['stage'], 1)
        self.assertEqual(receipt['stage']['cumulative_reports'], 2)
        self.assertEqual(receipt['knowledge_version_id'], second['knowledge']['version_id'])
        self.assertEqual(receipt['processed_report_ids'], second['knowledge']['processed_report_ids'])
        self.assertIsNone(receipt['parameter_version'])
        self.assertEqual(receipt['parameter_status'], 'not_available')
        saved = self.root/'learning'/plan['plan_id']/'stage_checkpoints'/(receipt['checkpoint_id']+'.json')
        original = saved.read_bytes()
        self.assertEqual(self.store.record_stage_checkpoint(plan['plan_id'], receipt['knowledge_version_id']), receipt)
        self.assertEqual(saved.read_bytes(), original)
        self.store.run_next(plan['plan_id'], self.call, max_reports=20)
        all_receipts = self.store.status(plan['plan_id'])['stage_checkpoints']
        self.assertEqual([r['stage']['stage'] for r in all_receipts], [1,2,3,4,5])
        self.assertEqual(saved.read_bytes(), original)
        self.assertNotEqual(first['knowledge']['version_id'], second['knowledge']['version_id'])

    def test_boundary_failure_stops_then_backfills_without_repeating_calls(self):
        plan = self.plan()
        import v3.study_learning as module
        write = module._write
        failed = []
        def break_once(path, value, **kwargs):
            if 'stage_checkpoints' in Path(path).parts and not failed:
                failed.append(True)
                raise OSError('fixture storage failure')
            return write(path, value, **kwargs)
        with patch.object(module, '_write', side_effect=break_once):
            with self.assertRaises(StudyLearningError):
                self.store.run_next(plan['plan_id'], self.call, max_reports=3)
        state = self.store.status(plan['plan_id'])['progress']
        boundary_version = state['latest_version_id']
        self.assertEqual(state['status'], 'failed')
        self.assertEqual(state['completed_reports'], 2)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.store.list_stage_checkpoints(plan['plan_id']), [])
        fresh = StudyLearningStore(self.studies, self.root/'learning', self.root/'cohorts')
        fresh.run_next(plan['plan_id'], self.call, max_reports=1, resume=True)
        receipt = fresh.list_stage_checkpoints(plan['plan_id'])[0]
        self.assertEqual(receipt['knowledge_version_id'], boundary_version)
        self.assertEqual(len(self.calls), 6)  # only the next report's two new calls

    def test_completed_legacy_progress_backfills_on_explicit_execution_not_read(self):
        plan = self.plan()
        result = self.store.run_next(plan['plan_id'], self.call, max_reports=20)
        folder = self.root/'learning'/plan['plan_id']/'stage_checkpoints'
        for path in folder.glob('*.json'): path.unlink()
        count = len(self.calls)
        self.assertEqual(self.store.status(plan['plan_id'])['stage_checkpoints'], [])
        self.store.run_next(plan['plan_id'], self.call)
        self.assertEqual(len(self.calls), count)
        self.assertEqual(len(self.store.list_stage_checkpoints(plan['plan_id'])), 5)
        self.assertEqual(result['knowledge']['version_id'], self.store.status(plan['plan_id'])['knowledge']['version_id'])

    def test_parameter_reference_is_validated_and_separate_from_notebook_only_receipt(self):
        plan = self.plan(report_ids=[self.plan()['reports'][0]['report_id']])
        result = self.store.run_next(plan['plan_id'], self.call)
        value = snapshot(source=context('initial-event'))
        receipt = self.store.record_stage_checkpoint(plan['plan_id'], result['knowledge']['version_id'],
                                                     parameter_snapshot=value, execution_plan_id='a'*64)
        self.assertEqual(receipt['parameter_version']['snapshot_sha256'], value['sha256'])
        self.assertEqual(receipt['parameter_status'], 'saved_version_referenced')
        self.assertEqual(len(self.store.list_stage_checkpoints(plan['plan_id'])), 2)
        with self.assertRaises(StudyLearningError):
            self.store.record_stage_checkpoint(plan['plan_id'], result['knowledge']['version_id'],
                parameter_snapshot=snapshot(source=context('different-initial')), execution_plan_id='a'*64)
        broken = deepcopy(value); broken['rows'][0]['probabilities']['present'] = .999
        with self.assertRaises(ValueError):
            self.store.record_stage_checkpoint(plan['plan_id'], result['knowledge']['version_id'],
                                               parameter_snapshot=broken, execution_plan_id='a'*64)
        with self.assertRaises(StudyLearningError):
            self.store.record_stage_checkpoint(plan['plan_id'], result['knowledge']['version_id'],
                                               parameter_snapshot=snapshot(), execution_plan_id='a'*64)

    def service_fixture(self, numerical=False):
        base = self.plan()
        plan = self.plan(report_ids=[base['reports'][0]['report_id']])
        source = Source(); source.manifest = {'package_id':self.study['package_id'],
                                            'manifest_sha256':self.study['dataset']['manifest_sha256']}
        service = StudyService(self.root/'execution',self.studies,self.store,source)
        settings = {'mode':'offline','task_scope':'full_study','shared_references':[],
                    'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64}
        table = None
        if numerical:
            c = contract(); c['question'] = self.study['question']; c['sha256']=digest({k:v for k,v in c.items() if k!='sha256'})
            table = snapshot(c=c,source=context('initial-event'))
            settings.update(model_contract=c,history_parameter_snapshot=table)
        prepared = service.prepare(self.study['study_id'],plan['plan_id'],settings)
        provider = ScriptedProviders(); provider.complete = self.call
        return service, prepared['plan']['sha256'], provider, table

    def test_service_records_no_table_explicitly(self):
        service, pid, provider, _ = self.service_fixture()
        result = service.run_step(pid, provider,budget=None,readiness=lambda *a:{'ready':True,'reasons':[]})
        receipt = result['state']['learning_receipts'][0]['receipt']['stage_checkpoint']
        self.assertEqual(receipt['execution_plan_id'],pid)
        self.assertIsNone(receipt['parameter_version'])
        self.assertEqual(receipt['parameter_status'],'not_available')

    def test_service_uses_post_update_table_and_recovers_publication_without_new_calls(self):
        service,pid,provider,initial=self.service_fixture(True)
        updated=[]
        def updater(report,knowledge,previous):
            item=event(previous,report['event_id'],report_id=report['report_id'])
            result=update_parameter_snapshot(previous,[item],**update_args(previous))
            updated.append(result)
            return result
        import v3.study_learning as module
        write=module._write; failed=[]
        def break_execution_receipt(path,value,**kwargs):
            if 'stage_checkpoints' in Path(path).parts and value.get('execution_plan_id') and not failed:
                failed.append(True); raise OSError('fixture stage publication failure')
            return write(path,value,**kwargs)
        kwargs={'budget':None,'readiness':lambda *a:{'ready':True,'reasons':[]},'table_updater':updater}
        with patch.object(module,'_write',side_effect=break_execution_receipt):
            with self.assertRaises(StudyRunnerError):
                service.run_step(pid,provider,**kwargs)
        state=service.runner.status(pid)
        self.assertEqual(state['status'],'failed')
        self.assertEqual(state['learning_index'],0)
        calls=len(self.calls)
        service.resume(pid)
        result=service.run_step(pid,provider,retry_unconfirmed=True,**kwargs)
        self.assertEqual(len(self.calls),calls)
        self.assertEqual(len(updated),1)
        self.assertEqual(result['state']['learning_index'],1)
        receipt=result['state']['learning_receipts'][0]['receipt']['stage_checkpoint']
        self.assertEqual(receipt['parameter_version']['snapshot_sha256'],updated[0]['sha256'])
        self.assertNotEqual(receipt['parameter_version']['snapshot_sha256'],initial['sha256'])
        self.assertEqual(receipt['parameter_version']['parent_version'],initial['sha256'])
        self.assertEqual(result['state']['history_table_sha256'],updated[0]['sha256'])

    def test_reader_rejects_resealed_parent_status_and_parameter_metadata_changes(self):
        plan=self.plan(report_ids=[self.plan()['reports'][0]['report_id']])
        result=self.store.run_next(plan['plan_id'],self.call)
        receipt=self.store.record_stage_checkpoint(plan['plan_id'],result['knowledge']['version_id'],
            parameter_snapshot=snapshot(source=context('initial-event')),execution_plan_id='a'*64)
        path=self.root/'learning'/plan['plan_id']/'stage_checkpoints'/(receipt['checkpoint_id']+'.json')
        mutations=[lambda x:x.update(study_id='wrong'),lambda x:x.update(notebook_parent_version_id='f'*64),
            lambda x:x.update(parameter_status='not_available'),lambda x:x.update(execution_plan_id=None),
            lambda x:x['parameter_version'].update(condition='without_history'),
            lambda x:x['parameter_version'].update(snapshot_sha256='invalid'),lambda x:x.update(extra=True),lambda x:x['stage'].update(stage=True)]
        for mutate in mutations:
            bad=deepcopy(receipt);mutate(bad);bad['record_sha256']=digest({k:v for k,v in bad.items() if k!='record_sha256'})
            path.write_text(json.dumps(bad))
            with self.assertRaises(StudyLearningError):self.store.list_stage_checkpoints(plan['plan_id'])
        path.write_text(json.dumps(receipt))
        self.assertEqual(len(self.store.list_stage_checkpoints(plan['plan_id'])),2)

    def test_new_equal_date_reports_keep_whole_events_together(self):
        source,inventory,excluded=self.store._inventory(self.study)
        rows=deepcopy(inventory[:4]);ids=[row['report_id'] for row in sorted(rows,key=lambda x:x['report_id'])]
        event_by_id=dict(zip(ids,['event-b','event-a','event-b','event-a']))
        for row in rows:row['source']['ev_id']=event_by_id[row['report_id']]
        def report(_source,row,_excluded,_loader):
            return {'report_id':row['report_id'],'source':row['source'],'event_date':'2000-01-01',
                'narratives':{},'field_sha256':row['field_sha256'],'recipients':row['recipients'],
                'complete_source_fields_preserved':True}
        with patch.object(self.store,'_inventory',return_value=(source,rows,excluded)),patch.object(self.store,'_report',side_effect=report):
            plan=self.plan()
        self.assertEqual([r['source']['ev_id'] for r in plan['reports']],['event-a','event-a','event-b','event-b'])
        self.assertEqual(plan['processing_order'],'event_date_then_event_id_then_report_id')

    def test_legacy_interleaved_boundary_is_rejected_without_reordering(self):
        plan=deepcopy(self.plan());original=deepcopy(plan)
        rows=[]
        for i,event_id in enumerate(['event-a','event-c','event-a','event-b','event-d','event-e','event-f','event-g']):
            rows.append({'report_id':f'report-{i:024x}','source':{'ev_id':event_id},'event_date':'2000-01-01'})
        plan['reports']=rows
        knowledge={'processed_report_ids':[r['report_id'] for r in rows[:3]],'version_id':'b'*64,'parent_version_id':None}
        with patch.object(self.store,'_plan',return_value=plan),patch.object(self.store,'_knowledge',return_value=knowledge):
            with self.assertRaisesRegex(StudyLearningError,'partial or different event group'):
                self.store.record_stage_checkpoint(plan['plan_id'],knowledge['version_id'])
        self.assertEqual(self.store._plan(original['plan_id']),original)
