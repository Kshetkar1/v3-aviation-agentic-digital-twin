"""Study setup uses invented metadata fixtures and never calls providers."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from v3.real_cohort import prepare, digest
from v3.real_research import prepare_package
from v3.studies import StudyStore, StudyError


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.packages = root / "packages"
        sources = [{"archive": name, "sha256": letter * 64, "listed_date": "test only",
                    "bytes": 1, "mdb_sha256": letter * 64}
                   for name, letter in (("Pre2008.zip", "a"), ("avall.zip", "b"))]
        rows = [{"ev_id": "event-" + str(i), "aircraft_key": "1", "far_part": "121", "event_type": "ACC",
                 "event_year": 2000, "event_date": "2000-01-01", "source_archive": "Pre2008.zip",
                 "source_sha256": "a" * 64,
                 "narrative_presence": dict.fromkeys(("narr_accp", "narr_accf", "narr_cause"), True)}
                for i in range(10)]
        cohort = prepare({"schema_version": 1, "sources": sources, "rows": rows}, "setup-test")
        reports = [{"ev_id": r["ev_id"], "aircraft_key": r["aircraft_key"],
                    "source_archive": r["source_archive"], "source_sha256": r["source_sha256"],
                    "narr_accp": "PRIVATE_NARRATIVE_SENTINEL.", "narr_accf": "PRIVATE_FINAL_SENTINEL",
                    "narr_cause": "PRIVATE_CAUSE_SENTINEL"} for r in rows]
        self.package = prepare_package(cohort, reports, self.packages)
        self.store = StudyStore(root / "studies", self.packages)
        self.request = {"title": "A test study", "package_id": self.package.name,
                        "task_type": "diagnosis", "question": "What may explain this observation?",
                        "forecast_horizon": None}

    def rewrite_manifest(self, change):
        path = self.package / "manifest.json"
        data = json.loads(path.read_text())
        change(data)
        data.pop("manifest_sha256")
        data["manifest_sha256"] = digest(data)
        path.write_text(json.dumps(data))

    def test_setup_is_idempotent_private_and_reopenable_without_source_mutation(self):
        before = {p: p.read_bytes() for p in self.package.rglob("*.json")}
        saved = self.store.create(self.request)
        self.assertEqual(saved, self.store.create(self.request))
        reloaded = StudyStore(self.store.root, self.packages).get(saved["study_id"])
        self.assertEqual(saved, reloaded)
        self.assertEqual(saved["status"], "setup_saved")
        self.assertFalse(saved["execution"]["enabled"])
        self.assertEqual(saved["provider_calls"], 0)
        self.assertTrue(saved["policies"]["shared_test_observations"])
        self.assertEqual(saved["dataset"]["counts"]["training_events"], 7)
        self.assertEqual(saved["dataset"]["counts"]["test_events"], 3)
        self.assertIsNone(saved["dataset"]["counts"]["approved_test_tasks"])
        self.assertFalse(saved["dataset"]["split"]["editable"])
        self.assertEqual(before, {p: p.read_bytes() for p in self.package.rglob("*.json")})
        self.assertEqual(len(list(self.store.root.glob("*.json"))), 1)
        self.assertEqual((self.store.root / (saved["study_id"] + ".json")).stat().st_mode & 0o777, 0o600)

    def test_no_provider_report_or_reference_access_during_catalog_create_and_read(self):
        import v3.real_research as real
        reader = real._read
        reads = []
        def metadata_only(path):
            reads.append(Path(path).name)
            self.assertIn(Path(path).name, ("manifest.json", "tasks.json"))
            return reader(path)
        with patch.object(real, "_read", side_effect=metadata_only), \
             patch.object(real.RealResearchStore, "review_task", side_effect=AssertionError("test narrative read")), \
             patch.object(real.RealResearchStore, "learning_report", side_effect=AssertionError("report read")), \
             patch.object(real.RealResearchStore, "evaluate_pair", side_effect=AssertionError("reference access")), \
             patch("v3.engine.run", side_effect=AssertionError("provider execution")), \
             patch("v3.providers.LiveProviders", side_effect=AssertionError("provider creation")):
            catalog = self.store.datasets()
            saved = self.store.create(self.request)
            self.store.get(saved["study_id"])
            self.store.list_studies()
        self.assertTrue(reads)
        text = json.dumps([catalog, saved])
        self.assertNotIn("PRIVATE_", text)
        self.assertNotIn("narr_cause", text)

    def test_prognosis_requires_finite_positive_horizon_and_diagnosis_disallows_it(self):
        request = {**self.request, "task_type": "prognosis"}
        for horizon in (None, {}, {"value": 0, "unit": "seconds"}, {"value": -1, "unit": "days"},
                        {"value": True, "unit": "minutes"}, {"value": float("inf"), "unit": "hours"},
                        {"value": float("nan"), "unit": "hours"}, {"value": 1, "unit": "years"}):
            with self.subTest(horizon=horizon), self.assertRaises(StudyError):
                self.store.create({**request, "forecast_horizon": horizon})
        saved = self.store.create({**request, "forecast_horizon": {"value": 30, "unit": "seconds"}})
        self.assertEqual(saved["forecast_horizon"], {"value": 30, "unit": "seconds"})
        with self.assertRaises(StudyError):
            self.store.create({**self.request, "forecast_horizon": {"value": 30, "unit": "seconds"}})

    def test_client_cannot_supply_split_counts_readiness_or_paths(self):
        for key in ("split", "counts", "execution", "root", "ready", "historical_reports", "narr_cause"):
            with self.subTest(key=key), self.assertRaises(StudyError):
                self.store.create({**self.request, key: "do not accept"})
        for bad in ("../elsewhere", "/tmp/package", "a" * 31, None):
            with self.assertRaises(StudyError):
                self.store.create({**self.request, "package_id": bad})
        self.assertFalse(self.store.root.exists())

    def test_synthetic_or_invalid_package_not_selectable_and_corrupt_list_is_explicit(self):
        self.rewrite_manifest(lambda x: x.update(synthetic=True))
        with self.assertRaises(StudyError): self.store.create(self.request)
        self.assertEqual(self.store.datasets()[0]["status"], "unavailable")
        self.assertFalse(self.store.datasets()[0]["available"])
        self.rewrite_manifest(lambda x: x.update(synthetic=False))
        (self.package / "manifest.json").write_text("not json")
        with self.assertRaises(StudyError): self.store.create(self.request)
        self.assertFalse(self.store.root.exists())

    def test_source_change_and_tampered_saved_configuration_are_not_silently_accepted(self):
        saved = self.store.create(self.request)
        self.rewrite_manifest(lambda x: x.update(knowledge_sha256="f" * 64))
        with self.assertRaisesRegex(StudyError, "changed"):
            self.store.get(saved["study_id"])
        self.assertEqual(self.store.list_studies()[0]["status"], "unavailable")
        path = self.store.root / (saved["study_id"] + ".json")
        changed = deepcopy(saved); changed["question"] = "silently replaced"
        path.write_text(json.dumps(changed))
        with self.assertRaisesRegex(StudyError, "integrity"):
            self.store.get(saved["study_id"])

    def test_symlink_storage_is_rejected(self):
        link = Path(self.temp.name) / "link"
        link.symlink_to(self.packages, target_is_directory=True)
        with self.assertRaises(StudyError): StudyStore(link, self.packages)
        with self.assertRaises(StudyError): StudyStore(self.store.root, link)


class StudyAPITests(unittest.TestCase):
    def setUp(self):
        import server
        self.fixture = StudyTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store_patch = patch.object(server, "study_store", return_value=self.fixture.store)
        self.store_patch.start(); self.addCleanup(self.store_patch.stop)
        self.http = server.make_server(0)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.base = "http://127.0.0.1:" + str(self.http.server_port)

    def close(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join(timeout=3)

    def request(self, path, body=None, headers=None):
        actual = {"Content-Type": "application/json"} if body is not None else {}
        actual.update(headers or {})
        data = (body if type(body) is str else json.dumps(body)).encode() if body is not None else None
        request = Request(self.base + path, data=data, headers=actual)
        try:
            with urlopen(request) as response: return response.status, json.load(response)
        except HTTPError as response:
            return response.code, json.load(response)

    def test_http_save_list_reopen_and_disabled_execution(self):
        with patch("v3.engine.run", side_effect=AssertionError("execution not allowed")):
            code, catalog = self.request("/api/studies/datasets")
            self.assertEqual(code, 200); self.assertEqual(len(catalog["datasets"]), 1)
            code, saved = self.request("/api/studies", self.fixture.request)
            self.assertEqual(code, 201)
            code, reloaded = self.request("/api/studies/" + saved["study_id"])
            self.assertEqual(code, 200); self.assertEqual(saved, reloaded)
            self.assertEqual(self.request("/api/studies")[1]["studies"], [saved])
            self.assertEqual(self.request("/api/studies/" + saved["study_id"] + "/start", {})[0], 404)
        self.assertNotIn("PRIVATE_", json.dumps(saved))

    def test_http_validation_and_cross_origin_are_rejected(self):
        self.assertEqual(self.request("/api/studies", "bad json")[0], 400)
        self.assertEqual(self.request("/api/studies", {**self.fixture.request, "ready": True})[0], 400)
        self.assertEqual(self.request("/api/studies", self.fixture.request,
                                      {"Origin": "https://external.invalid"})[0], 403)
        self.assertEqual(self.request("/api/studies/not-an-id")[0], 404)
        self.assertFalse(self.fixture.store.root.exists())

    def test_http_storage_failure_reports_unconfirmed_without_private_details(self):
        import v3.studies as studies
        original_write = studies._write_new
        private_error = OSError("PRIVATE_DISK_PATH /private/user-data/studies")
        with patch("v3.engine.run", side_effect=AssertionError("execution not allowed")) as run:
            with patch.object(studies, "_write_new", side_effect=private_error):
                code, response = self.request("/api/studies", self.fixture.request)
            self.assertEqual(code, 503)
            self.assertEqual(response["save_status"], "unconfirmed")
            self.assertIn("could not be confirmed", response["error"])
            self.assertNotIn("PRIVATE_DISK_PATH", json.dumps(response))
            self.assertNotIn("/private/user-data", json.dumps(response))
            self.assertEqual(self.fixture.store.list_studies(), [])

            def fail_after_publication(path, value):
                original_write(path, value)
                raise private_error

            with patch.object(studies, "_write_new", side_effect=fail_after_publication):
                code, response = self.request("/api/studies", self.fixture.request)
            self.assertEqual(code, 503)
            self.assertEqual(response["save_status"], "unconfirmed")
            self.assertNotIn("PRIVATE_DISK_PATH", json.dumps(response))
            saved = self.fixture.store.list_studies()
            self.assertEqual(len(saved), 1)
            code, retried = self.request("/api/studies", self.fixture.request)
            self.assertEqual(code, 201)
            self.assertEqual(retried["study_id"], saved[0]["study_id"])
            self.assertEqual(len(self.fixture.store.list_studies()), 1)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
