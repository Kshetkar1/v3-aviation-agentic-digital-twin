from copy import deepcopy
import unittest
from unittest.mock import patch
from v3.providers import LiveProviders, ProviderError
from v3.parameters import parameter_questions
from tests.test_model_parameters import contract, context

class ParameterProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = LiveProviders.__new__(LiveProviders)
        self.provider.configuration = {'models': {'jev': {'model_id': 'jev-1.14.0'}}}
        self.q = parameter_questions(contract(), context())[0]
    def answer(self, value):
        return {'model': 'jev-1.14.0','answers': {self.q['question_id']: {'type':'noul','noul':value}}}, 1
    def test_named_parameter_is_not_candidate_ranking(self):
        with patch('v3.providers._credential',return_value='unit-only'), patch.object(self.provider,'_post',return_value=self.answer(.27)) as post:
            result=self.provider.binary_probability(self.q)
        self.assertEqual(result['probability'],.27)
        body=post.call_args.args[2]
        self.assertEqual(set(body['questions']),{self.q['question_id']})
        self.assertNotIn('rankings',result)
        self.assertNotIn('unit-only',str(result))
    def test_rejects_missing_or_current_case_context_before_call(self):
        for q in [{}, {**self.q,'current_narrative':'not allowed'}]:
            with patch('v3.providers._credential',side_effect=AssertionError('must validate before secrets')):
                with self.assertRaises(ProviderError):self.provider.binary_probability(q)
    def test_invalid_values_never_fall_back(self):
        for value in [None,True,-.1,1.1,float('nan')]:
            with patch('v3.providers._credential',return_value='unit-only'), patch.object(self.provider,'_post',return_value=self.answer(value)):
                with self.assertRaises(ProviderError):self.provider.binary_probability(self.q)
    def test_missing_answer_is_rejected(self):
        with patch('v3.providers._credential',return_value='unit-only'), patch.object(self.provider,'_post',return_value=({'model':'jev-1.14.0','answers':{}},1)):
            with self.assertRaises(ProviderError):self.provider.binary_probability(self.q)
    def test_changed_context_or_current_case_source_fails_before_credential_access(self):
        changed = deepcopy(self.q)
        changed['source_context']['sources'][0]['text'] = 'different'
        current = deepcopy(self.q)
        current['source_context']['sources'][0]['kind'] = 'current_observation'
        missing = deepcopy(self.q)
        missing.pop('source_context')
        for value in [changed, current, missing]:
            with patch('v3.providers._credential',side_effect=AssertionError('must validate first')):
                with self.assertRaises(ProviderError):self.provider.binary_probability(value)
