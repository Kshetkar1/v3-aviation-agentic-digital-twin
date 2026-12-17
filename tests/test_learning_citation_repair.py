"""Invented fixtures: explicit source-bound feedback, never automatic retries."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

import test_study_learning as fixture
from v3.real_cohort import digest
from v3.study_learning import StudyLearningError, CITATION_REPAIR_GUIDANCE


class CitationRepairTests(unittest.TestCase):
    def setUp(self):
        fixture.StudyLearningTests.setUp(self)

    def plan(self, **kwargs):
        return fixture.StudyLearningTests.plan(self, **kwargs)

    def call(self, actor, stage, task):
        return fixture.StudyLearningTests.call(self, actor, stage, task)

    def failed_report(self):
        plan = self.plan()
        role = sorted(plan["reports"][0]["recipients"])[-1]
        def bad(actor, stage, task):
            packet = self.call(actor, stage, task)
            if task["context"]["role"]["id"] == role:
                packet["data"]["notes"][0]["quote"] = "This quotation is absent from the fixture."
            return packet
        with self.assertRaises(StudyLearningError):
            self.store.run_next(plan["plan_id"], bad)
        state = self.store.status(plan["plan_id"])["progress"]
        directory = self.root / "learning" / plan["plan_id"] / "attempts" / state["attempt_id"]
        request_path = next(p for p in directory.glob("*-request.json")
                            if json.loads(p.read_text())["task"]["context"]["role"]["id"] == role)
        request = json.loads(request_path.read_text())
        response_path = request_path.with_name(request_path.name.replace("-request.json", "-response.json"))
        return plan, state, request_path, request, response_path

    def save_feedback(self, plan, state, path, request, **changes):
        quote = request["task"]["context"]["complete_historical_reports"][0]["narratives"]["narr_accp"]
        args = dict(rejected_attempt_id=state["attempt_id"],
                    rejected_call_id=path.name.removesuffix("-request.json"),
                    note_index=0, field="narr_accp", start=0, end=len(quote))
        args.update(changes)
        return self.store.record_citation_repair(plan["plan_id"], **args)

    def test_review_makes_no_call_and_resume_changes_only_rejected_role(self):
        plan, state, path, request, response_path = self.failed_report()
        original_response = response_path.read_bytes()
        original_requests = deepcopy(self.calls)
        record = self.save_feedback(plan, state, path, request)
        self.assertEqual(self.calls, original_requests)
        self.assertEqual(record["quote"], "Engine vibration was reported.")
        self.assertEqual(record["base_cache_key"], request["cache_key"])
        result = self.store.run_next(plan["plan_id"], self.call, resume=True)
        self.assertEqual(result["progress"]["cached_calls"], 1)
        self.assertEqual(result["progress"]["provider_calls"], 1)
        self.assertEqual(result["progress"]["completed_reports"], 1)
        corrected = self.calls[-1]
        self.assertIn(CITATION_REPAIR_GUIDANCE, corrected["instructions"])
        self.assertEqual(corrected["context"]["citation_repair"]["quote"], record["quote"])
        self.assertEqual(corrected["context"]["complete_historical_reports"],
                         request["task"]["context"]["complete_historical_reports"])
        self.assertEqual(response_path.read_bytes(), original_response)
        self.assertFalse((self.root / "learning" / plan["plan_id"] / "accepted" /
                          (request["cache_key"] + ".json")).exists())
        self.store.run_next(plan["plan_id"], self.call)
        self.assertNotIn("citation_repair", self.calls[-1]["context"])

    def test_guidance_does_not_accept_an_invalid_retry_or_start_more_reports(self):
        plan, state, path, request, _ = self.failed_report()
        self.save_feedback(plan, state, path, request)
        count = len(self.calls)
        def still_bad(actor, stage, task):
            packet = self.call(actor, stage, task)
            packet["data"]["notes"][0]["quote"] = "Still not a source quote."
            return packet
        with self.assertRaises(StudyLearningError):
            self.store.run_next(plan["plan_id"], still_bad, resume=True)
        self.assertEqual(len(self.calls), count + 1)
        state = self.store.status(plan["plan_id"])["progress"]
        self.assertEqual(state["completed_reports"], 0)
        retry_dir = self.root / "learning" / plan["plan_id"] / "attempts" / state["attempt_id"]
        retry_path = next(retry_dir.glob("*-request.json"))
        with self.assertRaises(StudyLearningError):
            self.save_feedback(plan, state, retry_path, json.loads(retry_path.read_text()))

    def test_rehashed_cross_identity_or_span_changes_are_rejected(self):
        plan, state, path, request, _ = self.failed_report()
        record = self.save_feedback(plan, state, path, request)
        target = self.root / "learning" / plan["plan_id"] / "citation_repairs" / (request["cache_key"] + ".json")
        report = request["task"]["context"]["complete_historical_reports"][0]
        for key, value in [("parent_version_id", "a" * 64), ("role", "general"),
                           ("report_id", "report-" + "f" * 24), ("quote", "Invented"),
                           ("start", True), ("end", 99999), ("rejected_call_id", "../escape")]:
            with self.subTest(key=key):
                altered = deepcopy(record); altered[key] = value
                altered.pop("record_sha256"); altered["record_sha256"] = digest(altered)
                target.write_text(json.dumps(altered))
                with self.assertRaises(StudyLearningError):
                    self.store._apply_citation_repair(plan, state["latest_version_id"], report,
                                                     request["task"], request["cache_key"])
        target.write_text(json.dumps(record))
        altered = deepcopy(record); altered["quote"] = "Tampered without resealing"
        target.write_text(json.dumps(altered))
        with self.assertRaises(StudyLearningError):
            self.store._apply_citation_repair(plan, state["latest_version_id"], report,
                                             request["task"], request["cache_key"])

    def test_invalid_review_span_and_repeat_write_do_not_change_source(self):
        plan, state, path, request, response = self.failed_report()
        original = response.read_bytes()
        with self.assertRaises(StudyLearningError):
            self.save_feedback(plan, state, path, request, end=99999)
        self.save_feedback(plan, state, path, request)
        with self.assertRaises(FileExistsError):
            self.save_feedback(plan, state, path, request)
        self.assertEqual(response.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
