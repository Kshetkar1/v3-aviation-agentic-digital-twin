"""Invented fixtures verify explicit reuse, never new model learning."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest

from tests import test_study_learning as fixture
from v3.learning_reuse import LearningReuseError, LearningReuseStore
from v3.model_contracts import digest
from v3.study_learning import StudyLearningBusy, StudyLearningError


class LearningReuseTests(unittest.TestCase):
    def setUp(self):
        fixture.StudyLearningTests.setUp(self)
        self.reuse = LearningReuseStore(self.root / "reuse")
        self.target = self.studies.create({"title": "Separate forecast study", "package_id": self.package.name,
            "task_type": "prognosis", "question": "What happens next?",
            "forecast_horizon": {"kind": "event", "description": "Before stopping"}})
        self.source_plan = self.plan()

    def plan(self, **kwargs):
        return fixture.StudyLearningTests.plan(self, **kwargs)

    def call(self, actor, stage, task):
        return fixture.StudyLearningTests.call(self, actor, stage, task)

    def learn(self):
        return self.store.run_next(self.source_plan["plan_id"], self.call)

    def hashes(self):
        return {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (self.root / "learning").rglob("*.json")}

    def create(self, mode, version):
        return self.reuse.create(self.target, self.store, source_plan_id=self.source_plan["plan_id"],
                                 mode=mode, starting_version_id=version)

    def test_frozen_snapshot_keeps_exact_original_version_without_copying_or_calls(self):
        first = self.learn(); before = self.hashes(); calls = len(self.calls)
        binding = self.create("frozen_snapshot", first["knowledge"]["version_id"])
        self.assertEqual(self.hashes(), before); self.assertEqual(len(self.calls), calls)
        self.assertEqual(binding["source_plan_id"], self.source_plan["plan_id"])
        self.assertEqual(binding["starting_completed_reports"], 1)
        self.assertEqual(len(list(self.reuse.root.glob("*.json"))), 1)
        self.learn()
        resolved = self.reuse.resolve(binding["sha256"], self.target, self.store)
        self.assertEqual(resolved["knowledge"], first["knowledge"])
        self.assertEqual(resolved["progress"]["completed_reports"], 2)
        self.assertFalse(binding["copies_learning"])

    def test_continuation_tracks_only_valid_descendants_without_relearning(self):
        first = self.learn()
        binding = self.create("continuation", first["knowledge"]["version_id"])
        second = self.learn(); before = self.hashes(); calls = len(self.calls)
        resolved = self.reuse.resolve(binding["sha256"], self.target, self.store)
        self.assertEqual(resolved["knowledge"], second["knowledge"])
        self.assertEqual(resolved["binding"]["starting_version_id"], first["knowledge"]["version_id"])
        self.assertEqual(self.hashes(), before); self.assertEqual(len(self.calls), calls)
        self.assertEqual(self.reuse.get(binding["sha256"], self.target, self.store), binding)

    def test_target_package_or_full_test_overlap_is_rejected(self):
        first = self.learn()
        changed = deepcopy(self.target); changed.pop("config_sha256")
        changed["dataset"]["manifest_sha256"] = "0" * 64; changed["config_sha256"] = digest(changed)
        with self.assertRaises(LearningReuseError):
            self.reuse.create(changed, self.store, source_plan_id=self.source_plan["plan_id"],
                              mode="frozen_snapshot", starting_version_id=first["knowledge"]["version_id"])
        original = self.store._inventory
        def overlap(study):
            source, inventory, tests = original(study)
            return source, inventory, tests | {self.source_plan["reports"][-1]["source"]["ev_id"]}
        self.store._inventory = overlap
        with self.assertRaises(LearningReuseError): self.create("continuation", first["knowledge"]["version_id"])

    def test_resealed_binding_cannot_change_model_roster_method_order_or_target(self):
        first = self.learn(); binding = self.create("frozen_snapshot", first["knowledge"]["version_id"])
        for key, value in [("roles_sha256", "0" * 64), ("method", "invented"),
                           ("ordered_reports_sha256", "0" * 64), ("excluded_event_ids_sha256", "0" * 64),
                           ("model_identity", {"actor": "astra", "provider": "another", "model_id": "changed"}),
                           ("target_study_config_sha256", "0" * 64)]:
            changed = deepcopy(binding); changed.pop("sha256"); changed[key] = value; changed["sha256"] = digest(changed)
            self.reuse._write(changed)
            with self.subTest(key=key), self.assertRaises(LearningReuseError):
                self.reuse.get(changed["sha256"], self.target, self.store)

    def test_checkpoint_from_another_plan_and_rewind_are_rejected(self):
        first = self.learn(); binding = self.create("continuation", first["knowledge"]["version_id"])
        second = self.learn()
        with self.assertRaises(LearningReuseError): self.create("continuation", first["knowledge"]["version_id"])
        path = self.root / "learning" / self.source_plan["plan_id"] / "progress.json"
        state = json.loads(path.read_text()); state.update(latest_version_id=None, completed_reports=0)
        path.write_text(json.dumps(state))
        with self.assertRaises(LearningReuseError): self.reuse.resolve(binding["sha256"], self.target, self.store)
        state.update(latest_version_id=second["knowledge"]["version_id"], completed_reports=2)
        path.write_text(json.dumps(state))
        other = self.store.prepare(self.study["study_id"], self.source_plan["roles"],
                                   {"actor": "astra", "provider": "fixture-only", "model_id": "other-fixture"})
        other_version = self.store.run_next(other["plan_id"], self.call)["knowledge"]["version_id"]
        with self.assertRaises((LearningReuseError, StudyLearningError)):
            self.create("frozen_snapshot", other_version)

    def test_active_or_uncertain_source_cannot_be_silently_continued(self):
        first = self.learn()
        with self.store._lock(self.source_plan["plan_id"]):
            with self.assertRaises(StudyLearningBusy): self.create("continuation", first["knowledge"]["version_id"])
        def unknown(*args): raise TimeoutError("invented timeout")
        with self.assertRaises(StudyLearningError): self.store.run_next(self.source_plan["plan_id"], unknown)
        with self.assertRaises(LearningReuseError): self.create("continuation", first["knowledge"]["version_id"])
        frozen = self.create("frozen_snapshot", first["knowledge"]["version_id"])
        self.assertEqual(frozen["starting_completed_reports"], 1)

    def test_picker_returns_only_safe_compatible_metadata_and_never_creates_binding(self):
        self.learn(); before = self.hashes(); calls = len(self.calls)
        choices = self.reuse.candidates(self.target, self.store)
        self.assertEqual(len(choices), 1)
        self.assertEqual(choices[0]["completed_reports"], 1)
        serialized = json.dumps(choices)
        for forbidden in ("historical_notes", "role_states", "Engine vibration", "PRIVATE_TEST", "Recorded historical"):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(self.hashes(), before); self.assertEqual(len(self.calls), calls)
        self.assertFalse(self.reuse.root.exists())

    def test_saved_link_listing_is_metadata_only_and_target_filtered(self):
        first = self.learn(); binding = self.create("frozen_snapshot", first["knowledge"]["version_id"])
        before = self.hashes(); count = len(self.calls)
        rows = self.reuse.list_records(self.target["study_id"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), {"sha256", "source_plan_id", "source_study_id", "target_study_id", "mode",
                                       "starting_version_id", "starting_completed_reports", "created_at"})
        self.assertEqual(rows[0]["sha256"], binding["sha256"])
        self.assertNotIn("role_states", rows[0]); self.assertNotIn("reports", rows[0])
        self.assertNotIn("Engine vibration", json.dumps(rows))
        self.assertEqual(self.reuse.list_records("another-study"), [])
        self.assertEqual(before, self.hashes()); self.assertEqual(count, len(self.calls))

    def test_empty_snapshot_and_tampered_or_redirected_binding_fail(self):
        with self.assertRaises(LearningReuseError): self.create("frozen_snapshot", None)
        binding = self.create("continuation", None)
        self.assertEqual(self.reuse.resolve(binding["sha256"], self.target, self.store)["knowledge"], None)
        path = self.reuse._path(binding["sha256"]); original = path.read_bytes()
        changed = json.loads(original); changed["starting_completed_reports"] = 7
        path.write_text(json.dumps(changed))
        with self.assertRaises(LearningReuseError): self.reuse.get(binding["sha256"], self.target, self.store)
        path.unlink(); target = self.root / "redirect.json"; target.write_bytes(original); path.symlink_to(target)
        with self.assertRaises(LearningReuseError): self.reuse.get(binding["sha256"], self.target, self.store)


if __name__ == "__main__":
    unittest.main()
