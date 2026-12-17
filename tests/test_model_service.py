"""Persistent workbench tests use invented receipts and no network access."""
from copy import deepcopy
import tempfile
import unittest
from unittest.mock import patch
import fcntl
import ssl
from urllib.error import URLError

from tests.test_model_parameters import contract, context, event, update_args
from v3.model_contracts import development_model_contracts
from v3.model_service import ModelService, _failure_metadata
from v3.parameters import ParameterError
from v3.providers import ProviderError


class Provider:
    def __init__(self, fail_at=None):
        self.calls = []
        self.fail_at = fail_at

    def binary_probability(self, question):
        self.calls.append(question["question_id"])
        if len(self.calls) == self.fail_at:
            raise RuntimeError("Unknown provider outcome; private error text must not be stored")
        return {"probability": .25, "request": {"question_id": question["question_id"]}, "response": {"offline": True}}


class ModelServiceTests(unittest.TestCase):
    def test_verified_no_send_metadata_survives_wrapping(self):
        provider_error=ProviderError('private diagnostics', request_sent=False)
        wrapped=ParameterError('private wrapper')
        wrapped.__cause__=provider_error
        result=_failure_metadata(wrapped)
        self.assertIs(result['request_sent'],False)
        self.assertNotIn('private',str(result))

    def test_failure_metadata_keeps_tls_category_without_private_messages(self):
        cert = ssl.SSLCertVerificationError('private certificate detail must not be copied')
        cert.verify_code = 20
        wrapped = URLError(cert)
        outer = ParameterError('private provider request text')
        outer.__cause__ = wrapped
        summary = _failure_metadata(outer)
        self.assertEqual(summary['category'], 'tls_certificate_verification')
        self.assertEqual(summary['certificate_code'], 20)
        self.assertNotIn('private', str(summary))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = ModelService(self.temp.name)

    def prepared(self):
        c = self.service.save_contract(contract())
        return self.service.prepare(c["sha256"], context())

    def test_builtin_drafts_prepare_without_call_but_block_execution(self):
        catalog = self.service.catalog()
        self.assertEqual(len(catalog), 2)
        prepared = self.service.prepare(catalog[0]["sha256"], context())
        self.assertEqual(prepared["readiness"]["status"], "unavailable")
        provider = Provider()
        with self.assertRaises(ParameterError): self.service.elicit(prepared["sha256"], provider)
        self.assertEqual(provider.calls, [])
        self.assertEqual(self.service.status(prepared["sha256"])["status"], "not_started")

    def test_preparation_is_idempotent_and_source_bound(self):
        first = self.prepared()
        second = self.service.prepare(first["model_contract"]["sha256"], context())
        self.assertEqual(first, second)
        self.assertEqual(self.service.get_preparation(first["sha256"]), first)
        self.assertEqual(len(first["questions"]), 5)

    def test_completed_elicitation_reload_never_repeats_provider_calls(self):
        prepared = self.prepared()
        provider = Provider()
        snapshot = self.service.elicit(prepared["sha256"], provider)
        self.assertEqual(len(provider.calls), 5)
        reopened = ModelService(self.temp.name)
        self.assertEqual(reopened.elicit(prepared["sha256"], provider), snapshot)
        self.assertEqual(len(provider.calls), 5)
        self.assertEqual(reopened.status(prepared["sha256"])["snapshot_id"], snapshot["sha256"])

    def test_failed_unknown_call_requires_ack_and_reuses_completed_receipts(self):
        prepared = self.prepared()
        first = Provider(fail_at=2)
        with self.assertRaises(ParameterError): self.service.elicit(prepared["sha256"], first)
        state = self.service.status(prepared["sha256"])
        self.assertEqual(len(state["completed_estimates"]), 1)
        self.assertNotIn("private error", str(state))
        retry = Provider()
        with self.assertRaisesRegex(ParameterError, "duplicate billing"):
            self.service.elicit(prepared["sha256"], retry)
        self.assertEqual(retry.calls, [])
        snapshot = self.service.elicit(prepared["sha256"], retry, retry_unconfirmed=True)
        self.assertEqual(len(retry.calls), 4)
        self.assertEqual(snapshot["status"], "experimental_unreviewed_parameters")
        self.assertEqual(len(self.service.status(prepared["sha256"])["unconfirmed_retry_acknowledgements"]), 1)

    def test_parameter_publication_failure_does_not_repeat_paid_calls_on_resume(self):
        prepared = self.prepared()
        provider = Provider()
        with patch.object(self.service.snapshots, "save", side_effect=OSError("disk issue")):
            with self.assertRaises(ParameterError): self.service.elicit(prepared["sha256"], provider)
        self.assertEqual(len(provider.calls), 5)
        self.service.elicit(prepared["sha256"], provider)
        self.assertEqual(len(provider.calls), 5)

    def test_update_and_admission_require_explicit_snapshot_bound_review(self):
        prepared = self.prepared()
        snapshot = self.service.elicit(prepared["sha256"], Provider())
        updated = self.service.apply_update(snapshot["sha256"], [event(snapshot)], **update_args(snapshot))
        self.assertEqual(self.service.get_snapshot(updated["sha256"]), updated)
        review = {"status": "reviewed", "reviewer": "Offline fixture", "scope": "Algebra only",
                  "parameter_sources": ["wrong snapshot"]}
        with self.assertRaises(ParameterError): self.service.admission_package(updated["sha256"], review)
        review["parameter_sources"] = ["parameter-snapshot:" + updated["sha256"]]
        package = self.service.admission_package(updated["sha256"], review)
        self.assertEqual(package["model"], updated["model"])

    def test_path_traversal_and_unreviewed_custom_contract_do_not_bypass_gate(self):
        for bad in ["../file", "../../secret", "not-a-hash"]:
            with self.assertRaises(ParameterError): self.service.get_snapshot(bad)
        c = self.service.save_contract(development_model_contracts()[0])
        p = self.service.prepare(c["sha256"], context())
        with self.assertRaises(ParameterError): self.service.elicit(p["sha256"], Provider())

    def test_same_preparation_cannot_run_concurrently(self):
        p = self.prepared()
        directory = self.service.root / "locks"
        directory.mkdir()
        with (directory / (p["sha256"] + ".lock")).open("a+") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            provider = Provider()
            with self.assertRaisesRegex(ParameterError, "already running"):
                self.service.elicit(p["sha256"], provider)
            self.assertEqual(provider.calls, [])

    def test_cancelled_operation_can_resume_without_repeating_returned_call(self):
        from v3.progress import RunCancelled
        p = self.prepared()
        provider = Provider()
        with patch("v3.progress.check_cancelled", side_effect=[None, RunCancelled("Stopped")]):
            with self.assertRaises(RunCancelled): self.service.elicit(p["sha256"], provider)
        self.assertEqual(self.service.status(p["sha256"])["status"], "cancelled")
        self.assertIsNone(self.service.status(p["sha256"])["in_flight_question"])
        snapshot = self.service.elicit(p["sha256"], provider)
        self.assertEqual(len(provider.calls), 5)
        self.assertEqual(len(snapshot["receipts"]), 5)


if __name__ == "__main__":
    unittest.main()
