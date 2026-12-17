"""Bounded Tavily transport. Construction does not enable search or access keys.

RawSourceDiscovery must screen queries and returned metadata; its source gateway
must screen full documents. This transport alone never approves evidence.
API schema: https://docs.tavily.com/documentation/api-reference/endpoint/search
"""
from copy import deepcopy
import http.client
import json
import re
import ssl
import socket
from .search_budget import SearchCreditBudget, request_digest
from .providers import _verified_ssl_context
from .source_gateway import _digest, _normal
from .source_discovery import _CASE_MATERIAL, _CASE_ID, _FLIGHT_ID, _TAIL_ID, _QUERY_DATE, _NORMAL_DATE

ENDPOINT_HOST = 'api.tavily.com'
MAX_BYTES = 100000


_FAILURES = frozenset(('local_predispatch', 'key_unavailable', 'connection_error', 'timeout', 'tls_error',
    'http_error', 'invalid_json', 'invalid_format', 'invalid_receipt', 'caller_mutation',
    'credential_echo', 'response_too_large', 'dispatch_unknown', 'settlement_failed'))


class TavilySearchError(RuntimeError):
    def __init__(self, message='Search failed; no automatic retry.', *, failure_code='local_predispatch',
                 phase='predispatch', request_sent=False, status_code=None):
        # Only enumerated metadata can escape a transport exception.
        self.failure_code = failure_code if failure_code in _FAILURES else 'dispatch_unknown'
        self.phase = phase if phase in ('predispatch','key','dispatch','response','validation','settlement') else 'dispatch'
        self.request_sent = request_sent if type(request_sent) is bool else None
        self.status_code = status_code if type(status_code) is int and 100 <= status_code <= 599 else None
        super().__init__('Search failure: ' + self.failure_code + '; no automatic retry.')


def _key():
    from .providers import _keychain_password, V3_KEYCHAIN_SERVICE
    return _keychain_password('tavily', V3_KEYCHAIN_SERVICE)


def _send(body, key):
    """One HTTPS request; safe diagnostics without response bodies or headers."""
    connection = None
    sent = False
    status = None
    phase = 'predispatch'
    try:
        payload = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        context = _verified_ssl_context()
        if context.verify_mode != ssl.CERT_REQUIRED or context.check_hostname is not True:
            raise TavilySearchError(failure_code='tls_error', phase='predispatch', request_sent=False)
        connection = http.client.HTTPSConnection(ENDPOINT_HOST, timeout=20, context=context)
        phase, sent = 'dispatch', None
        connection.request('POST', '/search', body=payload,
                           headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json', 'Accept': 'application/json'})
        response = connection.getresponse()
        sent = True
        phase, status = 'response', response.status
        if status != 200:
            raise TavilySearchError(failure_code='http_error', phase=phase, request_sent=sent, status_code=status)
        content_type = response.getheader('Content-Type', '').split(';', 1)[0].strip().lower()
        if content_type != 'application/json':
            raise TavilySearchError(failure_code='invalid_format', phase=phase, request_sent=sent, status_code=status)
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise TavilySearchError(failure_code='response_too_large', phase=phase, request_sent=sent, status_code=status)
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError):
            raise TavilySearchError(failure_code='invalid_json', phase=phase, request_sent=sent, status_code=status) from None
    except TavilySearchError:
        raise
    except Exception as exc:
        code = ('tls_error' if isinstance(exc, ssl.SSLError) else 'timeout' if isinstance(exc, (TimeoutError, socket.timeout))
                else 'connection_error' if isinstance(exc, (OSError, http.client.HTTPException)) else
                'local_predispatch' if phase == 'predispatch' else 'dispatch_unknown')
        raise TavilySearchError(failure_code=code, phase=phase, request_sent=sent, status_code=status) from None
    finally:
        if connection is not None:
            try: connection.close()
            except Exception: pass


class TavilySearchBackend:
    def __init__(self, budget, *, sender=None, key_loader=None, allow_network=False):
        if not isinstance(budget, SearchCreditBudget):
            raise TavilySearchError('Persistent search and shared-dollar admission are required.')
        self.budget = budget
        self._last_receipt = dict(phase='predispatch', request_sent=False, status_code=None, failure_code=None, observed_credits=None)
        self.allow_network = allow_network is True
        self.injected_sender = sender is not None
        self.sender = sender if sender is not None else _send
        self.key_loader = key_loader if key_loader is not None else _key
        if not callable(self.sender) or not callable(self.key_loader):
            raise TavilySearchError('Invalid transport dependency.')

    @property
    def last_receipt(self):
        return deepcopy(self._last_receipt)

    def __call__(self, request):
        self._last_receipt = dict(phase='predispatch', request_sent=False, status_code=None,
                                 failure_code='local_predispatch', observed_credits=None)
        # No runtime configuration, credential or network access before admission.
        if (type(request) is not dict or set(request) != {'schema_version', 'query', 'max_results', 'request_sha256'}
                or type(request['schema_version']) is not int or request['schema_version'] != 1
                or request['request_sha256'] != _digest({k:v for k,v in request.items() if k != 'request_sha256'})
                or type(request['max_results']) is not int or not 1 <= request['max_results'] <= 5
                or type(request['query']) is not str):
            raise TavilySearchError('Invalid bound discovery request.')
        if not self.injected_sender and not self.allow_network:
            raise TavilySearchError('Network search is not enabled.')
        original_request = request
        request = deepcopy(request)
        query = request['query']
        normal = _normal(query)
        if any(pattern.search(normal) for pattern in (_CASE_MATERIAL, _CASE_ID, _FLIGHT_ID, _TAIL_ID, _NORMAL_DATE)) or _QUERY_DATE.search(query):
            raise TavilySearchError('Identifying case searches are not permitted.')
        wire = dict(query=query, search_depth='basic', topic='general', auto_parameters=False,
                    max_results=request['max_results'], include_usage=True, include_answer=False,
                    include_raw_content=False, include_images=False, include_image_descriptions=False,
                    include_favicon=False, exclude_domains=['ntsb.gov'])
        digest = request_digest(wire)
        reservation = self.budget.reserve(deepcopy(wire))
        observed = None
        try:
            self._last_receipt.update(phase='key', failure_code='key_unavailable')
            key = self.key_loader()
            if type(key) is not str or not 1 <= len(key) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
                raise TavilySearchError('Search credential unavailable.')
            sent = deepcopy(wire)
            self._last_receipt.update(phase='dispatch', request_sent=None, failure_code='dispatch_unknown')
            response = self.sender(sent, key)
            self._last_receipt.update(phase='validation', request_sent=True, status_code=None if self.injected_sender else 200, failure_code='invalid_format')
            usage = response.get('usage') if type(response) is dict else None
            if type(usage) is dict and type(usage.get('credits')) is int and usage['credits'] >= 0:
                observed = usage['credits']
                self._last_receipt['observed_credits'] = observed
            if key in json.dumps(response, allow_nan=False):
                self._last_receipt['failure_code'] = 'credential_echo'
                raise ValueError()
            key = None
            if original_request != request:
                self._last_receipt['failure_code'] = 'caller_mutation'
                raise ValueError()
            if request_digest(sent) != digest:
                self._last_receipt['failure_code'] = 'caller_mutation'
                raise ValueError()
            if type(response) is not dict or len(json.dumps(response, allow_nan=False).encode()) > MAX_BYTES:
                raise TavilySearchError('Invalid search response.')
            response_id = response.get('request_id')
            if (type(response_id) is not str or re.fullmatch(r'[A-Za-z0-9_-]{1,128}', response_id) is None
                    or observed != 1 or type(response.get('results')) is not list
                    or len(response['results']) > request['max_results']):
                self._last_receipt['failure_code'] = 'invalid_receipt'
                raise ValueError()
            results = []
            for item in response['results']:
                if type(item) is not dict:
                    raise TavilySearchError('Invalid search result.')
                clean = {}
                for source, target, bound in [('url','url',4000), ('title','title',6000), ('content','snippet',6000)]:
                    value = item.get(source)
                    if type(value) is not str or len(value) > bound:
                        raise TavilySearchError('Invalid search metadata.')
                    clean[target] = value
                if item.get('published_date') is not None:
                    value = item['published_date']
                    if type(value) is not str or len(value) > 6000:
                        raise TavilySearchError('Invalid publication metadata.')
                    clean['publication_date'] = value
                results.append(clean)
            result = {'request_sha256': request['request_sha256'], 'results': results}
            if len(json.dumps(result, allow_nan=False).encode()) > MAX_BYTES:
                raise TavilySearchError('Search metadata exceeds capacity.')
            self._last_receipt.update(phase='settlement', failure_code='settlement_failed')
            self.budget.settle(reservation, wire, {'provider':'tavily', 'operation':'search',
                'request_sha256':digest, 'response_id':response_id, 'credits':observed})
            self._last_receipt.update(failure_code=None)
            return result
        except Exception as exc:
            if isinstance(exc, TavilySearchError) and self._last_receipt['phase'] == 'dispatch':
                self._last_receipt.update(phase=exc.phase, request_sent=exc.request_sent, status_code=exc.status_code, failure_code=exc.failure_code)
            try:
                self.budget.hold(reservation, reason_code='search_dispatch_uncertain', observed_credits=observed)
            except Exception:
                pass  # Persistent budget retains its prior admitting/reserved/held state.
            raise TavilySearchError(failure_code=self._last_receipt['failure_code'], phase=self._last_receipt['phase'],
                                    request_sent=self._last_receipt['request_sent'], status_code=self._last_receipt['status_code']) from None
