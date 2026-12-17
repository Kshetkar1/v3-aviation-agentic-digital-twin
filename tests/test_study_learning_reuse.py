"""Shared learning reuses an original prefix; all data and callbacks are invented."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from tests.test_study_service import Studies, Source
from v3.engine import ScriptedProviders
from v3.model_contracts import digest
from v3.study_service import StudyService, StudyServiceError


class SharedLearning:
    def __init__(self):
        self.plan = {'plan_id': 'source-plan', 'plan_sha256': 'd'*64, 'study_id': 'original-study',
                     'study_config_sha256': 'e'*64, 'dataset': {'manifest_sha256': 'b'*64},
                     'model_identity': {'actor': 'astra', 'provider': 'fixture', 'model_id': 'fixture'},
                     'reports': [{'report_id': 'report-'+str(n), 'source': {'ev_id': 'old-'+str(n)},
                                  'event_date': '2000-01-0'+str(n),
                                  'report_sha256': str(n)*64} for n in (1, 2)]}
        self.versions = {}
        self.current = None
        self.calls = 0
        self.stops = 0
        self.run_next('source-plan', None)
        self.calls = 0

    def status(self, identity):
        assert identity == 'source-plan'
        return {'plan': deepcopy(self.plan), 'knowledge': deepcopy(self.current), 'events': [],
                'progress': {'completed_reports': len(self.current['processed_report_ids']),
                             'latest_version_id': self.current['version_id']}}

    def run_next(self, identity, call, **kwargs):
        assert identity == 'source-plan'
        self.calls += 1
        old = self.current
        index = len(old['processed_report_ids']) if old else 0
        report = self.plan['reports'][index]
        note = {'text': 'Invented learned note '+str(index), 'report_id': report['report_id'],
                'quote': 'Invented supporting quotation', 'quote_fields': ['narr_accp'],
                'status': 'model_interpretation_not_independently_verified'}
        notes = (old['role_states']['general']['after']['notes'] if old else []) + [note]
        version = {'processed_report_ids': [r['report_id'] for r in self.plan['reports'][:index+1]],
                   'parent_version_id': old['version_id'] if old else None,
                   'report_receipt': {'report_id': report['report_id']},
                   'role_states': {'general': {'status': 'notes_added', 'before': {'note_count': index},
                       'after': {'notes': notes, 'note_count': len(notes)}, 'limitations': []}}}
        version['version_id'] = digest(version)
        self.current = version; self.versions[version['version_id']] = deepcopy(version)
        return self.status(identity)

    def get_version(self, identity, version_id):
        assert identity == 'source-plan'
        return deepcopy(self.versions[version_id])

    def request_stop(self, identity):
        self.stops += 1


class ReuseStore:
    def __init__(self, learning, mode):
        self.learning = learning
        self.record = {'source_plan_id': 'source-plan', 'source_study_id': 'original-study',
                       'mode': mode, 'starting_completed_reports': 1,
                       'starting_version_id': learning.current['version_id']}
        self.record['sha256'] = digest(self.record)

    def resolve(self, identity, study, learning):
        assert identity == self.record['sha256']
        status = learning.status('source-plan')
        knowledge = (learning.get_version('source-plan', self.record['starting_version_id'])
                     if self.record['mode'] == 'frozen_snapshot' else status['knowledge'])
        return {'binding': deepcopy(self.record), 'plan': status['plan'],
                'progress': status['progress'], 'knowledge': knowledge}


class StudyLearningReuseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.learning, self.source = SharedLearning(), Source()
        self.inputs = []
        def engine(narrative, **kwargs):
            self.inputs.append(deepcopy(kwargs))
            return {'status': 'completed', 'after': {'text': 'Invented answer.'}}
        self.service = StudyService(self.root, Studies(), self.learning, self.source, engine_runner=engine)
        self.settings = {'mode': 'offline', 'task_scope': 'full_study', 'shared_references': [],
                         'source_policy_sha256': '1'*64, 'shared_model_sha256': '2'*64}

    def prepare(self, mode):
        self.reuse = ReuseStore(self.learning, mode)
        self.service.learning_reuse = self.reuse
        self.settings['learning_lineage_id'] = self.reuse.record['sha256']
        return self.service.prepare('study', 'source-plan', self.settings)

    def step(self, plan_id):
        return self.service.run_step(plan_id, ScriptedProviders(), budget=None,
                                     readiness=lambda *args: {'ready': True, 'reasons': []})

    def test_foreign_history_requires_explicit_binding(self):
        with self.assertRaisesRegex(StudyServiceError, 'different study version'):
            self.service.prepare('study', 'source-plan', self.settings)
        self.assertEqual(self.learning.calls, 0)

    def test_frozen_reuse_never_runs_remaining_reports_even_if_source_advances(self):
        value = self.prepare('frozen_snapshot'); identity = value['plan']['sha256']
        frozen_version = self.learning.current['version_id']
        self.assertEqual(value['plan']['plan']['learning_reports'], [])
        self.assertFalse(value['status']['learning_reuse']['full_history_completed'])
        self.learning.run_next('source-plan', None); self.learning.calls = 0
        self.step(identity); self.step(identity); result = self.step(identity)
        self.assertEqual(result['state']['status'], 'completed')
        self.assertEqual(self.learning.calls, 0)
        self.assertNotIn('historical_knowledge', self.inputs[0])
        self.assertEqual(self.inputs[1]['historical_knowledge']['knowledge_version'], frozen_version)
        self.assertEqual(result['learning_reuse']['effective_reports'], 1)
        self.assertFalse(result['learning_reuse']['full_history_completed'])
        self.assertEqual(result['learning']['knowledge']['version_id'], frozen_version)
        self.assertEqual(result['learning']['progress']['completed_reports'], 1)
        self.assertEqual(result['source_live_progress']['completed_reports'], 2)
        self.assertEqual(result['learning']['knowledge']['processed_report_ids'], ['report-1'])
        self.assertNotIn('Invented learned note 1', json.dumps(result['learning']))

    def test_continuation_runs_only_original_remaining_report(self):
        value = self.prepare('continuation'); identity = value['plan']['sha256']
        self.assertEqual([r['report_id'] for r in value['plan']['plan']['learning_reports']], ['report-2'])
        self.step(identity)
        self.assertEqual(self.learning.calls, 1)
        self.step(identity); self.step(identity); result = self.step(identity)
        self.assertEqual(result['state']['status'], 'completed')
        self.assertEqual(self.learning.calls, 1)
        self.assertNotIn('historical_knowledge', self.inputs[0])
        self.assertEqual(self.inputs[1]['historical_knowledge']['knowledge_version'], self.learning.current['version_id'])
        self.assertEqual(result['learning_reuse']['reused_reports'], 1)
        self.assertEqual(result['learning_reuse']['new_reports'], 1)
        self.assertTrue(result['learning_reuse']['full_history_completed'])

    def test_continuation_preparation_uses_current_descendant_prefix(self):
        self.reuse = ReuseStore(self.learning, 'continuation')
        self.service.learning_reuse = self.reuse
        self.learning.run_next('source-plan', None); self.learning.calls = 0
        self.settings['learning_lineage_id'] = self.reuse.record['sha256']
        value = self.service.prepare('study', 'source-plan', self.settings)
        self.assertEqual(value['plan']['plan']['learning_reports'], [])
        self.assertEqual(value['binding']['learning_offset'], 2)
        self.assertEqual(value['plan']['plan']['frozen']['initial_history_knowledge_sha256'], self.learning.current['version_id'])

    def test_pausing_frozen_execution_does_not_stop_shared_source_learning(self):
        value = self.prepare('frozen_snapshot'); identity = value['plan']['sha256']
        self.service.request_pause(identity)
        self.service.request_stop(identity)
        self.assertEqual(self.learning.stops, 0)

    def test_same_model_name_on_different_provider_cannot_reuse_live_lineage(self):
        configuration = {'models': {'astra': {'provider': 'different', 'model_id': 'fixture'}}}
        self.settings.update(mode='live', shared_model_sha256=digest(configuration['models']), screening_sha256='3'*64)
        value = self.prepare('frozen_snapshot')
        def research(*args):
            self.fail('No research call expected')
        research.gateway = SimpleNamespace(policy_sha256='1'*64, index_sha256='3'*64)
        with self.assertRaisesRegex(StudyServiceError, 'original provider identity'):
            self.service.run_step(value['plan']['sha256'], SimpleNamespace(configuration=configuration),
                                  budget=None, readiness=lambda *args: self.fail('No execution expected'),
                                  research=research)
        self.assertEqual(self.learning.calls, 0)
        self.assertEqual(self.inputs, [])


class StoredLearningReuseIntegrationTests(unittest.TestCase):
    def test_original_store_snapshot_is_reused_without_new_learning_calls(self):
        from tests import test_learning_reuse as fixtures
        from v3.real_research import RealResearchStore
        fixture = fixtures.LearningReuseTests()
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        first = fixture.learn()
        target = fixture.studies.create({'title': 'Another diagnostic comparison', 'package_id': fixture.package.name,
                    'task_type': 'diagnosis', 'question': 'What explains this reviewed event?', 'forecast_horizon': None})
        lineage = fixture.reuse.create(target, fixture.store, source_plan_id=fixture.source_plan['plan_id'],
                                       mode='frozen_snapshot', starting_version_id=first['knowledge']['version_id'])
        source = RealResearchStore(fixture.package)
        task = source.list_tasks()[0]
        candidate = source.review_task(task['task_id'])
        source.approve_task(task['task_id'], {'reviewer': 'Fixture only', 'start': 0,
            'end': len(candidate['candidate_text']), 'cause_leakage_checked': True,
            'outcome_leakage_checked': True, 'timing_checked': True, 'timing_basis': 'Invented observations'})
        calls_before = len(fixture.calls)
        seen = []
        def engine(narrative, **kwargs):
            seen.append(kwargs)
            return {'status': 'completed', 'after': {'text': 'Invented result.'}}
        service = StudyService(fixture.root/'execution', fixture.studies, fixture.store, source,
                               engine_runner=engine, learning_reuse=fixture.reuse)
        settings = {'mode': 'offline', 'task_scope': 'reviewed_tasks_only', 'shared_references': [],
                    'source_policy_sha256': '1'*64, 'shared_model_sha256': '2'*64,
                    'learning_lineage_id': lineage['sha256']}
        prepared = service.prepare(target['study_id'], fixture.source_plan['plan_id'], settings)
        self.assertEqual(prepared['plan']['plan']['learning_reports'], [])
        for _ in range(3):
            result = service.run_step(prepared['plan']['sha256'], ScriptedProviders(), budget=None,
                                      readiness=lambda *args: {'ready': True, 'reasons': []})
        self.assertEqual(result['state']['status'], 'completed')
        self.assertEqual(len(fixture.calls), calls_before)
        self.assertNotIn('historical_knowledge', seen[0])
        self.assertEqual(seen[1]['historical_knowledge']['knowledge_version'], first['knowledge']['version_id'])
        self.assertEqual(result['learning_reuse']['effective_reports'], 1)
        self.assertFalse(result['learning_reuse']['full_history_completed'])
