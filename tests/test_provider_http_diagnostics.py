"""Offline HTTP error receipts disclose only bounded allowlisted metadata."""
import io
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from v3 import providers


class ObservedBody(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        return super().read(size)


class ProviderHTTPDiagnosticsTests(TestCase):
    def failure(self, data, headers=None, status=429):
        stream = ObservedBody(data)
        error = HTTPError("https://invalid.test/private", status, "private upstream reason", headers or {}, stream)
        return error, stream

    def execute(self, failure):
        provider = providers.LiveProviders.__new__(providers.LiveProviders)
        provider.timeout = 5
        provider.budget = MagicMock()
        with patch.object(providers, "_verified_ssl_context", return_value=object()), \
                patch.object(providers, "urlopen", side_effect=failure) as request:
            with self.assertRaises(providers.ProviderError) as caught:
                provider._post("https://invalid.test", {}, {"model": "gpt-invented"}, "invented-private-secret")
        request.assert_called_once()
        provider.budget.reserve.assert_called_once()
        self.assertIsNone(caught.exception.request_sent)
        self.assertNotIn("private", str(caught.exception))
        return caught.exception

    def test_rate_limit_and_quota_have_distinct_codes_without_retry(self):
        for code in ("rate_limit_exceeded", "insufficient_quota"):
            with self.subTest(code=code):
                error, body = self.failure(json.dumps({"error": {"code": code, "type": "tokens",
                    "message": "invented-private-secret organization details"}}).encode(), {"Retry-After": "2.5"})
                caught = self.execute(error)
                self.assertEqual(caught.response, {"model": "gpt-invented", "http_status": 429,
                    "error_code": code, "error_type": "tokens", "retry_after_seconds": 2.5})
                self.assertNotIn("invented-private-secret", json.dumps(caught.response))
                self.assertTrue(body.closed)
                self.assertEqual(body.read_sizes, [providers._HTTP_ERROR_BYTES + 1])

    def test_unknown_and_malicious_fields_are_not_disclosed(self):
        error, body = self.failure(json.dumps({"error": {"code": "invented-private-secret",
            "type": "arbitrary-organization-name", "message": "private raw body"},
            "authorization": "invented-private-secret"}).encode(),
            {"Retry-After": "private-header", "Authorization": "invented-private-secret"})
        caught = self.execute(error)
        self.assertEqual(caught.response, {"model": "gpt-invented", "http_status": 429,
            "error_code": "unknown", "error_type": "unknown"})
        self.assertTrue(body.closed)

    def test_oversized_and_malformed_bodies_remain_unknown(self):
        bodies = [b"{not json", b"[" * 4000, json.dumps({"error": {"code": "insufficient_quota",
            "message": "private" * providers._HTTP_ERROR_BYTES}}).encode()]
        for raw in bodies:
            with self.subTest(size=len(raw)):
                error, body = self.failure(raw)
                caught = self.execute(error)
                self.assertEqual(caught.response["error_code"], "unknown")
                self.assertEqual(caught.response["error_type"], "unknown")
                self.assertEqual(body.read_sizes, [providers._HTTP_ERROR_BYTES + 1])
                self.assertTrue(body.closed)

    def test_retry_after_accepts_only_bounded_numeric_seconds(self):
        for value in ("NaN", "Infinity", "-1", "999999999999999999999999999999999", "86401", "Wed, 21 Oct 2015 07:28:00 GMT", "4\r\nprivate"):
            with self.subTest(value=value):
                error, _ = self.failure(b"{}", {"Retry-After": value})
                self.assertNotIn("retry_after_seconds", self.execute(error).response)

    def test_complete_retains_safe_metadata_and_request_identity(self):
        provider = providers.LiveProviders.__new__(providers.LiveProviders)
        provider.timeout = 5
        provider.budget = None
        provider.configuration = {"models": {"astra": {"provider": "openai", "model_id": "gpt-invented"}}}
        error, _ = self.failure(b'{"error":{"type":"invalid_request_error","code":"insufficient_quota"}}')
        with patch.object(providers, "_credential", return_value="invented-private-secret"), \
                patch.object(providers, "_verified_ssl_context", return_value=object()), \
                patch.object(providers, "urlopen", side_effect=error) as request:
            with self.assertRaises(providers.ProviderError) as caught:
                provider.complete("astra", "encode", {"instructions": "Invented offline prompt"})
        self.assertEqual(caught.exception.request["model"], "gpt-invented")
        self.assertEqual(caught.exception.response["error_code"], "insufficient_quota")
        self.assertNotIn("usage", caught.exception.response)
        self.assertIsNone(caught.exception.request_sent)
        request.assert_called_once()

    def test_inventory_error_also_retains_only_safe_diagnostics(self):
        error, body = self.failure(b'{"error":{"code":"rate_limit_exceeded"}}')
        with patch.object(providers, "_credential", return_value="invented-private-secret"), \
                patch.object(providers, "_verified_ssl_context", return_value=object()), \
                patch.object(providers, "urlopen", side_effect=error) as request:
            with self.assertRaises(providers.ProviderError) as caught:
                providers.list_provider_models("openai")
        self.assertEqual(caught.exception.response["error_code"], "rate_limit_exceeded")
        self.assertNotIn("model", caught.exception.response)
        self.assertTrue(body.closed)
        request.assert_called_once()
