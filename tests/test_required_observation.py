"""Invented model eligibility checks; no source data or provider calls."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from tests.test_evidence_eligibility import model, packet, encoded, rehash
from tests import test_evidence_policy_engine as policy_fixtures
from tests.test_model_parameters import snapshot
from tests.test_shared_initial_parameters import OfflineActors
from v3.bayes import infer
from v3.engine import run, RunError
from v3.evidence_eligibility import gate_encoding, validate_policy, EvidenceEligibilityError
from v3.model_contracts import digest, validate_model_contract, ModelContractError


class RequiredObservationTests(unittest.TestCase):
    def setup_run(self, state="indeterminate", required=True, missing=False):
        args, captured = policy_fixtures.EvidencePolicyEngineTests().setup_run(state)
        contract = args["model_contract"]
        if required is not None:
            contract["context"]["evidence_policy"]["rules"][0]["required_for_inference"] = required
        rehash(contract)
        params = snapshot(c=contract)
        args["parameter_snapshot"] = params
        args["admitted_model"] = {"model": deepcopy(params["model"]), "review": {
            "status": "reviewed", "reviewer": "Offline fixture", "scope": "Invented software check only",
            "parameter_sources": ["parameter-snapshot:" + params["sha256"]]}}
        args["evidence_packet"] = packet(contract, args["narrative"])
        if missing:
            class MissingActors(OfflineActors):
                def complete(self, actor, stage, value):
                    captured.append((stage, deepcopy(value)))
                    return super().complete(actor, stage, value)
            args["providers"] = MissingActors()
        return args, captured

    def test_missing_and_excluded_required_evidence_skip_solver_keep_answer(self):
        for missing in (False, True):
            with self.subTest(missing=missing):
                args, captured = self.setup_run(missing=missing)
                with patch("v3.engine.infer", side_effect=AssertionError("No solver for unavailable input")) as solver:
                    result = run(**args)
                solver.assert_not_called()
                self.assertEqual(result["status"], "completed")
                self.assertTrue(result["assessments"])
                self.assertTrue(result["rankings"])
                self.assertTrue(result["before"]["text"])
                self.assertTrue(result["after"]["text"])
                self.assertEqual(result["bayesian"]["status"], "unavailable")
                self.assertEqual(result["bayesian"]["reason_code"], "required_observation_unavailable")
                self.assertEqual(result["bayesian"]["missing_nodes"], ["examination"])
                self.assertEqual(result["bayesian"]["prior"], {})
                self.assertEqual(result["bayesian"]["posterior"], {})
                self.assertEqual(result["bayesian"]["graph"]["highlight_states"], {})
                receipt = result["encoding"]["eligibility"]
                self.assertEqual(receipt["inference_availability"]["status"], "unavailable")
                self.assertEqual(receipt["sha256"], digest({k:v for k,v in receipt.items() if k != "sha256"}))
                if not missing:
                    self.assertEqual(receipt["original_evidence"], {"examination": "indeterminate"})
                self.assertIn("decode", [stage for stage, _ in captured])

    def test_supported_required_observation_computes(self):
        args, _ = self.setup_run("specified_features")
        with patch("v3.engine.infer", wraps=infer) as solver:
            result = run(**args)
        self.assertEqual(solver.call_count, 2)
        self.assertEqual(result["bayesian"]["status"], "computed")
        self.assertEqual(result["encoding"]["eligibility"]["inference_availability"], {
            "status": "available", "reason_code": None,
            "required_nodes": ["examination"], "missing_nodes": []})

    def test_unavailable_writer_receives_metadata_not_admitted_probability_tables(self):
        args, captured = self.setup_run()
        result = run(**args)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["after"]["text"])
        self.assertEqual(result["model_admission"]["model"], args["admitted_model"]["model"])
        self.assertEqual(result["parameter_service"]["snapshot"], args["parameter_snapshot"])
        for stage, value in captured:
            if stage not in ("decode", "decode_revision"):
                continue
            context = value["context"]
            if stage == "decode_revision":
                context = context["evidence_context"]
            numerical = context["bayesian_result"]
            self.assertTrue(numerical["parameters_withheld"])
            self.assertEqual(numerical["graph"]["nodes"], [])
            self.assertEqual(numerical["graph"]["assumptions"], [])
            self.assertNotIn("model", numerical["admission"])
            self.assertNotIn("review", numerical["admission"])
            self.assertEqual(set(numerical["admission"]), {"sha256", "status", "targets", "limitation"})
            def assert_no_tables(item):
                if isinstance(item, dict):
                    self.assertNotIn("cpt", item)
                    self.assertNotIn("rows", item)
                    self.assertNotIn("probabilities", item)
                    for child in item.values():
                        assert_no_tables(child)
                elif isinstance(item, list):
                    for child in item:
                        assert_no_tables(child)
            assert_no_tables(numerical)

    def test_absent_and_false_requirement_keep_legacy_prior_behavior(self):
        for requirement in (None, False):
            with self.subTest(requirement=requirement):
                args, _ = self.setup_run(required=requirement)
                with patch("v3.engine.infer", wraps=infer) as solver:
                    result = run(**args)
                self.assertEqual(solver.call_count, 2)
                self.assertEqual(result["bayesian"]["status"], "computed")
                self.assertEqual(result["bayesian"]["prior"], result["bayesian"]["posterior"])
                self.assertNotIn("inference_availability", result["encoding"]["eligibility"])

    def test_requirement_flag_is_boolean_and_targets_observation_only(self):
        for value in (None, 0, 1, "true", [], {}):
            contract = model()
            contract["context"]["evidence_policy"]["rules"][0]["required_for_inference"] = value
            rehash(contract)
            with self.subTest(value=value), self.assertRaises(ModelContractError):
                validate_model_contract(contract)
        for node in ("unknown", "cylinder_crack"):
            contract = model()
            rule = contract["context"]["evidence_policy"]["rules"][0]
            rule.update(node_id=node, required_for_inference=True)
            rehash(contract)
            with self.subTest(node=node), self.assertRaises(EvidenceEligibilityError):
                validate_policy(contract)

    def test_every_required_node_must_remain_in_effective_evidence(self):
        contract = model()
        contract["context"]["evidence_policy"]["rules"][0]["required_for_inference"] = True
        contract["nodes"].append({
            "id": "indicator", "label": "Invented indicator", "kind": "observation",
            "states": ["present", "absent"], "parents": [],
            "coding": "Invented explicit indicator observations only."})
        contract["context"]["evidence_policy"]["rules"].append({
            "node_id": "indicator", "eligible_evidence_types": ["indicator_observation"],
            "component_id": "current_cylinder", "excluded_states": [], "required_for_inference": True})
        rehash(contract)
        text = "An invented examination report."
        effective, receipt = gate_encoding(encoded("specified_features", text), contract, text, packet(contract, text))
        self.assertEqual(effective["evidence"], {"examination": "specified_features"})
        self.assertEqual(receipt["inference_availability"], {
            "status": "unavailable", "reason_code": "required_observation_unavailable",
            "required_nodes": ["examination", "indicator"], "missing_nodes": ["indicator"]})

    def test_required_does_not_bypass_bad_quote_or_unknown_state_validation(self):
        contract = model()
        contract["context"]["evidence_policy"]["rules"][0]["required_for_inference"] = True
        rehash(contract)
        text = "An invented examination report."
        release = packet(contract, text)
        for original in (encoded("indeterminate", "not in this report"), encoded("unknown", text)):
            with self.subTest(original=original), self.assertRaises(EvidenceEligibilityError):
                gate_encoding(original, contract, text, release)
        args, _ = self.setup_run()
        args["evidence_packet"]["spans"][0]["evidence_type"] = "wrong_type"
        rehash(args["evidence_packet"])
        with patch("v3.engine.infer", side_effect=AssertionError("No solver")) as solver:
            with self.assertRaises(RunError):
                run(**args)
        solver.assert_not_called()


if __name__ == "__main__":
    unittest.main()
