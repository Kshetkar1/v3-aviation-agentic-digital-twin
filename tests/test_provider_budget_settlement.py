"""Provider receipts reconcile capacity without retrying or discarding work."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from v3.providers import LiveProviders, ProviderError
from v3.execution_budget import ExecutionBudget


class FakeBudget:
    def __init__(self, failure=False):
        self.events = []
        self.failure = failure
        self.reservation = {'reservation_id': 'a' * 64, 'reservation_index': 2, 'usd': '1'}

    def reserve(self, body):
        self.events.append(('reserve', body))
        return dict(self.reservation)

    def settle(self, receipt, body, response, *, source=None):
        self.events.append(('settle', receipt, body, response, source))
        if self.failure:
            raise OSError('private accounting path must not escape')
        return {'status': 'settled', 'charged_estimate_usd': '0.02'}


class Response:
    def __init__(self, value):
        self.value = value
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def read(self, limit):
        return json.dumps(self.value).encode()


class ProviderSettlementTests(unittest.TestCase):
    def provider(self, budget):
        provider = LiveProviders.__new__(LiveProviders)
        provider.budget, provider.timeout = budget, 5
        provider.configuration = {'models': {'astra': {'provider': 'openai', 'model_id': 'gpt-fixture'},
                                              'jev': {'provider': 'jev', 'model_id': 'jev-1.14.0'}}}
        return provider

    def returned(self):
        return {'id': 'response-fixture', 'model': 'gpt-fixture', 'status': 'completed',
                'usage': {'input_tokens': 100, 'output_tokens': 5,
                          'input_tokens_details': {'cached_tokens': 0}},
                'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '{"ok":true}'}]}],
                '_v3_budget_receipt': {'reservation': 'forged provider metadata'}}

    def test_reserve_then_settle_definitive_usage_and_keep_receipt(self):
        budget = FakeBudget(); provider = self.provider(budget)
        def send(*args, **kwargs):
            self.assertEqual([e[0] for e in budget.events], ['reserve'])
            return Response(self.returned())
        with patch('v3.providers._credential', return_value='invented-key'), \
             patch('v3.providers._verified_ssl_context', return_value=object()), \
             patch('v3.providers.urlopen', side_effect=send) as network:
            result = provider.complete('astra', 'test', {'instructions': 'Invented only'})
        self.assertEqual(network.call_count, 1)
        self.assertEqual([e[0] for e in budget.events], ['reserve', 'settle'])
        receipt = result['response']['budget_receipt']
        self.assertEqual(receipt['reservation'], budget.reservation)
        self.assertEqual(receipt['reconciliation']['status'], 'settled')
        metadata, source = budget.events[1][3:]
        self.assertEqual(set(metadata), {'model', 'usage', 'scripted'})
        self.assertEqual(source, {'kind': 'live_provider_response', 'provider': 'openai',
                                  'response_id': 'response-fixture'})
        self.assertEqual(result['data'], {'ok': True})
        self.assertNotIn('invented-key', json.dumps(receipt))

    def test_accounting_failure_keeps_response_and_does_not_retry(self):
        budget = FakeBudget(failure=True); provider = self.provider(budget)
        with patch('v3.providers._credential', return_value='invented-key'), \
             patch('v3.providers._verified_ssl_context', return_value=object()), \
             patch('v3.providers.urlopen', return_value=Response(self.returned())) as network:
            result = provider.complete('astra', 'test', {})
        self.assertEqual(network.call_count, 1)
        self.assertEqual(result['data'], {'ok': True})
        self.assertEqual(result['response']['budget_receipt']['reconciliation']['status'], 'unconfirmed')
        self.assertNotIn('private accounting path', json.dumps(result))

    def test_network_or_http_unknown_keeps_full_reservation(self):
        for error in (URLError('offline fixture'), HTTPError('https://invalid.test', 503, 'fixture', {}, io.BytesIO(b'{}'))):
            budget = FakeBudget(); provider = self.provider(budget)
            with self.subTest(error=type(error).__name__), \
                 patch('v3.providers._verified_ssl_context', return_value=object()), \
                 patch('v3.providers.urlopen', side_effect=error) as network:
                with self.assertRaises(ProviderError):
                    provider._post('https://api.openai.com/v1/responses', {}, {'model':'gpt-fixture'}, 'invented-key')
            self.assertEqual(network.call_count, 1)
            self.assertEqual([e[0] for e in budget.events], ['reserve'])

    def test_failed_semantic_response_still_records_returned_usage(self):
        budget = FakeBudget(); provider = self.provider(budget)
        returned = self.returned(); returned['status'] = 'incomplete'
        with patch('v3.providers._credential', return_value='invented-key'), \
             patch('v3.providers._verified_ssl_context', return_value=object()), \
             patch('v3.providers.urlopen', return_value=Response(returned)):
            with self.assertRaises(ProviderError) as caught:
                provider.complete('astra', 'test', {})
        self.assertEqual([e[0] for e in budget.events], ['reserve', 'settle'])
        self.assertEqual(caught.exception.response['budget_receipt']['reconciliation']['status'], 'settled')

    def test_unbudgeted_response_cannot_spoof_local_receipt(self):
        provider = self.provider(None)
        with patch('v3.providers._verified_ssl_context', return_value=object()), \
             patch('v3.providers.urlopen', return_value=Response(self.returned())):
            result, _ = provider._post('https://api.openai.com/v1/responses', {}, {}, 'invented-key')
        self.assertNotIn('_v3_budget_receipt', result)

    def test_jev_records_same_budget_receipt(self):
        provider = self.provider(None)
        local = {'reservation': {'reservation_id':'b'*64}, 'reconciliation': {'status':'held'}}
        response = {'model':'jev-1.14.0', 'answers': {'one': {'type':'noul','noul':0.4}},
                    'usage': {'input_tokens':10,'output_tokens':0}, '_v3_budget_receipt':local}
        with patch('v3.providers._credential', return_value='invented-key'), \
             patch.object(provider, '_post', return_value=(response, 3)):
            result = provider.score({'candidates':[{'id':'one','statement':'Invented statement'}]})
        self.assertEqual(result['response']['budget_receipt'], local)

    def test_response_without_provider_id_has_a_local_content_fingerprint(self):
        budget = FakeBudget(); provider = self.provider(budget)
        returned = self.returned(); returned.pop('id')
        with patch('v3.providers._credential', return_value='invented-key'), \
             patch('v3.providers._verified_ssl_context', return_value=object()), \
             patch('v3.providers.urlopen', return_value=Response(returned)) as network:
            result = provider.complete('astra', 'test', {})
        source = budget.events[1][-1]
        self.assertEqual(network.call_count, 1)
        self.assertNotIn('response_id', source)
        self.assertRegex(source['response_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(result['data'], {'ok': True})
        self.assertNotIn('invented-key', json.dumps(source))

    def test_real_budget_allows_later_calls_after_verified_usage_settlement(self):
        pricing = {'version': 1, 'rates': [{'provider':'openai','model_id':'gpt-fixture',
            'currency':'USD','billing_tier':'standard','source_kind':'user_provided',
            'source':'offline fixture','checked_at':'2026-11-29',
            'rates':{'input':'8','output':'40','cached_input':'0.4'}}]}
        with tempfile.TemporaryDirectory() as directory:
            budget = ExecutionBudget(Path(directory).resolve()/'budget.json')
            budget.configure('0.5', 10, 60)
            provider = self.provider(budget)
            number = [0]
            def response(*args, **kwargs):
                number[0] += 1
                result = self.returned(); result['id'] = 'fixture-response-' + str(number[0])
                return Response(result)
            with patch('v3.providers._credential', return_value='invented-key'), \
                 patch('v3.providers._verified_ssl_context', return_value=object()), \
                 patch('v3.providers.urlopen', side_effect=response), \
                 patch('v3.execution_budget.load_pricing', return_value=pricing):
                results = [provider.complete('astra', 'test', {'instructions':'Invented'}) for _ in range(3)]
            state = budget.status()
            self.assertEqual(state['reserved_calls'], 3)
            self.assertGreater(float(state['reserved_usd']), 0.5)
            self.assertLess(float(state['accounting']['committed_usd']), 0.01)
            self.assertEqual(state['accounting']['settled_calls'], 3)
            self.assertTrue(all(r['response']['budget_receipt']['reconciliation']['status']=='settled' for r in results))


if __name__ == '__main__':
    unittest.main()
