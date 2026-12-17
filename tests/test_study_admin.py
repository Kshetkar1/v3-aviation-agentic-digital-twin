"""Administrative source/review imports use invented records and no providers."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_model_parameters import contract, snapshot, context, event, update_args
from v3.model_service import ModelService
from v3.model_contracts import digest
from v3.study_admin import StudyAdmin, StudyAdminError, load_source_configuration, load_coding_receipt
from v3.study_readiness import GATES, readiness


RID = "report-" + "a" * 24
STUDY = "b" * 32


class Studies:
    def get(self, identity):
        return {"study_id": identity, "config_sha256": "c" * 64, "dataset": {"counts": {"learning_reports": 1}}}


class Learning:
    def _plan(self, identity):
        return {"reports": [{"report_id": RID, "source": {"ev_id": "learning-event"}, "report_sha256": "d" * 64}]}


class StudyAdminTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.models = ModelService(self.root / "models")
        self.admin = StudyAdmin(self.root, Studies(), Learning(), self.models)
        self.text = "General invented engineering reference."
        self.policy = {"schema_version": 1, "sources": [{"source_id": "background", "url": "https://example.org/reference",
                        "kind": "background", "content_sha256": sha256(self.text.encode()).hexdigest()}],
                       "max_bytes": 10000, "timeout_seconds": 1}
        self.index = {"schema_version": 1, "coverage_status": "reviewed", "held_out": [], "assigned_history": [], "ambiguous_patterns": []}
        self.review = {"approved": True, "reviewer": "Offline reviewer", "scope": "Invented fixture only"}

    def activate(self):
        return self.admin.activate_sources({"policy": self.policy, "screening": self.index,
                                           "assigned_event_bindings": {}, "review": self.review})

    def test_activation_is_explicit_atomic_and_returns_no_private_index(self):
        self.index["held_out"] = [{"identifiers": ["PRIVATE_CASE_ID"], "aliases": [], "urls": [], "text_fragments": [], "text_fingerprints": []}]
        result = self.activate()
        self.assertFalse(result["private_index_returned"])
        self.assertNotIn("PRIVATE_CASE_ID", json.dumps(result))
        loaded = load_source_configuration(self.root)
        self.assertEqual(loaded["screening"], self.index)
        self.assertEqual(loaded["review"], self.review)
        self.assertEqual(len(list((self.root / "research_access/configurations").glob("*.json"))), 1)
        changed = deepcopy(self.review); changed["scope"] = "Another explicit review"
        self.admin.activate_sources({"policy": self.policy, "screening": self.index, "assigned_event_bindings": {}, "review": changed})
        self.assertEqual(len(list((self.root / "research_access/configurations").glob("*.json"))), 2)

    def test_missing_approval_incomplete_index_and_unmapped_history_are_rejected(self):
        body = {"policy": self.policy, "screening": self.index, "assigned_event_bindings": {}, "review": {**self.review, "approved": False}}
        with self.assertRaises(ValueError): self.admin.activate_sources(body)
        body["review"] = self.review
        body["screening"] = {**self.index, "coverage_status": "incomplete"}
        with self.assertRaises(ValueError): self.admin.activate_sources(body)
        body["screening"] = self.index
        body["policy"] = deepcopy(self.policy); body["policy"]["sources"][0]["kind"] = "assigned_history"
        with self.assertRaises(ValueError): self.admin.activate_sources(body)
        self.assertFalse((self.root / "research_access/active.json").exists())

    def test_source_retrieval_is_bounded_to_configured_source_ids(self):
        self.activate()
        calls = []
        def fetch(url, maximum, timeout):
            calls.append(url)
            return {"url": url, "content_type": "text/plain", "body": self.text.encode()}
        result = self.admin.retrieve("background", "without_history", fetcher=fetch)
        self.assertEqual(result["decision"], "allowed")
        self.assertEqual(result["content"]["text"], self.text)
        with self.assertRaises(ValueError): self.admin.retrieve("https://evil.example", "without_history", fetcher=fetch)
        self.assertEqual(len(calls), 1)

    def test_readiness_save_does_not_infer_missing_reviews_or_budget(self):
        gates = {key: {"ready": False, "evidence": ""} for key in GATES}
        gates["models"] = {"ready": True, "evidence": "Explicit offline fixture review"}
        record = self.admin.save_readiness(STUDY, {"config_sha256": "c" * 64, "gates": gates, "review": self.review})
        self.assertEqual(self.admin.readiness_record(STUDY), record)
        current = readiness(Studies().get(STUDY), self.root / "study_readiness")
        self.assertFalse(current["final_test_ready"])
        self.assertEqual([g["id"] for g in current["gates"] if g["ready"]], ["models"])
        path = self.root / "study_readiness" / (STUDY + ".json")
        changed = json.loads(path.read_text())
        changed["gates"]["sources"] = {"ready": True, "evidence": "tampered"}
        path.write_text(json.dumps(changed))
        self.assertFalse(any(g["ready"] for g in readiness(Studies().get(STUDY), self.root / "study_readiness")["gates"]))
        changed.pop("record_sha256")
        path.write_text(json.dumps(changed))
        self.assertFalse(any(g["ready"] for g in readiness(Studies().get(STUDY), self.root / "study_readiness")["gates"]))
        with self.assertRaises(ValueError): self.admin.save_readiness(STUDY, {"config_sha256": "0" * 64, "gates": gates, "review": self.review})

    def test_reviewed_coding_import_binds_source_model_and_population(self):
        c = self.models.save_contract(contract())
        s = snapshot(c=c)
        body = {"learning_plan_id": "fixture", "report_id": RID, "source_sha256": "d" * 64,
                "model_contract_id": c["sha256"], "records": [event(s, "learning-event", report_id=RID)],
                "coding_review": update_args(s)["coding_review"], "review": self.review}
        record = self.admin.save_coding(body)
        self.assertEqual(load_coding_receipt(self.root, RID), record)
        self.assertEqual(record["model_contract_sha256"], c["sha256"])
        for key, value in (("source_sha256", "0" * 64), ("model_contract_id", "bad")):
            with self.assertRaises(ValueError): self.admin.save_coding({**body, key: value})
        wrong = deepcopy(body); wrong["records"][0]["event_id"] = "different-event"
        with self.assertRaises(ValueError): self.admin.save_coding(wrong)

    def test_parameter_history_event_binding_is_server_authenticated(self):
        self.policy["sources"][0]["kind"] = "assigned_history"
        admin = StudyAdmin(self.root / "runtime", Studies(), Learning(), self.models)
        admin.activate_sources({"policy": self.policy, "screening": self.index,
                                     "assigned_event_bindings": {"background": "learning-event"}, "review": self.review})
        source = admin.source_status()
        admin.retrieve("background", "with_history", fetcher=lambda url, *args: {"url": url, "content_type": "text/plain", "body": self.text.encode()})
        ctx = {"condition": "with_history", "policy_sha256": source["policy_sha256"], "sources": [
            {"source_id": "background", "event_id": "wrong-event", "kind": "assigned_learning", "text": self.text,
             "sha256": digest(self.text), "screening": {"status": "allowed", "policy_sha256": source["policy_sha256"]}}]}
        prepared = self.models.prepare(self.models.save_contract(contract())["sha256"], ctx)
        import server
        with patch.object(server, "ROOT", self.root), patch.object(server, "model_service", return_value=self.models):
            with self.assertRaisesRegex(ValueError, "event is not authenticated"):
                server.parameter_source_guard(prepared)
            ctx["sources"][0]["event_id"] = "learning-event"
            corrected = self.models.prepare(self.models.save_contract(contract())["sha256"], ctx)
            self.assertEqual(server.parameter_source_guard(corrected)["status"], "allowed")


if __name__ == "__main__": unittest.main()
