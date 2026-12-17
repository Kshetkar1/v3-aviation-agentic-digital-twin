"""Verified TLS selection and safe failure receipts; no real provider calls."""
import json
import ssl
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import URLError

from v3 import providers


def context(count=1, *, mode=ssl.CERT_REQUIRED, hostname=True):
    result=MagicMock()
    result.cert_store_stats.return_value={'x509_ca':count}
    result.verify_mode=mode;result.check_hostname=hostname
    return result


class ProviderTLSTests(unittest.TestCase):
    def test_populated_default_trust_is_preserved(self):
        trusted=context()
        with patch.dict('os.environ',{},clear=True),patch.object(providers.ssl,'create_default_context',return_value=trusted) as create,patch.object(providers,'_certifi_bundle') as fallback:
            self.assertIs(providers._verified_ssl_context(),trusted)
        fallback.assert_not_called();create.assert_called_once_with()

    def test_zero_default_trust_uses_installed_bundle_without_relaxing_tls(self):
        empty,trusted=context(0),context(147)
        with patch.dict('os.environ',{},clear=True),patch.object(providers.ssl,'create_default_context',side_effect=[empty,trusted]) as create,patch.object(providers.ssl,'get_default_verify_paths',return_value=SimpleNamespace(capath=None)),patch.object(providers,'_certifi_bundle',return_value='/installed/certifi/cacert.pem'):
            self.assertIs(providers._verified_ssl_context(),trusted)
        self.assertEqual(create.call_args_list[1].kwargs,{'cafile':'/installed/certifi/cacert.pem'})
        self.assertEqual(trusted.verify_mode,ssl.CERT_REQUIRED)
        self.assertTrue(trusted.check_hostname)

    def test_missing_or_empty_fallback_fails_closed_and_hides_paths(self):
        for failure in [ImportError('/private/fallback/path'),ValueError('/private/fallback/path')]:
            with self.subTest(failure=type(failure).__name__),patch.dict('os.environ',{},clear=True),patch.object(providers.ssl,'create_default_context',return_value=context(0)),patch.object(providers.ssl,'get_default_verify_paths',return_value=SimpleNamespace(capath=None)),patch.object(providers,'_certifi_bundle',side_effect=failure):
                with self.assertRaises(providers.ProviderError) as caught:providers._verified_ssl_context()
                self.assertIs(caught.exception.request_sent,False)
                self.assertNotIn('/private/',str(caught.exception))
        with patch.dict('os.environ',{},clear=True),patch.object(providers.ssl,'create_default_context',return_value=context(0)),patch.object(providers.ssl,'get_default_verify_paths',return_value=SimpleNamespace(capath=None)),patch.object(providers,'_certifi_bundle',return_value='/installed/bundle'):
            with self.assertRaises(providers.ProviderError):providers._verified_ssl_context()

    def test_explicit_invalid_custom_trust_never_falls_back(self):
        for custom in [{'SSL_CERT_FILE':'/missing/private/file'},{'SSL_CERT_DIR':'/missing/private/dir'},{'SSL_CERT_FILE':''}]:
            with self.subTest(custom_key=next(iter(custom))),patch.dict('os.environ',custom,clear=True),patch.object(providers,'_certifi_bundle') as fallback:
                with self.assertRaises(providers.ProviderError) as caught:providers._verified_ssl_context()
                self.assertIs(caught.exception.request_sent,False)
                self.assertNotIn('/missing/private',str(caught.exception))
                fallback.assert_not_called()

    def test_explicit_existing_unusable_custom_trust_never_falls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            invalid=Path(temp)/'empty.pem';invalid.write_text('not a certificate')
            with patch.dict('os.environ',{'SSL_CERT_FILE':str(invalid)},clear=True),patch.object(providers.ssl,'create_default_context',side_effect=ssl.SSLError('private diagnostic')),patch.object(providers,'_certifi_bundle') as fallback:
                with self.assertRaises(providers.ProviderError):providers._verified_ssl_context()
                fallback.assert_not_called()

    def test_lazy_hashed_default_directory_is_checked_before_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp)/'abcdef12.0').write_text('invented certificate fixture')
            lazy=context(0)
            lazy.cert_store_stats.side_effect=[{'x509_ca':0},{'x509_ca':1}]
            with patch.dict('os.environ',{},clear=True),patch.object(providers.ssl,'create_default_context',return_value=lazy),patch.object(providers.ssl,'get_default_verify_paths',return_value=SimpleNamespace(capath=temp)),patch.object(providers,'_certifi_bundle') as fallback:
                self.assertIs(providers._verified_ssl_context(),lazy)
                fallback.assert_not_called()
                lazy.load_verify_locations.assert_called_once()

    def test_insecure_context_is_never_accepted(self):
        for bad in [context(mode=ssl.CERT_NONE),context(hostname=False)]:
            with patch.dict('os.environ',{},clear=True),patch.object(providers.ssl,'create_default_context',return_value=bad):
                with self.assertRaises(providers.ProviderError):providers._verified_ssl_context()

    def test_context_failure_precedes_budget_reservation_and_request(self):
        provider=providers.LiveProviders.__new__(providers.LiveProviders)
        provider.timeout=5;provider.budget=MagicMock()
        with patch.object(providers,'_verified_ssl_context',side_effect=providers.ProviderError('No trusted CA',request_sent=False)),patch.object(providers,'urlopen') as open_request:
            with self.assertRaises(providers.ProviderError):provider._post('https://example.test',{}, {},'invented')
            provider.budget.reserve.assert_not_called();open_request.assert_not_called()

    def test_post_passes_verified_context_once_and_tls_error_is_safe(self):
        provider=providers.LiveProviders.__new__(providers.LiveProviders);provider.timeout=5;provider.budget=MagicMock()
        trusted=context()
        failure=URLError(ssl.SSLCertVerificationError(20,'secret certificate path'))
        with patch.object(providers,'_verified_ssl_context',return_value=trusted),patch.object(providers,'urlopen',side_effect=failure) as request:
            with self.assertRaises(providers.ProviderError) as caught:provider._post('https://example.test',{}, {},'invented')
            self.assertIs(caught.exception.request_sent,False)
            self.assertNotIn('secret',str(caught.exception))
            request.assert_called_once();self.assertIs(request.call_args.kwargs['context'],trusted)
            provider.budget.reserve.assert_called_once()

    def test_generic_network_error_remains_unknown(self):
        provider=providers.LiveProviders.__new__(providers.LiveProviders);provider.timeout=5;provider.budget=None
        with patch.object(providers,'_verified_ssl_context',return_value=context()),patch.object(providers,'urlopen',side_effect=URLError('private unknown transport detail')):
            with self.assertRaises(providers.ProviderError) as caught:provider._post('https://example.test',{}, {},'invented')
            self.assertIsNone(caught.exception.request_sent)
            self.assertNotIn('private',str(caught.exception))

    def test_model_inventory_also_uses_verified_context(self):
        response=MagicMock();response.__enter__.return_value=response;response.read.return_value=json.dumps({'data':[]}).encode()
        trusted=context()
        with patch.object(providers,'_credential',return_value='invented'),patch.object(providers,'_verified_ssl_context',return_value=trusted),patch.object(providers,'urlopen',return_value=response) as request:
            self.assertEqual(providers.list_provider_models('openai'),[])
            self.assertIs(request.call_args.kwargs['context'],trusted)
            self.assertEqual(request.call_args.args[0].method,'GET')
