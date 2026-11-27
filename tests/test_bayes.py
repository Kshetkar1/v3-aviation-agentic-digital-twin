from copy import deepcopy
import json
import math
from pathlib import Path
import unittest

from v3.bayes import BayesianError, graph_projection, infer, validate


ROOT = Path(__file__).resolve().parents[1]


class BayesianTests(unittest.TestCase):
    def setUp(self):
        self.model = json.loads((ROOT / "config/demo_network.json").read_text())

    def test_exact_observation_update_matches_independent_arithmetic(self):
        observed = infer(self.model, {"warning": "yes", "low_voltage": "yes"}, ["cause"])
        weights = {"electrical_fault": 0.25 * 0.9 * 0.85,
                   "indication_fault": 0.2 * 0.5 * 0.8,
                   "other": 0.55 * 0.08 * 0.1}
        for state, weight in weights.items():
            self.assertAlmostEqual(observed["marginals"]["cause"][state], weight / sum(weights.values()))
        self.assertAlmostEqual(sum(observed["marginals"]["cause"].values()), 1)
        prior = infer(self.model, {}, ["cause"])["marginals"]["cause"]
        self.assertAlmostEqual(prior["electrical_fault"], 0.25)

    def test_unordered_nodes_are_topologically_resolved(self):
        expected = infer(self.model, {"warning": "yes"}, ["cause"])
        self.model["nodes"].reverse()
        self.assertEqual(infer(self.model, {"warning": "yes"}, ["cause"]), expected)

    def test_invalid_probabilities_are_not_normalized_or_repaired(self):
        for bad in (float("nan"), float("inf"), -0.01, 1.01, True):
            model = deepcopy(self.model)
            model["nodes"][0]["cpt"][0]["probabilities"]["electrical_fault"] = bad
            with self.assertRaises(BayesianError):
                validate(model)
        self.model["nodes"][0]["cpt"][0]["probabilities"]["electrical_fault"] = 0.3
        with self.assertRaises(BayesianError):
            validate(self.model)

    def test_missing_rows_unknown_fields_cycles_and_states_fail(self):
        cases = []
        missing = deepcopy(self.model)
        missing["nodes"][1]["cpt"].pop()
        cases.append(missing)
        extra = deepcopy(self.model)
        extra["hidden_default"] = 0.5
        cases.append(extra)
        cycle = deepcopy(self.model)
        cycle["nodes"][0]["parents"] = ["warning"]
        cases.append(cycle)
        for model in cases:
            with self.assertRaises(BayesianError):
                validate(model)
        for evidence in ({"unrecognized": "yes"}, {"warning": "unknown"}, {"warning": True}):
            with self.assertRaises(BayesianError):
                infer(self.model, evidence)

    def test_impossible_evidence_does_not_create_arbitrary_answer(self):
        for row in self.model["nodes"][1]["cpt"]:
            row["probabilities"] = {"yes": 0, "no": 1}
        with self.assertRaisesRegex(BayesianError, "zero probability"):
            infer(self.model, {"warning": "yes"}, ["cause"])

    def test_graph_uses_original_complete_tables_and_valid_edge_endpoints(self):
        prior = infer(self.model, {})
        evidence = {"warning": "yes", "low_voltage": "yes"}
        posterior = infer(self.model, evidence)
        graph = graph_projection(self.model, prior, posterior, evidence)
        source = {node["id"]: node for node in self.model["nodes"]}
        output = {node["id"]: node for node in graph["nodes"]}
        for name, node in output.items():
            self.assertEqual(node["cpt"], source[name]["cpt"])
            self.assertEqual(node["prior"], prior["marginals"][name])
            self.assertEqual(node["posterior"], posterior["marginals"][name])
            self.assertEqual(node["observed_state"], evidence.get(name))
        for edge in graph["edges"]:
            self.assertIn(edge["source"], output)
            self.assertIn(edge["target"], output)
            self.assertIn(edge["source"], output[edge["target"]]["parents"])

    def test_graph_rejects_incomplete_or_mismatched_calculation(self):
        prior = infer(self.model, {})
        posterior = infer(self.model, {"warning": "yes"})
        with self.assertRaises(BayesianError):
            graph_projection(self.model, prior, posterior, {"warning": "no"})
        del posterior["marginals"]["low_voltage"]
        with self.assertRaises(BayesianError):
            graph_projection(self.model, prior, posterior, {"warning": "yes"})

    def two_node_model(self):
        return {
            "model_id": "two-node-counterexample", "parameters_source": "invented test", "invented": True,
            "nodes": [
                {"id": "a", "label": "A", "kind": "cause", "states": ["no", "yes"], "parents": [],
                 "cpt": [{"when": {}, "probabilities": {"no": 0.6, "yes": 0.4}}]},
                {"id": "b", "label": "B", "kind": "observation", "states": ["no", "yes"], "parents": ["a"],
                 "cpt": [{"when": {"a": "no"}, "probabilities": {"no": 0.6, "yes": 0.4}},
                         {"when": {"a": "yes"}, "probabilities": {"no": 0, "yes": 1}}]},
            ],
        }

    def test_joint_map_is_not_the_combination_of_marginal_modes(self):
        result = infer(self.two_node_model(), {})
        marginal_modes = {node: max(probabilities, key=probabilities.get)
                          for node, probabilities in result["marginals"].items()}
        scenario = result["most_likely_scenario"]
        # Joint table: (no,no)=.36, (no,yes)=.24, (yes,no)=0, (yes,yes)=.40.
        self.assertEqual(marginal_modes, {"a": "no", "b": "yes"})
        self.assertEqual(scenario["states"], {"a": "yes", "b": "yes"})
        self.assertEqual(scenario["joint_probability"], 0.4)
        self.assertEqual(scenario["posterior_probability"], 0.4)
        self.assertNotEqual(scenario["joint_probability"],
                            result["marginals"]["a"]["yes"] * result["marginals"]["b"]["yes"])
        self.assertEqual(scenario["tie_count"], 1)
        self.assertTrue(scenario["unique"])

    def test_conditional_map_retains_joint_weight_and_exact_normalizer(self):
        result = infer(self.two_node_model(), {"a": "no"})
        scenario = result["most_likely_scenario"]
        self.assertEqual(scenario["states"], {"a": "no", "b": "no"})
        self.assertEqual(scenario["joint_probability"], 0.36)
        self.assertEqual(scenario["evidence_probability"], 0.6)
        self.assertEqual(scenario["posterior_probability"], 0.6)
        self.assertEqual(result["evidence_probability"], scenario["evidence_probability"])

    def test_joint_map_ties_are_counted_and_deterministically_resolved(self):
        model = self.two_node_model()
        model["nodes"][0]["cpt"][0]["probabilities"] = {"no": 0.5, "yes": 0.5}
        for row in model["nodes"][1]["cpt"]:
            row["probabilities"] = {"no": 0.5, "yes": 0.5}
        scenario = infer(model, {})["most_likely_scenario"]
        self.assertEqual(scenario["tie_count"], 4)
        self.assertFalse(scenario["unique"])
        self.assertEqual(scenario["states"], {"a": "no", "b": "no"})
        self.assertEqual(scenario["posterior_probability"], 0.25)
        model["nodes"].reverse()
        self.assertEqual(infer(model, {})["most_likely_scenario"], scenario)
        conditional = infer(model, {"b": "no"})["most_likely_scenario"]
        self.assertEqual(conditional["tie_count"], 2)
        self.assertEqual(conditional["states"], {"a": "no", "b": "no"})
        self.assertEqual(conditional["posterior_probability"], 0.5)

    def test_near_equal_map_probabilities_are_not_declared_tied(self):
        model = self.two_node_model()
        model["nodes"] = [model["nodes"][0]]
        model["nodes"][0]["cpt"][0]["probabilities"] = {"no": 0.5000000000001, "yes": 0.4999999999999}
        result = infer(model, {})
        self.assertEqual(result["most_likely_scenario"]["tie_count"], 1)
        self.assertEqual(result["most_likely_scenario"]["states"], {"a": "no"})

    def test_joint_map_supports_declared_outcome_nodes_without_inventing_them(self):
        model = self.two_node_model()
        model["nodes"][1]["kind"] = "outcome"
        prior, posterior = infer(model, {}), infer(model, {"a": "no"})
        graph = graph_projection(model, prior, posterior, {"a": "no"})
        self.assertEqual(graph["nodes"][1]["kind"], "outcome")
        self.assertEqual(graph["most_likely_scenario"], posterior["most_likely_scenario"])
        self.assertEqual(graph["highlight_states"], {"a": "no", "b": "no"})


if __name__ == "__main__":
    unittest.main()
