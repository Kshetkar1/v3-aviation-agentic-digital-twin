"""Instruction experiments are explicit, bounded and separate from defaults."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

import test_study_service as fixture
from v3.engine import ScriptedProviders, RunError, demo, run
from v3.execution_settings import ExecutionSettingsStore
from v3.model_contracts import digest
from v3.prompt_profiles import (PromptProfileError, causal_focus_profile,
                                instruction_addition, validate_prompt_profile)


DIAGNOSIS = {"task_type": "diagnosis", "question": "Which possible cause explains the reported indications?",
             "observation_cutoff": "Only supplied invented observations.",
             "forecast_event": None, "forecast_horizon": None}


class CaptureProvider(ScriptedProviders):
    def __init__(self, revise=False):
        self.calls = []
        self.revise = revise

    def complete(self, actor, stage, task):
        self.calls.append((actor, stage, deepcopy(task)))
        packet = super().complete(actor, stage, task)
        if self.revise and stage == "final_review":
            packet["data"]["verdict"] = "revise"
            packet["data"]["issues"] = [{"section": "summary", "problem": "Fixture review",
                                         "correction": "Retain the supported explanation."}]
        return packet

    def score(self, task):
        self.calls.append(("jev", "score", deepcopy(task)))
        return super().score(task)


class PromptProfileTests(unittest.TestCase):
    def test_known_profile_is_hash_bound_and_returns_isolated_copies(self):
        profile = causal_focus_profile()
        self.assertEqual(profile["sha256"], digest({k: v for k, v in profile.items() if k != "sha256"}))
        validated = validate_prompt_profile(profile)
        validated["stages"].append("coordinate")
        self.assertNotIn("coordinate", profile["stages"])
        self.assertEqual(causal_focus_profile(), profile)

    def test_unknown_rehashed_wording_scope_and_types_fail_closed(self):
        for field, value in [("version", "arbitrary"), ("shared_instruction", "Invent causes"),
                             ("stages", ["coordinate"]), ("schema_version", True), ("sha256", "0" * 64)]:
            with self.subTest(field=field):
                bad = causal_focus_profile()
                bad[field] = value
                if field != "sha256":
                    bad["sha256"] = digest({k: v for k, v in bad.items() if k != "sha256"})
                with self.assertRaises(PromptProfileError):
                    validate_prompt_profile(bad)
        for bad in [None, "causal_focus_v1", {}, {**causal_focus_profile(), "extra": True}]:
            with self.assertRaises(PromptProfileError):
                validate_prompt_profile(bad)

    def test_scope_excludes_routing_scoring_encoding_and_review(self):
        profile = causal_focus_profile()
        for stage in ["specialist:general", "specialist:mechanical", "synthesize", "decode", "decode_revision"]:
            self.assertTrue(instruction_addition(profile, stage))
        for stage in ["coordinate", "score", "encode", "explanation_graph", "bayesian",
                      "source_research_plan", "final_review", "final_review_recheck"]:
            self.assertEqual(instruction_addition(profile, stage), "")

    def test_default_requests_are_identical_and_profile_is_absent(self):
        first, second = CaptureProvider(), CaptureProvider()
        a = run(demo()["narrative"], mode="live", providers=first)
        b = run(demo()["narrative"], mode="live", providers=second, prompt_profile=None)
        self.assertEqual(first.calls, second.calls)
        self.assertNotIn("prompt_profile", a)
        self.assertNotIn("prompt_profile", b)

    def test_only_declared_requests_change_including_writer_revision(self):
        original, candidate = CaptureProvider(revise=True), CaptureProvider(revise=True)
        before = run(demo()["narrative"], mode="live", providers=original, task=DIAGNOSIS)
        profile = causal_focus_profile()
        after = run(demo()["narrative"], mode="live", providers=candidate, prompt_profile=profile, task=DIAGNOSIS)
        self.assertEqual(len(original.calls), len(candidate.calls))
        changed = []
        for (actor, stage, baseline), (other_actor, other_stage, experimental) in zip(original.calls, candidate.calls):
            self.assertEqual((actor, stage), (other_actor, other_stage))
            addition = instruction_addition(profile, stage)
            if addition:
                expected = deepcopy(baseline)
                expected["instructions"] += " " + addition
                self.assertEqual(experimental, expected)
                changed.append(stage)
            else:
                self.assertEqual(experimental, baseline)
        self.assertIn("decode_revision", changed)
        self.assertIn("synthesize", changed)
        self.assertEqual(after["prompt_profile"], profile)
        self.assertEqual(before["routing"], after["routing"])
        self.assertEqual(before["rankings"], after["rankings"])
        self.assertEqual(after["selected"], after["rankings"])
        self.assertEqual(after["candidate_handoff"]["forwarded_count"], len(after["synthesis"]["candidates"]))
        self.assertEqual(before["encoding"], after["encoding"])
        self.assertEqual(before["bayesian"], after["bayesian"])
        self.assertEqual(profile, causal_focus_profile())

    def test_invalid_profile_fails_before_provider_or_fixed_demo(self):
        provider = CaptureProvider()
        with self.assertRaises(PromptProfileError):
            run(demo()["narrative"], mode="live", providers=provider, prompt_profile={})
        self.assertEqual(provider.calls, [])
        with self.assertRaises(RunError):
            run(demo()["narrative"], providers=provider, prompt_profile=causal_focus_profile())
        self.assertEqual(provider.calls, [])

    def test_profile_cannot_be_applied_to_an_implicit_or_forecast_task(self):
        provider = CaptureProvider()
        for task in [None, {**DIAGNOSIS, "task_type": "prognosis", "forecast_event": "Later loss of indication",
                            "forecast_horizon": "Before the end of the next phase"}]:
            with self.subTest(task=task), self.assertRaisesRegex(RunError, "explicit diagnosis"):
                run(demo()["narrative"], mode="live", providers=provider, prompt_profile=causal_focus_profile(), task=task)
        self.assertEqual(provider.calls, [])


class ProfileSettingsTests(unittest.TestCase):
    def setUp(self):
        fixture.StudyServiceTests.setUp(self)

    def test_prepared_profile_changes_frozen_identity_without_mutating_input(self):
        baseline = self.service.prepare("study", "learn-id", self.settings)
        settings = {**self.settings, "prompt_profile": causal_focus_profile()}
        expected = deepcopy(settings)
        candidate = self.service.prepare("study", "learn-id", settings)
        plan = candidate["plan"]["plan"]
        self.assertEqual(settings, expected)
        self.assertEqual(plan["shared_settings"]["prompt_profile"], expected["prompt_profile"])
        self.assertEqual(plan["frozen"]["shared_settings_sha256"], digest(plan["shared_settings"]))
        self.assertNotEqual(baseline["plan"]["sha256"], candidate["plan"]["sha256"])
        self.assertEqual(self.learning.calls, 0)
        self.assertEqual(self.source.reference_reads, 0)

    def test_settings_store_preserves_profile_and_rejects_forecast_scope(self):
        settings = {**self.settings, "prompt_profile": causal_focus_profile()}
        store = ExecutionSettingsStore("/unused", None, Mock())
        result = store._resolve(settings, {"task_type": "diagnosis"})
        self.assertEqual(result["prompt_profile"], settings["prompt_profile"])
        with self.assertRaisesRegex(ValueError, "only to a diagnosis"):
            store._resolve(settings, {"task_type": "prognosis"})

    def test_settings_and_service_reject_modified_profile_before_source_access(self):
        bad = causal_focus_profile()
        bad["shared_instruction"] += " Modified"
        bad["sha256"] = digest({k: v for k, v in bad.items() if k != "sha256"})
        settings = {**self.settings, "prompt_profile": bad}
        store = ExecutionSettingsStore("/unused", None, Mock())
        with self.assertRaises(PromptProfileError):
            store._resolve(settings)
        with patch.object(self.service, "catalog", side_effect=AssertionError("no source access")):
            with self.assertRaises(PromptProfileError):
                self.service.prepare("study", "learn-id", settings)

    def test_direct_runner_cannot_freeze_unknown_rehashed_profile(self):
        prepared = self.service.prepare("study", "learn-id", self.settings)
        plan = deepcopy(prepared["plan"]["plan"])
        bad = causal_focus_profile()
        bad["version"] = "unknown"
        bad["sha256"] = digest({k: v for k, v in bad.items() if k != "sha256"})
        plan["shared_settings"]["prompt_profile"] = bad
        plan["frozen"]["shared_settings_sha256"] = digest(plan["shared_settings"])
        with self.assertRaises(PromptProfileError):
            self.service.runner.prepare(plan)

    def test_runtime_passes_exact_frozen_profile_to_both_predictions(self):
        profile = causal_focus_profile()
        prepared = self.service.prepare("study", "learn-id", {**self.settings, "prompt_profile": profile})
        identity = prepared["plan"]["sha256"]
        for _ in range(3):
            result = self.service.run_step(identity, ScriptedProviders(), budget=None,
                                           readiness=lambda *args: {"ready": True, "reasons": []})
        self.assertEqual(len(result["raw_runs"]), 2)
        for record in result["raw_runs"]:
            self.assertEqual(record["result"]["prompt_profile"], profile)
        self.assertEqual(self.source.reference_reads, 0)

    def test_runtime_revalidates_profile_before_provider_construction(self):
        prepared = self.service.prepare("study", "learn-id", {**self.settings, "prompt_profile": causal_focus_profile()})
        bad = deepcopy(prepared["plan"])
        bad["plan"]["shared_settings"]["prompt_profile"]["version"] = "changed"
        with patch.object(self.service.runner, "get_plan", return_value=bad):
            with self.assertRaises(PromptProfileError):
                self.service._validated_execution(prepared["plan"]["sha256"])


if __name__ == "__main__":
    unittest.main()
