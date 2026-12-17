"""Forecast-unavailable decisions bind source intent without inventing a task."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from tests import test_study_dispositions as fixtures
from v3.model_contracts import digest
from v3.observation_review import approve_review_source
from v3.study_dispositions import (
    PROGNOSIS_INPUT_UNAVAILABLE_REASONS, StudyInputDispositionError)


class PrognosisInputDispositionTests(TestCase):
    def setUp(self):
        self.f = fixtures.StudyInputDispositionTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.diagnosis = deepcopy(self.f.study)
        self.f.study.update(study_id='c'*32, task_type='prognosis', question='What follows the early event?',
                            forecast_horizon={'kind': 'event', 'description': 'Until this flight lands'})
        self.f.study['config_sha256'] = digest({k:v for k,v in self.f.study.items() if k != 'config_sha256'})
        self.store, self.source = self.f.store, self.f.source
        self.review = {**self.f.review, 'reason_code': 'no_usable_forecast_observations',
                       'reason': 'The invented source has no defensible early-only input.'}

    def save(self, review=None):
        return self.store.save(self.f.study['study_id'], self.f.fixture.task, review or self.review)

    def test_schema_two_binds_study_horizon_and_source_without_fake_task(self):
        with patch('v3.providers.urlopen', side_effect=AssertionError('No provider')):
            record = self.save()
            self.assertEqual(record, self.store.get(self.f.study['study_id'], record['sha256']))
        self.assertEqual(record['schema_version'], 2)
        self.assertEqual(record['kind'], 'reviewed_prognosis_input_disposition')
        self.assertEqual(record['question'], self.f.study['question'])
        self.assertEqual(record['forecast_horizon'], self.f.study['forecast_horizon'])
        self.assertEqual(record['source_identity'], self.f.material['source'])
        self.assertEqual(record['source_material_sha256'], self.f.material['sha256'])
        for key in ('task', 'task_contract', 'forecast_event', 'observation_cutoff', 'observation_text', 'fields'):
            self.assertNotIn(key, record)
        self.assertEqual(self.store.list(self.f.study['study_id'])[0]['binding_status'], 'current')

    def test_existing_diagnosis_observation_does_not_block_forecast_unavailable(self):
        approve_review_source(self.source, self.f.fixture.task, self.f.fixture.review(self.f.material))
        before = self.source.latest_review(self.f.fixture.task)
        record = self.save()
        self.assertEqual(self.source.latest_review(self.f.fixture.task), before)
        self.assertEqual(self.store.get(self.f.study['study_id'], record['sha256']), record)

    def test_reason_codes_are_task_specific_and_need_explicit_review(self):
        for reason in PROGNOSIS_INPUT_UNAVAILABLE_REASONS:
            self.assertEqual(self.save({**self.review, 'reason_code': reason})['reason_code'], reason)
        for update in ({'approved': False}, {'approved': 1}, {'reason_code': 'no_usable_observations'},
                       {'reason_code': 'outcome_unavailable'}, {'status': 'reference_unscorable'},
                       {'reason': ''}, {'reviewer': ''}, {'source_material_sha256': 'b'*64}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.save({**self.review, **update})
        self.f.study.clear(); self.f.study.update(self.diagnosis)
        with self.assertRaises(ValueError):
            self.store.save(self.diagnosis['study_id'], self.f.fixture.task, self.review)
        legacy = self.store.save(self.diagnosis['study_id'], self.f.fixture.task, self.f.review)
        self.assertEqual(legacy['schema_version'], 1)
        self.assertNotIn('task_type', legacy)

    def test_changed_question_horizon_and_source_invalidate_saved_review(self):
        record = self.save(); original = deepcopy(self.f.study)
        for field, value in [('question', 'A different forecast'), ('forecast_horizon', {'kind':'event','description':'Next flight'})]:
            self.f.study[field] = value
            self.f.study['config_sha256'] = digest({k:v for k,v in self.f.study.items() if k != 'config_sha256'})
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.store.get(self.f.study['study_id'], record['sha256'])
            self.f.study.clear(); self.f.study.update(deepcopy(original))
        path = self.source.directory/'review_sources'/'material'/self.f.fixture.task/(self.f.material['sha256']+'.json')
        path.write_text('{}')
        with self.assertRaises(ValueError): self.store.get(self.f.study['study_id'], record['sha256'])

    def test_schema_one_cannot_be_resealed_as_forecast_unavailable(self):
        forecast = deepcopy(self.f.study)
        self.f.study.clear(); self.f.study.update(self.diagnosis)
        legacy = self.store.save(self.diagnosis['study_id'], self.f.fixture.task,
                                 {**self.f.review, 'reason_code': 'source_binding_unresolved'})
        forged = {**legacy, 'study_id': forecast['study_id'], 'study_config_sha256': forecast['config_sha256']}
        forged['sha256'] = digest({k:v for k,v in forged.items() if k != 'sha256'})
        self.store._path(forged['sha256']).write_text(json.dumps(forged))
        self.f.study.clear(); self.f.study.update(forecast)
        with self.assertRaisesRegex(StudyInputDispositionError, 'one task type'):
            self.store.get(forecast['study_id'], forged['sha256'])

    def test_no_extra_target_cutoff_or_wrong_schema_can_sneak_in(self):
        record = self.save()
        for fields in ({'forecast_event': 'Invented target'}, {'observation_cutoff':'Invented cutoff'},
                       {'schema_version': True}, {'task_type':'diagnosis'}, {'source_identity':{}}):
            forged = {**record, **fields}
            forged['sha256'] = digest({k:v for k,v in forged.items() if k != 'sha256'})
            self.store._path(forged['sha256']).write_text(json.dumps(forged))
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.store.get(self.f.study['study_id'], forged['sha256'])

    def test_unsupported_duration_is_not_filled_with_an_event_horizon(self):
        self.f.study['forecast_horizon'] = {'value': 10, 'unit': 'minutes'}
        self.f.study['config_sha256'] = digest({k:v for k,v in self.f.study.items() if k != 'config_sha256'})
        with self.assertRaisesRegex(StudyInputDispositionError, 'event-bounded'):
            self.save()
