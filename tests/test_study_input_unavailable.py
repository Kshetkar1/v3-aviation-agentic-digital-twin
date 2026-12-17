"""Explicit absent-input tasks never become empty model calls or scored answers."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.test_study_runner import plan, prediction
from v3.model_contracts import digest
from v3.study_runner import StudyRunner, StudyRunnerError


def unavailable(task, reason='No usable observation narrative.'):
    result=deepcopy(task)
    result.update(narrative='',observations_sha256=digest(''),input_disposition={
        'status':'input_unavailable','record_sha256':'f'*64,
        'reason_code':'no_usable_observations','reason':reason})
    return result


class UnavailableRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.runner=StudyRunner(Path(self.temp.name).resolve())
        self.forbidden=Mock(side_effect=AssertionError('An unavailable input must not invoke a callback'))

    def skip(self,identity,**kwargs):
        return self.runner.run_step(identity,learning_step=self.forbidden,predictor=self.forbidden,
            reference_loader=self.forbidden,readiness=self.forbidden,**kwargs)

    def test_all_unavailable_live_plan_has_zero_callbacks_budget_pairs_and_repeat_work(self):
        value=plan('live');value['learning_reports']=[]
        first=unavailable(value['tasks'][0]);second=deepcopy(first)
        second.update(task_id='task-2',case_id='case-2')
        value['tasks']=[first,second]
        identity=self.runner.prepare(value)['sha256']
        with patch.object(self.runner,'_budget',side_effect=AssertionError('No reservation')):
            one=self.skip(identity);two=self.skip(identity);again=self.skip(identity)
        self.assertEqual(one['task_index'],1);self.assertEqual(two['status'],'completed')
        self.assertEqual(two,again);self.assertEqual(len(two['input_dispositions']),2)
        self.assertEqual(self.runner.pairs.list_pairs(value['study_id']),[])
        self.assertEqual(two['budget_audit'],[]);self.assertEqual(two['failures'],[])
        self.forbidden.assert_not_called()

    def test_source_binding_unresolved_skips_with_exact_reason_and_resume_receipt(self):
        value=plan('live');value['learning_reports']=[]
        task=unavailable(value['tasks'][0],'Source aircraft does not match its row.')
        task['input_disposition']['reason_code']='source_binding_unresolved'
        value['tasks']=[task];identity=self.runner.prepare(value)['sha256']
        with patch.object(self.runner,'_budget',side_effect=AssertionError('No reservation')):
            state=self.skip(identity)
            self.assertEqual(self.skip(identity),state)
        self.assertEqual(state['input_dispositions'][0]['reason_code'],'source_binding_unresolved')
        self.assertEqual(state['input_dispositions'][0]['reason'],task['input_disposition']['reason'])
        self.assertEqual(state['pair_ids'],[]);self.assertEqual(state['budget_audit'],[])
        self.forbidden.assert_not_called()

    def test_mixed_plan_preserves_learning_and_only_predicts_usable_task(self):
        value=plan();usable=deepcopy(value['tasks'][0]);missing=unavailable(usable)
        missing.update(task_id='no-input',case_id='empty-case')
        value['tasks']=[missing,usable];calls=[]
        def learn(report,context):
            calls.append(('learn',report['report_id']))
            return {'knowledge_sha256':digest(report['report_id']),'table_sha256':None,
                    'receipt':{'report_id':report['report_id']}}
        def predict(task,arm,context):
            self.assertEqual(task['task_id'],usable['task_id']);calls.append(('predict',arm));return prediction()
        def reference(contract):
            calls.append(('reference',contract['case_id']))
            return {'task_type':'diagnosis','reviewed':True,'scorable':False,'accepted_targets':[],
                    'contradicted_targets':[],'answer_space_complete':False,'binary_labels':{},
                    'categorical_target':None,'horizon':None,'source_receipt':{},'text':'No reviewed label.'}
        identity=self.runner.prepare(value)['sha256']
        for _ in range(2):self.runner.run_step(identity,learning_step=learn,predictor=predict,
            reference_loader=reference,readiness=lambda *a:{'ready':True,'reasons':[]})
        self.skip(identity)
        for _ in range(3):state=self.runner.run_step(identity,learning_step=learn,predictor=predict,
            reference_loader=reference,readiness=lambda *a:{'ready':True,'reasons':[]})
        self.assertEqual(state['status'],'completed');self.assertEqual(state['learning_index'],2)
        self.assertEqual([x[0] for x in calls],['learn','learn','predict','predict','reference'])
        self.assertEqual(len(state['pair_ids']),1);self.assertEqual(len(state['input_dispositions']),1)

    def test_receipt_published_before_checkpoint_is_reconciled_without_repeat_or_ack(self):
        value=plan('live');value['learning_reports']=[];value['tasks']=[unavailable(value['tasks'][0])]
        identity=self.runner.prepare(value)['sha256']
        with patch.object(self.runner,'_persist',side_effect=OSError('fixture checkpoint interruption')):
            with self.assertRaises(OSError):self.skip(identity)
        self.assertEqual(len(list((self.runner.io.root/'study_input_dispositions').glob('*.json'))),1)
        self.assertEqual(self.runner.status(identity)['task_index'],0)
        self.runner.request_pause(identity);self.assertEqual(self.skip(identity)['status'],'paused')
        self.runner.resume(identity);saved=self.skip(identity)
        self.assertEqual(saved['status'],'completed');self.assertEqual(len(saved['input_dispositions']),1)
        self.assertEqual(self.skip(identity),saved);self.forbidden.assert_not_called()

    def test_empty_or_unreviewed_or_disguised_disposition_is_rejected(self):
        for mutation in ('absent','spaces','unreviewed','bad_hash','extra','missing_reason','wrong_code','malformed_code','nonempty'):
            with self.subTest(mutation=mutation):
                value=plan();task=unavailable(value['tasks'][0]);value['tasks']=[task]
                if mutation=='absent':task.pop('input_disposition')
                if mutation=='spaces':task['narrative']=' ';task['observations_sha256']=digest(' ')
                if mutation=='unreviewed':task['reviewed']=False
                if mutation=='bad_hash':task['input_disposition']['record_sha256']='bad'
                if mutation=='extra':task['input_disposition']['approved']=True
                if mutation=='missing_reason':task['input_disposition']['reason']=' '
                if mutation=='malformed_code':task['input_disposition']['reason_code']=[]
                if mutation=='wrong_code':task['input_disposition']['reason_code']='model_failed'
                if mutation=='nonempty':task['narrative']='Current facts';task['observations_sha256']=digest('Current facts')
                with self.assertRaises(StudyRunnerError):self.runner.prepare(value)

    def test_lost_or_changed_receipt_cannot_silently_advance_denominator(self):
        value=plan();value['learning_reports']=[];value['tasks']=[unavailable(value['tasks'][0])]
        identity=self.runner.prepare(value)['sha256'];state=self.skip(identity)
        changed=deepcopy(state);changed['input_dispositions']=[];self.runner._persist(changed)
        with self.assertRaisesRegex(StudyRunnerError,'no saved disposition'):self.runner.status(identity)
        self.runner._persist(state)
        receipt=state['input_dispositions'][0];altered=deepcopy(receipt);altered['reason']='changed'
        self.runner.io._write('study_input_dispositions',receipt['receipt_sha256'],altered)
        with self.assertRaisesRegex(StudyRunnerError,'receipt changed'):self.runner.status(identity)
