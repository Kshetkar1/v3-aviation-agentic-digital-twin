"""Raw search fixtures never contact search providers or read real cases."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from v3.source_discovery import (RawSourceDiscovery, SourceDiscoveryError,
                                 validate_public_source_url, validate_discovery_result)
from v3.source_gateway import FrozenSourceGateway


class SourceDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.policy = {"schema_version": 1, "sources": [], "max_bytes": 10000, "timeout_seconds": 10}
        entry = {"identifiers": ["PROTECTEDCASE42"], "aliases": [], "urls": [],
                 "text_fragments": ["the secret bearing answer"], "text_fingerprints": []}
        history = {"identifiers": ["TRAININGCASE17"], "aliases": [], "urls": [],
                   "text_fragments": [], "text_fingerprints": []}
        self.index = {"schema_version": 1, "coverage_status": "reviewed", "held_out": [entry],
                      "assigned_history": [history], "ambiguous_patterns": ["unresolved protected phrase"]}
        self.calls = []
        self.records = []
        self.result = {"url": "https://unlisted.example.org/new-handbook", "title": "Engineering handbook",
                       "snippet": "Materials and loading principles.", "publication_date": "2025-11-29"}

    def gateway(self):
        return FrozenSourceGateway(self.policy, self.index, root=self.root)

    def searcher(self, results=None, **kwargs):
        results = [self.result] if results is None else results
        def backend(request):
            self.calls.append(deepcopy(request))
            return {"request_sha256": request["request_sha256"], "results": deepcopy(results)}
        return RawSourceDiscovery(self.gateway(), backend, "invented-offline", recorder=self.records.append, **kwargs)

    def test_unlisted_public_source_is_discovered_without_content_admission(self):
        searcher = self.searcher()
        result = searcher.search("structures", "beam loading reference", "without_history")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertFalse(result["receipt"]["content_admitted"])
        self.assertFalse(result["receipt"]["formal_evaluation_approved"])
        self.assertEqual(result["candidates"][0]["publication_date"], "2025-11-29")
        self.assertEqual(set(self.calls[0]), {"schema_version", "query", "max_results", "request_sha256"})
        self.assertNotIn("role", self.calls[0])
        self.assertNotIn("condition", self.calls[0])

    def test_case_queries_are_blocked_before_backend_and_not_echoed(self):
        searcher = self.searcher()
        for query in ("PROTECTEDCASE42", "%50ROTECTEDCASE42", "ＰＲＯＴＥＣＴＥＤＣＡＳＥ４２",
                      "NTSB bearing", "the secret bearing answer", "probable cause of bearing failure",
                      "Flight 123 failure", "N903VJ failure", "2025-11-29 crash",
                      "%32%30%32%35-%31%31-%32%39 failure", "November 29 weather"):
            result = searcher.search("mechanical", query, "with_history")
            self.assertEqual(result["status"], "blocked", query)
            self.assertFalse(result["candidates"])
            self.assertNotIn(query, json.dumps(result))
        self.assertFalse(self.calls)

    def test_publication_year_and_engine_n2_are_not_incident_identifiers(self):
        searcher = self.searcher()
        self.assertEqual(searcher.search("mechanical", "2025 handbook engine N2 speed", "without_history")["status"], "completed")

    def test_answer_metadata_and_markup_are_withheld_before_release(self):
        for field, text in (("title", "PROTECTED<b>CASE42"), ("snippet", "the secret bearing answer"),
                            ("title", "Flight 123 crash"), ("snippet", "N903VJ case details"),
                            ("snippet", "unresolved protected phrase"), ("publication_date", "PROTECTEDCASE42")):
            item = deepcopy(self.result); item[field] = text
            result = self.searcher([item]).search("general", "bearing reference", "with_history")
            self.assertFalse(result["candidates"])
            self.assertNotIn("PROTECTED", json.dumps(result))

    def test_ntsb_case_urls_and_local_hosts_are_rejected(self):
        for url in ("https://ntsb.gov/manual", "https://data.ntsb.gov/a", "https://example.org/accident-report",
                    "https://127.0.0.1/data", "https://169.254.169.254/data", "https://localhost/a",
                    "https://secret.internal/a", "http://public.example.org/a",
                    "https://user:password@public.example.org/a", "https://public.example.org/?api_key=private"):
            with self.assertRaises(SourceDiscoveryError, msg=url):
                validate_public_source_url(url)

    def test_duplicate_urls_are_not_multiple_sources(self):
        result = self.searcher([self.result, self.result]).search("general", "materials handbook", "without_history")
        self.assertEqual(len(result["candidates"]), 1)
        self.assertIn("duplicate_source_url", result["receipt"]["rejected_metadata_reasons"])

    def test_no_history_condition_cannot_search_assigned_report(self):
        result = self.searcher().search("general", "TRAININGCASE17", "without_history")
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(self.calls)

    def test_unreviewed_coverage_prevents_backend_use(self):
        self.index["coverage_status"] = "incomplete"
        result = self.searcher().search("general", "beam loads", "without_history")
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(self.calls)

    def test_mutated_gateway_is_rejected_before_backend(self):
        searcher = self.searcher(); searcher.gateway.policy["max_bytes"] += 1
        with self.assertRaises(SourceDiscoveryError):
            searcher.search("general", "beam loads", "without_history")
        self.assertFalse(self.calls)

    def test_query_count_limit_is_enforced(self):
        searcher = self.searcher(max_searches=1)
        searcher.search("general", "beam loads", "without_history")
        with self.assertRaises(SourceDiscoveryError):
            searcher.search("general", "beam materials", "without_history")
        self.assertEqual(len(self.calls), 1)

    def test_backend_or_limit_change_is_rejected(self):
        for field, replacement in (("max_searches", 20), ("max_results", 9), ("backend_id", "other"),
                                   ("backend", lambda request: {})):
            searcher = self.searcher()
            setattr(searcher, field, replacement)
            with self.assertRaises(SourceDiscoveryError):
                searcher.search("general", "beam loads", "without_history")
        self.assertFalse(self.calls)

    def test_backend_failure_halts_and_never_exposes_exception(self):
        def backend(request):
            self.calls.append(request)
            raise RuntimeError("private-key-must-not-escape")
        searcher = RawSourceDiscovery(self.gateway(), backend, "fixture", recorder=self.records.append)
        for _ in range(2):
            with self.assertRaises(SourceDiscoveryError) as caught:
                searcher.search("general", "beam loads", "without_history")
            self.assertNotIn("private-key", str(caught.exception))
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("private-key", json.dumps(self.records))

    def test_malformed_or_oversized_results_halt(self):
        for results in ([{"url": self.result["url"], "title": "ok", "snippet": "x" * 6001}],
                        [self.result] * 6, [{**self.result, "arbitrary": "extra"}]):
            searcher = self.searcher(results)
            with self.assertRaises(SourceDiscoveryError):
                searcher.search("general", "beam loads", "without_history")
            self.assertTrue(searcher.halted)

    def test_wrong_response_binding_or_mutated_request_halts(self):
        for mutate in (False, True):
            def backend(request):
                if mutate:
                    request["query"] = "different"
                return {"request_sha256": "wrong" if not mutate else request["request_sha256"], "results": []}
            searcher = RawSourceDiscovery(self.gateway(), backend, "fixture")
            with self.assertRaises(SourceDiscoveryError):
                searcher.search("general", "beam loads", "without_history")
            self.assertTrue(searcher.halted)

    def test_unknown_roles_and_nonfinite_limits_are_rejected(self):
        searcher = self.searcher()
        for role in ("invented", [], None):
            with self.assertRaises(SourceDiscoveryError):
                searcher.search(role, "beam loads", "without_history")
        for value in (True, 0, 101):
            with self.assertRaises(SourceDiscoveryError):
                self.searcher(max_searches=value)
        self.assertFalse(self.calls)

    def test_result_revalidation_binds_query_candidate_and_current_policy(self):
        searcher = self.searcher()
        result = searcher.search("structures", "beam loads", "without_history")
        validated = validate_discovery_result(result, searcher.gateway, "structures", "beam loads", "without_history")
        self.assertEqual(validated, result)
        with self.assertRaises(SourceDiscoveryError):
            validate_discovery_result(result, searcher.gateway, "structures", "different query", "without_history")
        changed = deepcopy(result); changed["candidates"][0]["title"] = "Changed title"
        with self.assertRaises(SourceDiscoveryError):
            validate_discovery_result(changed, searcher.gateway, "structures", "beam loads", "without_history")
        searcher.gateway.policy["max_bytes"] += 1
        with self.assertRaises(SourceDiscoveryError):
            validate_discovery_result(result, searcher.gateway, "structures", "beam loads", "without_history")


if __name__ == "__main__":
    unittest.main()
