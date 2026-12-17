"""Final summaries preserve the distinction between findings and forecasts."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from v3.outcomes import summarize_outcomes
from v3.engine import run, demo
from v3.research import demo_dataset, learn_reports
from v3.research_flow import run_stage
from v3.research_model import default_model, infer_observations


class OutcomeTests(unittest.TestCase):
    def test_live_highest_reported_fact_is_not_promoted_to_confirmed_diagnosis(self):
        source = {"status": "completed", "mode": "live",
                  "assessments": [{"observations": ["A warning appeared."]}],
                  "synthesis": {"candidates": [{"id": "fact", "statement": "A warning appeared.", "evidence": ["A warning appeared."]},
                                                 {"id": "cause", "statement": "Possible supply fault.", "evidence": []}]},
                  "rankings": [{"id": "fact", "score": .999}, {"id": "cause", "score": .7}],
                  "bayesian": {"status": "unavailable", "reason": "No reviewed model supplied."}}
        snapshot = deepcopy(source)
        result = summarize_outcomes(source)
        self.assertEqual(result["diagnosis"]["status"], "tentative")
        self.assertEqual(result["diagnosis"]["observations"], ["A warning appeared."])
        self.assertEqual(len(result["diagnosis"]["candidates"]), 2)
        self.assertEqual(result["diagnosis"]["candidates"][0]["jev_estimate"], .999)
        self.assertEqual(result["diagnosis"]["probabilities"], {})
        self.assertNotIn("warning", " ".join(result["diagnosis"]["statements"]))
        self.assertEqual(result["prognosis"]["status"], "unavailable")
        self.assertEqual(source, snapshot)

    def test_demo_has_model_diagnosis_but_no_future_forecast(self):
        with patch("v3.providers.urlopen", side_effect=AssertionError("No calls")):
            result = run(demo()["narrative"], mode="demo")
        output = result["outcomes"]
        self.assertEqual(output["diagnosis"]["status"], "computed")
        self.assertEqual(output["diagnosis"]["probabilities"], result["bayesian"]["posterior"])
        self.assertTrue(any("Invented demonstration" in item for item in output["diagnosis"]["limitations"]))
        self.assertEqual(output["prognosis"]["status"], "unavailable")
        self.assertIsNone(output["prognosis"]["horizon"])

    def test_legacy_known_demo_without_graph_still_separates_current_and_future(self):
        legacy = {"status": "completed", "mode": "demo", "bayesian": {
            "status": "computed", "model_id": "invented-electrical-v1",
            "posterior": {"electrical_fault": .5, "indication_fault": .5}}}
        result = summarize_outcomes(legacy)
        self.assertEqual(result["diagnosis"]["status"], "computed")
        self.assertIn("Tied", result["diagnosis"]["statements"][0])
        self.assertEqual(result["prognosis"]["status"], "unavailable")

    def test_bench_has_actual_future_probability_and_horizon(self):
        data = demo_dataset()
        result = run_stage(default_model(), data["cases"][0]["stages"][0]["evidence"],
                           learn_reports(data)["without_history"], "without_history", "Unit test")
        output = result["outcomes"]
        forecast = result["inference"]["predictions"]
        self.assertEqual(output["diagnosis"]["probabilities"], result["inference"]["posterior"])
        self.assertEqual(output["prognosis"]["status"], "computed")
        self.assertEqual(output["prognosis"]["horizon"]["seconds"], forecast["horizon_seconds"])
        self.assertEqual(output["prognosis"]["probabilities"]["future_low_voltage"], forecast["future_low_voltage_probability"])
        self.assertIn("latest observation", output["prognosis"]["statements"][0])
        self.assertTrue(any("synthetic" in item for item in output["prognosis"]["limitations"]))

    def test_generic_outcome_even_named_future_is_not_automatically_prognosis(self):
        result = summarize_outcomes({"status": "completed", "mode": "live", "bayesian": {
            "status": "computed", "target_marginals": {"future_damage": {"yes": .8, "no": .2}},
            "graph": {"nodes": [{"id": "future_damage", "kind": "outcome", "posterior": {"yes": .8, "no": .2}}]}}})
        self.assertEqual(result["prognosis"]["status"], "unavailable")
        self.assertEqual(result["diagnosis"]["status"], "unavailable")

    def test_explicit_future_contract_uses_only_matching_computed_targets(self):
        source = {"status": "completed", "bayesian": {"status": "computed",
                  "target_marginals": {"damage": {"yes": .25, "no": .75}},
                  "forecast_contract": {"horizon_seconds": 60, "origin": "current observation",
                    "targets": [{"node_id": "damage", "state": "yes", "event": "Damage occurs"}]}}}
        result = summarize_outcomes(source)
        self.assertEqual(result["prognosis"]["status"], "computed")
        self.assertEqual(result["prognosis"]["probabilities"], {"damage:yes": .25})
        source["bayesian"]["forecast_contract"]["targets"][0]["node_id"] = "not_computed"
        self.assertEqual(summarize_outcomes(source)["prognosis"]["status"], "unavailable")

    def test_failed_and_nonfinite_results_cannot_be_presented_as_completed_outputs(self):
        inference = infer_observations(default_model(), [])
        failed = summarize_outcomes({"status": "failed", "inference": inference})
        self.assertEqual(failed["diagnosis"]["status"], "unavailable")
        self.assertEqual(failed["prognosis"]["status"], "unavailable")
        inference["graph"]["nodes"][0]["posterior"]["healthy"] = float("nan")
        inference["predictions"]["future_low_voltage_probability"] = float("nan")
        result = summarize_outcomes({"status": "completed", "inference": inference})
        self.assertEqual(result["diagnosis"]["status"], "unavailable")
        self.assertEqual(result["prognosis"]["status"], "unavailable")
        json.dumps(result, allow_nan=False)

    def event_forecast(self):
        horizon = "Until the aircraft stops in the same landing roll"
        origin = "After the initial vibration report, before any rightward veer"
        return {"status": "completed", "mode": "live",
                "task": {"task_type": "prognosis", "observation_cutoff": origin, "forecast_horizon": horizon},
                "bayesian": {"status": "computed", "target_marginals": {"veer": {"present": .3, "absent": .7}},
                             "graph": {"nodes": [{"id": "veer", "kind": "outcome", "posterior": {"present": .3, "absent": .7}}]},
                             "forecast_contract": {"horizon_text": horizon, "origin": origin,
                                                   "targets": [{"node_id": "veer", "state": "present", "event": "Rightward veer"}]}}}

    def test_event_defined_horizon_preserves_origin_without_inventing_seconds(self):
        source = self.event_forecast()
        result = summarize_outcomes(source)["prognosis"]
        self.assertEqual(result["status"], "computed")
        self.assertEqual(result["probabilities"], {"veer:present": .3})
        self.assertNotIn("seconds", result["horizon"])
        self.assertEqual(result["horizon"]["origin"], source["task"]["observation_cutoff"])
        self.assertEqual(result["horizon"]["description"], source["task"]["forecast_horizon"])

    def test_event_forecast_rejects_changed_origin_horizon_or_nonoutcome_node(self):
        for mutation in ["origin", "horizon", "node_kind", "distribution", "duplicate", "two_horizons"]:
            source = self.event_forecast()
            forecast = source["bayesian"]["forecast_contract"]
            if mutation == "origin": forecast["origin"] = "After the veer"
            elif mutation == "horizon": forecast["horizon_text"] = "Different horizon"
            elif mutation == "node_kind": source["bayesian"]["graph"]["nodes"][0]["kind"] = "cause"
            elif mutation == "distribution": source["bayesian"]["graph"]["nodes"][0]["posterior"]["present"] = .9
            elif mutation == "duplicate": forecast["targets"] *= 2
            else: forecast["horizon_seconds"] = 60
            self.assertEqual(summarize_outcomes(source)["prognosis"]["status"], "unavailable", mutation)


if __name__ == "__main__":
    unittest.main()
