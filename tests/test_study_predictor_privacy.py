"""Private review notes never become provider evidence; invented inputs only."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from v3.engine import ScriptedProviders, demo
from v3.model_contracts import digest
from v3.study_service import (StudyService, StudyServiceError,
                              DIAGNOSIS_OBSERVATION_CUTOFF, PREDICTOR_PROJECTION_VERSION)
from test_study_service import Studies, Source, Learning


PRIVATE_MARKERS = ('EXCLUDED_CAUSE_SENTINEL', 'PRIVATE_REVIEWER_SENTINEL', 'CURATOR_COMMENT_SENTINEL')


class PrivateSource(Source):
    def latest_review(self, identity):
        value=super().latest_review(identity)
        value['review'].update(timing_basis=PRIVATE_MARKERS[0], reviewer=PRIVATE_MARKERS[1],
                               commentary=PRIVATE_MARKERS[2])
        return value


class SpyProvider(ScriptedProviders):
    def __init__(self):self.requests=[]
    def complete(self,actor,stage,task):
        self.requests.append({'actor':actor,'stage':stage,'task':deepcopy(task)})
        return super().complete(actor,stage,task)
    def score(self,task):
        self.requests.append({'actor':'jev','stage':'score','task':deepcopy(task)})
        return super().score(task)


class StudyPredictorPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.source=PrivateSource();self.learning=Learning()
        self.service=StudyService(self.root,Studies(),self.learning,self.source)
        self.settings={'mode':'offline','task_scope':'full_study','shared_references':[],
                       'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64}

    def test_private_review_notes_absent_from_catalog_plan_and_every_actor_request(self):
        original=self.source.latest_review('task-example')
        catalog=self.service.catalog('study')
        prepared=self.service.prepare('study','learn-id',self.settings)
        self.assertEqual(prepared['binding']['predictor_projection_version'],PREDICTOR_PROJECTION_VERSION)
        task=prepared['plan']['plan']['tasks'][0]
        self.assertEqual(task['task']['observation_cutoff'],DIAGNOSIS_OBSERVATION_CUTOFF)
        self.assertEqual(task['narrative'],demo()['narrative'])
        self.assertEqual(task['observations_sha256'],digest(demo()['narrative']))
        spy=SpyProvider()
        for _ in range(3):
            result=self.service.run_step(prepared['plan']['sha256'],spy,budget=None,
                                         readiness=lambda *args:{'ready':True,'reasons':[]})
        self.assertEqual(len(result['raw_runs']),2)
        self.assertEqual(self.source.reference_reads,0)
        self.assertTrue(any(r['actor']=='jev' for r in spy.requests))
        self.assertTrue(any(demo()['narrative'] in json.dumps(r) for r in spy.requests))
        for value in (catalog,prepared,spy.requests):
            for marker in PRIVATE_MARKERS:self.assertNotIn(marker,json.dumps(value))
        self.assertEqual(self.source.latest_review('task-example'),original,'Private audit source must stay intact')

    def test_legacy_binding_is_viewable_but_cannot_resume(self):
        prepared=self.service.prepare('study','learn-id',self.settings)
        identity=prepared['plan']['sha256'];binding=deepcopy(prepared['binding'])
        binding.pop('predictor_projection_version');binding.pop('predictor_tasks_sha256')
        binding['sha256']=digest({k:v for k,v in binding.items() if k!='sha256'})
        (self.root/'bindings'/(identity+'.json')).write_text(json.dumps(binding))
        self.assertEqual(self.service.status(identity)['plan_id'],identity)
        spy=SpyProvider()
        with self.assertRaisesRegex(StudyServiceError,'predates predictor-safe'):
            self.service.run_step(identity,spy,budget=None,readiness=Mock())
        with self.assertRaisesRegex(StudyServiceError,'predates predictor-safe'):
            self.service.run_local_step(identity)
        self.assertFalse(spy.requests);self.assertEqual(self.learning.calls,0)
        self.assertEqual(self.source.reference_reads,0)

    def test_prognosis_does_not_use_private_notes_or_invent_safe_cutoff(self):
        class PrognosisStudies(Studies):
            def get(self,identity):
                value=super().get(identity)
                value.update(task_type='prognosis',forecast_horizon={'kind':'duration','value':1,'unit':'hour'})
                return value
        service=StudyService(self.root,PrognosisStudies(),self.learning,self.source)
        with self.assertRaisesRegex(StudyServiceError,'separately reviewed predictor-safe'):
            service.prepare('study','learn-id',self.settings)
        self.assertEqual(self.learning.calls,0);self.assertEqual(self.source.reference_reads,0)
        self.assertFalse(list((self.root/'runner/study_plans').glob('*.json')))

    def test_resealed_unsafe_plan_does_not_pass_current_projection_version(self):
        prepared=self.service.prepare('study','learn-id',self.settings)
        unsafe=deepcopy(prepared['plan']['plan'])
        unsafe['tasks'][0]['task']['observation_cutoff']=PRIVATE_MARKERS[0]
        changed=self.service.runner.prepare(unsafe)
        binding=deepcopy(prepared['binding']);binding['plan_id']=changed['sha256']
        binding['predictor_tasks_sha256']=digest([{'task_id':t['task_id'],'task':t['task']}for t in unsafe['tasks']])
        binding['sha256']=digest({k:v for k,v in binding.items() if k!='sha256'})
        self.service.io._write('bindings',changed['sha256'],binding,immutable=True)
        spy=SpyProvider()
        with self.assertRaisesRegex(StudyServiceError,'unreviewed predictor context'):
            self.service.run_step(changed['sha256'],spy,budget=None,readiness=Mock())
        self.assertFalse(spy.requests);self.assertEqual(self.learning.calls,0)
        self.assertEqual(self.source.reference_reads,0)


if __name__=='__main__':unittest.main()
