"""Full-study forecast routing uses invented early inputs and private outcomes."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_study_service import Studies, Source, Learning
from v3.engine import ScriptedProviders
from v3.model_contracts import digest, task_contract, development_model_contracts
from v3.study_service import (StudyService, StudyServiceError, PROGNOSIS_PROJECTION_VERSION,
                              forecast_probability_mapping)


class ForecastStudies(Studies):
    def get(self, identity):
        value = super().get(identity)
        value.update(task_type='prognosis', forecast_horizon={'kind': 'event', 'description': 'Before stopping'})
        return value


class ForecastReviews:
    def __init__(self):
        self.record = {'approved': True, 'task_id': 'task-example', 'source': {'ev_id': 'test-event'},
                       'observation_text': 'An invented vibration was reported.', 'stage_id': 'approved_forecast',
                       'task': {'task_type': 'prognosis', 'question': 'Which explanation is supported?',
                                'observation_cutoff': 'After the initial vibration, before subsequent motion.',
                                'forecast_event': 'A rightward veer', 'forecast_horizon': 'Before stopping'}}
        self.record['review_sha256'] = digest(self.record)
        self.identity = self.record['review_sha256']
        self.reference_reads = 0

    def get(self, identity, study, source):
        if identity != self.identity:
            raise ValueError('Unknown forecast review')
        return deepcopy(self.record)

    def list_records(self, study_id):
        return [{'review_sha256': self.identity, 'task_id': self.record['task_id']}]

    def load_reference(self, identity, contract, study, source, *, locked_pair):
        assert locked_pair['locked']
        assert locked_pair['pair']['contract'] == contract
        self.reference_reads += 1
        return {'task_type': 'prognosis', 'reviewed': True, 'scorable': True,
                'accepted_targets': [], 'contradicted_targets': [], 'answer_space_complete': False,
                'binary_labels': {}, 'categorical_target': None, 'horizon': contract['horizon'],
                'source_receipt': {'fixture': True}, 'text': 'PRIVATE_LATER_OUTCOME'}


class StudyPrognosisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source, self.learning, self.reviews = Source(), Learning(), ForecastReviews()
        self.requests = []
        def engine(narrative, **kwargs):
            self.requests.append((narrative, deepcopy(kwargs['task'])))
            return {'status': 'completed', 'after': {'text': 'An invented qualitative forecast.'}}
        self.service = StudyService(self.root, ForecastStudies(), self.learning, self.source,
                                    engine_runner=engine, prognosis_reviews=self.reviews)
        self.settings = {'mode': 'offline', 'task_scope': 'full_study', 'shared_references': [],
                         'source_policy_sha256': '1' * 64, 'shared_model_sha256': '2' * 64,
                         'prognosis_review_ids': {'task-example': self.reviews.identity}}
        self.adapter = patch('v3.prognosis_review.review_source', return_value={'fixture': True})
        self.adapter.start(); self.addCleanup(self.adapter.stop)

    def prepare(self):
        return self.service.prepare('study', 'learn-id', self.settings)

    def step(self, plan_id, **kwargs):
        return self.service.run_step(plan_id, ScriptedProviders(), budget=None,
                                     readiness=lambda *args: {'ready': True, 'reasons': []}, **kwargs)

    def test_explicit_early_release_and_post_lock_private_reference(self):
        value = self.prepare(); identity = value['plan']['sha256']
        self.assertEqual(value['binding']['predictor_projection_version'], PROGNOSIS_PROJECTION_VERSION)
        self.assertEqual(value['plan']['plan']['tasks'][0]['narrative'], self.reviews.record['observation_text'])
        self.assertEqual(self.source.reference_reads, 0)
        for _ in range(3):
            self.step(identity)
            self.assertEqual(self.reviews.reference_reads, 0)
        result = self.step(identity, reference_loader=lambda _: self.fail('No injected outcome bypass'))
        self.assertEqual(result['state']['status'], 'completed')
        self.assertEqual(self.reviews.reference_reads, 1)
        self.assertEqual(self.source.reference_reads, 0)
        self.assertEqual(len(self.requests), 2)
        for narrative, task in self.requests:
            self.assertNotIn('PRIVATE_LATER_OUTCOME', narrative)
            self.assertEqual(task, self.reviews.record['task'])

    def test_missing_forecast_selection_does_not_use_diagnosis_approval(self):
        self.settings.pop('prognosis_review_ids')
        with self.assertRaisesRegex(StudyServiceError, 'separately reviewed predictor-safe'):
            self.prepare()
        self.assertFalse(self.requests)
        self.assertEqual(self.source.reference_reads, 0)

    def test_changed_early_input_rejected_before_predictor(self):
        self.learning.run_next('learn-id', None, max_reports=1)
        value = self.prepare()
        self.reviews.record['observation_text'] += ' Later material.'
        with self.assertRaisesRegex(StudyServiceError, 'early observations or source changed'):
            self.step(value['plan']['sha256'])
        self.assertFalse(self.requests)
        self.assertEqual(self.reviews.reference_reads, 0)

    def test_prognosis_semantic_protocol_and_diagnosis_dispositions_are_rejected(self):
        self.settings['semantic_evaluator'] = {'provider': 'fixture', 'model_id': 'fixture',
                                               'prompt_version': 'paired_semantic_review_v2_blinded'}
        with self.assertRaisesRegex(StudyServiceError, 'separate validated'):
            self.prepare()
        self.settings.pop('semantic_evaluator')
        self.settings['input_disposition_ids'] = {'task-example': 'a' * 64}
        with self.assertRaisesRegex(StudyServiceError, 'cannot both select'):
            self.prepare()

    def test_duration_horizon_rejected_instead_of_miscast_as_event(self):
        base = self.service.studies.get
        def duration(identity):
            value = base(identity); value['forecast_horizon'] = {'value': 1, 'unit': 'hours'}
            return value
        self.service.studies.get = duration
        with self.assertRaisesRegex(StudyServiceError, 'event-bounded|invalid or outside'):
            self.prepare()
        self.assertFalse(self.requests)


class ForecastProbabilityMappingTests(unittest.TestCase):
    def setUp(self):
        self.model = development_model_contracts()[1]
        self.model['context']['prediction_target'] = {'node_id': 'rightward_veer', 'state': 'present',
                                                     'forecast_event': 'Rightward veer'}
        self.model['sha256'] = digest({k:v for k,v in self.model.items() if k != 'sha256'})
        definition = {'task_type': 'prognosis', 'question': self.model['question'],
                      'observation_cutoff': 'Before later movement.', 'forecast_event': 'Rightward veer',
                      'forecast_horizon': self.model['horizon']}
        self.task = {'task': definition, 'target_id': 'question-explicit',
                     'numerical_binding': {'model_contract_sha256': self.model['sha256'], 'baseline_table_sha256': 'a'*64}}
        self.settings = {'model_contract': self.model, 'baseline_parameter_snapshot': {'sha256': 'a'*64}}
        self.result = {'status': 'completed', 'task': task_contract(definition),
                       'condition': 'without_history', 'parameter_service': {'snapshot': {'sha256': 'a'*64}},
                       'model_contract': self.model, 'encoding': {'evidence': {'early_vibration': 'present'}},
                       'jev': {'candidates': [{'probability': .99}]},
                       'bayesian': {'status': 'computed', 'invented': False,
                                    'target_marginals': {'rightward_veer': {'present': .4, 'absent': .6}},
                                    'evidence': {'early_vibration': 'present'},
                                    'forecast_contract': {'origin': definition['observation_cutoff'],
                                       'horizon_text': definition['forecast_horizon'],
                                       'targets': [{'node_id': 'rightward_veer', 'state': state,
                                                    'event': 'Rightward veer — ' + state}
                                                   for state in ('present', 'absent')]}}}

    def test_maps_bn_marginal_without_creating_categorical_answer(self):
        mapped, receipt = forecast_probability_mapping(self.task, self.result, self.settings)
        self.assertEqual(mapped['probabilities'], {'question-explicit': .4})
        self.assertEqual(mapped['probability_kind'], 'binary')
        self.assertIsNone(mapped['leading'])
        self.assertEqual(receipt['source'], 'saved_bayesian_target_marginal')

    def test_missing_declared_target_keeps_numbers_unavailable(self):
        model = deepcopy(self.model); model['context'].pop('prediction_target')
        mapped, receipt = forecast_probability_mapping(self.task, self.result, {'model_contract': model})
        self.assertEqual(mapped['probabilities'], {})
        self.assertEqual(receipt['status'], 'unavailable')

    def test_mismatched_or_invalid_calculations_cannot_supply_probabilities(self):
        for mutation in ('outcome_evidence', 'horizon', 'model', 'probability', 'boolean', 'unavailable', 'invented', 'table', 'condition'):
            with self.subTest(mutation=mutation):
                result = deepcopy(self.result)
                if mutation == 'outcome_evidence': result['encoding']['evidence']['rightward_veer'] = 'present'
                elif mutation == 'horizon': result['bayesian']['forecast_contract']['horizon_text'] = 'Later flight'
                elif mutation == 'model': result['model_contract']['sha256'] = 'a' * 64
                elif mutation == 'probability': result['bayesian']['target_marginals']['rightward_veer']['present'] = 1.5
                elif mutation == 'boolean': result['bayesian']['target_marginals']['rightward_veer']['present'] = True
                elif mutation == 'unavailable': result['bayesian']['status'] = 'unavailable'
                elif mutation == 'invented': result['bayesian']['invented'] = True
                elif mutation == 'table': result['parameter_service']['snapshot']['sha256'] = 'b'*64
                elif mutation == 'condition': result['condition'] = 'with_history'
                with self.assertRaises(StudyServiceError):
                    forecast_probability_mapping(self.task, result, self.settings)


class StoredForecastIntegrationTests(unittest.TestCase):
    def test_typed_evidence_requires_forecast_release_and_matching_horizon(self):
        from v3.study_evidence import requirements, StudyEvidenceError
        model = development_model_contracts()[1]
        model['context'].update(forecast_event='Rightward veer', evidence_policy={'schema_version': 1, 'rules': [
            {'node_id': 'early_vibration', 'eligible_evidence_types': ['crew_report'],
             'component_id': 'aircraft', 'excluded_states': []}]})
        model['sha256'] = digest({k:v for k,v in model.items() if k != 'sha256'})
        study = {'study_id': 'invented', 'task_type': 'prognosis', 'question': model['question'],
                 'forecast_horizon': {'kind': 'event', 'description': model['horizon']}}
        study['config_sha256'] = digest(study)
        review = {'approved': True, 'stage_id': 'approved_forecast', 'task_id': 'task-example',
                  'observation_text': 'The crew reported an invented vibration.',
                  'task': {'task_type': 'prognosis', 'question': model['question'],
                           'observation_cutoff': 'Before later motion', 'forecast_event': 'Rightward veer',
                           'forecast_horizon': model['horizon']}}
        review['review_sha256'] = digest(review)
        result = requirements(study, review, model)
        self.assertEqual(result['evidence_binding']['stage_id'], 'approved_forecast')
        for mutation in ('stage', 'horizon', 'event'):
            invalid = deepcopy(review)
            if mutation == 'stage': invalid['stage_id'] = 'approved_observation'
            elif mutation == 'horizon': invalid['task']['forecast_horizon'] = 'Another flight'
            else: invalid['task']['forecast_event'] = 'Another event'
            invalid['review_sha256'] = digest({k:v for k,v in invalid.items() if k != 'review_sha256'})
            with self.subTest(mutation=mutation), self.assertRaises(StudyEvidenceError):
                requirements(study, invalid, model)

    def test_real_review_store_and_service_lock_before_later_outcome_access(self):
        from tests import test_prognosis_review as sources
        fixture = sources.PrognosisReviewTests()
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        study = deepcopy(fixture.study)
        study['package_id'] = study['dataset']['package_id']
        study['config_sha256'] = digest({k:v for k,v in study.items() if k != 'config_sha256'})
        fixture.study = study
        release = fixture.create()
        fixture.store.save_outcome(release['review_sha256'], study, fixture.source, fixture.outcome)
        class CurrentStudy:
            def get(self, identity):
                assert identity == study['study_id']
                return deepcopy(study)
        class CurrentSource:
            manifest = {'package_id': study['package_id'], 'manifest_sha256': study['dataset']['manifest_sha256']}
            def list_tasks(self):
                return [{'task_id': fixture.source['task_id'], 'review_status': 'unreviewed'}]
            def latest_review(self, _):
                raise AssertionError('Diagnosis review must not be used')
        learning = Learning()
        learning.plan.update(study_id=study['study_id'], study_config_sha256=study['config_sha256'])
        learning.plan['dataset']['manifest_sha256'] = study['dataset']['manifest_sha256']
        learning.run_next('learn-id', None, max_reports=1)
        inputs = []
        def engine(narrative, **kwargs):
            inputs.append((narrative, kwargs['task']))
            return {'status': 'completed', 'after': {'text': 'An invented forecast.'}}
        service = StudyService(fixture.root/'service', CurrentStudy(), learning, CurrentSource(),
                               engine_runner=engine, prognosis_reviews=fixture.store)
        settings = {'mode': 'offline', 'task_scope': 'full_study', 'shared_references': [],
                    'source_policy_sha256': '1'*64, 'shared_model_sha256': '2'*64,
                    'prognosis_review_ids': {fixture.source['task_id']: release['review_sha256']}}
        reads = []
        original = fixture.store._read
        def observe(kind, identity):
            if kind == 'outcomes':
                reads.append(identity)
                pairs = service.runner.pairs.list_pairs(study['study_id'])
                self.assertEqual(len(pairs), 1)
                self.assertTrue(pairs[0]['locked'])
            return original(kind, identity)
        with patch('v3.prognosis_review.review_source', return_value=fixture.source), \
             patch.object(fixture.store, '_read', side_effect=observe):
            prepared = service.prepare(study['study_id'], 'learn-id', settings)
            identity = prepared['plan']['sha256']
            for _ in range(2):
                service.run_step(identity, ScriptedProviders(), budget=None,
                                 readiness=lambda *args: {'ready': True, 'reasons': []})
                self.assertEqual(reads, [])
            state = service.run_step(identity, ScriptedProviders(), budget=None,
                                     readiness=lambda *args: {'ready': True, 'reasons': []})
        self.assertEqual(state['state']['status'], 'completed')
        self.assertEqual(len(reads), 1)
        self.assertEqual([text for text, _ in inputs], [fixture.early]*2)
        self.assertNotIn(fixture.later, str(inputs))
