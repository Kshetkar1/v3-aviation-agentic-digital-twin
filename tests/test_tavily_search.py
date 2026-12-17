import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from v3.source_gateway import _digest
from v3.search_budget import SearchCreditBudget
from v3.tavily_search import TavilySearchBackend, TavilySearchError, _send


class Guard:
    def reserve(self, value): return dict(value, status='reserved')
    def settle(self, value): return dict(value, status='settled')
    def hold(self, value): return dict(value, status='held')


class TavilySearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.budget = SearchCreditBudget(Path(self.tmp.name)/'budget.sqlite', dollar_guard=Guard())
        self.budget.configure(max_credits=2, usd_per_credit='0.008', authorization_id='test')
        self.request = dict(schema_version=1, query='aerodynamic stall principles', max_results=3)
        self.request['request_sha256'] = _digest(self.request)
        self.calls=[]
        self.response=dict(request_id='invented-request-1', usage={'credits':1}, results=[
            dict(url='https://example.com/theory', title='Theory', content='General principles.', score=0.9)])
    def key(self):
        self.calls.append('key')
        return 'invented-test-key'
    def send(self, body, key):
        self.calls.append(('send', copy.deepcopy(body)))
        self.assertEqual(key, 'invented-test-key')
        return copy.deepcopy(self.response)
    def backend(self):
        return TavilySearchBackend(self.budget, key_loader=self.key, sender=self.send)
    def enable(self): self.budget.set_enabled(True, authorization_id='test')
    def test_disabled_budget_never_reads_key_or_sends(self):
        with self.assertRaises(Exception): self.backend()(self.request)
        self.assertEqual(self.calls, [])
    def test_default_network_disabled_without_key_access(self):
        self.enable()
        with self.assertRaises(TavilySearchError):
            TavilySearchBackend(self.budget, key_loader=self.key)(self.request)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.budget.status()['committed_credits'], 0)
    def test_success_exact_wire_and_raw_normalization(self):
        self.enable()
        result=self.backend()(self.request)
        self.assertEqual(result, {'request_sha256':self.request['request_sha256'], 'results':[
            dict(url='https://example.com/theory',title='Theory',snippet='General principles.')]})
        wire=self.calls[1][1]
        self.assertEqual(wire['exclude_domains'], ['ntsb.gov'])
        self.assertEqual(wire['search_depth'], 'basic')
        for field in ('auto_parameters','include_answer','include_raw_content','include_images'):
            self.assertIs(wire[field], False)
        self.assertNotIn('include_domains', wire)
        self.assertNotIn('start_date', wire)
        self.assertEqual(self.budget.status()['unresolved'], 0)
    def test_missing_receipt_holds_and_blocks_retry(self):
        self.enable(); self.response.pop('usage')
        backend=self.backend()
        with self.assertRaises(TavilySearchError): backend(self.request)
        self.assertTrue(self.budget.status()['halted'])
        with self.assertRaises(Exception): backend(self.request)
        self.assertEqual(len(self.calls), 2)
    def test_extra_cost_retained(self):
        self.enable(); self.response['usage']['credits']=2
        with self.assertRaises(TavilySearchError): self.backend()(self.request)
        self.assertEqual(self.budget.status()['committed_credits'], 2)
    def test_oversize_retains_known_credits(self):
        self.enable(); self.response['usage']['credits']=3
        self.response['oversize']='x'*100001
        with self.assertRaises(TavilySearchError): self.backend()(self.request)
        self.assertEqual(self.budget.status()['committed_credits'], 3)
    def test_mutation_retains_known_credits(self):
        self.enable(); self.response['usage']['credits']=3
        def mutate(body,key):
            body['query']='changed'
            return self.response
        with self.assertRaises(TavilySearchError):
            TavilySearchBackend(self.budget, sender=mutate, key_loader=self.key)(self.request)
        self.assertEqual(self.budget.status()['committed_credits'], 3)
    def test_echoed_credential_is_not_released(self):
        self.enable(); self.response['results'][0]['content']='invented-test-key'
        with self.assertRaises(TavilySearchError): self.backend()(self.request)
        self.assertTrue(self.budget.status()['halted'])
    def test_exception_does_not_echo_key(self):
        self.enable()
        def fail(body,key): raise RuntimeError(key)
        with self.assertRaises(TavilySearchError) as error:
            TavilySearchBackend(self.budget, sender=fail, key_loader=self.key)(self.request)
        self.assertNotIn('invented-test-key', str(error.exception))
        self.assertIsNone(error.exception.__cause__)
        self.assertTrue(self.budget.status()['halted'])
    def test_key_failure_keeps_hold(self):
        self.enable()
        def fail(): raise RuntimeError('private error')
        with self.assertRaises(TavilySearchError):
            TavilySearchBackend(self.budget, sender=self.send, key_loader=fail)(self.request)
        self.assertTrue(self.budget.status()['halted'])
        self.assertEqual(self.calls, [])
    def test_request_mutation_holds(self):
        self.enable()
        def mutate(body,key):
            body['query']='changed'
            return self.response
        with self.assertRaises(TavilySearchError):
            TavilySearchBackend(self.budget, sender=mutate, key_loader=self.key)(self.request)
        self.assertTrue(self.budget.status()['halted'])
    def test_caller_request_mutation_holds(self):
        self.enable()
        def mutate(body,key):
            self.request['request_sha256']='changed'
            self.request['max_results']=5
            return self.response
        with self.assertRaises(TavilySearchError):
            TavilySearchBackend(self.budget, sender=mutate, key_loader=self.key)(self.request)
        self.assertTrue(self.budget.status()['halted'])
    def test_invalid_metadata_holds(self):
        self.enable(); self.response['results'][0]['content']=None
        with self.assertRaises(TavilySearchError): self.backend()(self.request)
        self.assertTrue(self.budget.status()['halted'])
    def test_case_query_blocked_before_admission(self):
        self.enable()
        for query in ['NTSB probable cause', 'accident July 10 1999', 'flight 123', 'N12345 inspection']:
            request=dict(self.request, query=query)
            request['request_sha256']=_digest({k:v for k,v in request.items() if k!='request_sha256'})
            with self.assertRaises(TavilySearchError): self.backend()(request)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.budget.status()['committed_credits'], 0)
    def test_diagnostics_key_failure_are_safe_and_readonly(self):
        self.enable()
        def fail(): raise RuntimeError('invented-secret-content')
        backend=TavilySearchBackend(self.budget, sender=self.send, key_loader=fail)
        with self.assertRaises(TavilySearchError): backend(self.request)
        self.assertEqual(backend.last_receipt['failure_code'], 'key_unavailable')
        self.assertIs(backend.last_receipt['request_sent'], False)
        snapshot=backend.last_receipt; snapshot['failure_code']='changed'
        self.assertEqual(backend.last_receipt['failure_code'], 'key_unavailable')
        self.assertNotIn('invented-secret-content', str(backend.last_receipt))
    def test_diagnostics_structured_http_error(self):
        self.enable()
        def fail(body,key):
            raise TavilySearchError(key, failure_code='http_error', phase='response', request_sent=True, status_code=401)
        backend=TavilySearchBackend(self.budget, sender=fail, key_loader=self.key)
        with self.assertRaises(TavilySearchError) as error: backend(self.request)
        self.assertEqual(backend.last_receipt['status_code'],401)
        self.assertEqual(backend.last_receipt['failure_code'],'http_error')
        self.assertNotIn('invented-test-key', str(error.exception))
    def test_sender_classifies_json_timeout_tls(self):
        import ssl
        for fault, expected in [(TimeoutError('secret'), 'timeout'), (ssl.SSLError('secret'), 'tls_error')]:
            with patch('v3.tavily_search.http.client.HTTPSConnection', side_effect=fault):
                with self.assertRaises(TavilySearchError) as error: _send({},'fake')
                self.assertEqual(error.exception.failure_code, expected)
                self.assertIs(error.exception.request_sent,False)
                self.assertNotIn('secret',str(error.exception))
        class Response:
            status=200
            def getheader(self,*args): return 'application/json'
            def read(self,n): return b'not json secret'
        class Connection:
            def request(self,*args,**kwargs): pass
            def getresponse(self): return Response()
            def close(self): pass
        with patch('v3.tavily_search.http.client.HTTPSConnection', return_value=Connection()):
            with self.assertRaises(TavilySearchError) as error: _send({},'fake')
            self.assertEqual(error.exception.failure_code,'invalid_json')
            self.assertEqual(error.exception.status_code,200)
            self.assertIs(error.exception.request_sent,True)
    def test_response_timeout_dispatch_is_unknown(self):
        class Connection:
            def request(self,*args,**kwargs): pass
            def getresponse(self): raise TimeoutError('private error')
            def close(self): pass
        with patch('v3.tavily_search.http.client.HTTPSConnection', return_value=Connection()):
            with self.assertRaises(TavilySearchError) as error: _send({},'fake')
            self.assertEqual(error.exception.failure_code,'timeout')
            self.assertIsNone(error.exception.request_sent)
            self.assertIsNone(error.exception.status_code)
    def test_injected_response_does_not_invent_http_status(self):
        self.enable()
        backend=self.backend()
        backend(self.request)
        self.assertIsNone(backend.last_receipt['status_code'])
        self.assertIs(backend.last_receipt['request_sent'],True)
    def test_receipt_diagnostics_have_observed_credits(self):
        self.enable(); self.response['usage']['credits']=3
        backend=self.backend()
        with self.assertRaises(TavilySearchError): backend(self.request)
        self.assertEqual(backend.last_receipt['failure_code'],'invalid_receipt')
        self.assertEqual(backend.last_receipt['observed_credits'],3)
    def test_sender_uses_shared_verified_tls_context(self):
        import ssl
        context=ssl.create_default_context()
        class Response:
            status=200
            def getheader(self,*args): return 'application/json'
            def read(self,n): return b'{}'
        class Connection:
            def request(self,*args,**kwargs): pass
            def getresponse(self): return Response()
            def close(self): pass
        with patch('v3.tavily_search._verified_ssl_context', return_value=context) as helper, patch(
                'v3.tavily_search.http.client.HTTPSConnection', return_value=Connection()) as connection:
            self.assertEqual(_send({},'fake'),{})
            helper.assert_called_once_with()
            self.assertIs(connection.call_args.kwargs['context'],context)
            self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
    def test_sender_refuses_insecure_tls_without_dispatch(self):
        import ssl
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname=False
        context.verify_mode=ssl.CERT_NONE
        with patch('v3.tavily_search._verified_ssl_context', return_value=context), patch(
                'v3.tavily_search.http.client.HTTPSConnection') as connection:
            with self.assertRaises(TavilySearchError) as error: _send({},'fake')
            self.assertEqual(error.exception.failure_code,'tls_error')
            self.assertIs(error.exception.request_sent,False)
            connection.assert_not_called()
    def test_verified_context_failure_has_no_insecure_fallback(self):
        from v3.providers import ProviderError
        with patch('v3.tavily_search._verified_ssl_context', side_effect=ProviderError('private trust detail')), patch(
                'v3.tavily_search.http.client.HTTPSConnection') as connection:
            with self.assertRaises(TavilySearchError) as error: _send({},'fake')
            self.assertIs(error.exception.request_sent,False)
            self.assertNotIn('private trust detail',str(error.exception))
            connection.assert_not_called()
    def test_https_sender_no_redirect_and_bounded_response(self):
        class Response:
            status=302
            def getheader(self,*args): return 'application/json'
            def read(self,n): raise AssertionError('redirect body must not be read')
        class Connection:
            def request(self,*args,**kwargs): pass
            def getresponse(self): return Response()
            def close(self): pass
        with patch('v3.tavily_search.http.client.HTTPSConnection', return_value=Connection()) as ctor:
            with self.assertRaises(TavilySearchError): _send({},'fake')
            self.assertEqual(ctor.call_args.args[0], 'api.tavily.com')
            self.assertEqual(ctor.call_args.kwargs['timeout'], 20)

if __name__=='__main__': unittest.main()
