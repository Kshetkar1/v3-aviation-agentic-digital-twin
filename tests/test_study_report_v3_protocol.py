"""Post-lock reports preserve rubric receipts and refuse invalid winner overrides."""
from copy import deepcopy
import json
import unittest

from tests import test_evaluation_protocol as fixtures
from v3.model_contracts import digest
from v3.study_reports import _pair, StudyReportError


class RubricReportTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.RubricBoundEvaluationTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)

    def saved(self, common='scorable'):
        f=self.fixture;f.evaluate(lambda p:f.response(p,common))
        value=f.store.get(f.pair['pair_id'])
        value['evaluation']=f.store.evaluation(f.pair['pair_id'])
        value['lock_receipt']=json.loads((f.root/f.pair['pair_id']/'lock.json').read_text())
        return value

    def test_report_exports_common_assessment_and_protocol_without_private_mapping(self):
        value=self.saved();result=_pair(value,self.fixture.contract['study_id'])
        semantic=result['evaluation']['semantic_review']
        self.assertEqual(semantic['reference_assessment']['status'],'scorable')
        self.assertEqual(semantic['protocol_sha256'],value['pair']['contract']['evaluation_protocol']['sha256'])
        self.assertNotIn('opaque_to_condition',json.dumps(result))

    def test_common_unscorable_cannot_be_overridden_by_a_per_arm_review(self):
        value=self.saved('unscorable')
        record={'adjudication_id':'a'*32,'pair_id':value['pair']['pair_id'],'condition':'with_history',
                'category':'correct','reason':'Unsupported winner','reviewer':'Fixture',
                'created_at':'2026-01-01T00:00:00+00:00',
                'evaluation_sha256':value['evaluation']['evaluation_sha256']}
        record['adjudication_sha256']=digest(record)
        value['adjudications']=[record]
        with self.assertRaises(StudyReportError):_pair(value,self.fixture.contract['study_id'])
        value['adjudications']=[]
        result=_pair(value,self.fixture.contract['study_id'])
        self.assertTrue(all(s['category']=='unscorable' for s in result['evaluation']['scores'].values()))
