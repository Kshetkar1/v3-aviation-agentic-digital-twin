"""HTTP wiring uses isolated invented records and never contacts providers."""
import json
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import server
from v3.study_jobs import StudyLearningJobs
from tests import test_study_learning as learning_fixture


class StudyLearningAPITests(unittest.TestCase):
    def setUp(self):
        self.fixture = learning_fixture.StudyLearningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.started = threading.Event()
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        outer = self
        class Provider:
            configuration = {'models': {'astra': {
                'provider': 'fixture-only', 'model_id': 'fixture-model'}}}
            def complete(self, actor, stage, task):
                outer.started.set()
                if not outer.release.wait(3):
                    raise AssertionError('Test did not release provider fixture')
                return outer.fixture.call(actor, stage, task)
        self.jobs = StudyLearningJobs(lambda: self.fixture.store, Provider, server.RUN_LOCK)
        self.patches = [patch.object(server, 'study_store', return_value=self.fixture.studies),
                        patch.object(server, 'study_learning_store', return_value=self.fixture.store),
                        patch.object(server, 'study_learning_jobs', return_value=self.jobs),
                        patch('v3.providers.model_configuration', return_value=Provider.configuration)]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)
        self.http = server.make_server(0)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.base = 'http://127.0.0.1:' + str(self.http.server_port)
        self.root = '/api/studies/' + self.fixture.study['study_id'] + '/learning'

    def close(self):
        self.release.set()
        with self.jobs.lock:
            active = list(self.jobs.active.values())
        for t in active: t.join(3)
        self.http.shutdown(); self.http.server_close(); self.thread.join(3)

    def request(self, path, body=None, headers=None):
        h = {'Content-Type': 'application/json'} if body is not None else {}
        h.update(headers or {})
        req = Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers=h)
        try:
            with urlopen(req, timeout=5) as r: return r.status, json.load(r)
        except HTTPError as r:
            return r.code, json.load(r)

    def plan(self):
        code, result = self.request(self.root + '/plans', {})
        self.assertEqual(code, 201, result)
        self.assertEqual(result['progress']['status'], 'ready')
        self.assertFalse(self.fixture.calls)
        return self.root + '/' + result['plan']['plan_id']

    def join_job(self):
        with self.jobs.lock: active = list(self.jobs.active.values())
        self.release.set()
        for t in active: t.join(3); self.assertFalse(t.is_alive())

    def test_real_route_preparation_and_reads_do_not_run_models_or_expose_test_answers(self):
        path = self.plan()
        for p in [self.root + '/plans', path]:
            code, value = self.request(p)
            self.assertEqual(code, 200, value)
            self.assertNotIn('PRIVATE_TEST_CAUSE', json.dumps(value))
        self.assertFalse(self.fixture.calls)
        self.assertFalse(self.started.is_set())

    def test_async_stop_then_explicit_resume_reuses_completed_role(self):
        path = self.plan()
        code, value = self.request(path + '/start', {'max_reports': 1, 'resume': False})
        self.assertEqual(code, 202, value)
        self.assertTrue(value['execution']['active'])
        self.assertTrue(self.started.wait(1))
        self.assertEqual(self.request(path + '/stop', {})[0], 200)
        self.join_job()
        code, stopped = self.request(path)
        self.assertEqual(code, 200, stopped)
        self.assertEqual(stopped['progress']['status'], 'cancelled')
        self.assertEqual(len(self.fixture.calls), 1)
        code, value = self.request(path + '/start', {'max_reports': 1, 'resume': True})
        self.assertEqual(code, 202, value)
        self.join_job()
        result = self.request(path)[1]
        self.assertEqual(result['progress']['completed_reports'], 1)
        self.assertEqual(result['progress']['cached_calls'], 1)
        self.assertEqual(len(self.fixture.calls), 2)

    def test_invalid_requests_and_other_study_plan_are_rejected(self):
        path = self.plan()
        for body in [{'max_reports': True, 'resume': False}, {'max_reports': 1, 'resume': False, 'historical_reports': []}]:
            self.assertEqual(self.request(path + '/start', body)[0], 400)
        wrong = path.replace(self.fixture.study['study_id'], 'f' * 32)
        self.assertEqual(self.request(wrong)[0], 404)
        self.assertEqual(self.request(path + '/start', {'max_reports': 1, 'resume': False}, {'Origin': 'https://other.example'})[0], 403)
        self.assertFalse(self.started.is_set())

    def test_storage_uncertainty_is_reported_for_reconciliation(self):
        with patch.object(self.fixture.store, 'prepare', side_effect=OSError('PRIVATE_STORAGE_PATH')):
            code, result = self.request(self.root + '/plans', {})
        self.assertEqual(code, 503)
        self.assertEqual(result['execution_status'], 'unconfirmed')
        self.assertNotIn('PRIVATE_STORAGE_PATH', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
