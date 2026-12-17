"""Reference-runtime selection checks without reading real credentials."""
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from v3.providers import ROOT, KEYCHAIN_SERVICE, _keychain_interpreter, _keychain_password


class ProviderRuntimeTests(unittest.TestCase):
    def test_existing_reference_runtime_is_reused(self):
        with patch("pathlib.Path.is_file", return_value=True):
            self.assertEqual(_keychain_interpreter(), str(ROOT.parent / "Aviation Agentic Digital Twin" / ".venv/bin/python"))

    def test_missing_reference_runtime_uses_current_interpreter(self):
        with patch("pathlib.Path.is_file", return_value=False), \
             patch("v3.providers.subprocess.run", return_value=SimpleNamespace(returncode=1, stdout="")):
            self.assertEqual(_keychain_interpreter(), sys.executable)

    def test_worktree_git_output_text_or_bytes_preserves_trusted_sibling_selection(self):
        for output in ('/fixture/main/.git\n', b'/fixture/main/.git\n'):
            with self.subTest(output_type=type(output).__name__), \
                 patch('pathlib.Path.is_file', side_effect=[False, True]), \
                 patch('v3.providers.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=output)) as child:
                self.assertEqual(_keychain_interpreter(), '/fixture/Aviation Agentic Digital Twin/.venv/bin/python')
                self.assertEqual(child.call_args.args[0], ['git','rev-parse','--path-format=absolute','--git-common-dir'])
                self.assertTrue(child.call_args.kwargs['text'])

    def test_malformed_git_output_cannot_choose_a_runtime(self):
        for output in (b'\xff', b'relative-path', '/fixture/a\n/fixture/b', '/fixture/\x00path', None):
            with self.subTest(output_type=type(output).__name__), \
                 patch('pathlib.Path.is_file', return_value=False), \
                 patch('v3.providers.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=output)):
                self.assertEqual(_keychain_interpreter(), sys.executable)

    def test_reader_keeps_original_service_and_private_bounded_pipe(self):
        fake = SimpleNamespace(returncode=0, stdout=b"invented-unit-test-value")
        with patch("v3.providers._keychain_interpreter", return_value="/reference/python"), patch("v3.providers.subprocess.run", return_value=fake) as runner:
            self.assertEqual(_keychain_password("anthropic"), "invented-unit-test-value")
        args, kwargs = runner.call_args
        self.assertEqual(args[0][0], "/reference/python")
        self.assertEqual(args[0][-2:], [KEYCHAIN_SERVICE, "anthropic"])
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(kwargs["timeout"], 10)


if __name__ == "__main__":
    unittest.main()
