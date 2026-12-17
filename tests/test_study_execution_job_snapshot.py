"""Status concurrency checks with local invented state; no providers or files."""
from copy import deepcopy
from types import SimpleNamespace
import threading
import unittest

from v3.study_execution_jobs import StudyExecutionJobs


class ExecutionJobSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.value = {
            'binding': {'study_id': 'study'},
            'state': {'status': 'running', 'learning_index': 0, 'task_index': 0,
                      'in_flight': {'phase': 'predict', 'pair_id': 'pair',
                                    'arm': 'with_history'}},
            'pairs': [], 'raw_runs': [],
            'learning': {'progress': {'unconfirmed_calls': 0}},
        }
        self.service = SimpleNamespace(
            status=lambda plan: deepcopy(self.value),
            runner=SimpleNamespace(get_plan=lambda plan: {
                'plan': {'learning_reports': [], 'tasks': ['task']}}))
        self.jobs = StudyExecutionJobs(lambda: self.service, threading.Lock(),
                                      None, None)

    def test_completion_cannot_turn_a_stale_active_snapshot_into_unknown_call(self):
        captured = threading.Event()
        return_snapshot = threading.Event()
        finish = threading.Event()
        self.addCleanup(return_snapshot.set)
        self.addCleanup(finish.set)
        original_status = self.service.status

        def paused_status(plan):
            snapshot = original_status(plan)
            captured.set()
            if not return_snapshot.wait(3):
                raise AssertionError('Test did not release status snapshot')
            return snapshot

        def complete_worker():
            if not finish.wait(3):
                return
            self.value['state'].update(status='completed', task_index=1,
                                       in_flight=None)
            with self.jobs.lock:
                self.jobs.active.pop('plan', None)

        worker = threading.Thread(target=complete_worker)
        self.jobs.active['plan'] = worker
        worker.start()
        self.service.status = paused_status
        results, errors = [], []

        def read_status():
            try:
                results.append(self.jobs.status('study', 'plan'))
            except Exception as exc:
                errors.append(exc)

        reader = threading.Thread(target=read_status)
        reader.start()
        try:
            self.assertTrue(captured.wait(1))
            finish.set()
            # Force cleanup ahead of snapshot projection when the job lock is
            # unheld. With the fix, cleanup waits for coherent projection.
            acquired = self.jobs.lock.acquire(blocking=False)
            if acquired:
                self.jobs.lock.release()
                worker.join(3)
                self.assertFalse(worker.is_alive())
        finally:
            return_snapshot.set()
            reader.join(3)
            worker.join(3)
            self.service.status = original_status
        self.assertFalse(reader.is_alive())
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        result = results[0]
        self.assertIn((result['execution']['active'], result['progress']['status']),
                      ((True, 'running'), (False, 'completed')))
        self.assertEqual(result['progress']['unconfirmed_calls'], 0)
        self.assertNotEqual(result['progress']['confirmation_status'],
                            'needs_confirmation')
        complete = self.jobs.status('study', 'plan')
        self.assertFalse(complete['execution']['active'])
        self.assertEqual(complete['progress']['status'], 'completed')
        self.assertEqual(complete['progress']['confirmation_status'], 'clear')

    def test_genuinely_interrupted_unsaved_operation_stays_unconfirmed(self):
        self.value['state']['status'] = 'failed'
        result = self.jobs.status('study', 'plan')
        self.assertFalse(result['execution']['active'])
        self.assertEqual(result['progress']['confirmation_status'],
                         'needs_confirmation')
        self.assertEqual(result['progress']['unconfirmed_calls'], 1)
        self.assertFalse(result['progress']['unconfirmed_call_count_exact'])
        self.assertEqual(result['progress']['unconfirmed_operation'],
                         self.value['state']['in_flight'])
        self.assertEqual(self.value['state']['in_flight']['phase'], 'predict')

    def test_saved_result_pending_checkpoint_is_not_an_unknown_call(self):
        self.value['pairs'] = [{'pair': {'pair_id': 'pair'},
                                'predictions': {'with_history': {}},
                                'evaluated': False}]
        result = self.jobs.status('study', 'plan')
        self.assertEqual(result['progress']['confirmation_status'],
                         'saved_result_pending_checkpoint')
        self.assertEqual(result['progress']['unconfirmed_calls'], 0)
        self.assertIsNotNone(self.value['state']['in_flight'])

    def test_unanswered_learning_receipts_remain_held_without_inflight_operation(self):
        self.value['state'].update(status='failed', in_flight=None)
        self.value['learning']['progress']['unconfirmed_calls'] = 2
        result = self.jobs.status('study', 'plan')
        self.assertEqual(result['progress']['confirmation_status'],
                         'needs_confirmation')
        self.assertEqual(result['progress']['unconfirmed_calls'], 2)
        self.assertTrue(result['progress']['unconfirmed_call_count_exact'])
        self.assertEqual(result['progress']['unconfirmed_operation_count'], 0)


if __name__ == '__main__':
    unittest.main()
