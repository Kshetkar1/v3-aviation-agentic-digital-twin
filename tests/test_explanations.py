from copy import deepcopy
import json
import unittest

from v3.engine import RunError, ScriptedProviders, demo, run
from v3.explanations import ExplanationError, demo_draft, validate_explanation_graph


class ExplanationTests(unittest.TestCase):
    def setUp(self):
        self.narrative = demo()["narrative"]
        self.draft = demo_draft()

    def validate(self, draft=None):
        return validate_explanation_graph(self.draft if draft is None else draft, self.narrative,
                                          "Saved scripted proposal in test fixture")

    def test_demo_has_expanding_branches_rejoins_and_only_proposed_faults(self):
        graph = self.validate()
        self.assertEqual(graph["status"], "proposed")
        self.assertEqual(len(graph["nodes"]), 12)
        self.assertEqual(len(graph["edges"]), 12)
        self.assertEqual(graph["max_depth"], 3)
        nodes = {node["id"]: node for node in graph["nodes"]}
        self.assertEqual(set(graph["roots"]), {"reported_warning", "reported_low_indication"})
        self.assertEqual(nodes["actual_bus_voltage_low"]["kind"], "hypothesis")
        self.assertEqual(nodes["actual_bus_voltage_low"]["status"], "proposed")
        for node in nodes.values():
            self.assertIsNone(node["probability"])
            if node["kind"] == "observation":
                self.assertIn(node["label"], self.narrative)
                self.assertTrue(node["explanation"].startswith("The current narrative reports:"))
        incoming = [edge["source"] for edge in graph["edges"] if edge["target"] == "actual_bus_voltage_low"]
        self.assertEqual(set(incoming), {"charging_output_reduced", "power_delivery_reduced"})
        self.assertTrue(all(edge["status"] == "proposed" for edge in graph["edges"]))

    def test_observation_label_cannot_upgrade_indication_to_physical_fact(self):
        node = next(node for node in self.draft["nodes"] if node["id"] == "actual_bus_voltage_low")
        node.update({"kind": "observation", "evidence": ["bus-voltage indication falls below its normal range"]})
        self.draft["roots"].append(node["id"])
        with self.assertRaisesRegex(ExplanationError, "label must itself"):
            self.validate()

    def test_unquoted_observation_and_invented_evidence_are_rejected(self):
        self.draft["nodes"][0]["evidence"] = ["An independent meter confirmed low voltage."]
        with self.assertRaisesRegex(ExplanationError, "exact nonempty quotes"):
            self.validate()
        self.draft = demo_draft()
        self.draft["nodes"][0]["evidence"] = []
        with self.assertRaises(ExplanationError):
            self.validate()

    def test_probabilities_and_confirmed_statuses_are_rejected(self):
        for probability in (0, 0.8, "unknown", {"yes": 0.7}):
            draft = deepcopy(self.draft)
            draft["nodes"][2]["probability"] = probability
            with self.assertRaisesRegex(ExplanationError, "probabilities"):
                self.validate(draft)
        self.draft["nodes"][2]["status"] = "observed"
        with self.assertRaisesRegex(ExplanationError, "cannot be labeled"):
            self.validate()
        self.draft = demo_draft()
        self.draft["edges"][0]["status"] = "verified"
        with self.assertRaisesRegex(ExplanationError, "remain proposed"):
            self.validate()

    def test_cpts_and_numerical_edge_fields_are_rejected(self):
        draft = deepcopy(self.draft)
        draft["cpt"] = []
        with self.assertRaisesRegex(ExplanationError, "numerical model fields"):
            self.validate(draft)
        self.draft["edges"][0]["probability"] = 0.9
        with self.assertRaisesRegex(ExplanationError, "CPTs are not allowed"):
            self.validate()

    def test_unknown_duplicate_ids_and_edges_are_rejected(self):
        draft = deepcopy(self.draft)
        draft["nodes"][2]["id"] = draft["nodes"][1]["id"]
        with self.assertRaises(ExplanationError):
            self.validate(draft)
        draft = deepcopy(self.draft)
        draft["edges"][0]["source"] = "unknown"
        with self.assertRaises(ExplanationError):
            self.validate(draft)
        self.draft["edges"].append(deepcopy(self.draft["edges"][0]))
        with self.assertRaisesRegex(ExplanationError, "Duplicate"):
            self.validate()

    def test_cycles_and_disconnected_proposals_are_rejected(self):
        self.draft["edges"].append({"source": "actual_bus_voltage_low", "target": "generator_fault", "rationale": "Cycle test"})
        with self.assertRaisesRegex(ExplanationError, "cycle"):
            self.validate()
        self.draft = demo_draft()
        self.draft["nodes"].append({"id": "unrelated", "label": "Unconnected hypothesis", "kind": "hypothesis",
                                    "evidence": [], "explanation": "A proposal that has no route to observed evidence."})
        with self.assertRaisesRegex(ExplanationError, "connect to a reported observation"):
            self.validate()

    def test_capacity_and_root_inventory_are_enforced(self):
        draft = deepcopy(self.draft)
        draft["nodes"] *= 2
        with self.assertRaisesRegex(ExplanationError, "twenty nodes"):
            self.validate(draft)
        draft = deepcopy(self.draft)
        draft["edges"] *= 3
        with self.assertRaisesRegex(ExplanationError, "twenty-eight"):
            self.validate(draft)
        self.draft["roots"] = ["reported_warning"]
        with self.assertRaisesRegex(ExplanationError, "all and only"):
            self.validate()

    def test_hypotheses_require_explanatory_rationale_even_without_quotes(self):
        self.draft["nodes"][2]["explanation"] = ""
        with self.assertRaisesRegex(ExplanationError, "Node explanation"):
            self.validate()

    def test_unknown_probabilities_are_added_by_code_and_input_is_unchanged(self):
        original = deepcopy(self.draft)
        graph = self.validate()
        self.assertEqual(self.draft, original)
        self.assertTrue(all("probability" not in node for node in original["nodes"]))
        self.assertTrue(all(node["probability"] is None for node in graph["nodes"]))

    def test_engine_saves_proposal_separately_without_changing_numerics(self):
        class CaptureProvider(ScriptedProviders):
            def __init__(self):
                self.score_task = None
                self.encode_task = None
            def score(self, task):
                self.score_task = deepcopy(task)
                return super().score(task)
            def complete(self, actor, stage, task):
                if stage == "encode":
                    self.encode_task = deepcopy(task)
                return super().complete(actor, stage, task)
        provider = CaptureProvider()
        result = run(self.narrative, providers=provider)
        graph = result["explanation_graph"]
        self.assertEqual(graph["status"], "proposed")
        self.assertEqual(len(graph["nodes"]), 12)
        self.assertEqual(len(result["bayesian"]["graph"]["nodes"]), 3)
        self.assertEqual(set(result["bayesian"]["posterior"]), {"electrical_fault", "indication_fault", "other"})
        self.assertAlmostEqual(result["bayesian"]["posterior"]["electrical_fault"], 0.19125 / 0.27565)
        self.assertNotIn("explanation_graph", provider.score_task)
        self.assertNotIn("generator_fault", json.dumps(provider.score_task))
        self.assertNotIn("generator_fault", json.dumps(provider.encode_task))
        stages = [event["stage"] for event in result["events"]]
        self.assertLess(stages.index("synthesize"), stages.index("explanation_graph"))
        self.assertLess(stages.index("explanation_graph"), stages.index("score"))
        event = next(event for event in result["events"] if event["stage"] == "explanation_graph")
        self.assertIn("scripted demo", event["actor"])
        self.assertIn(event["id"], graph["source"])
        self.assertEqual(event["output"]["validated_graph"], graph)

    def test_prompt_explains_terminal_observations_for_three_node_graph(self):
        warning = "charging-system warning illuminates"
        indication = "bus-voltage indication falls below its normal range"
        proposal = {
            "nodes": [
                {"id": "mechanism", "label": "An invented common mechanism could explain both reports",
                 "kind": "hypothesis", "evidence": [], "explanation": "A possible mechanism, not an established physical state."},
                {"id": "warning", "label": warning, "kind": "observation", "evidence": [warning],
                 "explanation": "Reported warning."},
                {"id": "indication", "label": indication, "kind": "observation", "evidence": [indication],
                 "explanation": "Reported indication."}],
            "edges": [{"source": "mechanism", "target": target,
                       "rationale": "This possible mechanism could explain the report."}
                      for target in ("warning", "indication")],
            "roots": ["warning", "indication"]}
        original = deepcopy(proposal)
        captured = []
        class ThreeNodeProvider(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "explanation_graph":
                    captured.append(deepcopy(task))
                    packet["data"] = deepcopy(proposal)
                return packet
        result = run(self.narrative, providers=ThreeNodeProvider())
        self.assertEqual(len(result["explanation_graph"]["nodes"]), 3)
        self.assertEqual(result["explanation_graph"]["roots"], ["warning", "indication"])
        instructions = captured[0]["instructions"]
        self.assertIn("no edge may originate from an observation node", instructions)
        self.assertIn("Include every observation node in roots", instructions)
        self.assertIn("intermediary physical states as hypotheses", instructions)
        self.assertEqual(proposal, original)
        invalid = deepcopy(proposal)
        invalid["edges"] = [invalid["edges"][0],
                            {"source": "warning", "target": "indication", "rationale": "Invalid observation-to-observation edge."}]
        with self.assertRaisesRegex(ExplanationError, "terminal effects"):
            self.validate(invalid)

    def test_invalid_provider_probability_retains_rejected_partial_trace(self):
        class InvalidProposal(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "explanation_graph":
                    packet["data"]["nodes"][2]["probability"] = 0.95
                return packet
        with self.assertRaises(RunError) as caught:
            run(self.narrative, providers=InvalidProposal())
        partial = caught.exception.partial
        self.assertEqual(partial["explanation_graph"]["status"], "not_run")
        self.assertEqual(partial["events"][-1]["stage"], "explanation_graph")
        self.assertEqual(partial["events"][-1]["status"], "rejected")
        self.assertEqual(partial["rankings"], [])


if __name__ == "__main__":
    unittest.main()
