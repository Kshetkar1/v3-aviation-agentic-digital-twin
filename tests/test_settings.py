"""Local settings tests use fake credentials only; never touch actual Keychain."""
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from v3 import settings, providers


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "settings.json"
        self.stack = ExitStack()
        self.stack.enter_context(patch.object(settings, "SETTINGS_PATH", self.path))
        self.stack.enter_context(patch.object(settings, "MODEL_OPTIONS_PATH", Path(self.temp.name) / "model_options.json"))
        self.stack.enter_context(patch.dict("os.environ", {}, clear=True))
        self.stack.enter_context(patch.object(settings.sys, "platform", "darwin"))
        self.presence = self.stack.enter_context(patch.object(providers, "_keychain_presence", return_value=False))
        self.writer = self.stack.enter_context(patch.object(settings, "_write_key"))

    def tearDown(self):
        self.stack.close()
        self.temp.cleanup()

    def test_public_status_is_metadata_only_and_preserves_legacy_connection(self):
        self.presence.side_effect = lambda provider, service: service == providers.KEYCHAIN_SERVICE and provider == "openai"
        with patch.object(providers, "_keychain_password", side_effect=AssertionError("secret read")), \
                patch.object(providers, "_credential", side_effect=AssertionError("secret read")):
            result = settings.public_settings()
        self.assertEqual(result["providers"][0]["source"], "shared_keychain")
        self.assertTrue(result["providers"][0]["configured"])
        self.assertEqual(result["models"]["jev"]["model_id"], "jev-1.14.0")
        self.assertFalse(result["models"]["jev"]["writable"])
        self.assertEqual(providers.credential_presence()["openai"], True)

    def test_save_keys_only_calls_keychain_writer_and_models_are_private_atomic_file(self):
        result = settings.save_settings({"keys": {"openai": "FAKE_SENTINEL", "anthropic": ""}, "models": {"astra": "approved-model-1"}})
        self.writer.assert_called_once_with("openai", "FAKE_SENTINEL")
        self.assertEqual(result["saved"], {"providers": ["openai"], "models": ["astra"]})
        self.assertNotIn("FAKE_SENTINEL", json.dumps(result))
        self.assertEqual(json.loads(self.path.read_text()), {"models": {"astra": "approved-model-1"}})
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(providers.model_configuration()["models"]["astra"]["model_id"], "approved-model-1")
        self.assertFalse(list(self.path.parent.glob(".settings-*")))

    def test_all_input_validation_precedes_writes(self):
        invalid = [{"keys": {"other": "FAKE_SENTINEL"}}, {"keys": {"openai": "FAKE_SENTINEL"}, "models": {"jev": "changed"}},
                   {"keys": {"openai": "FAKE_SENTINEL"}, "models": {"astra": "https://example.invalid"}},
                   {"keys": {"openai": "two words"}}, {"keys": {"openai": 123}}, {"unrecognized": "FAKE_SENTINEL"}]
        for payload in invalid:
            with self.assertRaises(settings.SettingsError) as caught:
                settings.save_settings(payload)
            self.assertNotIn("FAKE_SENTINEL", str(caught.exception))
        self.writer.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_environment_sources_shadow_and_reject_changes_without_writes(self):
        self.path.write_text(json.dumps({"models": {"astra": "local-model"}}))
        with patch.dict("os.environ", {"OPENAI_API_KEY": "FAKE_ENV", "V3_ASTRA_MODEL": "environment-model"}):
            result = settings.public_settings()
            self.assertEqual(result["providers"][0]["source"], "environment:OPENAI_API_KEY")
            self.assertFalse(result["providers"][0]["writable"])
            self.assertEqual(result["models"]["astra"]["model_id"], "environment-model")
            self.assertFalse(result["models"]["astra"]["writable"])
            for payload in ({"keys": {"anthropic": "FAKE_NEW", "openai": "FAKE_NEW"}}, {"models": {"astra": "changed"}}):
                with self.assertRaises(settings.SettingsError):
                    settings.save_settings(payload)
            self.writer.assert_not_called()
            self.assertNotIn("FAKE_ENV", json.dumps(result))

    def test_partial_failure_reports_only_safe_completed_provider_ids(self):
        self.writer.side_effect = [None, RuntimeError("FAKE_SENTINEL_PRIVATE_ERROR")]
        with self.assertRaises(settings.SettingsError) as caught:
            settings.save_settings({"keys": {"openai": "FAKE_SENTINEL", "anthropic": "FAKE_SENTINEL"}, "models": {"astra": "new-model"}})
        self.assertEqual(caught.exception.saved, {"providers": ["openai"], "models": []})
        self.assertEqual(caught.exception.failed_provider, "anthropic")
        self.assertNotIn("FAKE_SENTINEL", str(caught.exception))
        self.assertFalse(self.path.exists())

    def test_non_macos_is_read_only(self):
        with patch.object(settings.sys, "platform", "linux"):
            self.assertFalse(settings.public_settings()["storage"]["editable"])
            with self.assertRaises(settings.SettingsError):
                settings.save_settings({"keys": {"openai": "FAKE_SENTINEL"}})
            with self.assertRaises(settings.SettingsError):
                settings.save_settings({"models": {"astra": "new-model"}})
        self.writer.assert_not_called()

    def test_keychain_writer_uses_stdin_and_discards_output(self):
        # Restore just the writer; subprocess is mocked before any invocation.
        # Resolve real function from module code without removing other mocks.
        import importlib.util
        spec = importlib.util.spec_from_file_location("v3._settings_writer_test", Path(settings.__file__))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with patch.object(providers, "_keychain_interpreter", return_value="/fake/trusted-python"), \
                patch.object(module.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            module._write_key("openai", "FAKE_SENTINEL")
        args, kwargs = run.call_args
        self.assertNotIn("FAKE_SENTINEL", str(args))
        self.assertEqual(json.loads(kwargs["input"])["password"], "FAKE_SENTINEL")
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(kwargs["timeout"], 15)

    def test_effective_credential_prefers_v3_and_does_not_fallback_on_failed_override(self):
        self.presence.return_value = True
        with patch.object(providers, "_keychain_password", return_value="FAKE_V3") as read:
            self.assertEqual(providers._credential("openai"), "FAKE_V3")
            read.assert_called_once_with("openai", providers.V3_KEYCHAIN_SERVICE)
        with patch.object(providers, "_keychain_password", return_value=None) as read, \
                patch.object(providers.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout=b"")) as cli:
            with self.assertRaises(providers.ProviderError):
                providers._credential("openai")
            read.assert_called_once_with("openai", providers.V3_KEYCHAIN_SERVICE)
            self.assertIn(providers.V3_KEYCHAIN_SERVICE, cli.call_args.args[0])

    def test_explicit_user_reveal_only_uses_whitelisted_effective_connection(self):
        with patch.object(providers, "_credential", return_value="FAKE_SENTINEL") as read:
            result = settings.read_key_for_user("openai")
            self.assertEqual(result["key"], "FAKE_SENTINEL")
            read.assert_called_once_with("openai")
            with self.assertRaises(settings.SettingsError):
                settings.read_key_for_user("../../other")
            self.assertEqual(read.call_count, 1)
        with patch.object(providers, "_credential", side_effect=RuntimeError("FAKE_SENTINEL")):
            with self.assertRaises(settings.SettingsError) as caught:
                settings.read_key_for_user("openai")
            self.assertNotIn("FAKE_SENTINEL", str(caught.exception))

    def test_model_options_seed_and_cached_reads_make_no_provider_calls(self):
        with patch.object(providers, "list_provider_models", side_effect=AssertionError("No API on load")), \
                patch.object(providers, "_credential", side_effect=AssertionError("No credential read")):
            result = settings.public_model_options()
        self.assertEqual(result["models"]["astra"]["source"], "configured_only")
        self.assertEqual(result["models"]["astra"]["options"][0]["availability"], "configured_unverified")
        self.assertEqual(result["models"]["jev"]["options"][0]["availability"], "pinned")

    def test_explicit_model_refresh_caches_public_inventory_and_keeps_failed_provider(self):
        def choices(provider):
            return [{"id": "gpt-test" if provider == "openai" else "claude-test", "label": provider, "availability": "provider_listed"}]
        with patch.object(providers, "list_provider_models", side_effect=choices) as refresh:
            first = settings.refresh_model_options()
        self.assertEqual(refresh.call_count, 2)
        self.assertEqual(first["models"]["astra"]["source"], "provider_api")
        self.assertTrue(first["models"]["astra"]["checked_at"])
        self.assertEqual(Path(settings.MODEL_OPTIONS_PATH).stat().st_mode & 0o777, 0o600)
        with patch.object(providers, "list_provider_models", side_effect=RuntimeError("FAKE_SENTINEL_PRIVATE_ERROR")):
            failed = settings.refresh_model_options()
        self.assertEqual(failed["models"]["astra"]["source"], "cached_after_refresh_failure")
        self.assertIn("gpt-test", [item["id"] for item in failed["models"]["astra"]["options"]])
        self.assertNotIn("FAKE_SENTINEL", json.dumps(failed))
        with patch.object(providers, "_credential", side_effect=AssertionError("No credential read")):
            self.assertEqual(settings.public_model_options(), failed)

    def test_new_key_invalidates_its_model_inventory_only(self):
        with patch.object(providers, "list_provider_models", return_value=[]):
            settings.refresh_model_options()
        settings.save_settings({"keys": {"openai": "FAKE_SENTINEL"}})
        cache = json.loads(Path(settings.MODEL_OPTIONS_PATH).read_text())["providers"]
        self.assertNotIn("openai", cache)
        self.assertIn("anthropic", cache)

    def test_model_inventory_uses_get_and_filters_non_text_models_without_secret_leak(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, limit):
                return json.dumps({"data": [{"id": "gpt-6.2-astra"}, {"id": "text-embedding-test"},
                                            {"id": "gpt-audio"}, {"id": "gpt-image-2"}, {"id": "o3"}]}).encode()
        with patch.object(providers, "_credential", return_value="FAKE_SENTINEL"), \
                patch.object(providers, "urlopen", return_value=Response()) as call:
            result = providers.list_provider_models("openai")
        request = call.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, "https://api.openai.com/v1/models")
        self.assertEqual(call.call_args.kwargs["timeout"], 8)
        self.assertEqual([item["id"] for item in result], ["gpt-6.2-astra", "o3"])
        self.assertNotIn("FAKE_SENTINEL", json.dumps(result))

    def test_model_inventory_pagination_is_bounded_and_keeps_only_public_fields(self):
        class Response:
            def __init__(self, packet): self.packet = packet
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, limit): return json.dumps(self.packet).encode()
        packets = [Response({"data": [{"id": "claude-a", "display_name": "Claude A", "private_extra": "ignored"}], "has_more": True, "last_id": "claude-a"}),
                   Response({"data": [{"id": "claude-retired", "lifecycle": "retired"}, {"id": "claude-b"}], "has_more": False})]
        with patch.object(providers, "_credential", return_value="FAKE_SENTINEL"), patch.object(providers, "urlopen", side_effect=packets) as call:
            result = providers.list_provider_models("anthropic")
        self.assertEqual([item["id"] for item in result], ["claude-a", "claude-b"])
        self.assertIn("after_id=claude-a", call.call_args.args[0].full_url)
        self.assertNotIn("private_extra", json.dumps(result))
        with patch.object(providers, "_credential", return_value="FAKE_SENTINEL"), \
                patch.object(providers, "urlopen", side_effect=TimeoutError("FAKE_SENTINEL")):
            with self.assertRaises(providers.ProviderError) as caught:
                providers.list_provider_models("openai")
            self.assertNotIn("FAKE_SENTINEL", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
