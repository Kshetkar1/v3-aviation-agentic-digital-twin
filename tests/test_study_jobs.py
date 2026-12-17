from copy import deepcopy
import threading
import unittest

from v3.study_jobs import StudyJobError, StudyLearningJobs


class FakeLearningStore:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.stopped = False
        self.calls = []
        self.fail = False
        self.value = {'plan': {'study_id': 's', 'model_identity': {
            'actor': 'astra', 'provider': 'openai', 'model_id': 'test-model'}},
            'progress': {'status': 'ready'}, 'knowledge': {}}

    def status(self, plan_id):
        return deepcopy(self.value)

    def request_stop(self, plan_id):
        self.stopped = True
        self.value['progress']['status'] = 'stopping'

    def run_next(self, plan_id, call, **kwargs):
        self.calls.append(kwargs)
        self.value['progress']['status'] = 'running'
        self.started.set()
        if not self.release.wait(3):
            raise AssertionError('Test did not release learning worker')
        if self.fail:
            raise RuntimeError('PRIVATE_PROVIDER_DETAILS')
        self.value['progress']['status'] = 'cancelled' if self.stopped else 'completed'
        return deepcopy(self.value)


class StudyJobTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeLearningStore()
        self.capacity = threading.Lock()
        self.provider = type('Provider', (), {'configuration': {'models': {'astra': {
            'provider': 'openai', 'model_id': 'test-model'}}}, 'complete': lambda *a: None})()
        self.jobs = StudyLearningJobs(lambda: self.store, lambda: self.provider, self.capacity)
        self.addCleanup(self.store.release.set)

    def finish(self):
        with self.jobs.lock:
            threads = list(self.jobs.active.values())
        self.store.release.set()
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())

    def test_explicit_start_returns_immediate_status_and_releases_capacity_after_completion(self):
        self.assertEqual(self.store.calls, [])
        response = self.jobs.start('s', 'p', max_reports=2)
        self.assertTrue(response['execution']['active'])
        self.assertEqual(response['progress']['status'], 'running')
        self.assertTrue(self.store.started.wait(1))
        self.assertTrue(self.capacity.locked())
        self.assertEqual(self.store.calls, [{'max_reports': 2, 'resume': False, 'retry_unconfirmed': False}])
        self.finish()
        self.assertFalse(self.capacity.locked())
        self.assertEqual(self.jobs.status('s', 'p')['progress']['status'], 'completed')

    def test_busy_or_cross_study_actions_do_not_start_more_calls(self):
        with self.assertRaises(StudyJobError):
            self.jobs.start('another-study', 'p')
        self.jobs.start('s', 'p')
        self.assertTrue(self.store.started.wait(1))
        with self.assertRaises(StudyJobError):
            self.jobs.start('s', 'p')
        with self.assertRaises(StudyJobError):
            self.jobs.start('s', 'another-plan')
        self.assertEqual(len(self.store.calls), 1)
        self.finish()

    def test_stop_preserves_active_worker_until_it_acknowledges_cancellation(self):
        self.jobs.start('s', 'p')
        self.assertTrue(self.store.started.wait(1))
        stopped = self.jobs.stop('s', 'p')
        self.assertTrue(stopped['execution']['active'])
        self.assertEqual(stopped['progress']['status'], 'stopping')
        self.finish()
        self.assertEqual(self.jobs.status('s', 'p')['progress']['status'], 'cancelled')
        self.assertEqual(len(self.store.calls), 1)

    def test_completion_cannot_mix_inactive_worker_with_stale_running_snapshot(self):
        self.jobs.start('s', 'p')
        self.assertTrue(self.store.started.wait(1))
        with self.jobs.lock:
            worker = self.jobs.active['p']
        captured = threading.Event()
        return_snapshot = threading.Event()
        self.addCleanup(return_snapshot.set)
        original_status = self.store.status

        def paused_status(plan_id):
            snapshot = original_status(plan_id)
            captured.set()
            if not return_snapshot.wait(3):
                raise AssertionError('Test did not release saved status snapshot')
            return snapshot

        self.store.status = paused_status
        results, errors = [], []

        def read_status():
            try:
                results.append(self.jobs.status('s', 'p'))
            except Exception as exc:
                errors.append(exc)

        reader = threading.Thread(target=read_status)
        reader.start()
        try:
            self.assertTrue(captured.wait(1))
            self.store.release.set()
            # If status does not own the job lock, force completion before
            # returning its stale store snapshot. Otherwise completion must
            # wait until that snapshot and active membership are assembled.
            acquired = self.jobs.lock.acquire(blocking=False)
            if acquired:
                self.jobs.lock.release()
                worker.join(3)
                self.assertFalse(worker.is_alive())
        finally:
            return_snapshot.set()
            reader.join(3)
            worker.join(3)
            self.store.status = original_status
        self.assertFalse(reader.is_alive())
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        result = results[0]
        self.assertIn((result['execution']['active'], result['progress']['status']),
                      ((True, 'running'), (False, 'completed')))
        finished = self.jobs.status('s', 'p')
        self.assertFalse(finished['execution']['active'])
        self.assertEqual(finished['progress']['status'], 'completed')
        self.assertFalse(self.capacity.locked())

    def test_invalid_limits_and_changed_models_do_not_execute(self):
        for n in (True, 0, 21, 1.5, '2'):
            with self.assertRaises(StudyJobError):
                self.jobs.start('s', 'p', max_reports=n)
        self.provider.configuration['models']['astra']['model_id'] = 'changed-model'
        with self.assertRaises(StudyJobError):
            self.jobs.start('s', 'p')
        self.assertEqual(self.store.calls, [])
        self.assertFalse(self.capacity.locked())

    def test_unexpected_failure_is_sanitized_and_does_not_retry(self):
        self.store.fail = True
        self.jobs.start('s', 'p')
        self.assertTrue(self.store.started.wait(1))
        self.finish()
        result = self.jobs.status('s', 'p')
        self.assertNotIn('PRIVATE_PROVIDER_DETAILS', str(result))
        self.assertIsNotNone(result['execution']['error'])
        self.assertEqual(len(self.store.calls), 1)
        self.assertFalse(self.capacity.locked())

    def test_continuous_replay_advances_only_after_successful_checkpoints(self):
        def next_batch(plan_id, call, **kwargs):
            self.store.calls.append(kwargs)
            self.store.value['progress']['status'] = 'completed_batch' if len(self.store.calls) < 3 else 'learning_complete'
            return deepcopy(self.store.value)
        self.store.run_next = next_batch
        self.jobs.start('s', 'p', continuous=True, resume=True, retry_unconfirmed=True)
        self.finish()
        self.assertEqual(len(self.store.calls), 3)
        self.assertTrue(self.store.calls[0]['retry_unconfirmed'])
        self.assertFalse(self.store.calls[1]['retry_unconfirmed'])
        self.assertFalse(self.store.calls[1]['resume'])
        self.assertEqual(self.jobs.status('s', 'p')['progress']['status'], 'learning_complete')


if __name__ == '__main__':
    unittest.main()
