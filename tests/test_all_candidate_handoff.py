"""All ranked candidates reach encoding; their scores never become evidence."""
from copy import deepcopy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

import server
from v3.bayes import infer
from v3.engine import RunError, ScriptedProviders, demo, run


class CandidateProvider(ScriptedProviders):
    def __init__(self, count, *, ties=False, promote_hypothesis=False, supplied=False):
        self.candidates = [{"id": f"h{i:02}", "statement": f"Mechanism {chr(65+i)} could account for the observed warning.",
                            "evidence": ["charging-system warning illuminates"]} for i in range(count)]
        self.scores = {c["id"]: 0.5 if ties else [0, 0.001, 0.5, 0.5, 1, 0.2, 0.01, 0.9, 0.1, 0.7][i]
                       for i, c in enumerate(self.candidates)}
        self.promote = promote_hypothesis
        self.supplied = supplied
        self.encoding_contexts = []
        self.score_inputs = []

    def complete(self, actor, stage, task):
        packet = super().complete(actor, stage, task)
        if stage == "synthesize":
            packet["data"] = {"candidates": deepcopy(self.candidates)}
        if stage == "encode":
            self.encoding_contexts.append(deepcopy(task["context"]))
            if self.promote:
                packet["data"] = {"evidence": {"cause": "fault"}, "mapping": [{
                    "node": "cause", "state": "fault", "source_quote": "charging-system warning illuminates"}]}
            elif self.supplied:
                packet["data"] = {"evidence": {"warning": "yes"}, "mapping": [{
                    "node": "warning", "state": "yes", "source_quote": "charging-system warning illuminates"}]}
        return packet

    def score(self, task):
        self.score_inputs.append(deepcopy(task["candidates"]))
        rankings = [{**deepcopy(c), "score": self.scores[c["id"]]} for c in reversed(task["candidates"])]
        return {"data": {"rankings": rankings}, "request": {"type": "scripted_noul", "task": deepcopy(task)},
                "response": {"scripted": True, "provider_calls": 0}}


def supplied_model():
    # Invented parameters with a deliberately fake review, only for offline
    # testing of admission/handoff arithmetic; not a product model catalog item.
    return {"model": {"model_id": "all-candidates-offline", "invented": False,
                      "parameters_source": "Invented offline test table; no real applicability claimed.",
                      "assumptions": ["Offline boundary and arithmetic test only."],
                      "nodes": [
                          {"id": "cause", "label": "Synthetic condition", "kind": "cause", "states": ["fault", "healthy"], "parents": [],
                           "cpt": [{"when": {}, "probabilities": {"fault": 0.2, "healthy": 0.8}}]},
                          {"id": "warning", "label": "Reported synthetic warning", "kind": "observation", "states": ["yes", "no"], "parents": ["cause"],
                           "cpt": [{"when": {"cause": "fault"}, "probabilities": {"yes": 0.9, "no": 0.1}},
                                   {"when": {"cause": "healthy"}, "probabilities": {"yes": 0.1, "no": 0.9}}]}]},
            "review": {"status": "reviewed", "reviewer": "Offline test fixture", "scope": "No real data",
                       "parameter_sources": ["Synthetic unit-test table"]}}


class AllCandidateHandoffTests(unittest.TestCase):
    def setUp(self):
        self.no_network = patch("v3.providers.urlopen", side_effect=AssertionError("No live calls in handoff tests"))
        self.no_network.start()
        self.addCleanup(self.no_network.stop)

    def test_all_counts_include_low_and_zero_scores_in_ranked_encoder_context(self):
        for count in (1, 3, 7, 10):
            with self.subTest(count=count):
                provider = CandidateProvider(count)
                result = run(demo()["narrative"], providers=provider)
                expected = sorted([{**c, "score": provider.scores[c["id"]]} for c in provider.candidates],
                                  key=lambda item: (-item["score"], item["id"]))
                self.assertEqual(result["status"], "completed")
                self.assertEqual(provider.score_inputs, [provider.candidates])
                self.assertEqual(result["rankings"], expected)
                self.assertEqual(result["selected"], expected)
                self.assertEqual(provider.encoding_contexts[0]["selected_hypotheses"], expected)
                self.assertEqual(result["before"]["scores"], expected)
                self.assertEqual(result["candidate_handoff"]["forwarded_count"], count)
                self.assertFalse(result["candidate_handoff"]["selection_is_verification"])
                self.assertTrue(any(c["score"] == 0 for c in result["selected"]))
                self.assertEqual(result["encoding"]["evidence"], {"warning": "yes", "low_voltage": "yes"})

    def test_ties_are_independent_of_reversed_provider_output_order(self):
        provider = CandidateProvider(10, ties=True)
        result = run(demo()["narrative"], providers=provider)
        self.assertEqual([c["id"] for c in result["selected"]], sorted(c["id"] for c in provider.candidates))
        self.assertEqual([c["score"] for c in result["selected"]], [0.5] * 10)

    def test_supplied_network_conditions_on_same_observation_once(self):
        package = supplied_model()
        posteriors = []
        for count in (1, 10):
            provider = CandidateProvider(count, supplied=True)
            with patch("v3.engine.infer", wraps=infer) as calculator:
                result = run(demo()["narrative"], mode="live", admitted_model=package, providers=provider)
            self.assertEqual(len(result["selected"]), count)
            self.assertEqual([call.args[1] for call in calculator.call_args_list], [{}, {"warning": "yes"}])
            self.assertEqual(result["bayesian"]["evidence"], {"warning": "yes"})
            self.assertAlmostEqual(result["bayesian"]["posterior"]["fault"], 9 / 13)
            posteriors.append(result["bayesian"]["posterior"])
        self.assertEqual(posteriors[0], posteriors[1])

    def test_candidate_hypotheses_cannot_be_promoted_to_observed_cause(self):
        provider = CandidateProvider(10, promote_hypothesis=True)
        with self.assertRaisesRegex(RunError, "hypotheses cannot") as caught:
            run(demo()["narrative"], mode="live", admitted_model=supplied_model(), providers=provider)
        self.assertEqual(len(provider.encoding_contexts[0]["selected_hypotheses"]), 10)
        self.assertFalse(any(e["stage"] == "bayesian" for e in caught.exception.partial["events"]))

    def test_empty_synthesis_stops_before_scoring_or_encoding(self):
        provider = CandidateProvider(0)
        with self.assertRaisesRegex(RunError, "between one and ten"):
            run(demo()["narrative"], providers=provider)
        self.assertEqual(provider.score_inputs, [])
        self.assertEqual(provider.encoding_contexts, [])

    def test_opening_legacy_top_two_run_preserves_saved_selection_and_bytes(self):
        identifier = str(uuid.uuid4())
        candidates = CandidateProvider(3).candidates
        legacy = {"run_id": identifier, "mode": "demo", "status": "completed", "events": [],
                  "rankings": [{**c, "score": 0.5} for c in candidates], "selected": candidates[:2]}
        with tempfile.TemporaryDirectory() as folder, patch.object(server, "RUNS", Path(folder)):
            path = Path(folder) / (identifier + ".json")
            original = json.dumps(legacy).encode()
            path.write_bytes(original)
            httpd = server.make_server(0)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            try:
                connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
                connection.request("GET", "/api/runs/" + identifier)
                response = connection.getresponse()
                loaded = json.loads(response.read())
                connection.close()
                self.assertEqual(response.status, 200)
                self.assertEqual(loaded["selected"], candidates[:2])
                self.assertNotIn("candidate_handoff", loaded)
                self.assertEqual(path.read_bytes(), original)
            finally:
                httpd.shutdown()
                httpd.server_close()
                worker.join(3)


if __name__ == "__main__":
    unittest.main()
