"""Invented local lineages verify one-resolution validation reuse only."""
import json
from unittest import TestCase
from unittest.mock import patch

from tests import test_learning_reuse as fixture
from v3 import learning_reuse
from v3.learning_reuse import LearningReuseError
from v3.study_learning import StudyLearningError


class LearningReuseDedupTests(TestCase):
    setUp = fixture.LearningReuseTests.setUp
    plan = fixture.LearningReuseTests.plan
    call = fixture.LearningReuseTests.call
    learn = fixture.LearningReuseTests.learn
    create = fixture.LearningReuseTests.create
    hashes = fixture.LearningReuseTests.hashes

    def _version_path(self, version):
        return (self.root / "learning" / self.source_plan["plan_id"] /
                "versions" / (version["version_id"] + ".json"))

    def test_identical_checkpoint_traverses_ancestry_once_with_same_outputs(self):
        self.learn()
        latest = self.learn()["knowledge"]
        for mode in ("frozen_snapshot", "continuation"):
            with self.subTest(mode=mode):
                binding = self.create(mode, latest["version_id"])
                before_files = self.hashes()
                before_calls = len(self.calls)
                plan = self.store._plan(self.source_plan["plan_id"])
                expected = {"binding": binding, "plan": plan, "knowledge": latest,
                            "progress": self.store._state(plan)}
                with patch.object(learning_reuse, "_version", wraps=learning_reuse._version) as versions, \
                        patch.object(self.store, "_knowledge", wraps=self.store._knowledge) as loads:
                    result = self.reuse.resolve(binding["sha256"], self.target, self.store)
                self.assertEqual(result, expected)
                self.assertEqual(versions.call_count, 1)
                # Two saved versions plus the None parent sentinel; the prior
                # duplicate traversal read those saved versions twice.
                self.assertEqual([call.args[1] for call in loads.call_args_list],
                                 [latest["version_id"], latest["parent_version_id"], None])
                self.assertEqual(self.hashes(), before_files)
                self.assertEqual(len(self.calls), before_calls)

    def test_distinct_starting_and_latest_versions_are_both_fully_validated(self):
        first = self.learn()["knowledge"]
        bindings = {mode: self.create(mode, first["version_id"])
                    for mode in ("frozen_snapshot", "continuation")}
        latest = self.learn()["knowledge"]
        for mode, binding in bindings.items():
            with self.subTest(mode=mode), \
                    patch.object(learning_reuse, "_version", wraps=learning_reuse._version) as versions, \
                    patch.object(self.store, "_knowledge", wraps=self.store._knowledge) as loads:
                result = self.reuse.resolve(binding["sha256"], self.target, self.store)
                self.assertEqual([call.args[2] for call in versions.call_args_list],
                                 [first["version_id"], latest["version_id"]])
                self.assertEqual([call.args[1] for call in loads.call_args_list],
                                 [first["version_id"], None, latest["version_id"],
                                  first["version_id"], None, first["version_id"]])
                self.assertEqual(result["knowledge"], first if mode == "frozen_snapshot" else latest)
                self.assertEqual(result["progress"]["completed_reports"], 2)

    def test_changed_parent_is_rejected_on_the_next_resolve(self):
        parent = self.learn()["knowledge"]
        latest = self.learn()["knowledge"]
        binding = self.create("frozen_snapshot", latest["version_id"])
        self.reuse.resolve(binding["sha256"], self.target, self.store)
        path = self._version_path(parent)
        changed = json.loads(path.read_text())
        changed["processed_report_ids"][0] = "invented-tampered-report"
        path.write_text(json.dumps(changed))
        with self.assertRaises((LearningReuseError, StudyLearningError)):
            self.reuse.resolve(binding["sha256"], self.target, self.store)

    def test_missing_parent_is_rejected_on_the_next_resolve(self):
        parent = self.learn()["knowledge"]
        latest = self.learn()["knowledge"]
        binding = self.create("frozen_snapshot", latest["version_id"])
        self.reuse.resolve(binding["sha256"], self.target, self.store)
        self._version_path(parent).unlink()
        with self.assertRaises((OSError, LearningReuseError, StudyLearningError)):
            self.reuse.resolve(binding["sha256"], self.target, self.store)

    def test_progress_and_distinct_latest_are_not_trusted_from_prior_resolve(self):
        first = self.learn()["knowledge"]
        binding = self.create("frozen_snapshot", first["version_id"])
        self.reuse.resolve(binding["sha256"], self.target, self.store)
        latest = self.learn()["knowledge"]
        self._version_path(latest).unlink()
        with self.assertRaises((OSError, LearningReuseError, StudyLearningError)):
            self.reuse.resolve(binding["sha256"], self.target, self.store)

    def test_progress_count_is_still_checked_when_identity_is_equal(self):
        latest = self.learn()["knowledge"]
        binding = self.create("frozen_snapshot", latest["version_id"])
        self.reuse.resolve(binding["sha256"], self.target, self.store)
        path = self.root / "learning" / self.source_plan["plan_id"] / "progress.json"
        state = json.loads(path.read_text())
        state["completed_reports"] = 0
        path.write_text(json.dumps(state))
        with self.assertRaisesRegex(LearningReuseError, "no longer descends"):
            self.reuse.resolve(binding["sha256"], self.target, self.store)

    def test_returned_mutation_does_not_create_a_cross_call_cache(self):
        latest = self.learn()["knowledge"]
        binding = self.create("frozen_snapshot", latest["version_id"])
        result = self.reuse.resolve(binding["sha256"], self.target, self.store)
        result["knowledge"]["processed_report_ids"][0] = "caller-mutation"
        result["progress"]["completed_reports"] = 0
        with patch.object(learning_reuse, "_version", wraps=learning_reuse._version) as versions:
            repeated = self.reuse.resolve(binding["sha256"], self.target, self.store)
        self.assertEqual(versions.call_count, 1)
        self.assertEqual(repeated["knowledge"], latest)
        self.assertEqual(repeated["progress"]["completed_reports"], 1)

    def test_empty_continuation_remains_empty_and_is_rechecked_later(self):
        binding = self.create("continuation", None)
        with patch.object(learning_reuse, "_version", wraps=learning_reuse._version) as versions:
            empty = self.reuse.resolve(binding["sha256"], self.target, self.store)
        self.assertIsNone(empty["knowledge"])
        self.assertEqual(versions.call_count, 1)
        latest = self.learn()["knowledge"]
        with patch.object(learning_reuse, "_version", wraps=learning_reuse._version) as versions:
            result = self.reuse.resolve(binding["sha256"], self.target, self.store)
        self.assertEqual(versions.call_count, 2)
        self.assertEqual(result["knowledge"], latest)

