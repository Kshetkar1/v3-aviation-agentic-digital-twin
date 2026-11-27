"""Offline injected actors verify learned context isolation, not efficacy."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.engine import RunError, ScriptedProviders, demo, run


REFERENCES = [{"id": "fixture-engineering", "title": "Invented shared reference",
               "url": "https://example.invalid/reference", "text": "SHARED_REFERENCE_ONLY: fixture engineering background."}]
REPORT_ID = "report-" + "a" * 24


def learning_context(empty=False):
    states = {}
    for role in ("electrical", "maintenance", "general"):
        notes = [] if empty else [{"text": role.upper() + "_LESSON_ONLY: a historical possibility, not this case's fact.",
                                   "report_id": REPORT_ID, "quote": role.upper() + "_QUOTE_ONLY",
                                   "quote_fields": ["narr_accp"],
                                   "status": "model_interpretation_not_independently_verified"}]
        states[role] = {"role": role, "status": "no_supported_notes" if empty else "notes_added",
                        "before": {"note_count": 0, "report_ids": []},
                        "after": {"note_count": len(notes), "report_ids": [REPORT_ID], "notes": notes},
                        "limitations": ["Invented source-grounding fixture only."]}
    return {"condition": "with_history", "knowledge_version": "b" * 64, "role_states": states,
            "historical_notes": [deepcopy(note) for state in states.values() for note in state["after"]["notes"]],
            "source_report_ids": [REPORT_ID], "foundation_weights_trained": False,
            "limitation": "Invented historical context for offline boundary tests; not current evidence or parameters."}


class CaptureProvider(ScriptedProviders):
    def __init__(self, promote=None):
        self.calls = []
        self.scores = []
        self.promote = promote

    def complete(self, actor, stage, task):
        self.calls.append((actor, stage, deepcopy(task)))
        packet = super().complete(actor, stage, task)
        if self.promote == "historical" and stage == "specialist:electrical":
            packet["data"]["observations"] = ["ELECTRICAL_QUOTE_ONLY"]
        if self.promote == "reference" and stage == "specialist:electrical":
            packet["data"]["observations"] = [REFERENCES[0]["text"]]
        if self.promote == "encoding" and stage == "encode":
            packet["data"] = {"evidence": {"warning": "yes"},
                              "mapping": [{"node": "warning", "state": "yes", "source_quote": "ELECTRICAL_QUOTE_ONLY"}]}
        return packet

    def score(self, task):
        self.scores.append(deepcopy(task))
        return super().score(task)


class LearningIntegrationTests(unittest.TestCase):
    def setUp(self):
        network = patch("v3.providers.urlopen", side_effect=AssertionError("No network in learning integration tests"))
        network.start()
        self.addCleanup(network.stop)

    def execute(self, *, knowledge=None, condition="without_history", references=REFERENCES, provider=None, reports=None):
        return run(demo()["narrative"], mode="live", condition=condition,
                   historical_reports=reports, historical_knowledge=knowledge,
                   shared_references=deepcopy(references), providers=provider or CaptureProvider())

    def test_shared_references_are_equal_in_control_and_treatment(self):
        control, treatment = CaptureProvider(), CaptureProvider()
        without = self.execute(provider=control)
        with_history = self.execute(provider=treatment, condition="with_history", knowledge=learning_context())
        self.assertEqual(json.dumps(without["shared_refs"], sort_keys=True), json.dumps(with_history["shared_refs"], sort_keys=True))
        for provider in (control, treatment):
            for _, stage, task in provider.calls:
                context = task["context"]
                if stage.startswith("final_review"):
                    # The final reviewer receives the same writer evidence context.
                    context = context.get("evidence_context", context)
                self.assertEqual(context.get("shared_references"), REFERENCES, stage)
            self.assertEqual(provider.scores[0]["shared_references"], REFERENCES)

    def test_only_matching_specialist_receives_its_saved_state(self):
        provider = CaptureProvider()
        knowledge = learning_context()
        result = self.execute(provider=provider, condition="with_history", knowledge=knowledge)
        self.assertEqual(result["historical_learning"]["knowledge_version"], "b" * 64)
        self.assertEqual(result["historical_learning"]["learning_effect"], "notes_added")
        for _, stage, task in provider.calls:
            context = task["context"]
            if stage.startswith("specialist:"):
                role = stage.split(":")[1]
                if role in knowledge["role_states"]:
                    self.assertEqual(context["historical_knowledge"]["role"], role)
                    self.assertEqual(context["historical_knowledge"]["state"], knowledge["role_states"][role])
                    serialized = json.dumps(context)
                    for other in knowledge["role_states"]:
                        if other != role: self.assertNotIn(other.upper() + "_QUOTE_ONLY", serialized)
                else:
                    self.assertNotIn("historical_knowledge", context)
            else:
                self.assertNotIn("historical_knowledge", context)
                self.assertNotIn("QUOTE_ONLY", json.dumps(context))
        self.assertNotIn("historical_notes", provider.scores[0])
        event = next(item for item in result["events"] if item["stage"] == "historical_learning")
        self.assertEqual(event["status"], "loaded")
        self.assertFalse(event["input"]["historical_context_is_current_evidence"])
        self.assertEqual(result["progress_plan"]["total_steps"], len(result["events"]))
        knowledge["role_states"]["electrical"]["after"]["notes"].clear()
        self.assertTrue(result["historical_learning"]["role_states"]["electrical"]["after"]["notes"])

    def test_control_has_no_learning_state_and_rejects_any_supplied_learning(self):
        provider = CaptureProvider()
        result = self.execute(provider=provider)
        self.assertNotIn("historical_learning", result)
        self.assertFalse(any(event["stage"] == "historical_learning" for event in result["events"]))
        for _, _, task in provider.calls:
            self.assertNotIn("QUOTE_ONLY", json.dumps(task))
        for knowledge in (learning_context(), {}, {"condition": "without_history", "role_states": {}}):
            unused = CaptureProvider()
            with self.assertRaises(RunError): self.execute(knowledge=knowledge, provider=unused)
            self.assertFalse(unused.calls)
        with self.assertRaises(RunError): self.execute(reports=["Historical source must not enter the control."])

    def test_empty_supported_notes_load_without_claiming_learning_effect(self):
        result = self.execute(condition="with_history", knowledge=learning_context(empty=True))
        self.assertEqual(result["historical_learning"]["learning_effect"], "no_supported_notes")
        event = next(item for item in result["events"] if item["stage"] == "historical_learning")
        self.assertEqual(event["output"]["note_count"], 0)
        self.assertEqual(result["status"], "completed")

    def test_real_learner_context_with_unassigned_role_runs_and_rejects_false_unrouted_notes(self):
        from v3.real_cohort import digest
        from v3.real_learning import arm_context, learn_reports, load_version
        narratives = {"narr_accp": "INVENTED HISTORY: a mechanical observation.",
                      "narr_accf": "INVENTED later inspection.", "narr_cause": "INVENTED historical finding."}
        report = {"report_id": REPORT_ID, "source": {"ev_id": "training-event", "aircraft_key": "1",
                  "source_archive": "test-only.zip", "source_sha256": "a" * 64},
                  "event_date": "2000-01-01", "narratives": narratives,
                  "field_sha256": {field: digest(value) for field, value in narratives.items()},
                  "recipients": ["mechanical", "general"], "complete_source_fields_preserved": True}
        receipt = {"report_id": REPORT_ID, "source": deepcopy(report["source"]),
                   "field_sha256": deepcopy(report["field_sha256"]), "whole_report": True}
        def callback(actor, stage, task):
            return {"data": {"notes": [{"text": "An invented historical lesson.", "report_id": REPORT_ID,
                                        "quote": narratives["narr_accp"]}],
                             "limitations": ["Synthetic regression fixture only."]},
                    "response": {"model": "fixture-model", "scripted": True}}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            version = learn_reports([report], [receipt], ["general", "electrical", "mechanical"], callback,
                                    {"actor": "astra", "provider": "test", "model_id": "fixture-model"},
                                    excluded_event_ids=["current-event"], root=root)
            loaded = load_version(version["version_id"], [report], root=root)
            context = arm_context(loaded, "with_history")
            self.assertEqual(context["role_states"]["electrical"]["status"], "unchanged_no_selected_reports")
            result = self.execute(condition="with_history", knowledge=context)
            self.assertEqual(result["status"], "completed")
            invalid = deepcopy(context)
            invalid["role_states"]["electrical"]["after"]["report_ids"] = [REPORT_ID]
            with self.assertRaises(RunError): self.execute(condition="with_history", knowledge=invalid)

    def test_legacy_raw_reports_remain_available_only_in_history_condition(self):
        provider = CaptureProvider()
        result = self.execute(condition="with_history", reports=["Invented complete historical report."], provider=provider)
        self.assertEqual(result["historical_reports"], ["Invented complete historical report."])
        self.assertNotIn("historical_learning", result)
        coordinate = next(task for _, stage, task in provider.calls if stage == "coordinate")
        self.assertEqual(coordinate["context"]["complete_historical_reports"], result["historical_reports"])

    def test_historical_or_reference_quotations_cannot_be_current_observations(self):
        for promote in ("historical", "reference", "encoding"):
            with self.subTest(promote=promote):
                provider = CaptureProvider(promote=promote)
                with self.assertRaises(RunError) as caught:
                    self.execute(provider=provider, condition="with_history", knowledge=learning_context())
                self.assertEqual(caught.exception.partial["status"], "failed")
                self.assertNotEqual(caught.exception.partial["bayesian"]["status"], "computed")

    def test_bad_learning_shapes_roles_and_versions_fail_before_calls(self):
        variants = []
        for key, value in [("knowledge_version", "bad"), ("foundation_weights_trained", True),
                           ("condition", "without_history"), ("source_report_ids", ["../source"]),
                           ("historical_notes", []), ("role_states", {"unknown_role": {}})]:
            item = learning_context(); item[key] = value; variants.append(item)
        item = learning_context(); item["role_states"]["electrical"]["after"]["note_count"] = 9; variants.append(item)
        item = learning_context(); item["role_states"]["electrical"]["after"]["notes"][0]["probability"] = 0.9; variants.append(item)
        item = learning_context(); item["unscoped_private_text"] = "wrong"; variants.append(item)
        for item in variants:
            provider = CaptureProvider()
            with self.subTest(keys=list(item)), self.assertRaises(RunError):
                self.execute(condition="with_history", knowledge=item, provider=provider)
            self.assertFalse(provider.calls)

    def test_shared_reference_validation_and_absent_optional_demo_behavior(self):
        for refs in ({}, [{**REFERENCES[0], "extra": "invalid"}], [REFERENCES[0], REFERENCES[0]],
                     [{**REFERENCES[0], "url": "javascript:unsafe"}], [{**REFERENCES[0], "text": "x" * 50001}]):
            provider = CaptureProvider()
            with self.assertRaises(RunError): self.execute(references=refs, provider=provider)
            self.assertFalse(provider.calls)
        result = run(demo()["narrative"], providers=CaptureProvider())
        self.assertNotIn("shared_refs", result)
        self.assertNotIn("historical_learning", result)
        self.assertEqual(result["status"], "completed")


if __name__ == "__main__":
    unittest.main()
