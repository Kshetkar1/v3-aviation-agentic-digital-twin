"""HTTP prognosis scoring action only; invented service, no provider/outcome reads."""
import unittest
from unittest.mock import patch
from tests import test_typed_pilot as fixtures


class PrognosisEvaluationRouteTests(unittest.TestCase):
    def setUp(self):
        self.api=fixtures.TypedPilotAPITests();self.api.setUp();self.addCleanup(self.api.doCleanups)

    def test_empty_explicit_action_and_reject_client_reference(self):
        path=self.api.path+'/attempts/'+'a'*32+'/evaluate-prognosis'
        service=self.api.fixture.service
        import server
        def guarded(*args):
            self.assertTrue(server.RUN_LOCK.locked())
            return {'status':'evaluated'}
        with patch.object(service,'evaluate_prognosis',side_effect=guarded,create=True) as evaluate:
            self.assertEqual(self.api.request(path,{})[0],200)
            evaluate.assert_called_once_with(self.api.fixture.pilot_id,'a'*32)
            evaluate.reset_mock()
            for body in ({'outcome':True},{'reference':{'expected':1}},{'retry_failed':True}):
                self.assertEqual(self.api.request(path,body)[0],400)
            self.assertEqual(self.api.request(path,{},origin='https://untrusted.invalid')[0],403)
            evaluate.assert_not_called()
