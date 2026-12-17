import json
import unittest
from unittest.mock import patch

from v3 import search_settings


class SearchSettingsTests(unittest.TestCase):
    def setUp(self):
        self.platform = patch.object(search_settings.sys, "platform", "darwin")
        self.platform.start()
        self.addCleanup(self.platform.stop)

    def test_status_is_metadata_only(self):
        with patch.object(search_settings.providers, "_keychain_presence", return_value=True) as presence, \
                patch.object(search_settings.providers, "_keychain_password", side_effect=AssertionError("No read")), \
                patch.object(search_settings.settings, "_write_key", side_effect=AssertionError("No write")):
            result = search_settings.public_status()
        presence.assert_called_once_with("tavily", search_settings.providers.V3_KEYCHAIN_SERVICE)
        self.assertTrue(result["configured"])
        self.assertFalse(result["search_enabled"])
        self.assertNotIn("api_key", result)

    def test_save_passes_only_to_existing_keychain_writer(self):
        secret = "tvly-invented-fixture-key"
        with patch.object(search_settings.providers, "_keychain_presence", return_value=True), \
                patch.object(search_settings.settings, "_write_key") as writer, \
                patch.object(search_settings.providers, "_keychain_password", side_effect=AssertionError("No read")):
            result = search_settings.save_search_key({"api_key": secret})
        writer.assert_called_once_with("tavily", secret)
        self.assertTrue(result["saved"])
        self.assertNotIn(secret, json.dumps(result))

    def test_blank_keeps_existing_key(self):
        with patch.object(search_settings.providers, "_keychain_presence", return_value=True), \
                patch.object(search_settings.settings, "_write_key") as writer:
            result = search_settings.save_search_key({"api_key": ""})
        writer.assert_not_called()
        self.assertFalse(result["saved"])
        self.assertTrue(result["configured"])

    def test_bad_bodies_fail_before_write_and_do_not_echo(self):
        secret = "tvly-fixture-secret"
        bodies = [None, [], {}, {"api_key": secret, "reveal": True},
                  {"api_key": None}, {"api_key": " " + secret},
                  {"api_key": secret + "\n"}, {"api_key": "x" * 4097}]
        with patch.object(search_settings.settings, "_write_key") as writer:
            for body in bodies:
                with self.subTest(body_type=type(body).__name__):
                    with self.assertRaises(search_settings.SearchSettingsError) as caught:
                        search_settings.save_search_key(body)
                    self.assertNotIn(secret, str(caught.exception))
        writer.assert_not_called()

    def test_backend_error_never_echoes_secret(self):
        secret = "tvly-fixture-secret"
        with patch.object(search_settings.settings, "_write_key", side_effect=RuntimeError(secret)):
            with self.assertRaises(search_settings.SearchSettingsError) as caught:
                search_settings.save_search_key({"api_key": secret})
        self.assertNotIn(secret, str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_unconfirmed_write_fails_closed(self):
        with patch.object(search_settings.providers, "_keychain_presence", return_value=False), \
                patch.object(search_settings.settings, "_write_key"):
            with self.assertRaisesRegex(search_settings.SearchSettingsError, "did not confirm"):
                search_settings.save_search_key({"api_key": "tvly-fixture-secret"})

    def test_nonmac_rejects_before_write(self):
        with patch.object(search_settings.sys, "platform", "linux"), \
                patch.object(search_settings.providers, "_keychain_presence") as presence, \
                patch.object(search_settings.settings, "_write_key") as writer:
            self.assertFalse(search_settings.public_status()["writable"])
            with self.assertRaises(search_settings.SearchSettingsError):
                search_settings.save_search_key({"api_key": "tvly-fixture-secret"})
        writer.assert_not_called()
        presence.assert_not_called()

    def test_status_failure_returns_fixed_message(self):
        with patch.object(search_settings.providers, "_keychain_presence", side_effect=RuntimeError("private details")):
            with self.assertRaises(search_settings.SearchSettingsError) as caught:
                search_settings.public_status()
        self.assertNotIn("private details", str(caught.exception))
