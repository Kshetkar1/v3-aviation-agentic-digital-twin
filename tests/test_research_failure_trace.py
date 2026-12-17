"""Failure provenance checks use invented responses and no network."""
import unittest
from v3.engine import RunError, ScriptedProviders, demo, run
from v3.providers import ProviderError


class PlanFailure(ValueError):
    def __init__(self):
        super().__init__('The specialist research plan exceeded its source limit.')
        self.planning_receipt = {'request': {'role': 'electrical', 'request_sha256': 'a'*64},
            'response': {'model': 'fixture', 'usage': {'input_tokens': 12, 'output_tokens': 3},
                         'response_sha256': 'b'*64}}
        self.reason_code = 'source_limit_exceeded'
        self.private_plan_id = 'c'*32


class ResearchFailureTraceTests(unittest.TestCase):
    def test_rejected_plan_keeps_usage_and_does_not_blame_previous_routing(self):
        calls = []
        def research(role, context):
            calls.append(role)
            raise PlanFailure()
        with self.assertRaisesRegex(RunError, 'source limit') as caught:
            run(demo()['narrative'], providers=ScriptedProviders(), research=research)
        result = caught.exception.partial
        self.assertEqual(len(calls), 1)
        self.assertEqual([e['status'] for e in result['events'] if e['stage']=='coordinate'], ['completed', 'completed'])
        failure = result['events'][-1]
        self.assertEqual((failure['stage'], failure['status']), ('source_research_plan', 'failed'))
        self.assertEqual(failure['output']['provider']['usage'], {'input_tokens':12, 'output_tokens':3})
        self.assertEqual(failure['output']['private_plan_id'], 'c'*32)
        self.assertEqual(failure['output']['reason_code'], 'source_limit_exceeded')
        self.assertFalse(result['assessments'])
        self.assertFalse(result['rankings'])
        self.assertFalse(any(e['stage']=='bayesian' for e in result['events']))

    def test_bad_retrieval_result_is_its_own_failure_not_a_coordinator_rejection(self):
        with self.assertRaisesRegex(RunError, 'unknown or missing fields') as caught:
            run(demo()['narrative'], providers=ScriptedProviders(), research=lambda *_: {})
        result = caught.exception.partial
        self.assertEqual(result['events'][-1]['stage'], 'source_research')
        self.assertEqual(result['events'][-1]['status'], 'failed')
        self.assertTrue(all(e['status']=='completed' for e in result['events'] if e['stage']=='coordinate'))


    def test_provider_failure_preserves_safe_usage_and_request_identity(self):
        def research(*_):
            error = ProviderError('Invented provider failure')
            error.request = {'text':'PRIVATE_FIXTURE_QUERY'}
            error.response = {'model':'fixture','usage':{'input_tokens':6,'output_tokens':2},
                              'text':'PRIVATE_FIXTURE_RESPONSE'}
            raise error
        with self.assertRaises(RunError) as caught:
            run(demo()['narrative'], providers=ScriptedProviders(), research=research)
        event=caught.exception.partial['events'][-1]
        self.assertEqual(event['output']['provider']['usage']['input_tokens'],6)
        self.assertIn('request_sha256',event['input'])
        self.assertNotIn('PRIVATE_FIXTURE',str(event))

    def test_retrieval_failure_is_attributed_to_research_not_planning(self):
        def research(*_):
            error=PlanFailure();error.reason_code='source_retrieval_failed';raise error
        with self.assertRaises(RunError) as caught:
            run(demo()['narrative'], providers=ScriptedProviders(), research=research)
        self.assertEqual(caught.exception.partial['events'][-1]['stage'],'source_research')


if __name__ == '__main__':
    unittest.main()
