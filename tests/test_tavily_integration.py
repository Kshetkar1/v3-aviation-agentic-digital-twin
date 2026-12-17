"""Invented-source composition checks; no provider or Keychain access."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from v3.execution_budget import ExecutionBudget
from v3.search_dollar_guard import SearchDollarGuard
from v3.search_budget import SearchCreditBudget
from v3.tavily_search import TavilySearchBackend
from v3.search_cache import CachedSearchBackend
from v3.source_discovery import RawSourceDiscovery
from v3.source_gateway import FrozenSourceGateway
from v3.discovery_cache import DiscoveryCache
from v3.broad_research import BroadResearch


class TavilyCompositionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / 'runtime'
        self.root.mkdir()
        self.money = ExecutionBudget(self.root / 'execution_budget.json')
        self.money.configure('1', 10, 60)
        self.credits = SearchCreditBudget(self.root / 'credits.sqlite',
                                          dollar_guard=SearchDollarGuard(self.money))
        self.credits.configure(max_credits=2, usd_per_credit='0.008',
                               authorization_id='offline-fixture', enabled=True)
        self.sent, self.loaded, self.fetched = [], [], []
        self.body = b'General beam loading principles. Loads and dimensions require verified measurements.'
        self.index = {'schema_version': 1, 'coverage_status': 'reviewed',
                      'held_out': [{'identifiers': ['SECRETCASE42'], 'aliases': [], 'urls': [],
                                    'text_fragments': ['hidden final answer'], 'text_fingerprints': []}],
                      'assigned_history': [], 'ambiguous_patterns': []}

    def build(self, use_factory=False):
        def key():
            self.loaded.append(True)
            return 'invented-test-key'
        def sender(wire, credential):
            self.sent.append(wire)
            return {'request_id': 'invented-response', 'usage': {'credits': 1},
                    'results': [{'url': 'https://manuals.example.org/beam',
                                 'title': 'Invented engineering reference',
                                 'content': 'General beam loading principles'}]}
        transport = TavilySearchBackend(self.credits, sender=sender, key_loader=key)
        cached = CachedSearchBackend(transport, self.root / 'queries', 'tavily-basic-fixture-v1')
        gateway = FrozenSourceGateway({'schema_version': 1, 'sources': [],
                                       'max_bytes': 10000, 'timeout_seconds': 10},
                                      self.index, root=self.root / 'gateway')
        discovery = RawSourceDiscovery(gateway, cached, 'tavily-basic-fixture-v1')
        def fetch(url, *_):
            self.fetched.append(url)
            return {'url': url, 'content_type': 'text/plain', 'body': self.body}
        if use_factory:
            from v3.tavily_research import build_tavily_research
            research = build_tavily_research(
                gateway, lambda *_: ['beam loading reference'], runtime_root=self.root,
                credit_ledger=self.root / 'credits.sqlite', sender=sender,
                key_loader=key, fetcher=fetch)
            return research, research.discovery.backend, research.discovery
        research = BroadResearch(gateway, discovery, lambda *_: ['beam loading reference'],
                                 DiscoveryCache(self.root / 'sources'), fetcher=fetch)
        return research, cached, discovery

    def test_second_condition_reuses_search_without_key_or_new_charge(self):
        research, cached, _ = self.build()
        first = research('structures', {'condition': 'without_history'})
        before = self.money.status()
        second = research('structures', {'condition': 'with_history'})
        self.assertTrue(first['references'])
        self.assertEqual(first['references'], second['references'])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.loaded), 1)
        self.assertEqual(self.money.status(), before)
        self.assertEqual(self.credits.status()['committed_credits'], 1)
        self.assertFalse(research.formal_evaluation_eligible)

    def test_protected_query_stops_before_reservation_or_key(self):
        _, _, discovery = self.build()
        before = self.money.status()
        result = discovery.search('general', 'SECRETCASE42', 'without_history')
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(self.money.status(), before)
        self.assertEqual(self.credits.status()['committed_credits'], 0)
        self.assertFalse(self.loaded)

    def test_protected_body_is_withheld_after_one_accounted_search(self):
        self.body = b'The hidden final answer appears in this invented document.'
        research, _, _ = self.build()
        result = research('general', {'condition': 'without_history'})
        self.assertEqual(result['references'], [])
        self.assertNotIn('hidden final answer', str(result))
        self.assertEqual(self.credits.status()['committed_credits'], 1)
        self.assertEqual(len(self.sent), 1)

    def test_disabled_credit_budget_blocks_before_key_or_sender(self):
        self.credits.set_enabled(False, authorization_id='offline-fixture')
        _, _, discovery = self.build()
        with self.assertRaises(Exception):
            discovery.search('general', 'beam loading reference', 'without_history')
        self.assertFalse(self.loaded)
        self.assertFalse(self.sent)

    def test_application_builder_uses_existing_shared_budget(self):
        research, _, _ = self.build(use_factory=True)
        result = research('general', {'condition': 'without_history'})
        self.assertTrue(result['references'])
        self.assertEqual(self.money.status()['reserved_calls'], 1)
        self.assertEqual(self.credits.status()['committed_credits'], 1)
        self.assertEqual(len(self.sent), 1)

    def test_application_builder_cannot_enable_injected_live_transport(self):
        from v3.tavily_research import build_tavily_research
        gateway = FrozenSourceGateway({'schema_version': 1, 'sources': [],
                                       'max_bytes': 10000, 'timeout_seconds': 10},
                                      self.index, root=self.root / 'gateway')
        with self.assertRaises(ValueError):
            build_tavily_research(gateway, lambda *_: [], runtime_root=self.root,
                                 credit_ledger=self.root / 'credits.sqlite',
                                 sender=lambda *_: {}, allow_network=True)
        self.assertEqual(self.money.status()['reserved_calls'], 0)

    def test_application_builder_rejects_external_and_traversal_credit_paths(self):
        from v3.tavily_research import build_tavily_research
        _, _, discovery = self.build()
        for ledger in (self.root / '..' / 'outside.sqlite',
                       self.root.parent / 'outside.sqlite'):
            with self.subTest(ledger=ledger), self.assertRaises(ValueError):
                build_tavily_research(discovery.gateway, lambda *_: [],
                                     runtime_root=self.root, credit_ledger=ledger)

    def test_application_builder_missing_grant_does_not_configure_one(self):
        from v3.tavily_research import build_tavily_research
        _, _, discovery = self.build()
        with self.assertRaises(Exception):
            build_tavily_research(discovery.gateway, lambda *_: [], runtime_root=self.root,
                                 credit_ledger=self.root / 'missing-grant.sqlite')
        self.assertEqual(self.money.status()['reserved_calls'], 0)

    def test_application_builder_leaves_disabled_grant_disabled(self):
        self.credits.set_enabled(False, authorization_id='offline-fixture')
        research, _, _ = self.build(use_factory=True)
        self.assertFalse(self.credits.status()['enabled'])
        with self.assertRaises(Exception):
            research('general', {'condition': 'without_history'})
        self.assertFalse(self.sent)

    def test_application_builder_defaults_to_no_network_before_key(self):
        from v3.tavily_research import build_tavily_research
        _, _, discovery = self.build()
        research = build_tavily_research(discovery.gateway, lambda *_: ['beam loading'],
                                         runtime_root=self.root,
                                         credit_ledger=self.root / 'credits.sqlite',
                                         key_loader=lambda: self.fail('key must not be read'))
        with self.assertRaises(Exception):
            research('general', {'condition': 'without_history'})
        self.assertEqual(self.money.status()['reserved_calls'], 0)


if __name__ == '__main__':
    unittest.main()
