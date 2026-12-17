"""Offline algebra/contracts only; the numeric fixtures are not aviation data."""
from copy import deepcopy
import unittest
import tempfile
from unittest.mock import patch

from v3.model_contracts import (ModelContractError, development_model_contracts, digest,
                                model_readiness, task_contract)
from v3.parameters import (ParameterError, build_parameter_snapshot, elicit_parameters,
                           parameter_questions, validate_parameter_snapshot, ParameterStore)
from v3.table_updates import population_identity, update_parameter_snapshot
from v3.bayes import infer, graph_projection
from v3.engine import ScriptedProviders, demo, run, RunError


def contract(reviewed=True):
    value = development_model_contracts()[0]
    if reviewed:
        value["population"] = "Explicitly invented offline test population"
        value["readiness"] = dict.fromkeys(value["readiness"], "reviewed")
        value["review"] = {"reviewer": "Offline test fixture", "scope": "Algebra only"}
        value["sha256"] = digest({k: v for k, v in value.items() if k != "sha256"})
    return value


def context(event=None):
    policy = "a" * 64
    text = "Invented background for an offline arithmetic test."
    return {"condition": "with_history" if event else "without_history", "policy_sha256": policy,
            "sources": [{"source_id": "fixture", "event_id": event,
                         "kind": "assigned_learning" if event else "shared_background",
                         "text": text, "sha256": digest(text),
                         "screening": {"status": "allowed", "policy_sha256": policy}}]}


def snapshot(c=None, source=None):
    c = c or contract()
    source = source or context()
    questions = parameter_questions(c, source)
    values = [.25, .6, .5, .2, .25]
    estimates = {q["question_id"]: {"probability": values[i], "request": {"id": q["question_id"]},
                                    "response": {"fixture": True}} for i, q in enumerate(questions)}
    return build_parameter_snapshot(c, source, estimates)


def update_args(s):
    return {"prior_strengths": {r["row_id"]: 4 for r in s["rows"]},
            "coding_review": {"reviewer": "Offline test", "population_sha256": population_identity(s["model_contract"]),
                              "method": "Invented labels", "prior_strength_basis": "Declared algebra fixture",
                              "sensitivity_review": "Strength comparisons are algebra only"}}


def event(s, identifier="event-a", **overrides):
    value = {"event_id": identifier, "report_id": "report-a", "partition": "learning",
             "population_sha256": population_identity(s["model_contract"]), "reviewed": True,
             "independent_event": True, "assignments": {"cylinder_crack": "present", "examination": "specified_features"}}
    value.update(overrides)
    return value


class ModelParametersTests(unittest.TestCase):
    def test_real_drafts_have_no_numbers_and_remain_blocked(self):
        values = development_model_contracts()
        self.assertEqual([v["task_type"] for v in values], ["diagnosis", "prognosis"])
        for value in values:
            self.assertEqual(model_readiness(value)["status"], "unavailable")
            self.assertFalse(any("cpt" in n for n in value["nodes"]))
        self.assertEqual(len(parameter_questions(values[0], context())), 5)
        self.assertEqual(len(parameter_questions(values[1], context())), 3)

    def test_task_requires_separate_explicit_future_target_and_horizon(self):
        task = {"task_type": "diagnosis", "question": "Why?", "observation_cutoff": "Before examination",
                "forecast_event": None, "forecast_horizon": None}
        self.assertEqual(task_contract(task)["question"], "Why?")
        task["task_type"] = "prognosis"
        with self.assertRaises(ModelContractError):
            task_contract(task)
        task.update(forecast_event="Rightward veer", forecast_horizon="Before landing roll ends")
        self.assertEqual(task_contract(task)["task_type"], "prognosis")

    def test_parameter_rows_and_receipts_reproduce_algebra(self):
        value = snapshot()
        self.assertEqual(value["rows"][1]["probabilities"],
                         {"specified_features": .6, "adequate_no_features": .2, "indeterminate": .2})
        self.assertEqual(validate_parameter_snapshot(value), value)
        calculation = infer(value["model"], {"examination": "specified_features"})
        self.assertAlmostEqual(calculation["marginals"]["cylinder_crack"]["present"], .5)
        self.assertEqual(calculation["arithmetic"]["normalizer_exact"], "3/10")
        projected = graph_projection(value["model"], infer(value["model"], {}), calculation,
                                     {"examination": "specified_features"})
        self.assertFalse(projected["invented"])
        self.assertIn("calibration", projected["limitations"][0])

    def test_current_case_and_unapproved_sources_are_rejected(self):
        c = context()
        c["sources"][0]["kind"] = "current_observation"
        with self.assertRaises(ParameterError): parameter_questions(contract(), c)
        c = context("history-event")
        c["condition"] = "without_history"
        with self.assertRaises(ParameterError): parameter_questions(contract(), c)
        c = context()
        c["sources"][0]["text"] = "changed"
        with self.assertRaises(ParameterError): parameter_questions(contract(), c)

    def test_binary_provider_calls_separate_questions_and_skips_impossible_condition(self):
        c = contract()
        class Provider:
            def __init__(self): self.calls = []
            def binary_probability(self, q):
                self.calls.append(q)
                return {"probability": 1, "request": {"id": q["question_id"]}, "response": {}}
            def score(self, _): raise AssertionError("ranking is not parameter elicitation")
        p = Provider()
        value = elicit_parameters(c, context(), p)
        self.assertEqual(len(p.calls), 3)
        self.assertEqual(value["rows"][1]["probabilities"]["specified_features"], 1)
        self.assertFalse(value["scientifically_admitted"])

    def test_invalid_values_do_not_get_normalized_or_defaulted(self):
        c, ctx = contract(), context()
        q = parameter_questions(c, ctx)
        for bad in [None, True, float("nan"), float("inf"), -1, 1.1]:
            estimates = {r["question_id"]: {"probability": .2, "request": {}, "response": {}} for r in q}
            estimates[q[0]["question_id"]]["probability"] = bad
            with self.assertRaises((ParameterError, ModelContractError)):
                build_parameter_snapshot(c, ctx, estimates)

    def test_failure_has_returned_receipts_and_no_retry(self):
        class Provider:
            count = 0
            def binary_probability(self, q):
                self.count += 1
                if self.count == 2: raise RuntimeError("uncertain provider outcome")
                return {"probability": .3, "request": {}, "response": {}}
        provider = Provider()
        with self.assertRaises(ParameterError) as caught:
            elicit_parameters(contract(), context(), provider)
        self.assertEqual(provider.count, 2)
        self.assertEqual(len(caught.exception.partial["completed_estimates"]), 1)
        self.assertFalse(caught.exception.partial["automatic_retry"])

    def test_count_update_unique_events_and_sequential_concentrations(self):
        original = snapshot()
        args = update_args(original)
        first = update_parameter_snapshot(original, [event(original), event(original, report_id="alias")], **args)
        root = first["rows"][0]
        self.assertAlmostEqual(root["probabilities"]["present"], 2/5)
        self.assertEqual(len(first["update_receipt"]["accepted"]), 1)
        second = update_parameter_snapshot(first, [event(original), event(original, "event-b")], **args)
        self.assertAlmostEqual(second["rows"][0]["probabilities"]["present"], 3/6)
        self.assertEqual(len(second["counted_event_ids"]), 2)
        self.assertEqual(original["rows"][0]["probabilities"]["present"], .25)
        self.assertEqual(second["parent_version"], first["sha256"])

    def test_unknown_labels_can_later_complete_a_new_row_without_recounting_root(self):
        original = snapshot()
        args = update_args(original)
        first = update_parameter_snapshot(original, [event(original, assignments={"cylinder_crack": "present", "examination": None})], **args)
        second = update_parameter_snapshot(first, [event(original)], **args)
        self.assertEqual(second["rows"][0]["probabilities"], first["rows"][0]["probabilities"])
        self.assertNotEqual(second["rows"][1]["probabilities"], first["rows"][1]["probabilities"])

    def test_conflicts_in_same_batch_or_later_do_not_choose_a_preferred_report(self):
        original = snapshot()
        opposite = event(original, assignments={"cylinder_crack": "absent"})
        first = update_parameter_snapshot(original, [event(original), opposite], **update_args(original))
        self.assertEqual(first["rows"], original["rows"])
        self.assertEqual(first["update_receipt"]["rejected"][0]["reason"], "conflicting_event_labels_require_rebuild")
        counted = update_parameter_snapshot(original, [event(original)], **update_args(original))
        later = update_parameter_snapshot(counted, [opposite], **update_args(original))
        self.assertEqual(later["rows"], counted["rows"])

    def test_prior_sources_test_events_and_missing_data_do_not_become_counts(self):
        original = snapshot(source=context("initial-event"))
        records = [event(original, "initial-event"), event(original, "test-event", partition="test"),
                   event(original, "missing", assignments={"cylinder_crack": None}),
                   event(original, "wrong-pop", population_sha256="b" * 64)]
        updated = update_parameter_snapshot(original, records, **update_args(original))
        self.assertEqual(updated["rows"], original["rows"])
        self.assertEqual(updated["counted_event_ids"], [])
        self.assertEqual(len(updated["update_receipt"]["rejected"]), 4)

    def test_strength_and_review_are_required_and_frozen(self):
        value = snapshot()
        args = update_args(value)
        args["prior_strengths"] = {}
        with self.assertRaises(ParameterError): update_parameter_snapshot(value, [], **args)
        blocked = snapshot(c=contract(False))
        with self.assertRaises(ParameterError): update_parameter_snapshot(blocked, [], **update_args(blocked))
        updated = update_parameter_snapshot(value, [event(value)], **update_args(value))
        args = update_args(value)
        args["prior_strengths"] = dict.fromkeys(args["prior_strengths"], 8)
        with self.assertRaises(ParameterError): update_parameter_snapshot(updated, [], **args)

    def test_snapshot_tampering_does_not_change_named_cell_mapping(self):
        value = snapshot()
        value["receipts"][0]["question"]["node_id"] = "other"
        value["sha256"] = digest({k: v for k, v in value.items() if k != "sha256"})
        with self.assertRaises(ParameterError): validate_parameter_snapshot(value)

    def test_prior_strength_sensitivity_is_explicit(self):
        value = snapshot()
        args = update_args(value)
        lower = update_parameter_snapshot(value, [event(value)], **args)
        args["prior_strengths"] = dict.fromkeys(args["prior_strengths"], 20)
        higher = update_parameter_snapshot(value, [event(value)], **args)
        self.assertGreater(lower["rows"][0]["probabilities"]["present"], higher["rows"][0]["probabilities"]["present"])

    def test_snapshot_storage_is_immutable_and_roundtrips_updates(self):
        value = snapshot()
        updated = update_parameter_snapshot(value, [event(value)], **update_args(value))
        with tempfile.TemporaryDirectory() as root:
            store = ParameterStore(root)
            identity = store.save(value)
            self.assertEqual(store.save(value), identity)
            self.assertEqual(store.load(identity), value)
            self.assertEqual(store.load(store.save(updated)), updated)
            with self.assertRaises(ParameterError): store.load("../not-a-hash")

    def test_cancellation_after_response_retains_callback_and_stops(self):
        from v3.progress import RunCancelled
        returned = []
        class Provider:
            count = 0
            def binary_probability(self, question):
                self.count += 1
                return {"probability": .25, "request": {}, "response": {}}
        provider = Provider()
        with patch("v3.progress.check_cancelled", side_effect=[None, RunCancelled("Stopped")]):
            with self.assertRaises(RunCancelled) as error:
                elicit_parameters(contract(), context(), provider,
                                  on_receipt=lambda q, p: returned.append(q["question_id"]))
        self.assertEqual(provider.count, 1)
        self.assertEqual(len(returned), 1)
        self.assertEqual(len(error.exception.partial["completed_estimates"]), 1)

    def test_changed_updated_concentration_cannot_be_rehashed_into_valid_arithmetic(self):
        value = snapshot()
        updated = update_parameter_snapshot(value, [event(value)], **update_args(value))
        row = updated["rows"][0]["row_id"]
        updated["concentrations"][row]["present"] = "999"
        updated["sha256"] = digest({k: v for k, v in updated.items() if k != "sha256"})
        with self.assertRaises(ParameterError): validate_parameter_snapshot(updated)

    def test_edge_estimates_are_not_smoothed_for_count_learning(self):
        value = snapshot()
        estimates = {r["question"]["question_id"]: {"probability": r["estimate"], "request": {}, "response": {}}
                     for r in value["receipts"]}
        estimates["cylinder_crack:row-0:part-1"]["probability"] = 0
        value = build_parameter_snapshot(value["model_contract"], context(), estimates)
        with self.assertRaisesRegex(ParameterError, "positive initial concentrations"):
            update_parameter_snapshot(value, [event(value)], **update_args(value))


class EngineTaskContractTests(unittest.TestCase):
    def test_reviewed_offline_prognosis_uses_event_horizon_and_saved_parameters(self):
        c = development_model_contracts()[1]
        c["readiness"] = dict.fromkeys(c["readiness"], "reviewed")
        c["review"] = {"reviewer": "Offline fixture", "scope": "Software arithmetic only"}
        c["sha256"] = digest({k: v for k, v in c.items() if k != "sha256"})
        s = snapshot(c=c)
        task = {"task_type": "prognosis", "question": c["question"],
                "observation_cutoff": "Initial observations in an offline fixture",
                "forecast_event": "Rightward veer", "forecast_horizon": c["horizon"]}
        package = {"model": s["model"], "review": {"status": "reviewed", "reviewer": "Offline test",
                   "scope": "Software only", "parameter_sources": ["parameter-snapshot:" + s["sha256"]]}}
        class Provider(ScriptedProviders):
            def complete(self, actor, stage, value):
                if stage == "encode":
                    return {"data": {"evidence": {}, "mapping": []}, "request": value, "response": {}}
                result = super().complete(actor, stage, value)
                if stage == "decode":
                    result["data"]["summary"] = "The modeled future course remains uncertain."
                    result["data"]["prognosis"].update(status="computed", summary="Later rightward veering is possible under the supplied model.")
                return result
        result = run(demo()["narrative"], mode="live", providers=Provider(), task=task,
                     model_contract=c, parameter_snapshot=s, admitted_model=package)
        self.assertEqual(result["outcomes"]["prognosis"]["status"], "computed")
        self.assertEqual(result["outcomes"]["prognosis"]["horizon"]["kind"], "event_defined")
        self.assertNotIn("seconds", result["outcomes"]["prognosis"]["horizon"])
        self.assertAlmostEqual(result["bayesian"]["target_marginals"]["rightward_veer"]["present"], .525)
        self.assertEqual(result["requested_answer"]["task"]["task_type"], "prognosis")

    def test_draft_model_task_provenance_and_research_are_carried_without_claimed_inference(self):
        c = development_model_contracts()[0]
        task = {"task_type": "diagnosis", "question": c["question"], "observation_cutoff": "Initial report only",
                "forecast_event": None, "forecast_horizon": None}
        class Provider(ScriptedProviders):
            def __init__(self): self.tasks = []
            def complete(self, actor, stage, value):
                self.tasks.append(value)
                if stage == "encode":
                    return {"data": {"evidence": {}, "mapping": []}, "request": value, "response": {}}
                return super().complete(actor, stage, value)
        p, called = Provider(), []
        def research(role, payload):
            called.append(role)
            self.assertEqual(payload["task"]["question"], task["question"])
            return {"references": [{"id": "ref", "title": "Offline source", "url": "https://example.org/ref", "text": "Background, not a case clue."}],
                    "receipts": [{"source_id": "ref", "status": "allowed", "reason": "Offline fixture", "policy_sha256": "a" * 64}],
                    "planning_receipt": {"request": {"stage": "research_plan", "fixture": True},
                                         "response": {"fixture": True, "model": "offline-test-model"}}}
        result = run(demo()["narrative"], mode="live", task=task, model_contract=c, providers=p, research=research)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["bayesian"]["status"], "unavailable")
        self.assertEqual(called, result["routing"]["selected_roles"])
        self.assertIn("general", called)
        self.assertTrue(all(t["context"]["task"]["question"] == task["question"] for t in p.tasks))
        self.assertEqual(result["encoding"]["evidence"], {})
        self.assertEqual(result["candidate_handoff"]["ranked_count"], result["candidate_handoff"]["forwarded_count"])
        planning_events = [e for e in result["events"] if e["stage"] == "source_research_plan"]
        self.assertEqual(len(planning_events), len(called))
        self.assertEqual(planning_events[0]["output"]["provider"]["model"], "offline-test-model")

    def test_unscreened_research_never_reaches_specialist(self):
        def research(role, payload):
            return {"references": [{"id": "ref", "title": "Bad source", "url": "https://example.org/", "text": "Not allowed"}], "receipts": []}
        with self.assertRaises(RunError):
            run(demo()["narrative"], mode="live", providers=ScriptedProviders(), research=research)


if __name__ == "__main__":
    unittest.main()
