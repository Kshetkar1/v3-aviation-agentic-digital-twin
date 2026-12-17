from copy import deepcopy
import unittest
import tempfile
from pathlib import Path

from scripts.prepare_sol_budget_pilot import select_settings, DISCOVERY_INVOCATION_CAP, ACTUAL_SEARCH_CREDIT_CAP


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.plan = {'tasks': [{'task_id': f'task-{i}'} for i in range(7)],
            'shared_settings': {'mode': 'live', 'task_scope': 'full_study',
               'task_model_bindings': {'task-0': {}, 'task-4': {}},
               'input_disposition_ids': {'task-0': 'old'},
               'semantic_evaluator': {'provider': 'openai', 'model_id': 'gpt-6.2-astra'}}}
        self.binding = {'approved_reviews': {f'task-{i}': 'hash' for i in range(7)},
                        'learning_lineage': {'mode': 'frozen_snapshot'}}
        self.original = {'models': {'astra': {'model_id': 'gpt-6.2-astra'},
                                    'fable': {'model_id': 'fable'}, 'jev': {'model_id': 'jev'}}}
        self.knowledge = {'processed_report_ids': list(range(100))}
    def test_select_exact_practice_and_next_three_without_mutation(self):
        before = deepcopy((self.plan, self.binding, self.original, self.knowledge))
        settings, candidate, tasks = select_settings(self.plan, self.binding, self.original, self.knowledge)
        self.assertEqual(settings['pilot_task_ids'], ['task-1', 'task-4', 'task-5', 'task-6'])
        self.assertEqual(candidate['models']['astra']['model_id'], 'gpt-6.2-sol')
        self.assertEqual(candidate['models']['fable'], self.original['models']['fable'])
        self.assertEqual(candidate['models']['jev'], self.original['models']['jev'])
        self.assertEqual(settings['semantic_evaluator']['model_id'], 'gpt-6.2-astra')
        self.assertEqual(settings['input_disposition_ids'], {})
        self.assertEqual(set(settings['task_model_bindings']), {'task-4'})
        self.assertEqual((self.plan, self.binding, self.original, self.knowledge), before)
    def test_cached_queries_can_exceed_paid_credit_count_without_more_backend_calls(self):
        from v3.source_gateway import FrozenSourceGateway
        from v3.source_discovery import RawSourceDiscovery
        from v3.search_cache import CachedSearchBackend
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / 'runtime'; root.mkdir()
            policy = {'schema_version': 1, 'sources': [], 'max_bytes': 10000, 'timeout_seconds': 10}
            index = {'schema_version': 1, 'coverage_status': 'reviewed', 'held_out': [],
                     'assigned_history': [], 'ambiguous_patterns': []}
            gateway = FrozenSourceGateway(policy, index, root=root / 'receipts')
            calls = []
            def backend(request):
                calls.append(request)
                return {'request_sha256': request['request_sha256'], 'results': []}
            cached = CachedSearchBackend(backend, root / 'cache', 'fixture-v1')
            discovery = RawSourceDiscovery(gateway, cached, 'fixture-v1',
                                            max_searches=DISCOVERY_INVOCATION_CAP, max_results=3)
            for _ in range(ACTUAL_SEARCH_CREDIT_CAP + 10):
                self.assertEqual(discovery.search('general', 'generic wing principles', 'without_history')['status'], 'completed')
            self.assertEqual(len(calls), 1)
            self.assertGreater(discovery.calls, ACTUAL_SEARCH_CREDIT_CAP)
    def test_reject_unreviewed_unavailable_or_nonfrozen_history(self):
        self.binding['approved_reviews'].pop('task-5')
        with self.assertRaises(ValueError): select_settings(self.plan, self.binding, self.original, self.knowledge)
        self.binding['approved_reviews']['task-5'] = 'hash'
        self.plan['tasks'][4]['input_disposition'] = {}
        with self.assertRaises(ValueError): select_settings(self.plan, self.binding, self.original, self.knowledge)
        self.plan['tasks'][4].pop('input_disposition')
        self.binding['learning_lineage']['mode'] = 'continuation'
        with self.assertRaises(ValueError): select_settings(self.plan, self.binding, self.original, self.knowledge)

if __name__ == '__main__': unittest.main()
