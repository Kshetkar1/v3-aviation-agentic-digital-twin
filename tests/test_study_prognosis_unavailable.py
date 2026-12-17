"""Unavailable forecasts retain inventory without manufactured model inputs."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from tests.test_study_runner import plan
from tests.test_study_prognosis import ForecastStudies, ForecastReviews
from tests.test_study_service import Source, Learning
from v3.study_runner import StudyRunner, unavailable_prognosis_descriptor
from v3.study_service import StudyService
from v3.engine import ScriptedProviders
from v3.model_contracts import digest


def record():
    study=ForecastStudies().get('study')
    return {'schema_version':2,'kind':'reviewed_prognosis_input_disposition','task_type':'prognosis',
        'study_config_sha256':study['config_sha256'],'question':study['question'],
        'forecast_horizon':study['forecast_horizon'],'source_material_sha256':'a'*64,
        'source_identity':{'ev_id':'missing-event','aircraft_key':'2','source_archive':'fixture','source_sha256':'b'*64},
        'event_id':'missing-event','task_id':'task-missing','status':'input_unavailable',
        'reason_code':'forecast_ordering_unresolved','reason':'PRIVATE_ORDERING_REASON','reviewer':'PRIVATE_REVIEWER',
        'approved':True,'sha256':'9'*64}


def missing_task():
    r=record()
    return {'task_id':r['task_id'],'case_id':r['task_id'],'event_id':r['event_id'],'target_id':None,
        'task':unavailable_prognosis_descriptor(r),'narrative':'','observations_sha256':digest(''),'reviewed':True,
        'input_disposition':{'schema_version':2,'status':'input_unavailable','record_sha256':r['sha256'],
                             'reason_code':r['reason_code'],'reason':r['reason']}}


class ForecastUnavailableRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.runner=StudyRunner(Path(self.temp.name));self.forbidden=Mock(side_effect=AssertionError('No model/reference operation'))

    def test_offline_bookkeeping_has_no_task_contract_provider_pair_or_repeat(self):
        value=plan();value['learning_reports']=[];value['tasks']=[missing_task()]
        with patch('v3.study_runner.task_contract',side_effect=AssertionError('No manufactured forecast task')):
            saved=self.runner.prepare(value)
        kwargs=dict(learning_step=self.forbidden,predictor=self.forbidden,reference_loader=self.forbidden,readiness=self.forbidden)
        state=self.runner.run_step(saved['sha256'],**kwargs)
        self.assertEqual(state,self.runner.run_step(saved['sha256'],**kwargs))
        self.assertEqual(state['status'],'completed');self.assertEqual(state['pair_ids'],[])
        receipt=state['input_dispositions'][0]
        self.assertEqual(receipt['schema_version'],2);self.assertIsNone(receipt['target_id'])
        self.assertNotIn('forecast_event',receipt['unavailable_task']);self.assertNotIn('observation_cutoff',receipt['unavailable_task'])
        self.assertEqual(state['budget_audit'],[]);self.forbidden.assert_not_called()

    def test_live_requires_runnable_forecast_and_fake_targets_are_rejected(self):
        value=plan('live');value['learning_reports']=[];value['tasks']=[missing_task()]
        with self.assertRaisesRegex(ValueError,'at least one runnable'):self.runner.prepare(value)
        value['mode']='offline'
        for field in ('target_id','task'):
            bad=deepcopy(value)
            if field=='target_id':bad['tasks'][0][field]='invented-event'
            else:bad['tasks'][0][field]['observation_cutoff']='fabricated cutoff'
            with self.assertRaises(ValueError):self.runner.prepare(bad)

    def test_descriptor_source_identity_and_version_are_strict(self):
        for mutation in ('float_version','wrong_event','empty_horizon','extra_cutoff','learning_work'):
            value=plan();value['learning_reports']=[];value['tasks']=[missing_task()]
            if mutation=='float_version':value['tasks'][0]['input_disposition']['schema_version']=2.0
            elif mutation=='wrong_event':value['tasks'][0]['task']['source_identity']['ev_id']='different'
            elif mutation=='empty_horizon':value['tasks'][0]['task']['forecast_horizon']['description']=''
            elif mutation=='extra_cutoff':value['tasks'][0]['task']['observation_cutoff']='invented'
            else:value['learning_reports']=plan()['learning_reports']
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):self.runner.prepare(value)

    def test_lost_checkpoint_reuses_exact_receipt_and_tampered_receipt_fails(self):
        value=plan();value['learning_reports']=[];value['tasks']=[missing_task()]
        identity=self.runner.prepare(value)['sha256'];kwargs=dict(learning_step=self.forbidden,predictor=self.forbidden,reference_loader=self.forbidden,readiness=self.forbidden)
        with patch.object(self.runner,'_persist',side_effect=OSError('Interrupted checkpoint')):
            with self.assertRaises(OSError):self.runner.run_step(identity,**kwargs)
        state=self.runner.run_step(identity,**kwargs);self.assertEqual(len(state['input_dispositions']),1)
        receipt=deepcopy(state['input_dispositions'][0]);receipt['unavailable_task']['question']='changed'
        self.runner.io._write('study_input_dispositions',receipt['receipt_sha256'],receipt)
        with self.assertRaises(ValueError):self.runner.status(identity)


class MixedSource(Source):
    only_unavailable=False
    def list_tasks(self):
        other=[{'task_id':'task-missing','review_status':'approved','event_date':'2001-01-01'}]
        return other if self.only_unavailable else super().list_tasks()+other

class Dispositions:
    def __init__(self):self.record=record();self.stale=False
    def get(self,study,identity):
        if self.stale or identity!=self.record['sha256']:raise ValueError('Stale source')
        return deepcopy(self.record)

class ForecastUnavailableServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.source=MixedSource();self.learning=Learning();self.reviews=ForecastReviews();self.dispositions=Dispositions();self.requests=[]
        def engine(narrative,**kwargs):
            self.requests.append((narrative,deepcopy(kwargs['task'])))
            return {'status':'completed','after':{'text':'An invented qualitative forecast.'}}
        self.service=StudyService(Path(self.temp.name),ForecastStudies(),self.learning,self.source,
            input_dispositions=self.dispositions,prognosis_reviews=self.reviews,engine_runner=engine)
        self.settings={'mode':'offline','task_scope':'full_study','shared_references':[],
            'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64,
            'prognosis_review_ids':{'task-example':self.reviews.identity},'input_disposition_ids':{'task-missing':'9'*64}}
        p=patch('v3.prognosis_review.review_source',return_value={'fixture':True});p.start();self.addCleanup(p.stop)

    def prepare(self):return self.service.prepare('study','learn-id',self.settings)
    def step(self,identity):return self.service.run_step(identity,ScriptedProviders(),budget=None,readiness=lambda *a:{'ready':True,'reasons':[]})

    def test_mixed_full_study_keeps_missing_slot_out_of_both_predictors(self):
        result=self.prepare();identity=result['plan']['sha256'];tasks=result['plan']['plan']['tasks']
        self.assertEqual(len(tasks),2);self.assertIsNone(tasks[1]['target_id'])
        self.assertEqual(tasks[1]['task']['kind'],'unavailable_prognosis_task')
        self.assertEqual(result['binding']['blocked_tasks'],[])
        for _ in range(5):state=self.step(identity)
        self.assertEqual(state['state']['status'],'completed');self.assertEqual(len(state['state']['pair_ids']),1)
        self.assertEqual(len(state['state']['input_dispositions']),1);self.assertEqual(len(self.requests),2)
        self.assertEqual(self.reviews.reference_reads,1)
        self.assertNotIn('PRIVATE_ORDERING_REASON',str(self.requests));self.assertNotIn('PRIVATE_REVIEWER',str(self.requests))

    def test_all_unavailable_offline_local_and_live_rejected(self):
        self.source.only_unavailable=True;self.settings['prognosis_review_ids']={}
        result=self.prepare();identity=result['plan']['sha256']
        self.assertEqual(result['plan']['plan']['learning_reports'],[])
        self.assertFalse(result['status']['unavailable_accounting']['source_learning_complete'])
        self.assertEqual(result['status']['learning']['progress']['completed_reports'],0)
        self.assertTrue(self.service.local_step_available(identity))
        state=self.service.run_local_step(identity)
        self.assertEqual(state['state']['status'],'completed');self.assertEqual(self.requests,[])
        self.assertEqual(self.reviews.reference_reads,0);self.assertEqual(self.source.reference_reads,0)
        self.assertEqual(self.learning.calls,0)
        self.assertFalse(state['unavailable_accounting']['source_learning_complete'])
        self.settings['mode']='live'
        with self.assertRaisesRegex(ValueError,'Live studies need runnable'):self.prepare()

    def test_wrong_schema_changed_source_and_overlapping_reviews_block(self):
        for mutation in ('schema','horizon','question'):
            original=deepcopy(self.dispositions.record)
            if mutation=='schema':self.dispositions.record['schema_version']=1
            elif mutation=='horizon':self.dispositions.record['forecast_horizon']['description']='Other endpoint'
            else:self.dispositions.record['question']='Other question'
            with self.assertRaises(ValueError):self.prepare()
            self.dispositions.record=original
        result=self.prepare();self.dispositions.stale=True
        with self.assertRaises(ValueError):self.step(result['plan']['sha256'])
        self.assertEqual(self.requests,[])
        self.dispositions.stale=False;self.settings['input_disposition_ids']['task-example']='9'*64
        with self.assertRaisesRegex(ValueError,'cannot both select'):self.prepare()
