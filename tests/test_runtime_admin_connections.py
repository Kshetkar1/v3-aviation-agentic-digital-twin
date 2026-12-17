"""Runtime paths consume the same authenticated records as the local UI."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from v3.model_contracts import digest
from v3.research_tools import from_runtime, SpecialistResearch
from v3.runtime_capabilities import table_updater
from v3.study_admin import StudyAdmin, StudyAdminError


class RuntimeAdminConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.provider = Mock()

    def activate(self):
        return StudyAdmin(self.root, None, None, None).activate_sources({
            "policy": {"schema_version": 1, "sources": [], "max_bytes": 2000, "timeout_seconds": 5},
            "screening": {"schema_version": 1, "coverage_status": "reviewed", "held_out": [],
                          "assigned_history": [], "ambiguous_patterns": []},
            "assigned_event_bindings": {},
            "review": {"approved": True, "reviewer": "offline test", "scope": "invented empty inventory"}})

    def test_missing_configuration_withholds_without_a_planner_call(self):
        result = from_runtime(self.root, self.provider)("general", {})
        self.assertEqual(result["references"], [])
        self.assertEqual(result["receipts"][0]["status"], "withheld")
        self.provider.complete.assert_not_called()

    def test_runtime_uses_atomic_import_instead_of_legacy_side_files(self):
        status = self.activate()
        research = from_runtime(self.root, self.provider)
        self.assertIsInstance(research, SpecialistResearch)
        self.assertEqual(research.gateway.policy_sha256, status["policy_sha256"])
        self.assertFalse((self.root / "research_access/policy.json").exists())
        self.provider.complete.assert_not_called()

    def test_tampered_source_configuration_fails_before_planning(self):
        self.activate()
        active = self.root / "research_access/active.json"
        packet = json.loads(active.read_text())
        packet["configuration_sha256"] = "f" * 64
        active.write_text(json.dumps(packet))
        with self.assertRaises(StudyAdminError):
            from_runtime(self.root, self.provider)
        self.provider.complete.assert_not_called()

    def test_coding_loader_requires_integrity_and_matching_model(self):
        report = {"report_id": "report-" + "a" * 24, "source_sha256": "b" * 64}
        packet = {**report, "model_contract_sha256": "c" * 64, "records": [], "coding_review": {}}
        packet["record_sha256"] = digest(packet)
        directory = self.root / "learning_codings"
        directory.mkdir()
        path = directory / (report["report_id"] + ".json")
        path.write_text(json.dumps(packet))
        update = table_updater({"table_update_policy": {"prior_strengths": {}}}, self.root)
        with patch("v3.runtime_capabilities.update_parameter_snapshot") as calculate:
            with self.assertRaisesRegex(ValueError, "different mathematical model"):
                update(report, {}, {"model_contract_sha256": "d" * 64})
            calculate.assert_not_called()
            update(report, {}, {"model_contract_sha256": "c" * 64})
            calculate.assert_called_once()
        broken = deepcopy(packet)
        broken["records"] = [{}]
        path.write_text(json.dumps(broken))
        with self.assertRaises(StudyAdminError):
            update(report, {}, {"model_contract_sha256": "c" * 64})
