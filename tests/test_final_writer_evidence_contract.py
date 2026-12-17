"""Invented evidence and offline prompts preserve whole candidate quotations."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from v3.engine import ScriptedProviders, _decode_summary, demo, run
from v3.final_review import FinalReviewError, WRITER_SCHEMA, validate_writer


class FinalWriterEvidenceContractTests(unittest.TestCase):
    def fixture(self):
        quote = "A warning was reported during ground testing; the measurement was unavailable."
        context = {
            "bayesian_result": {"status": "unavailable"},
            "outcomes_contract": {"prognosis": {"status": "unavailable"}},
            "current_narrative": quote,
            "candidate_statements": [{"id": "hyp_a", "statement": "A supply fault is possible.",
                                      "evidence": [quote]}],
        }
        draft = {
            "status": "unavailable", "summary": "Bayesian inference is unavailable. The cause is uncertain.",
            "diagnosis": {
                "summary": "The warning supports a possible fault, with uncertainty.",
                "observations": [quote],
                "explanations": [{"candidate_id": "hyp_a", "reasoning": "A supply fault could explain the warning.",
                                  "evidence": [quote]}],
                "limitations": ["An independent measurement is missing."],
            },
            "prognosis": {"status": "unavailable", "summary": "Prognosis is unavailable because no future event is modeled.",
                          "limitations": ["No future-event model was supplied."]},
        }
        return context, draft

    def test_entire_candidate_evidence_entry_passes_unchanged(self):
        context, draft = self.fixture()
        before = deepcopy((context, draft))
        result = validate_writer(draft, context, _decode_summary)
        self.assertEqual(result["diagnosis"]["explanations"][0]["evidence"], context["candidate_statements"][0]["evidence"])
        self.assertEqual((context, draft), before)

    def test_contiguous_excerpt_still_fails_exact_candidate_binding(self):
        context, draft = self.fixture()
        excerpt = "A warning was reported during ground testing"
        self.assertIn(excerpt, context["current_narrative"])
        draft["diagnosis"]["explanations"][0]["evidence"] = [excerpt]
        with self.assertRaisesRegex(FinalReviewError, "bound to its original candidate"):
            validate_writer(draft, context, _decode_summary)

    def test_whole_quote_from_another_candidate_still_fails(self):
        context, draft = self.fixture()
        other_quote = "A separate caution appeared."
        context["current_narrative"] += " " + other_quote
        context["candidate_statements"].append({"id": "hyp_b", "statement": "A sensor fault is possible.",
                                                "evidence": [other_quote]})
        draft["diagnosis"]["explanations"][0]["evidence"] = [other_quote]
        with self.assertRaisesRegex(FinalReviewError, "bound to its original candidate"):
            validate_writer(draft, context, _decode_summary)

    def test_initial_and_revision_payloads_require_whole_entries(self):
        tasks = {}

        class ReviseOnce(ScriptedProviders):
            def complete(self, actor, stage, task):
                if stage in ("decode", "decode_revision"):
                    tasks[stage] = deepcopy(task)
                packet = super().complete(actor, stage, task)
                if stage == "final_review":
                    packet["data"]["verdict"] = "revise"
                    packet["data"]["issues"] = [{"section": "diagnosis", "problem": "Clarify uncertainty.",
                                                 "correction": "Retain the stated limitation."}]
                return packet

        with patch("v3.providers.urlopen", side_effect=AssertionError("Offline only")):
            result = run(demo()["narrative"], mode="demo", providers=ReviseOnce())
        self.assertEqual(result["final_review"]["status"], "accepted")
        self.assertEqual(set(tasks), {"decode", "decode_revision"})
        for stage, task in tasks.items():
            with self.subTest(stage=stage):
                self.assertIn("copy one entire string verbatim from that same candidate's evidence list", task["instructions"])
                self.assertIn("Do not shorten, excerpt, paraphrase, merge, or reassign", task["instructions"])
                self.assertIn("select fewer complete evidence entries", task["instructions"])
                self.assertEqual(task["output_schema"], WRITER_SCHEMA)
                self.assertIn("no excerpts", task["output_schema"]["diagnosis"]["explanations"][0]["evidence"][0])


if __name__ == "__main__":
    unittest.main()
