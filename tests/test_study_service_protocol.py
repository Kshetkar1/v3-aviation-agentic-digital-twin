"""Service preparation binds the opt-in rubric before freezing settings."""
from copy import deepcopy
import unittest
from unittest.mock import patch
import test_study_service as fixture
from v3.evaluation_protocol import VERSION, builtin_protocol, EvaluationProtocolError
from v3.model_contracts import digest


class StudyServiceProtocolTests(unittest.TestCase):
    def configured(self, version=VERSION):
        return {**self.settings_base, 'semantic_evaluator':{
            'provider':'offline','model_id':'fixture-judge','prompt_version':version}}

    def setUp(self):
        fixture.StudyServiceTests.setUp(self)
        self.settings_base = self.settings

    def test_opt_in_protocol_is_frozen_without_calls_or_input_mutation(self):
        settings=self.configured()
        before=deepcopy(settings)
        result=self.service.prepare('study','learn-id',settings)
        plan=result['plan']['plan']
        self.assertEqual(settings,before)
        self.assertEqual(plan['shared_settings']['evaluation_protocol'],builtin_protocol())
        self.assertEqual(plan['frozen']['shared_settings_sha256'],digest(plan['shared_settings']))
        self.assertEqual(self.learning.calls,0)
        self.assertEqual(self.source.reference_reads,0)
        self.assertNotIn('semantic_reference_review',plan['shared_settings'])

    def test_explicit_same_protocol_has_same_frozen_identity(self):
        first=self.service.prepare('study','learn-id',self.configured())
        second=self.service.prepare('study','learn-id',{**self.configured(),'evaluation_protocol':builtin_protocol()})
        self.assertEqual(first['plan']['sha256'],second['plan']['sha256'])

    def test_altered_rubric_is_rejected_before_source_or_learning_access(self):
        protocol=builtin_protocol();protocol['category_rules']['correct']='Anything passes'
        with patch.object(self.service,'catalog',side_effect=AssertionError('must reject before catalog')):
            with self.assertRaises(EvaluationProtocolError):
                self.service.prepare('study','learn-id',{**self.configured(),'evaluation_protocol':protocol})

    def test_old_versions_and_no_judge_do_not_gain_rubric_or_approval(self):
        for version in ['paired_semantic_review_v1','paired_semantic_review_v2_blinded']:
            result=self.service.prepare('study','learn-id',self.configured(version))
            self.assertNotIn('evaluation_protocol',result['plan']['plan']['shared_settings'])
            with self.assertRaises(EvaluationProtocolError):
                self.service.prepare('study','learn-id',{**self.configured(version),'evaluation_protocol':builtin_protocol()})
        plain=self.service.prepare('study','learn-id',self.settings_base)
        self.assertNotIn('evaluation_protocol',plain['plan']['plan']['shared_settings'])
