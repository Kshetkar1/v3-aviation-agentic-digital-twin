from copy import deepcopy
import unittest

from v3.study_service import validate_pilot_task_ids, StudyServiceError
from tests import test_study_service as fixture


class PilotSelectionTests(unittest.TestCase):
    def test_explicit_reviewed_subset_only(self):
        settings = {'task_scope': 'reviewed_tasks_only', 'pilot_task_ids': ['task-b', 'task-a']}
        self.assertEqual(validate_pilot_task_ids(settings, {'task-a', 'task-b', 'task-c'}), ['task-b', 'task-a'])
    def test_duplicate_unknown_oversized_or_full_scope_rejected(self):
        for ids, scope in [([], 'reviewed_tasks_only'), (['a', 'a'], 'reviewed_tasks_only'),
                           (['unknown'], 'reviewed_tasks_only'), (list('abcde'), 'reviewed_tasks_only'),
                           (['a'], 'full_study')]:
            with self.subTest(ids=ids, scope=scope), self.assertRaises(StudyServiceError):
                validate_pilot_task_ids({'pilot_task_ids': ids, 'task_scope': scope}, set('abcde'))
    def test_no_field_preserves_existing_behavior(self):
        self.assertIsNone(validate_pilot_task_ids({'task_scope': 'full_study'}, []))


class PilotServiceTests(unittest.TestCase):
    def setUp(self):
        fixture.StudyServiceTests.setUp(self)
    def test_new_plan_records_subset_without_changing_source_inventory(self):
        original_settings = deepcopy(self.settings)
        settings = dict(self.settings, task_scope='reviewed_tasks_only', pilot_task_ids=['task-example'])
        prepared = self.service.prepare('study', 'learn-id', settings)
        plan = prepared['plan']['plan']
        self.assertEqual([t['task_id'] for t in plan['tasks']], ['task-example'])
        self.assertEqual(plan['shared_settings']['pilot_task_ids'], ['task-example'])
        self.assertEqual(self.settings, original_settings)
        self.assertEqual(self.source.reference_reads, 0)
        self.service._validated_execution(prepared['plan']['sha256'])
    def test_subset_keeps_source_order_and_full_inventory(self):
        inventory = [{'task_id': name, 'review_status': 'approved', 'event_date': '2000-01-01'}
                     for name in ('task-a', 'task-b', 'task-c')]
        self.source.list_tasks = lambda: deepcopy(inventory)
        settings = dict(self.settings, task_scope='reviewed_tasks_only', pilot_task_ids=['task-c', 'task-a'])
        prepared = self.service.prepare('study', 'learn-id', settings)
        self.assertEqual([t['task_id'] for t in prepared['plan']['plan']['tasks']], ['task-a', 'task-c'])
        self.assertEqual(len(self.source.list_tasks()), 3)
        self.service._validated_execution(prepared['plan']['sha256'])
    def test_unreviewed_selection_fails_before_answer_access(self):
        settings = dict(self.settings, task_scope='reviewed_tasks_only', pilot_task_ids=['unknown'])
        with self.assertRaises(StudyServiceError): self.service.prepare('study', 'learn-id', settings)
        self.assertEqual(self.source.reference_reads, 0)

if __name__ == '__main__': unittest.main()
