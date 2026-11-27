"""No-network boundary and arithmetic checks for declared reviewed models."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from v3.admission import admit
from v3.engine import run, demo, ScriptedProviders
from v3.bayes import infer


class AdmissionTests(unittest.TestCase):
    def package(self):
        model = json.loads((Path(__file__).resolve().parents[1] / "config/demo_network.json").read_text())
        # A fake review used ONLY in offline boundary tests, never exposed as a
        # reviewed aircraft model or made available in the product's inventory.
        model.update(model_id="offline-test-model", invented=False, parameters_source="Offline test parameters")
        return {"model": model, "review": {"status": "reviewed", "reviewer": "Offline test fixture",
                "scope": "No real applicability claimed", "parameter_sources": ["Synthetic test record"]}}

    def test_invented_or_unreviewed_parameters_are_not_admitted(self):
        package = self.package()
        package["model"]["invented"] = True
        with self.assertRaises(ValueError):
            admit(package)
        package = self.package()
        package["review"]["status"] = "draft"
        with self.assertRaises(ValueError):
            admit(package)

    def test_complete_declared_model_runs_without_api_and_uses_supplied_tables(self):
        package = self.package()
        package["model"]["nodes"][0]["cpt"][0]["probabilities"] = {
            "electrical_fault": 0.1, "indication_fault": 0.3, "other": 0.6}
        with patch("v3.providers.urlopen", side_effect=AssertionError("No provider calls permitted")):
            result = run(demo()["narrative"], mode="live", admitted_model=package, providers=ScriptedProviders())
        self.assertEqual(result["status"], "completed")
        expected = infer(package["model"], {"warning": "yes", "low_voltage": "yes"})
        self.assertEqual(result["bayesian"]["posterior"], expected["marginals"]["cause"])
        self.assertEqual(result["bayesian"]["model_id"], "offline-test-model")
        self.assertEqual(result["model_admission"]["review"], package["review"])
        self.assertIn("not independent calibration", result["after"]["text"])

    def test_invalid_model_is_rejected_before_provider_execution(self):
        package = self.package()
        package["model"]["nodes"][0]["cpt"] = []
        providers = ScriptedProviders()
        with patch.object(providers, "complete", side_effect=AssertionError("Called before admission")):
            with self.assertRaises(ValueError):
                run(demo()["narrative"], mode="live", admitted_model=package, providers=providers)


if __name__ == "__main__":
    unittest.main()
