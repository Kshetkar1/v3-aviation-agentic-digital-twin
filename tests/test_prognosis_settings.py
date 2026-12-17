"""Forecast settings retain explicit review identities without approving inputs."""
from copy import deepcopy
import unittest
from unittest.mock import Mock
from v3.execution_settings import ExecutionSettingsStore, ExecutionSettingsError

class PrognosisSettingsTests(unittest.TestCase):
    def setUp(self):
        self.store=ExecutionSettingsStore('/unused',None,Mock())
        self.study={'task_type':'prognosis','forecast_horizon':{'kind':'event','description':'Until stop'}}
        self.settings={'mode':'offline','task_scope':'reviewed_tasks_only','shared_references':[],
                       'source_policy_sha256':'a'*64,'shared_model_sha256':'b'*64,
                       'prognosis_review_ids':{'case-1':'c'*64}}

    def test_forecast_map_is_explicit_and_preserved(self):
        result=self.store._resolve(self.settings,self.study)
        self.assertEqual(result['prognosis_review_ids'],self.settings['prognosis_review_ids'])
        self.assertNotIn('approved',result)

    def test_malformed_map_diagnosis_duration_and_wrong_scorer_rejected(self):
        cases=[]
        bad=deepcopy(self.settings);bad['prognosis_review_ids']={'case-1':'bad'};cases.append((bad,self.study))
        bad=deepcopy(self.settings);bad['prognosis_review_ids']=[];cases.append((bad,self.study))
        cases.append((self.settings,{'task_type':'diagnosis'}))
        cases.append((self.settings,{'task_type':'prognosis','forecast_horizon':{'kind':'duration','value':5,'unit':'minutes'}}))
        bad=deepcopy(self.settings);bad['semantic_evaluator']={'provider':'x','model_id':'x','prompt_version':'paired_semantic_review_v3_rubric_bound'};cases.append((bad,self.study))
        for settings,study in cases:
            with self.subTest(settings=settings,study=study),self.assertRaises(ExecutionSettingsError):
                self.store._resolve(settings,study)
