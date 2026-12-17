"""Source-bound forecast absence is accounting, not prediction or completion."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from tests.test_study_runner import plan
from tests import test_study_reports as fixtures
from v3.model_contracts import digest
from v3.study_runner import StudyRunner, unavailable_prognosis_descriptor
from v3.study_reports import study_evidence_bundle, render_study_report, StudyReportError, _input_disposition_summary


def seal(value,key):return {**value,key:digest(value)}

class ForecastUnavailableReportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.study=seal({'study_id':'fixture-study','package_id':'package','title':'Forecast inventory',
            'task_type':'prognosis','question':'Will a veer occur?',
            'forecast_horizon':{'kind':'event','description':'Before stopping'},
            'dataset':{'manifest_sha256':'a'*64,'cohort_sha256':'b'*64},'policies':{}},'config_sha256')
        self.ready={'study_id':self.study['study_id'],'final_test_ready':False,'gates':[]}
        self.source_plan=seal({'plan_id':'source-plan','study_id':self.study['study_id'],
            'study_config_sha256':self.study['config_sha256'],'report_count':10,'reports':[{'report_id':f'report-{i}'} for i in range(1,11)]},'plan_sha256')
        self.record=seal({'schema_version':2,'kind':'reviewed_prognosis_input_disposition','task_type':'prognosis',
            'study_id':self.study['study_id'],'study_config_sha256':self.study['config_sha256'],
            'question':self.study['question'],'forecast_horizon':self.study['forecast_horizon'],
            'source_material_sha256':'c'*64,'source_identity':{'ev_id':'event-one','aircraft_key':'1','source_archive':'fixture','source_sha256':'d'*64},
            'event_id':'event-one','task_id':'task-one','status':'input_unavailable','approved':True,
            'reason_code':'forecast_ordering_unresolved','reason':'<script>Order unclear</script>',
            'reviewer':'fixture','created_at':'2026-11-29T00:00:00+00:00','package_id':'package','package_manifest_sha256':'a'*64},'sha256')

    def execution(self,complete=True):
        r=self.record
        task={'task_id':r['task_id'],'case_id':r['task_id'],'event_id':r['event_id'],'target_id':None,
            'task':unavailable_prognosis_descriptor(r),'narrative':'','observations_sha256':digest(''),'reviewed':True,
            'input_disposition':{'schema_version':2,'status':'input_unavailable','record_sha256':r['sha256'],
                'reason_code':r['reason_code'],'reason':r['reason']}}
        value=plan();value.update(study_id=self.study['study_id'],tasks=[task],learning_reports=[])
        runner=StudyRunner(Path(self.temp.name)/'runner');prepared=runner.prepare(value)
        forbidden=lambda *a,**k:self.fail('No provider, learning, or reference call')
        state=runner.run_step(prepared['sha256'],learning_step=forbidden,predictor=forbidden,
            reference_loader=forbidden,readiness=forbidden) if complete else runner.status(prepared['sha256'])
        binding=seal({'plan_id':prepared['sha256'],'study_id':self.study['study_id'],
            'study_config_sha256':self.study['config_sha256'],'learning_plan_id':self.source_plan['plan_id'],
            'learning_plan_sha256':self.source_plan['plan_sha256'],'unavailable_accounting_only':True,
            'input_dispositions':{r['task_id']:r}},'sha256')
        return {'plan':prepared,'binding':binding,'state':state,'pairs':[],
            'source_learning':{'plan':self.source_plan,'progress':{'completed_reports':0,'latest_version_id':None},'knowledge':None}}

    def bundle(self,x):return study_evidence_bundle(self.study,[],[],self.ready,executions=[x])

    def test_exact_null_target_receipt_keeps_counts_and_actual_incomplete_learning(self):
        value=self.execution();before=deepcopy(value);group=self.bundle(value)['executions'][0]
        self.assertEqual(group['counts']['planned_tasks'],1)
        self.assertEqual(group['counts']['planned_forecast_input_unavailable_tasks'],1)
        self.assertEqual(group['counts']['forecast_targets_not_defined'],1)
        self.assertEqual(group['counts']['not_run_counts_by_reason']['forecast_ordering_unresolved'],1)
        self.assertEqual(group['counts']['saved_pairs'],0)
        receipt=group['input_availability']['receipts'][0]
        self.assertIsNone(receipt['target_id']);self.assertEqual(receipt['schema_version'],2)
        self.assertNotIn('forecast_event',receipt['unavailable_task'])
        self.assertEqual(group['unavailable_accounting']['source_learning_completed_reports'],0)
        self.assertFalse(group['unavailable_accounting']['source_learning_complete'])
        self.assertFalse(group['unavailable_accounting']['full_study_completed'])
        self.assertTrue(group['unavailable_accounting']['accounting_complete'])
        self.assertEqual(group['event_clusters']['missing_planned_tasks'],0)
        self.assertEqual(value,before)
        html=render_study_report(self.study,[],[],self.ready,executions=[value])
        self.assertIn('accounting only',html);self.assertIn('&lt;script&gt;Order unclear',html)
        self.assertNotIn('<script>',html);self.assertIn('incomplete',html)

    def test_pending_absence_not_labeled_done_and_missing_progress_remains_unknown(self):
        value=self.execution(False);value.pop('source_learning')
        group=self.bundle(value)['executions'][0]
        self.assertFalse(group['unavailable_accounting']['accounting_complete'])
        self.assertIsNone(group['unavailable_accounting']['source_learning_complete'])
        self.assertEqual(group['counts']['pending_input_unavailable_tasks'],1)

    def test_nonzero_actual_learning_checkpoint_is_checked_without_exporting_notes(self):
        value=self.execution()
        knowledge=seal({'plan_sha256':self.source_plan['plan_sha256'],'processed_report_ids':['report-1'],
                        'role_states':{'general':'PRIVATE_NOTE_SHOULD_NOT_EXPORT'}},'version_id')
        value['source_learning'].update(progress={'completed_reports':1,'latest_version_id':knowledge['version_id']},knowledge=knowledge)
        result=self.bundle(value)
        accounting=result['executions'][0]['unavailable_accounting']
        self.assertEqual(accounting['source_learning_completed_reports'],1)
        self.assertFalse(accounting['source_learning_complete'])
        self.assertNotIn('PRIVATE_NOTE_SHOULD_NOT_EXPORT',str(result))
        bad=deepcopy(value)
        k=bad['source_learning']['knowledge'];k['processed_report_ids']=['report-2'];k.pop('version_id');bad['source_learning']['knowledge']=seal(k,'version_id')
        bad['source_learning']['progress']['latest_version_id']=bad['source_learning']['knowledge']['version_id']
        with self.assertRaises(StudyReportError):self.bundle(bad)
        value['source_learning']['progress']['completed_reports']=2
        with self.assertRaises(StudyReportError):self.bundle(value)

    def test_resealed_receipt_descriptor_and_bound_source_changes_fail(self):
        original=self.execution()
        for mutation in ('receipt','bound_source','horizon','missing_binding','fake_completion','missing_source_field','wrong_package','wrong_manifest','extra_field'):
            value=deepcopy(original)
            if mutation=='receipt':value['state']['input_dispositions'][0]['unavailable_task']['source_identity']['aircraft_key']='other'
            elif mutation=='bound_source':
                r=value['binding']['input_dispositions']['task-one'];r['source_identity']['aircraft_key']='other';r.pop('sha256');value['binding']['input_dispositions']['task-one']=seal(r,'sha256')
            elif mutation=='horizon':value['plan']['plan']['tasks'][0]['task']['forecast_horizon']['description']='new horizon'
            elif mutation=='missing_binding':value['binding'].pop('input_dispositions')
            elif mutation=='missing_source_field':
                r=value['binding']['input_dispositions']['task-one'];r.pop('source_identity');r.pop('sha256');value['binding']['input_dispositions']['task-one']=seal(r,'sha256')
            elif mutation in ('wrong_package','wrong_manifest','extra_field'):
                r=value['binding']['input_dispositions']['task-one']
                key={'wrong_package':'package_id','wrong_manifest':'package_manifest_sha256','extra_field':'made_up'}[mutation]
                r[key]='other' if mutation!='wrong_manifest' else 'e'*64
                r.pop('sha256');value['binding']['input_dispositions']['task-one']=seal(r,'sha256')
            else:value['source_learning']['progress']['completed_reports']=10
            value['state'].pop('checkpoint_sha256');value['state']=seal(value['state'],'checkpoint_sha256')
            value['binding'].pop('sha256');value['binding']=seal(value['binding'],'sha256')
            with self.subTest(mutation=mutation),self.assertRaises(StudyReportError):self.bundle(value)

    def test_any_pair_for_no_target_slot_rejected_even_if_target_differs(self):
        x=self.execution();p=x['plan']['plan']
        with self.assertRaisesRegex(StudyReportError,'cannot have any prediction pair'):
            _input_disposition_summary(x['plan']['sha256'],p,x['state'],[
                {'contract':{'case_id':'task-one','target_id':'invented-target','task_sha256':'f'*64}}])
