import contextlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import tavily_connection_probe as probe
from v3.execution_budget import ExecutionBudget
from test_budget_settlement import prices, response, SOURCE


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / 'runtime'; self.root.mkdir()
        self.directory = self.root / probe.RELATIVE; self.directory.mkdir(parents=True)
        proposal = dict(schema_version=1, status='prepared_awaiting_approval',
            purpose='connection, metadata screening, cache and credit receipt check; not an accuracy comparison',
            query=probe.QUERY, provider='tavily', search_depth='basic', auto_parameters=False,
            max_results=3, max_actual_searches=1, max_search_credits=1, maximum_additional_usd='0.01',
            model_calls=0, repeat_query_uses_cache=True, automatic_retries=False, activate_study_search=False,
            source_scope='general engineering; no case identifiers, incident dates or answers', existing_budget_unchanged=True)
        proposal['sha256'] = probe._digest(proposal)
        (self.directory / 'proposal.json').write_text(json.dumps(proposal))
        self.budget = ExecutionBudget(self.root / 'execution_budget.json')
        self.budget.configure('1', 10, 60)
        body = {'model': 'fixture-model', 'max_output_tokens': 100}
        receipt = self.budget.reserve(body, prices())
        self.budget.settle(receipt, body, response(), source=SOURCE)
        with self.budget._process_lock():
            value = self.budget._read(); value['max_usd'] = '.0001'; self.budget._write(value)
        self.original = {k: self.budget.status()[k] for k in ('max_usd', 'max_calls', 'max_seconds')}
        auth = dict(schema_version=1, approved=True, proposal_sha256=probe.PROPOSAL_HASH,
                    budget_path=str(self.budget.path), baseline_reservation_count=1, max_new_calls=1,
                    max_search_credits=1, incremental_cap_usd='0.01', model_calls=0, automatic_retries=False)
        auth['sha256'] = probe._digest(auth)
        (self.directory / 'authorization.json').write_text(json.dumps(auth))
        self.addCleanup(patch.stopall)
        patch.object(probe, 'AUTHORIZATION_HASH', auth['sha256']).start()
        patch.object(probe, 'exclusive_runtime', lambda *args: contextlib.nullcontext()).start()
        patch.object(probe, 'app_is_listening', return_value=False).start()
        patch.object(probe, 'load_source_configuration', return_value={
            'policy': {'schema_version': 1, 'sources': [], 'max_bytes': 10000, 'timeout_seconds': 10},
            'screening': {'schema_version': 1, 'coverage_status': 'reviewed', 'held_out': [],
                          'assigned_history': [], 'ambiguous_patterns': []}}).start()
        self.calls = []
    def sender(self, body, key):
        self.calls.append(body)
        return {'request_id': 'fixture', 'usage': {'credits': 1}, 'results': [
            {'url': 'https://example.org/aerodynamics', 'title': 'Aerodynamics', 'content': 'Generic lift theory.'}]}
    def assert_restored(self):
        self.assertEqual({k: self.budget.status()[k] for k in self.original}, self.original)
    def test_single_search_cache_repeat_and_restoration(self):
        result = probe.run_probe(self.root, sender=self.sender, key_loader=lambda: 'fixture-key')
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(result['cache_hit'])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.budget.status()['reserved_calls'], 2)
        self.assert_restored()
        with self.assertRaises((FileExistsError, ValueError)):
            probe.run_probe(self.root, sender=self.sender, key_loader=lambda: 'fixture-key')
        self.assertEqual(len(self.calls), 1)
    def test_failure_retains_attempt_and_restores(self):
        def bad(body, key):
            self.calls.append(body)
            raise RuntimeError('unconfirmed')
        with self.assertRaises(Exception):
            probe.run_probe(self.root, sender=bad, key_loader=lambda: 'fixture-key')
        self.assert_restored()
        self.assertTrue((self.directory / 'attempt.json').exists())
        self.assertEqual(len(self.calls), 1)
    def test_default_entry_never_admits_or_loads_key(self):
        key = unittest.mock.Mock(side_effect=AssertionError('must not load key'))
        with self.assertRaises(ValueError):
            probe.run_probe(self.root, key_loader=key)
        key.assert_not_called()
        self.assertEqual(self.budget.status()['reserved_calls'], 1)
        self.assertFalse((self.directory / 'attempt.json').exists())
    def test_app_restart_blocks_dispatch_and_restores(self):
        with patch.object(probe, 'app_is_listening', return_value=True):
            with self.assertRaises(Exception):
                probe.run_probe(self.root, sender=self.sender, key_loader=lambda: 'fixture-key')
        self.assertEqual(self.calls, [])
        self.assert_restored()
    def test_credit_disable_error_still_restores_budget(self):
        original = probe.SearchCreditBudget.set_enabled
        def fail_disable(instance, enabled, **kwargs):
            if not enabled:
                raise OSError('fixture disk failure')
            return original(instance, enabled, **kwargs)
        with patch.object(probe.SearchCreditBudget, 'set_enabled', fail_disable):
            with self.assertRaises(OSError):
                probe.run_probe(self.root, sender=self.sender, key_loader=lambda: 'fixture-key')
        self.assert_restored()
    def test_independent_retry_preserves_old_hold_and_limits(self):
        with self.budget._process_lock():
            state = self.budget._read(); state['max_usd'] = '.02'; self.budget._write(state)
        old = dict(provider='tavily', operation='search', reservation_id='a' * 32,
                   request_sha256='b' * 64, credits=1, max_usd='0.01', authorization_id='original')
        self.budget.reserve_flat_tool(old)
        self.budget.hold_flat_tool(dict(old, observed_credits=1, held_usd='0.01'))
        with self.budget._process_lock():
            state = self.budget._read(); state['max_usd'] = self.original['max_usd']; self.budget._write(state)
        old_rows = self.budget.status()['reservations']
        (self.directory / 'attempt.json').write_text('original attempt must remain')
        second = self.root / 'full_study_prep' / 'tavily-connection-probe-v2'; second.mkdir()
        proposal = json.loads((self.directory / 'proposal.json').read_text())
        proposal.pop('sha256'); proposal['prior_proposal_sha256'] = probe.PROPOSAL_HASH
        proposal['acknowledged_holds'] = [{'reservation_id': old['reservation_id'], 'held_usd': '0.01'}]
        proposal['sha256'] = probe._digest(proposal)
        (second / 'proposal.json').write_text(json.dumps(proposal))
        auth = json.loads((self.directory / 'authorization.json').read_text())
        auth.pop('sha256'); auth['proposal_sha256'] = proposal['sha256']; auth['baseline_reservation_count'] = 2
        auth['acknowledged_holds'] = [{'reservation_id': old['reservation_id'], 'held_usd': '0.01'}]
        auth['sha256'] = probe._digest(auth)
        (second / 'authorization.json').write_text(json.dumps(auth))
        result = probe.run_probe(self.root, version=2, proposal_hash=proposal['sha256'], authorization_hash=auth['sha256'],
                                 sender=self.sender, key_loader=lambda: 'fixture-key')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.budget.status()['reservations'][:2], old_rows)
        self.assertTrue(self.budget.status()['accounting']['flat_tool_halted'])
        self.assert_restored()
        self.assertEqual((self.directory / 'attempt.json').read_text(), 'original attempt must remain')
        self.assertTrue((second / 'attempt.json').exists())
    def test_changed_proposal_blocks_before_attempt(self):
        path = self.directory / 'proposal.json'
        value = json.loads(path.read_text()); value['query'] = 'changed'; path.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            probe.run_probe(self.root, sender=self.sender, key_loader=lambda: 'fixture-key')
        self.assertEqual(self.calls, [])
        self.assertFalse((self.directory / 'attempt.json').exists())

if __name__ == '__main__':
    unittest.main()
