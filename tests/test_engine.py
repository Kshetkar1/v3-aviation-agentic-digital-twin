from copy import deepcopy
import json
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from v3.engine import RunError, ScriptedProviders, demo, run
from v3.providers import KEYCHAIN_SERVICE, V3_KEYCHAIN_SERVICE, LiveProviders, ProviderError, _credential, _keychain_password


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.fixture = demo()

    def test_demo_complete_trace_ranking_and_exact_decoded_numbers(self):
        with patch("v3.providers.urlopen", side_effect=AssertionError("No network is permitted")):
            result = run(self.fixture["narrative"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(result["routing"]["decisions"]), 2)
        self.assertEqual(set(result["routing"]["selected_roles"]), {"electrical", "avionics", "maintenance", "general"})
        self.assertEqual(sum(a["role"] == "general" for a in result["assessments"]), 1)
        self.assertEqual(len(result["rankings"]), 3)
        self.assertEqual(result["selected"], result["rankings"])
        self.assertEqual(result["candidate_handoff"]["forwarded_count"], 3)
        self.assertEqual([c["score"] for c in result["rankings"]], [0.82, 0.47, 0.21])
        self.assertEqual(result["bayesian"]["status"], "computed")
        self.assertNotEqual(result["bayesian"]["posterior"]["electrical_fault"], result["rankings"][0]["score"])
        for value in result["bayesian"]["posterior"].values():
            self.assertIn(repr(value), result["after"]["text"])
        for event in result["events"]:
            self.assertIsNotNone(event["input"])
            self.assertIsNotNone(event["output"])
            if event["stage"] not in {"bayesian", "specialist_baselines", "specialist_inverse"}:
                self.assertIn("scripted demo", event["actor"])

    def test_whole_demo_history_is_retained_and_does_not_fabricate_benefit(self):
        without = run(self.fixture["narrative"])
        reports = [self.fixture["historical_report"]]
        with_history = run(self.fixture["narrative"], condition="with_history", historical_reports=reports)
        self.assertEqual(with_history["historical_reports"], reports)
        coordinator = next(event for event in with_history["events"] if event["stage"] == "coordinate")
        self.assertEqual(coordinator["input"]["task"]["context"]["complete_historical_reports"], reports)
        self.assertEqual(without["bayesian"]["posterior"], with_history["bayesian"]["posterior"])
        self.assertEqual(without["specialist_baselines"], with_history["specialist_baselines"])
        self.assertNotIn(self.fixture["historical_report"], json.dumps(with_history["events"][0]))
        self.assertTrue(any("does not measure" in w for w in with_history["warnings"]))

    def test_demo_rejects_new_narrative_and_arbitrary_history(self):
        with self.assertRaises(RunError):
            run("A different narrative")
        with self.assertRaises(RunError):
            run(self.fixture["narrative"], condition="with_history", historical_reports=["A shortened report"])
        with self.assertRaises(RunError):
            run(self.fixture["narrative"], historical_reports=[self.fixture["historical_report"]])

    def test_cause_hypotheses_cannot_be_encoded_as_observed_evidence(self):
        class BadEncoder(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "encode":
                    packet["data"] = {"evidence": {"cause": "electrical_fault"}, "mapping": [
                        {"node": "cause", "state": "electrical_fault", "source_quote": "charging-system warning illuminates"}]}
                return packet
        with self.assertRaisesRegex(RunError, "hypotheses cannot") as caught:
            run(self.fixture["narrative"], providers=BadEncoder())
        self.assertFalse(any(e["stage"] == "bayesian" for e in caught.exception.partial["events"]))

    def test_scoring_failure_never_falls_back_to_scripted_numbers(self):
        class FailedScorer(ScriptedProviders):
            def score(self, task):
                raise ProviderError("Jev unavailable for this test")
        with self.assertRaisesRegex(RunError, "Jev unavailable") as caught:
            run(self.fixture["narrative"], providers=FailedScorer())
        partial = caught.exception.partial
        self.assertEqual(partial["rankings"], [])
        self.assertEqual(partial["events"][-1]["status"], "failed")
        self.assertEqual(partial["status"], "failed")

    def test_decoder_cannot_introduce_replacement_probabilities(self):
        class NumericDecoder(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "decode":
                    packet["data"]["summary"] = "The probability is 99%."
                return packet
        with self.assertRaisesRegex(RunError, "numerical statement"):
            run(self.fixture["narrative"], providers=NumericDecoder())

    def test_exact_quote_binding_rejects_invented_measurement(self):
        class InventedObservation(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "specialist:electrical":
                    packet["data"]["observations"] = ["An independent meter confirms low voltage."]
                return packet
        with self.assertRaisesRegex(RunError, "occur exactly"):
            run(self.fixture["narrative"], providers=InventedObservation())

    def test_live_injected_transport_leaves_numerics_unavailable(self):
        class OfflineLiveProvider(ScriptedProviders):
            def complete(self, actor, stage, task):
                if stage == "decode":
                    packet = super().complete(actor, stage, task)
                    packet["data"]["summary"] = "Bayesian inference is unavailable because a reviewed probability model has not been supplied."
                    return packet
                return super().complete(actor, stage, task)
        with patch("v3.specialist_updates.infer", side_effect=AssertionError("Live run must not execute toy inference")):
            result = run(self.fixture["narrative"], mode="live", providers=OfflineLiveProvider())
        self.assertEqual(result["bayesian"]["status"], "unavailable")
        self.assertEqual(result["bayesian"]["posterior"], {})
        self.assertEqual(result["bayesian"]["prior"], {})
        self.assertEqual(result["encoding"]["evidence"], {"warning": "yes", "low_voltage": "yes"})
        self.assertIn("unavailable", result["after"]["text"])
        self.assertEqual(result["bayesian"]["graph"]["status"], "unavailable")
        self.assertEqual(result["bayesian"]["graph"]["nodes"], [])
        self.assertIsNone(result["bayesian"]["most_likely_scenario"])
        self.assertIsNone(result["bayesian"]["graph"]["most_likely_scenario"])
        self.assertEqual(result["bayesian"]["graph"]["highlight_states"], {})
        self.assertIsNone(result["shared_inverse_receipt"])
        for update in result["specialist_updates"]:
            self.assertEqual(update["before"]["numerical"]["status"], "unavailable")
            self.assertEqual(update["after"]["numerical"]["status"], "unavailable")
            self.assertIsNone(update["after"]["numerical"]["prior"])
            self.assertIsNone(update["after"]["numerical"]["posterior"])

    def test_general_is_included_even_if_both_coordinators_select_nothing(self):
        class EmptyRoutes(ScriptedProviders):
            def complete(self, actor, stage, task):
                packet = super().complete(actor, stage, task)
                if stage == "coordinate":
                    packet["data"] = {"roles": [], "reason": "General perspective is sufficient for this injected test."}
                return packet
        result = run(self.fixture["narrative"], providers=EmptyRoutes())
        self.assertEqual(result["routing"]["selected_roles"], ["general"])
        self.assertEqual([a["role"] for a in result["assessments"]], ["general"])

    def test_live_provider_parses_complete_json_and_keeps_actual_request(self):
        provider = LiveProviders()
        upstream = {"status": "completed", "model": "gpt-6.2-astra", "usage": {"input_tokens": 12},
                    "service_tier": "priority", "inference_geo": "us",
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": '{"roles":[],"reason":"No specialist selected."}'}]}]}
        with patch("v3.providers._credential", return_value="fake-test-key"), patch.object(provider, "_post", return_value=(upstream, 3)):
            result = provider.complete("astra", "coordinate", {"instructions": "Test fixture"})
        self.assertEqual(result["data"]["roles"], [])
        self.assertEqual(result["request"]["store"], False)
        self.assertEqual(result["response"]["model"], "gpt-6.2-astra")
        self.assertEqual(result["response"]["service_tier"], "priority")
        self.assertEqual(result["response"]["inference_geo"], "us")
        self.assertNotIn("fake-test-key", json.dumps(result))

    def test_keyring_uses_reference_service_and_provider_account(self):
        fake_result = SimpleNamespace(returncode=0, stdout=b"fake-keyring-secret")
        with patch("v3.providers.sys.platform", "darwin"), patch.dict("os.environ", {}, clear=True), \
                patch("v3.providers._keychain_interpreter", return_value="/fixture/trusted/python"), \
                patch("v3.providers.subprocess.run", return_value=fake_result) as child:
            value = _credential("openai")
        self.assertEqual(value, "fake-keyring-secret")
        arguments = child.call_args.args[0]
        self.assertIn("keyring.backends.macOS", arguments[2])
        self.assertEqual(arguments[-2:], [V3_KEYCHAIN_SERVICE, "openai"])
        self.assertEqual(child.call_args.kwargs["timeout"], 10)
        self.assertEqual(child.call_args.kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(child.call_count, 2)  # Metadata presence, then private password pipe.

    def test_incomplete_provider_responses_preserve_usage_without_accepting_output(self):
        provider = LiveProviders()
        examples = [("astra", {"status": "incomplete", "model": "gpt-6.2-astra", "service_tier": "priority", "inference_geo": "us"}),
                    ("astra", {"status": "completed", "model": "gpt-6.2-astra", "output": None}),
                    ("astra", {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}]}]}),
                    ("fable", {"stop_reason": "max_tokens", "model": "claude-fable-5-2"}),
                    ("fable", {"stop_reason": "end_turn", "model": "claude-fable-5-2", "content": None})]
        for actor, value in examples:
            with self.subTest(actor=actor, value=value):
                upstream = {**value, "usage": {"input_tokens": 23, "output_tokens": 7, "private": "FAKE_SENTINEL"}}
                with patch("v3.providers._credential", return_value="FAKE_SENTINEL"), patch.object(provider, "_post", return_value=(upstream, 3)):
                    with self.assertRaises(ProviderError) as caught:
                        provider.complete(actor, "decode", {"instructions": "Invented test"})
                self.assertEqual(caught.exception.response["usage"]["input_tokens"], 23)
                self.assertEqual(caught.exception.response["usage"]["output_tokens"], 7)
                self.assertNotIn("FAKE_SENTINEL", json.dumps(caught.exception.response))
                self.assertIsNotNone(caught.exception.request)

    def test_optional_keyring_failure_has_safe_cli_fallback_and_error(self):
        failed_cli = SimpleNamespace(returncode=1, stdout=b"")
        with patch("v3.providers.subprocess.run", return_value=failed_cli):
            self.assertIsNone(_keychain_password("openai"))
            with patch("v3.providers.sys.platform", "darwin"), patch.dict("os.environ", {}, clear=True):
                with self.assertRaisesRegex(ProviderError, "credential is unavailable") as caught:
                    _credential("openai")
        self.assertNotIn("private OS detail", str(caught.exception))

    def test_keyring_access_timeout_is_bounded_and_suppressed(self):
        with patch("v3.providers.subprocess.run", side_effect=subprocess.TimeoutExpired("keyring", 10)):
            self.assertIsNone(_keychain_password("openai"))

    def test_every_baseline_is_frozen_before_any_current_case_delivery(self):
        from v3.specialist_updates import freeze_baselines
        order = []
        def recorded_freeze(*args):
            order.append("freeze")
            self.assertEqual(len(args), 4)
            self.assertNotIn(self.fixture["narrative"], json.dumps(args))
            return freeze_baselines(*args)
        class RecordingProvider(ScriptedProviders):
            def complete(self, actor, stage, task):
                order.append(stage)
                return super().complete(actor, stage, task)
        with patch("v3.engine.freeze_baselines", side_effect=recorded_freeze):
            result = run(self.fixture["narrative"], providers=RecordingProvider())
        self.assertEqual(order[0], "freeze")
        self.assertEqual(result["events"][0]["stage"], "specialist_baselines")
        self.assertEqual(len(result["specialist_baselines"]), 10)
        initial = result["events"][0]
        self.assertNotIn(self.fixture["narrative"], json.dumps(initial))
        self.assertNotIn(self.fixture["historical_report"], json.dumps(initial))
        for baseline in result["specialist_baselines"]:
            self.assertFalse(baseline["current_case_received"])
            self.assertEqual(baseline["observations"], [])
            self.assertEqual(baseline["hypotheses"], [])
            self.assertIsNone(baseline["numerical"]["posterior"])
        self.assertEqual(initial["output"]["baselines"], result["specialist_baselines"])

    def test_specialist_inverse_and_qualitative_updates_are_distinct(self):
        result = run(self.fixture["narrative"])
        updates = {item["role"]: item for item in result["specialist_updates"]}
        expected = {"electrical": (0.25, 0.25 * 0.9 * 0.85),
                    "avionics": (0.2, 0.2 * 0.5 * 0.8)}
        total = 0.25 * 0.9 * 0.85 + 0.2 * 0.5 * 0.8 + 0.55 * 0.08 * 0.1
        for role, (prior, weight) in expected.items():
            update = updates[role]
            self.assertAlmostEqual(update["before"]["numerical"]["prior"], prior)
            self.assertIsNone(update["before"]["numerical"]["posterior"])
            self.assertEqual(update["after"]["numerical"]["status"], "computed")
            self.assertAlmostEqual(update["after"]["numerical"]["posterior"], weight / total)
            self.assertAlmostEqual(update["after"]["numerical"]["details"]["target_weight"], weight)
            self.assertAlmostEqual(update["after"]["numerical"]["details"]["normalizer"], total)
            self.assertEqual(update["status"], "updated")
        for role in ("maintenance", "general"):
            update = updates[role]
            self.assertEqual(update["after"]["numerical"]["status"], "unavailable")
            self.assertIsNone(update["after"]["numerical"]["posterior"])
            self.assertTrue(update["after"]["observations"])
            self.assertIn("Qualitative", update["method"])
        synthesis = next(event for event in result["events"] if event["stage"] == "synthesize")
        self.assertEqual(synthesis["input"]["task"]["context"]["specialist_updates"], result["specialist_updates"])

    def test_complete_graph_retains_alternatives_and_marginals(self):
        result = run(self.fixture["narrative"])
        graph = result["bayesian"]["graph"]
        self.assertEqual(graph["status"], "computed")
        nodes = {node["id"]: node for node in graph["nodes"]}
        self.assertEqual(set(nodes), {"cause", "warning", "low_voltage"})
        self.assertEqual(nodes["cause"]["states"], ["electrical_fault", "indication_fault", "other"])
        self.assertEqual(set(nodes["cause"]["posterior"]), {"electrical_fault", "indication_fault", "other"})
        self.assertEqual({(edge["source"], edge["target"]) for edge in graph["edges"]},
                         {("cause", "warning"), ("cause", "low_voltage")})
        for node in nodes.values():
            self.assertAlmostEqual(sum(node["prior"].values()), 1)
            self.assertAlmostEqual(sum(node["posterior"].values()), 1)
            self.assertEqual(set(node["state_labels"]), set(node["states"]))
            if node["kind"] == "observation":
                self.assertEqual(node["observed_state"], "yes")
                self.assertEqual(node["posterior"]["yes"], 1)
            else:
                self.assertIsNone(node["observed_state"])

    def test_inverse_receipt_is_reused_without_counting_evidence_again(self):
        from v3.bayes import infer
        with patch("v3.specialist_updates.infer", wraps=infer) as calculations:
            result = run(self.fixture["narrative"])
        self.assertEqual(calculations.call_count, 2)  # one case-free prior, one evidence update
        receipt = result["shared_inverse_receipt"]
        self.assertEqual(receipt["evidence_application_count"], 1)
        self.assertFalse(receipt["independent_corroboration"])
        self.assertEqual(result["bayesian"]["shared_receipt_id"], receipt["receipt_id"])
        self.assertEqual(result["bayesian"]["graph"]["shared_receipt_id"], receipt["receipt_id"])
        for update in result["specialist_updates"]:
            if update["after"]["numerical"]["status"] == "computed":
                self.assertEqual(update["after"]["numerical"]["details"]["receipt_id"], receipt["receipt_id"])
        self.assertEqual(len([e for e in result["events"] if e["stage"] == "specialist_inverse"]), 1)

    def test_graph_highlight_uses_the_shared_joint_map_scenario(self):
        result = run(self.fixture["narrative"])
        shared = result["shared_inverse_receipt"]["posterior_calculation"]["most_likely_scenario"]
        graph = result["bayesian"]["graph"]
        self.assertEqual(result["bayesian"]["most_likely_scenario"], shared)
        self.assertEqual(graph["most_likely_scenario"], shared)
        self.assertEqual(graph["highlight_states"], shared["states"])
        self.assertEqual(shared["states"], {"cause": "electrical_fault", "warning": "yes", "low_voltage": "yes"})
        self.assertEqual(shared["joint_probability"], 0.19125)
        self.assertEqual(shared["evidence_probability"], 0.27565)
        self.assertAlmostEqual(shared["posterior_probability"], 0.19125 / 0.27565)
        self.assertIn("not a safest action", shared["meaning"])

    def test_jev_selection_cannot_change_bayesian_evidence(self):
        class DifferentRanking(ScriptedProviders):
            def score(self, task):
                packet = super().score(task)
                for item in packet["data"]["rankings"]:
                    item["score"] = {"h1": 0.1, "h2": 0.5, "h3": 0.9}[item["id"]]
                return packet
        original = run(self.fixture["narrative"])
        reranked = run(self.fixture["narrative"], providers=DifferentRanking())
        self.assertNotEqual(original["selected"][0]["id"], reranked["selected"][0]["id"])
        self.assertEqual(original["bayesian"]["evidence"], reranked["bayesian"]["evidence"])
        self.assertEqual(original["bayesian"]["posterior"], reranked["bayesian"]["posterior"])
        self.assertEqual(original["shared_inverse_receipt"]["receipt_id"], reranked["shared_inverse_receipt"]["receipt_id"])

    def test_malformed_provider_json_is_retained_in_safe_failure_metadata(self):
        provider = LiveProviders()
        upstream = {"status": "completed", "model": "gpt-6.2-astra", "usage": {},
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": "broken response"}]}]}
        with patch("v3.providers._credential", return_value="fake-test-key"), patch.object(provider, "_post", return_value=(upstream, 1)):
            with self.assertRaises(ProviderError) as caught:
                provider.complete("astra", "coordinate", {"instructions": "Test fixture"})
        self.assertEqual(caught.exception.response["text"], "broken response")
        self.assertEqual(caught.exception.request["model"], "gpt-6.2-astra")


if __name__ == "__main__":
    unittest.main()
