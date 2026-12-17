"""Source revalidation and provider dispatch share the existing capacity lock."""
import unittest
from unittest.mock import patch

from tests import test_model_workbench_api as fixtures
import server


class ParameterElicitLockTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.ModelWorkbenchAPITests('test_explicit_elicitation_update_admission_and_reload')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        _,self.prepared=self.fixture.prepare()
        self.fixture.budget()

    def test_guard_and_provider_constructed_under_lock(self):
        order=[]
        def guard(prepared):
            order.append(('guard',server.RUN_LOCK.locked()))
            code,_=self.fixture.request('/api/settings',{})
            self.assertEqual(code,409)
            return {'status':'allowed'}
        def provider(**kwargs):
            order.append(('provider',server.RUN_LOCK.locked()))
            return fixtures.Provider()
        with patch('server.parameter_source_guard',side_effect=guard),patch('v3.providers.LiveProviders',side_effect=provider):
            code,_=self.fixture.request('/api/models/preparations/'+self.prepared['sha256']+'/elicit',{})
        self.assertEqual(code,200)
        self.assertEqual(order,[('guard',True),('provider',True)])
        self.assertFalse(server.RUN_LOCK.locked())

    def test_guard_failure_never_constructs_provider_and_releases_lock(self):
        def guard(prepared):
            self.assertTrue(server.RUN_LOCK.locked())
            raise ValueError('Invented source revision changed')
        with patch('server.parameter_source_guard',side_effect=guard),patch('v3.providers.LiveProviders') as provider:
            code,result=self.fixture.request('/api/models/preparations/'+self.prepared['sha256']+'/elicit',{})
        self.assertEqual(code,400)
        provider.assert_not_called()
        self.assertFalse(server.RUN_LOCK.locked())
