"""Offline admission checks; every model and report here is an invented fixture."""
from copy import deepcopy
import unittest

from v3.model_contracts import digest
from v3.study_service import validate_frozen_learning_predictor, StudyServiceError


class FrozenLearningPredictorTests(unittest.TestCase):
    def setUp(self):
        self.original = {'astra': {'provider': 'openai', 'model_id': 'gpt-6.2-astra', 'reasoning_effort': 'low'},
                         'fable': {'provider': 'anthropic', 'model_id': 'claude-fable-5-2'},
                         'jev': {'provider': 'jev', 'model_id': 'jev-1.14.0'}}
        self.predictor = deepcopy(self.original); self.predictor['astra']['model_id'] = 'gpt-6.2-sol'
        self.source = {'actor': 'astra', 'provider': 'openai', 'model_id': 'gpt-6.2-astra'}
        self.plan = {'model_identity': self.source}
        self.lineage = {'sha256': 'a'*64, 'mode': 'frozen_snapshot', 'starting_completed_reports': 100,
                        'starting_version_id': 'b'*64}
        self.knowledge = {'version_id': 'b'*64, 'processed_report_ids': [f'fixture-{i}' for i in range(100)]}
        self.evaluator = {'provider': 'openai', 'model_id': 'gpt-6.2-astra', 'prompt_version': 'fixture'}
        self.settings = {'learning_lineage_id': 'a'*64, 'shared_model_sha256': digest(self.predictor),
                         'semantic_evaluator': self.evaluator}
        self.settings['frozen_learning_predictor'] = {
            'schema_version': 1, 'learning_lineage_id': 'a'*64, 'knowledge_version': 'b'*64,
            'completed_reports': 100, 'source_model_identity': deepcopy(self.source),
            'original_models': deepcopy(self.original), 'predictor_models': deepcopy(self.predictor),
            'semantic_evaluator': deepcopy(self.evaluator)}
    def validate(self, settings=None, lineage=None, knowledge=None, reports=None, configured=None):
        return validate_frozen_learning_predictor(settings or self.settings, self.plan,
            lineage or self.lineage, knowledge or self.knowledge, [] if reports is None else reports,
            configured=self.predictor if configured is None else configured)
    def test_exact_snapshot_admits_sol_and_preserves_author(self):
        before = deepcopy((self.plan, self.knowledge, self.settings))
        result = self.validate()
        self.assertEqual(result['source_model_identity']['model_id'], 'gpt-6.2-astra')
        self.assertEqual(result['predictor_models']['astra']['model_id'], 'gpt-6.2-sol')
        self.assertEqual((self.plan, self.knowledge, self.settings), before)
    def test_missing_field_does_not_create_exception(self):
        settings = deepcopy(self.settings); settings.pop('frozen_learning_predictor')
        self.assertIsNone(self.validate(settings=settings))
    def test_explicit_null_is_not_an_admission(self):
        settings = deepcopy(self.settings); settings['frozen_learning_predictor'] = None
        with self.assertRaises(StudyServiceError): self.validate(settings=settings)
    def test_new_learning_always_rejected(self):
        with self.assertRaises(StudyServiceError): self.validate(reports=[{'report_id': 'new'}])
    def test_continuation_or_wrong_version_rejected(self):
        for patch in ({'mode': 'continuation'}, {'starting_version_id': 'c'*64}, {'starting_completed_reports': 99}):
            with self.subTest(patch=patch), self.assertRaises(StudyServiceError):
                self.validate(lineage=dict(self.lineage, **patch))
    def test_wrong_author_model_and_checkpoint_count_rejected(self):
        settings = deepcopy(self.settings)
        settings['frozen_learning_predictor']['source_model_identity']['model_id'] = 'gpt-6.2-sol'
        with self.assertRaises(StudyServiceError): self.validate(settings=settings)
        with self.assertRaises(StudyServiceError):
            self.validate(knowledge=dict(self.knowledge, processed_report_ids=['only-one']))
    def test_fable_jev_or_effort_change_rejected(self):
        for actor, key, value in (('fable', 'model_id', 'changed'), ('jev', 'model_id', 'changed'),
                                  ('astra', 'reasoning_effort', 'high')):
            settings = deepcopy(self.settings)
            settings['frozen_learning_predictor']['predictor_models'][actor][key] = value
            settings['shared_model_sha256'] = digest(settings['frozen_learning_predictor']['predictor_models'])
            with self.subTest(actor=actor), self.assertRaises(StudyServiceError): self.validate(settings=settings)
    def test_changing_both_original_and_predictor_models_is_rejected(self):
        settings = deepcopy(self.settings)
        for key in ('original_models', 'predictor_models'):
            settings['frozen_learning_predictor'][key]['fable']['model_id'] = 'other-fable'
        settings['shared_model_sha256'] = digest(settings['frozen_learning_predictor']['predictor_models'])
        with self.assertRaises(StudyServiceError): self.validate(settings=settings)
    def test_evaluator_stays_astra_and_exact(self):
        settings = deepcopy(self.settings)
        settings['semantic_evaluator']['model_id'] = 'gpt-6.2-sol'
        settings['frozen_learning_predictor']['semantic_evaluator'] = deepcopy(settings['semantic_evaluator'])
        with self.assertRaises(StudyServiceError): self.validate(settings=settings)
    def test_live_config_and_settings_hash_must_match(self):
        with self.assertRaises(StudyServiceError): self.validate(configured=self.original)
        settings = deepcopy(self.settings); settings['shared_model_sha256'] = 'c'*64
        with self.assertRaises(StudyServiceError): self.validate(settings=settings)
    def test_unknown_fields_or_boolean_count_rejected(self):
        for patch in ({'unknown': True}, {'completed_reports': True}):
            settings = deepcopy(self.settings); settings['frozen_learning_predictor'].update(patch)
            with self.subTest(patch=patch), self.assertRaises(StudyServiceError): self.validate(settings=settings)

if __name__ == '__main__': unittest.main()
