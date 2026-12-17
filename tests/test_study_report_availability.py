"""Saved numerical availability is explicit without creating numerical claims."""
from copy import deepcopy
import json
from unittest import TestCase

from tests import test_study_reports as fixtures
from v3.real_cohort import digest
from v3.study_reports import study_evidence_bundle, render_study_report


def seal(value,field):
    value[field]=digest({k:v for k,v in value.items() if k!=field})


class StudyReportAvailabilityTests(TestCase):
    def setUp(self):
        self.fixture=fixtures.StudyReportTests();self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_unavailable_is_explicit_and_never_treated_as_computed(self):
        view=self.fixture.view();original=deepcopy(view)
        bundle=study_evidence_bundle(self.fixture.study,[],[view],self.fixture.readiness)
        for prediction in bundle['pairs'][0]['predictions'].values():
            availability=prediction['numerical_availability']
            self.assertEqual(availability['mode'],'qualitative_only')
            self.assertEqual(availability['reason'],'No reviewed model')
            self.assertFalse(availability['scientific_validation_claim'])
        groups=bundle['counts']['by_numerical_availability']
        self.assertEqual(groups['qualitative_only']['saved_predictions'],{'without_history':1,'with_history':1})
        self.assertEqual(groups['numerical_computed']['saved_predictions'],{'without_history':0,'with_history':0})
        self.assertEqual(groups['qualitative_only']['categories']['without_history']['unanswered'],1)
        self.assertEqual(view,original)

    def test_mixed_modes_have_separate_per_arm_denominators(self):
        view=self.fixture.view()
        record=view['predictions']['with_history']
        record['prediction']['raw_output']['bayesian']={'status':'computed','posterior':{'invented_target':0.4}}
        seal(record,'prediction_sha256')
        lock=view['lock_receipt'];lock['prediction_hashes']['with_history']=record['prediction_sha256'];seal(lock,'lock_sha256')
        view['evaluation']['lock_sha256']=lock['lock_sha256'];seal(view['evaluation'],'evaluation_sha256')
        bundle=study_evidence_bundle(self.fixture.study,[],[view],self.fixture.readiness)
        groups=bundle['counts']['by_numerical_availability']
        self.assertEqual(groups['qualitative_only']['saved_predictions'],{'without_history':1,'with_history':0})
        self.assertEqual(groups['numerical_computed']['saved_predictions'],{'without_history':0,'with_history':1})
        self.assertEqual(groups['numerical_computed']['verified_evaluations']['with_history'],1)
        self.assertEqual(groups['qualitative_only']['verified_evaluations']['with_history'],0)
        self.assertIn('applicability needs separate review',bundle['pairs'][0]['predictions']['with_history']['numerical_availability']['label'])
        self.assertIn('evaluator categories do not imply probability calibration',bundle['aggregation_policy'])

    def test_missing_or_not_run_stays_distinct_and_html_is_safe(self):
        view=self.fixture.view(lock=False)
        without=view['predictions']['without_history'];without['prediction']['raw_output'].pop('bayesian')
        seal(without,'prediction_sha256')
        history=view['predictions']['with_history'];history['prediction']['raw_output']['bayesian']={'status':'not_run','reason':'<script>not approved</script>'}
        seal(history,'prediction_sha256')
        bundle=study_evidence_bundle(self.fixture.study,[],[view],self.fixture.readiness)
        rows=bundle['pairs'][0]['predictions']
        self.assertEqual(rows['without_history']['numerical_availability']['mode'],'not_recorded')
        self.assertEqual(rows['with_history']['numerical_availability']['mode'],'numerical_not_run')
        html=render_study_report(self.fixture.study,[],[view],self.fixture.readiness)
        self.assertIn('numerical availability',html)
        self.assertIn('&lt;script&gt;not approved&lt;/script&gt;',html)
        self.assertNotIn('<script>not approved',html)
        self.assertNotIn('PRIVATE_REFERENCE_SENTINEL',json.dumps(bundle))
