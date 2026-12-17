"""Invented actors and numerical fixtures for explicit evidence-policy routing."""
from copy import deepcopy
from unittest.mock import patch
import unittest

from tests.test_evidence_eligibility import model, packet, encoded, rehash
from tests.test_model_parameters import snapshot
from tests.test_shared_initial_parameters import OfflineActors
from v3.engine import demo, run, RunError
from v3.bayes import infer
from v3.model_contracts import validate_model_contract, ModelContractError


class EvidencePolicyEngineTests(unittest.TestCase):
    def setup_run(self, state="indeterminate", wrong_type=False):
        contract = model()
        params = snapshot(c=contract)
        narrative = demo()["narrative"]
        release = packet(contract, narrative)
        if wrong_type:
            release["spans"][0]["evidence_type"] = "gross_damage"
            rehash(release)
        captured = []

        class Actors(OfflineActors):
            def complete(self, actor, stage, value):
                captured.append((stage, deepcopy(value)))
                if stage == "encode":
                    self.calls.append(stage)
                    return {"data": encoded(state, narrative), "request": value, "response": {}}
                return super().complete(actor, stage, value)

        args = {"narrative": narrative, "mode": "live", "providers": Actors(),
                "task": {"task_type": "diagnosis", "question": contract["question"],
                         "observation_cutoff": "Invented released examination", "forecast_event": None,
                         "forecast_horizon": None},
                "model_contract": contract, "parameter_snapshot": params, "evidence_packet": release,
                "evidence_binding": {key: release[key] for key in ("case_id", "stage_id", "source_plan_sha256")},
                "admitted_model": {"model": deepcopy(params["model"]), "review": {
                    "status": "reviewed", "reviewer": "Offline fixture", "scope": "Software algebra only",
                    "parameter_sources": ["parameter-snapshot:" + params["sha256"]]}}}
        return args, captured

    def test_unclear_is_retained_while_posterior_keeps_prior(self):
        args, captured = self.setup_run()
        original = deepcopy(args["evidence_packet"])
        with patch("v3.engine.infer", wraps=infer) as calculation:
            result = run(**args)
        self.assertEqual(result["bayesian"]["posterior"], result["bayesian"]["prior"])
        self.assertEqual(result["encoding"]["evidence"], {})
        receipt = result["encoding"]["eligibility"]
        self.assertEqual(receipt["original_evidence"], {"examination": "indeterminate"})
        self.assertEqual(receipt["decisions"][0]["disposition"], "excluded")
        self.assertTrue(all(call.args[1] == {} for call in calculation.call_args_list))
        encoding_input = next(value for stage, value in captured if stage == "encode")
        self.assertEqual(encoding_input["context"]["reviewed_observation_spans"], original["spans"])
        self.assertNotIn("expected_evidence", encoding_input["context"])
        decoding_input = next(value for stage, value in captured if stage == "decode")
        self.assertEqual(decoding_input["context"]["evidence_eligibility"], receipt)
        self.assertEqual(args["evidence_packet"], original)

    def test_clear_eligible_state_reaches_calculator(self):
        args, _ = self.setup_run("specified_features")
        result = run(**args)
        self.assertEqual(result["encoding"]["evidence"], {"examination": "specified_features"})
        self.assertNotEqual(result["bayesian"]["posterior"], result["bayesian"]["prior"])
        self.assertEqual(result["encoding"]["eligibility"]["decisions"][0]["disposition"], "included")

    def test_wrong_source_type_stops_before_posterior_and_retains_raw_encoding(self):
        args, _ = self.setup_run(wrong_type=True)
        with patch("v3.engine.infer", wraps=infer) as calculation:
            with self.assertRaises(RunError) as error:
                run(**args)
        self.assertEqual(calculation.call_count, 0)
        self.assertEqual(error.exception.partial["encoding"]["evidence"], {"examination": "indeterminate"})
        self.assertEqual(error.exception.partial["bayesian"]["status"], "not_run")
        self.assertEqual(error.exception.partial["bayesian"]["posterior"], {})

    def test_missing_or_changed_release_packet_stops_before_provider_construction(self):
        for mutation in ("missing", "unreviewed", "changed", "wrong_case", "wrong_stage", "wrong_source_plan"):
            args, _ = self.setup_run()
            args["providers"] = None
            if mutation == "missing":
                args["evidence_packet"] = None
            elif mutation == "unreviewed":
                args["evidence_packet"]["review"]["status"] = "unreviewed"
                rehash(args["evidence_packet"])
            elif mutation == "changed":
                args["evidence_packet"]["narrative_sha256"] = "f" * 64
                rehash(args["evidence_packet"])
            else:
                field = {"wrong_case": "case_id", "wrong_stage": "stage_id", "wrong_source_plan": "source_plan_sha256"}[mutation]
                args["evidence_binding"][field] = "b" * 64 if field == "source_plan_sha256" else "different"
            with patch("v3.engine.LiveProviders", side_effect=AssertionError("No provider construction")):
                with self.assertRaises(RunError):
                    run(**args)

    def test_invalid_policy_is_rejected_when_saving_model_definition(self):
        contract = model()
        contract["context"]["evidence_policy"]["rules"][0]["excluded_states"] = ["not-a-state"]
        rehash(contract)
        with self.assertRaises(ModelContractError):
            validate_model_contract(contract)


if __name__ == "__main__":
    unittest.main()
