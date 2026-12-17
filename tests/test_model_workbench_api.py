"""HTTP administrative and parameter workflows with offline provider fixtures."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from tests.test_model_parameters import contract, context, event, update_args, snapshot
from v3.model_service import ModelService
from v3.model_contracts import development_model_contracts
from v3.model_contracts import digest
from v3.source_gateway import FrozenSourceGateway
from hashlib import sha256
from tests.test_study_admin import Learning as AdminLearning, RID
from v3.study_readiness import GATES


class Studies:
    def get(self, study_id):
        return {"study_id": study_id, "package_id": "a" * 32, "config_sha256": "b" * 64}


class Provider:
    def __init__(self, fail_at=None): self.calls = 0; self.fail_at = fail_at
    def binary_probability(self, question):
        self.calls += 1
        if self.calls == self.fail_at: raise TimeoutError("Offline unknown outcome")
        return {"probability": .25, "request": {"id": question["question_id"]}, "response": {"fixture": True}}


class ModelWorkbenchAPITests(unittest.TestCase):
    def test_shared_initial_source_recheck_holds_execution_lock(self):
        import server
        parameters=snapshot();self.models.save_contract(parameters['model_contract'])
        body={'narrative':'Invented observation for a source-lock check.', 'mode':'live',
              'condition':'with_history','historical_reports':['Invented history.'],
              'model_contract':parameters['model_contract'],'parameter_snapshot':parameters,
              'shared_initial_parameters':True}
        lock_states=[]
        def guard(prepared):
            lock_states.append(server.RUN_LOCK.locked())
            return {'status':'allowed'}
        with patch('server.parameter_source_guard',side_effect=guard), \
             patch('v3.engine.run',return_value={'status':'completed','mode':'live','events':[]}) as engine, \
             patch('server.save_run',side_effect=lambda result:result):
            code,result=self.request('/api/run',body)
        self.assertEqual(code,200)
        self.assertEqual(lock_states,[True])
        engine.assert_called_once()
        self.assertTrue(engine.call_args.kwargs['shared_initial_parameters'])

    def setUp(self):
        import server
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.models = ModelService(self.root / "runtime/model_workbench")
        self.studies = Studies()
        self.context = context()
        for name, value in (("server.ROOT", self.root), ("server.model_service", lambda: self.models),
                            ("server.study_store", lambda: self.studies), ("server.study_learning_store", lambda: AdminLearning())):
            p = patch(name, value); p.start(); self.addCleanup(p.stop)
        self.http = server.make_server(0)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True); self.thread.start()
        self.addCleanup(self.close)
        self.base = "http://127.0.0.1:" + str(self.http.server_port)

    def close(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join(timeout=3)

    def request(self, path, body=None):
        request = Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                          headers={} if body is None else {"Content-Type": "application/json"})
        try:
            with urlopen(request) as response: return response.status, json.load(response)
        except HTTPError as response: return response.code, json.load(response)

    def prepare(self, definition=None):
        value = contract() if definition is None else definition
        value.pop("sha256", None)
        status, saved = self.request("/api/models/contracts", {"contract": value})
        self.assertEqual(status, 201)
        status, prepared = self.request("/api/models/preparations", {"contract_id": saved["sha256"], "context": self.context})
        self.assertEqual(status, 201)
        return saved, prepared

    def budget(self):
        self.assertEqual(self.request("/api/execution-budget", {"max_usd": 5, "max_calls": 20, "max_seconds": 120})[0], 200)

    def source_policy(self, forbidden=None):
        directory = self.root / "runtime/research_access"
        directory.mkdir(parents=True, exist_ok=True)
        text = self.context["sources"][0]["text"]
        policy = {"schema_version": 1, "sources": [{"source_id": "fixture", "url": "https://example.org/background",
                  "kind": "background", "content_sha256": sha256(text.encode()).hexdigest()}], "max_bytes": 10000, "timeout_seconds": 1}
        index = {"schema_version": 1, "coverage_status": "reviewed", "held_out": [], "assigned_history": [], "ambiguous_patterns": []}
        if forbidden:
            index["held_out"] = [{"identifiers": [forbidden], "aliases": [], "urls": [], "text_fragments": [], "text_fingerprints": []}]
        (directory / "policy.json").write_text(json.dumps(policy))
        (directory / "screening.json").write_text(json.dumps(index))
        gateway = FrozenSourceGateway(policy, index, root=directory / "receipts",
            fetcher=lambda *args: {"url": "https://example.org/background", "content_type": "text/plain", "body": text.encode()})
        self.assertEqual(gateway.retrieve("https://example.org/background", "without_history")["decision"], "allowed")
        self.context["policy_sha256"] = gateway.policy_sha256
        self.context["sources"][0]["screening"]["policy_sha256"] = gateway.policy_sha256

    def test_definition_hashing_and_question_preparation_are_read_only_for_providers(self):
        with patch("v3.providers.LiveProviders", side_effect=AssertionError("No provider during setup")):
            saved, prepared = self.prepare()
            self.assertEqual(self.request("/api/models/contracts/" + saved["sha256"])[1], saved)
            self.assertEqual(len(prepared["questions"]), 5)
            self.assertEqual(self.request("/api/models/preparations/" + prepared["sha256"] + "/status")[1]["status"], "not_started")

    def test_draft_and_missing_budget_block_before_constructing_provider(self):
        _, draft = self.prepare(development_model_contracts()[0])
        _, reviewed = self.prepare()
        with patch("v3.providers.LiveProviders", side_effect=AssertionError("Must gate first")):
            self.assertEqual(self.request("/api/models/preparations/" + draft["sha256"] + "/elicit", {})[0], 400)
            self.assertEqual(self.request("/api/models/preparations/" + reviewed["sha256"] + "/elicit", {})[0], 400)

    def test_explicit_elicitation_update_admission_and_reload(self):
        self.source_policy(); _, prepared = self.prepare(); self.budget()
        provider = Provider()
        with patch("v3.providers.LiveProviders", return_value=provider) as factory:
            status, snapshot = self.request("/api/models/preparations/" + prepared["sha256"] + "/elicit", {"retry_unconfirmed": False})
            factory.assert_called_once_with(require_budget=True)
        self.assertEqual(status, 200)
        self.assertEqual(provider.calls, 5)
        args = update_args(snapshot)
        status, updated = self.request("/api/models/snapshots/" + snapshot["sha256"] + "/updates", {"records": [event(snapshot)], **args})
        self.assertEqual(status, 201)
        review = {"status": "reviewed", "reviewer": "Offline fixture", "scope": "Software checks only",
                  "parameter_sources": ["parameter-snapshot:" + updated["sha256"]]}
        status, admission = self.request("/api/models/snapshots/" + updated["sha256"] + "/admission", {"review": review})
        self.assertEqual(status, 201)
        self.assertFalse(admission["calibration_claim"])
        self.assertEqual(self.request("/api/models/admissions/" + admission["sha256"])[1], admission)

    def test_unknown_outcome_exposes_saved_status_and_requires_explicit_retry(self):
        self.source_policy(); _, prepared = self.prepare(); self.budget()
        path = "/api/models/preparations/" + prepared["sha256"] + "/elicit"
        with patch("v3.providers.LiveProviders", return_value=Provider(fail_at=2)):
            status, failed = self.request(path, {})
        self.assertEqual(status, 400)
        self.assertEqual(failed["execution_status"], "unconfirmed")
        state = self.request("/api/models/preparations/" + prepared["sha256"] + "/status")[1]
        self.assertEqual(len(state["completed_estimates"]), 1)
        retry = Provider()
        with patch("v3.providers.LiveProviders", return_value=retry):
            self.assertEqual(self.request(path, {})[0], 400)
            self.assertEqual(retry.calls, 0)
            self.assertEqual(self.request(path, {"retry_unconfirmed": True})[0], 200)
        self.assertEqual(retry.calls, 4)

    def test_fabricated_allowed_receipt_does_not_bypass_private_source_screening(self):
        self.source_policy("SECRETCASE123")
        self.context["sources"][0]["text"] = "SECRETCASE123 final answer"
        self.context["sources"][0]["sha256"] = digest(self.context["sources"][0]["text"])
        _, prepared = self.prepare(); self.budget()
        with patch("v3.providers.LiveProviders", side_effect=AssertionError("Screen before provider construction")):
            code, result = self.request("/api/models/preparations/" + prepared["sha256"] + "/elicit", {})
        self.assertEqual(code, 400)
        self.assertIn("screening", result["error"])
        self.assertNotIn("SECRETCASE123", json.dumps(result))

    def test_unregistered_or_changed_source_is_not_accepted_as_cached_background(self):
        self.source_policy()
        self.context["sources"][0]["text"] = "A different invented source"
        self.context["sources"][0]["sha256"] = digest(self.context["sources"][0]["text"])
        _, prepared = self.prepare(); self.budget()
        with patch("v3.providers.LiveProviders", side_effect=AssertionError("Source must match verified cache")):
            self.assertEqual(self.request("/api/models/preparations/" + prepared["sha256"] + "/elicit", {})[0], 400)

    def test_settings_save_resolves_model_ids_and_starts_nothing(self):
        saved, _ = self.prepare()
        study_id = "a" * 32
        settings = {"mode": "live", "task_scope": "reviewed_tasks_only", "shared_references": [],
                    "source_policy_sha256": "c" * 64, "shared_model_sha256": "d" * 64,
                    "model_contract_id": saved["sha256"]}
        path = "/api/studies/" + study_id + "/execution-settings"
        with patch("v3.providers.LiveProviders", side_effect=AssertionError("Configuration cannot call models")):
            code, result = self.request(path, {"settings": settings})
            self.assertEqual(code, 201)
            self.assertEqual(result["stored_settings"], settings)
            self.assertEqual(result["settings"]["model_contract"], saved)
            self.assertFalse(result["execution_started"])
            self.assertEqual(self.request(path)[1], result)
        bad = {**settings, "ready": True}
        self.assertEqual(self.request(path, {"settings": bad})[0], 400)

    def test_runtime_identities_are_real_read_only_metadata_and_absence_is_explicit(self):
        with patch("v3.providers._credential", side_effect=AssertionError("Metadata must not access credentials")):
            code, missing = self.request("/api/runtime/identities")
        self.assertEqual(code, 200)
        self.assertIsNone(missing["source_policy_sha256"])
        self.assertEqual(missing["source_status"], "missing")
        self.assertEqual(len(missing["shared_model_sha256"]), 64)
        self.source_policy()
        code, configured = self.request("/api/runtime/identities")
        self.assertEqual(code, 200)
        self.assertEqual(configured["source_policy_sha256"], self.context["policy_sha256"])
        self.assertEqual(configured["source_status"], "configured")
        self.assertNotIn("sources", configured)

    def test_source_admin_routes_never_echo_private_index_and_retrieve_only_registered_text(self):
        self.source_policy()
        directory = self.root / "runtime/research_access"
        policy = json.loads((directory / "policy.json").read_text())
        index = json.loads((directory / "screening.json").read_text())
        index["held_out"] = [{"identifiers": ["PRIVATE_NO_ECHO"], "aliases": [], "urls": [], "text_fragments": [], "text_fingerprints": []}]
        with patch("v3.providers.LiveProviders", side_effect=AssertionError("Admin is not inference")):
            code, configured = self.request("/api/research-access/configuration", {"policy": policy, "screening": index,
                "assigned_event_bindings": {}, "review": {"approved": True, "reviewer": "Fixture", "scope": "Offline source review"}})
            self.assertEqual(code, 201)
            self.assertNotIn("PRIVATE_NO_ECHO", json.dumps(configured))
            code, choices = self.request("/api/research-access/sources/without_history")
            self.assertEqual(code, 200)
            self.assertEqual(choices["sources"][0]["source_id"], "fixture")
            code, source = self.request("/api/research-access/retrieve", {"source_id": "fixture", "condition": "without_history"})
            self.assertEqual(code, 201)
            self.assertEqual(source["parameter_source"]["text"], self.context["sources"][0]["text"])
            self.assertIsNone(source["parameter_source"]["event_id"])
            self.assertEqual(self.request("/api/research-access/retrieve", {"url": "http://127.0.0.1/private", "condition": "without_history"})[0], 400)

    def test_reviewed_readiness_and_coding_routes_are_explicit(self):
        study_id = "a" * 32
        review = {"approved": True, "reviewer": "Fixture", "scope": "Offline review"}
        gates = {key: {"ready": False, "evidence": ""} for key in GATES}
        code, record = self.request("/api/studies/" + study_id + "/readiness-record", {
            "config_sha256": "b" * 64, "gates": gates, "review": review})
        self.assertEqual(code, 201)
        self.assertEqual(self.request("/api/studies/" + study_id + "/readiness-record")[1], record)
        saved, prepared = self.prepare()
        from tests.test_model_parameters import snapshot
        s = snapshot(c=saved)
        body = {"learning_plan_id": "fixture", "report_id": RID, "source_sha256": "d" * 64,
                "model_contract_id": saved["sha256"], "records": [event(s, "learning-event", report_id=RID)],
                "coding_review": update_args(s)["coding_review"], "review": review}
        code, coding = self.request("/api/learning-codings", body)
        self.assertEqual(code, 201)
        self.assertEqual(self.request("/api/learning-codings/" + RID)[1], coding)


if __name__ == "__main__": unittest.main()
