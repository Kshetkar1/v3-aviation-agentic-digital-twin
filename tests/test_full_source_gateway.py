"""Full private corpus integration, using invented source text only."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.fingerprint_store import build_fingerprint_store
from v3.model_contracts import digest
from v3.source_gateway import FrozenSourceGateway
from v3.study_admin import StudyAdmin, load_source_configuration


class FullSourceGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.corpus = self.root / "source_screening/full_corpus"
        self.index = {"schema_version": 1, "coverage_status": "incomplete",
                      "held_out": [self.entry("held-event")],
                      "assigned_history": [self.entry("history-event")], "ambiguous_patterns": []}
        self.records = []
        for partition, event in (("held_out", "held-event"), ("assigned_history", "history-event")):
            fields = {field: " ".join(f"{partition}{field}{i}" for i in range(150))
                      for field in ("narr_accp", "narr_accf", "narr_cause")}
            self.records.append({"event_id": event, "aircraft_key": "1", "partition": partition,
                                 "fields": fields})
        built = build_fingerprint_store(self.records, {
            "source_sha256": "a" * 64, "cohort_sha256": "b" * 64,
            "screening_content_sha256": digest({k: v for k, v in self.index.items() if k != "coverage_status"}),
            "expected_records": {"held_out": 1, "assigned_history": 1}}, self.corpus)
        self.index["fingerprint_store"] = built["reference"]
        self.url = "https://engineering.example.org/reference"
        self.calls = []

    @staticmethod
    def entry(event):
        return {"identifiers": [event], "aliases": [], "urls": [], "text_fragments": [], "text_fingerprints": []}

    def gateway(self, text, *, index=None):
        policy = {"schema_version": 1, "sources": [{"source_id": "background", "url": self.url,
                   "kind": "background", "content_sha256": sha256(text.encode()).hexdigest()}],
                  "max_bytes": 10000, "timeout_seconds": 2}
        def fetch(url, limit, timeout):
            self.calls.append(url)
            return {"url": url, "body": text, "content_type": "text/plain"}
        selected = deepcopy(self.index if index is None else index)
        selected["coverage_status"] = "reviewed"
        return FrozenSourceGateway(policy, selected, root=self.root / "receipts", fetcher=fetch,
                                   corpus_root=self.corpus)

    def test_late_windows_in_each_field_block_without_returning_private_text(self):
        for field in self.records[0]["fields"]:
            phrase = " ".join(self.records[0]["fields"][field].split()[-8:])
            for condition in ("without_history", "with_history"):
                with self.subTest(field=field, condition=condition):
                    result = self.gateway("New prefix " + phrase).retrieve(self.url, condition)
                    self.assertEqual(result["decision"], "blocked")
                    self.assertNotIn(phrase, json.dumps(result))
                    self.assertNotIn("content", result)
        self.assertFalse((self.root / "receipts/cache").exists())

    def test_history_copy_only_restricted_to_control_and_engineering_control_passes(self):
        phrase = " ".join(self.records[1]["fields"]["narr_accp"].split()[-8:])
        self.assertEqual(self.gateway(phrase).retrieve(self.url, "without_history")["decision"], "blocked")
        self.assertEqual(self.gateway(phrase).retrieve(self.url, "with_history")["decision"], "allowed")
        control = "Engineering discussion of cylinder vibration and fatigue during a landing roll."
        for condition in ("without_history", "with_history"):
            self.assertEqual(self.gateway(control).retrieve(self.url, condition)["decision"], "allowed")

    def test_index_binding_and_root_are_required_before_fetch(self):
        changed = deepcopy(self.index)
        changed["held_out"][0]["aliases"].append("different case identity")
        with self.assertRaisesRegex(ValueError, "different screening index"):
            self.gateway("Engineering reference", index=changed)
        gateway = self.gateway("Engineering reference")
        with self.assertRaisesRegex(ValueError, "corpus root"):
            FrozenSourceGateway(gateway.policy, gateway.index, root=self.root / "receipts")
        bad = deepcopy(self.index)
        bad["fingerprint_store"]["store_id"] = "../private"
        with self.assertRaises(ValueError):
            self.gateway("Engineering reference", index=bad)
        self.assertFalse(self.calls)

    def test_changed_store_after_open_withheld_before_fetch(self):
        gateway = self.gateway("Engineering reference")
        database = self.corpus / self.index["fingerprint_store"]["store_id"] / "fingerprints.sqlite"
        with database.open("ab") as stream:
            stream.write(b"changed")
        result = gateway.retrieve(self.url, "with_history")
        self.assertEqual(result["decision"], "withheld")
        self.assertEqual(result["receipt"]["reason"], "private_fingerprint_store_unverifiable")
        self.assertFalse(self.calls)

    def test_admin_promotion_preserves_store_binding_and_exposes_only_safe_summary(self):
        gateway = self.gateway("Engineering reference")
        admin = StudyAdmin(self.root, None, None, None)
        with patch("socket.create_connection", side_effect=AssertionError("network must not run")):
            status = admin.activate_sources({"policy": gateway.policy, "screening": gateway.index,
                "assigned_event_bindings": {}, "review": {"approved": True, "reviewer": "fixture reviewer",
                                                            "scope": "Invented full corpus integration only"}})
            loaded = load_source_configuration(self.root)
        self.assertEqual(loaded["screening"]["fingerprint_store"], self.index["fingerprint_store"])
        coverage = status["fingerprint_coverage"]
        self.assertEqual(coverage["mode"], "full_corpus_exact_windows")
        self.assertTrue(coverage["full_field_coverage"])
        self.assertFalse(coverage["coverage_reviewed"])
        self.assertEqual(coverage["partitions"]["held_out"]["records"], 1)
        self.assertEqual(status["coverage_status"], "reviewed")
        self.assertNotIn("held-event", json.dumps(status))
        self.assertNotIn("text_fingerprints", json.dumps(status))
        self.assertFalse(self.calls)

    def test_legacy_mode_remains_explicit_and_incomplete_full_corpus_is_not_admitted(self):
        gateway = self.gateway("Engineering reference")
        legacy = deepcopy(gateway.index)
        del legacy["fingerprint_store"]
        summary = FrozenSourceGateway(gateway.policy, legacy, root=self.root / "legacy").summary()
        self.assertEqual(summary["fingerprint_coverage"]["mode"], "sampled_exact_windows")
        self.assertFalse(summary["fingerprint_coverage"]["full_field_coverage"])
        incomplete = deepcopy(gateway.index)
        incomplete["coverage_status"] = "incomplete"
        configured = FrozenSourceGateway(gateway.policy, incomplete, root=self.root / "incomplete",
                                        corpus_root=self.corpus)
        self.assertEqual(configured.retrieve(self.url, "with_history")["receipt"]["reason"],
                         "screening_coverage_incomplete")
        with self.assertRaises(ValueError):
            StudyAdmin(self.root, None, None, None).activate_sources({"policy": gateway.policy,
                "screening": incomplete, "assigned_event_bindings": {},
                "review": {"approved": True, "reviewer": "fixture", "scope": "not admitted"}})


if __name__ == "__main__":
    unittest.main()
