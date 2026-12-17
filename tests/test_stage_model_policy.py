from copy import deepcopy
import json
import unittest

from v3.model_contracts import digest
from v3.providers import completion_request_body
from v3.stage_model_policy import (
    ASTRA_STAGES, FABLE_STAGES, SUPPORTED_BASELINE, StageModelPolicyError,
    stage_model_profile, validate_stage_model_profile, resolve_stage,
    prepare_stage_request, validate_prepared_request, verify_response_model,
)


class StageModelPolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = {"models": deepcopy(SUPPORTED_BASELINE), "coordinators": ["fable", "astra"]}
        self.task = {"instructions": "Explain supplied evidence only.", "narrative": "Invented observation.",
                     "schema": {"answer": "text"}}

    def test_baseline_envelopes_are_byte_identical_for_every_generative_stage(self):
        profile = stage_model_profile(self.config)
        for actor, stages in (("astra", ASTRA_STAGES), ("fable", FABLE_STAGES)):
            for stage in stages:
                with self.subTest(actor=actor, stage=stage):
                    actual = prepare_stage_request(profile, self.config, actor, stage, self.task)
                    expected = completion_request_body(self.config, actor, self.task)
                    self.assertEqual(json.dumps(actual["request"], allow_nan=False),
                                     json.dumps(expected, allow_nan=False))
                    self.assertFalse(actual["execution_enabled"])

    def test_model_only_changes_exact_model_and_preserves_task_effort_and_other_actor(self):
        p = stage_model_profile(self.config, "sol_model_only_v1")
        for stage in ASTRA_STAGES:
            actual = prepare_stage_request(p, self.config, "astra", stage, self.task)["request"]
            expected = completion_request_body(self.config, "astra", self.task)
            expected["model"] = "gpt-6.2-sol"
            self.assertEqual(actual, expected)
        for stage in FABLE_STAGES:
            self.assertEqual(prepare_stage_request(p, self.config, "fable", stage, self.task)["request"],
                             completion_request_body(self.config, "fable", self.task))

    def test_effort_only_keeps_models_and_changes_only_declared_effort(self):
        p = stage_model_profile(self.config, "selective_effort_only_v1")
        synth = prepare_stage_request(p, self.config, "astra", "synthesize", self.task)["request"]
        self.assertEqual(synth["model"], "gpt-6.2-astra")
        self.assertEqual(synth["reasoning"], {"effort": "high"})
        for stage in ["specialist:general", "encode", "decode", "decode_revision"]:
            self.assertEqual(resolve_stage(p, "astra", stage)["reasoning_effort"], "medium")
        self.assertEqual(resolve_stage(p, "astra", "research_plan")["reasoning_effort"], "low")

    def test_mixed_candidate_keeps_strong_synthesis_and_pinned_independent_review(self):
        p = stage_model_profile(self.config, "mixed_candidate_v1")
        self.assertEqual(resolve_stage(p, "astra", "research_plan")["model_id"], "gpt-6.2-sol")
        self.assertEqual(resolve_stage(p, "astra", "specialist:mechanical")["reasoning_effort"], "medium")
        self.assertEqual(resolve_stage(p, "astra", "synthesize")["model_id"], "gpt-6.2-astra")
        self.assertEqual(resolve_stage(p, "astra", "synthesize")["reasoning_effort"], "high")
        self.assertEqual(resolve_stage(p, "fable", "final_review")["model_id"], "claude-fable-5-2")
        self.assertEqual(resolve_stage(p, "fable", "final_review")["reasoning_effort"], "low")
        self.assertEqual(resolve_stage(p, "jev", "score")["model_id"], "jev-1.14.0")
        with self.assertRaises(StageModelPolicyError):
            prepare_stage_request(p, self.config, "jev", "score", self.task)

    def test_unknown_stage_actor_or_scope_has_no_fallback(self):
        p = stage_model_profile(self.config)
        for actor, stage in [("astra", "historical_learning"), ("astra", "semantic_evaluation"),
                             ("astra", "source_research_plan"),
                             ("fable", "specialist:general"), ("astra", "specialist:invented"),
                             ("unknown", "coordinate"), (None, "coordinate"), ("astra", None)]:
            with self.subTest(actor=actor, stage=stage), self.assertRaises(StageModelPolicyError):
                resolve_stage(p, actor, stage)

    def test_resealed_changed_profile_is_rejected(self):
        for change in ["effort", "model", "scope", "stage", "invariant", "type"]:
            p = stage_model_profile(self.config)
            if change == "effort": p["stages"]["astra/encode"]["reasoning_effort"] = "max"
            elif change == "model": p["stages"]["fable/coordinate"]["model_id"] = "gpt-6.2-sol"
            elif change == "scope": p["scope"] = "production"
            elif change == "stage": del p["stages"]["astra/specialist:general"]
            elif change == "invariant": p["invariants"]["forward_all_generated_candidates"] = False
            else: p["schema_version"] = True
            p["sha256"] = digest({k: v for k, v in p.items() if k != "sha256"})
            with self.subTest(change=change), self.assertRaises(StageModelPolicyError):
                validate_stage_model_profile(p)

    def test_changed_original_configuration_is_rejected(self):
        p = stage_model_profile(self.config)
        for actor, field, value in [("astra", "model_id", "unknown-model"),
                                    ("fable", "provider", "openai"),
                                    ("jev", "model_id", "jev-unpinned")]:
            config = deepcopy(self.config); config["models"][actor][field] = value
            with self.assertRaises(StageModelPolicyError):
                prepare_stage_request(p, config, "astra", "decode", self.task)

    def test_nonfinite_task_and_tampered_prepared_body_are_rejected(self):
        p = stage_model_profile(self.config)
        with self.assertRaises(StageModelPolicyError):
            prepare_stage_request(p, self.config, "astra", "decode", {"n": float("nan")})
        request = prepare_stage_request(p, self.config, "astra", "decode", self.task)
        request["request"]["reasoning"]["effort"] = "high"
        request["sha256"] = digest({k: v for k, v in request.items() if k != "sha256"})
        with self.assertRaises(StageModelPolicyError):
            validate_prepared_request(p, self.config, "astra", "decode", self.task, request)

    def test_malformed_profiles_and_empty_prepared_models_fail_cleanly(self):
        for invalid in [None, [], "baseline_v1", {}]:
            with self.subTest(profile=invalid), self.assertRaises(StageModelPolicyError):
                prepare_stage_request(invalid, self.config, "astra", "decode", self.task)
        empty = {"request": {}, "sha256": digest({"request": {}})}
        with self.assertRaises(StageModelPolicyError):
            verify_response_model(empty, {"model": None}, profile=stage_model_profile(self.config),
                                  configuration=self.config, actor="astra", stage="decode", task=self.task)

    def test_response_check_rejects_resealed_changed_model_effort_or_stage(self):
        p = stage_model_profile(self.config, "mixed_candidate_v1")
        for field in ["model", "effort", "stage"]:
            request = prepare_stage_request(p, self.config, "astra", "research_plan", self.task)
            if field == "model":
                request["request"]["model"] = "gpt-6.2-astra"
                request["selection"]["model_id"] = "gpt-6.2-astra"
            elif field == "effort":
                request["request"]["reasoning"]["effort"] = "high"
                request["selection"]["reasoning_effort"] = "high"
            else:
                request["selection"]["stage"] = "synthesize"
            request["request_sha256"] = digest(request["request"])
            request["sha256"] = digest({k: v for k, v in request.items() if k != "sha256"})
            with self.subTest(field=field), self.assertRaises(StageModelPolicyError):
                verify_response_model(request, {"model": request["request"]["model"]},
                                      profile=p, configuration=self.config, actor="astra",
                                      stage="research_plan", task=self.task)

    def test_result_model_check_and_copy_isolation(self):
        original = deepcopy(self.config); task = deepcopy(self.task)
        p = stage_model_profile(self.config, "mixed_candidate_v1")
        request = prepare_stage_request(p, self.config, "astra", "research_plan", self.task)
        expected = dict(profile=p, configuration=self.config, actor="astra", stage="research_plan", task=self.task)
        self.assertTrue(verify_response_model(request, {"model": "gpt-6.2-sol"}, **expected))
        with self.assertRaises(StageModelPolicyError):
            verify_response_model(request, {"model": "gpt-6.2-astra"}, **expected)
        request["selection"]["stage"] = "encode"
        with self.assertRaises(StageModelPolicyError):
            verify_response_model(request, {"model": "gpt-6.2-sol"}, **expected)
        self.assertEqual(self.config, original); self.assertEqual(self.task, task)
        p["stages"]["astra/research_plan"]["model_id"] = "altered"
        self.assertEqual(stage_model_profile(self.config, "mixed_candidate_v1")["stages"]["astra/research_plan"]["model_id"],
                         "gpt-6.2-sol")


if __name__ == "__main__":
    unittest.main()
