import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from v3.execution_budget import ExecutionBudget, BudgetError
from v3.search_budget import SearchCreditBudget, SearchBudgetError
from v3.search_dollar_guard import SearchDollarGuard


class SearchDollarGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name).resolve() / 'shared.json'
        self.execution = ExecutionBudget(self.path)
        self.execution.configure('.02', 10, 60)
        self.guard = SearchDollarGuard(self.execution)
        self.search = SearchCreditBudget(self.path.with_name('credits.sqlite'), dollar_guard=self.guard)
        self.search.configure(max_credits=5, usd_per_credit='.008', authorization_id='test', enabled=True)
        self.request = dict(query='generic engineering', search_depth='basic', auto_parameters=False,
                            topic='general', max_results=3, include_usage=True)
        self.pricing = {'rates': [{'model_id': 'fixture', 'rates': {'input': '10', 'output': '20'}}]}
    def receipt(self, reservation, response='one'):
        return dict(provider='tavily', operation='search', request_sha256=reservation['request_sha256'],
                    response_id=response, credits=1)
    def test_real_credit_guard_roundtrip(self):
        reservation = self.search.reserve(self.request)
        self.assertEqual(Decimal(self.execution.status()['accounting']['committed_usd']), Decimal('.008'))
        self.search.settle(reservation, self.request, self.receipt(reservation))
        accounting = ExecutionBudget(self.path).status()['accounting']
        self.assertEqual(Decimal(accounting['settled_usage_estimate_usd']), Decimal('.008'))
        self.assertEqual(accounting['flat_tool_calls'], 1)
        self.assertEqual(accounting['held_calls'], 0)
        self.assertFalse(accounting['flat_tool_halted'])
    def test_model_admission_sees_search_cost(self):
        self.search.reserve(self.request)
        with self.assertRaises(BudgetError):
            self.execution.reserve({'model': 'fixture', 'max_tokens': 1000}, self.pricing)
        self.assertEqual(self.execution.status()['reserved_calls'], 1)
    def test_search_admission_sees_model_cost(self):
        self.execution.reserve({'model': 'fixture', 'max_tokens': 600}, self.pricing)
        with self.assertRaises(SearchBudgetError):
            self.search.reserve(self.request)
        self.assertEqual(self.execution.status()['reserved_calls'], 1)
        self.assertTrue(self.search.status()['halted'])
    def test_held_search_blocks_model_and_survives_restart(self):
        reservation = self.search.reserve(self.request)
        self.search.hold(reservation, observed_credits=2)
        accounting = ExecutionBudget(self.path).status()['accounting']
        self.assertEqual(Decimal(accounting['committed_usd']), Decimal('.016'))
        self.assertTrue(accounting['flat_tool_halted'])
        with self.assertRaises(BudgetError):
            self.execution.reserve({'model': 'fixture'}, self.pricing)
        self.search.hold(reservation, observed_credits=1)
        self.assertEqual(Decimal(self.execution.status()['accounting']['committed_usd']), Decimal('.016'))
    def test_ambiguous_local_failure_after_dollar_settlement_retains_hold(self):
        reservation = self.search.reserve(self.request)
        self.guard.settle(dict(reservation, receipt=self.receipt(reservation), charged_usd=reservation['max_usd']))
        self.search.hold(reservation)
        self.assertTrue(self.execution.status()['accounting']['flat_tool_halted'])
        self.assertEqual(Decimal(self.execution.status()['accounting']['committed_usd']), Decimal('.008'))
    def test_wrong_binding_no_settlement(self):
        reservation = self.search.reserve(self.request)
        with self.assertRaises(BudgetError):
            self.guard.settle(dict(reservation, request_sha256='0' * 64, charged_usd=reservation['max_usd'], receipt=self.receipt(reservation)))
        self.assertEqual(self.execution.status()['accounting']['held_calls'], 1)
    def test_bad_receipt_no_capacity_release(self):
        reservation = self.search.reserve(self.request)
        with self.assertRaises(BudgetError):
            self.guard.settle(dict(reservation, charged_usd=reservation['max_usd'], receipt=self.receipt(reservation) | {'credits': 0}))
        self.assertEqual(Decimal(self.execution.status()['accounting']['committed_usd']), Decimal('.008'))
    def test_model_only_old_ledger_roundtrip(self):
        self.execution.reserve({'model': 'fixture'}, self.pricing)
        data = json.loads(self.path.read_text())
        self.assertNotIn('flat_tool_state', data)
        self.assertEqual(ExecutionBudget(self.path).status()['accounting']['flat_tool_calls'], 0)
    def test_shared_call_cap_includes_search(self):
        self.execution.configure('.02', 1, 60)
        self.search.reserve(self.request)
        with self.assertRaises(BudgetError):
            self.execution.reserve({'model': 'fixture'}, self.pricing)
    def test_flat_journal_tampering_fails_closed(self):
        reservation = self.search.reserve(self.request)
        self.search.settle(reservation, self.request, self.receipt(reservation))
        data = json.loads(self.path.read_text())
        journal_path = self.execution._flat_journal_file(data['flat_tool_state']['head_sha256'])
        journal = json.loads(journal_path.read_text())
        journal['events'][-1]['usd'] = '0'
        journal_path.write_text(json.dumps(journal))
        with self.assertRaises(BudgetError):
            self.execution.status()
    def test_missing_or_truncated_flat_journal_blocks_capacity(self):
        reservation = self.search.reserve(self.request)
        self.search.hold(reservation, observed_credits=3)
        data = json.loads(self.path.read_text())
        original = json.dumps(data)
        del data['flat_tool_state']
        self.path.write_text(json.dumps(data))
        with self.assertRaises(BudgetError):
            self.execution.reserve({'model': 'fixture'}, self.pricing)
        self.path.write_text(original)
        data = json.loads(original)
        journal_path = self.execution._flat_journal_file(data['flat_tool_state']['head_sha256'])
        journal = json.loads(journal_path.read_text())
        journal['events'] = []
        journal_path.write_text(json.dumps(journal))
        with self.assertRaises(BudgetError):
            self.execution.status()
    def test_explicit_acknowledged_hold_permits_only_new_search(self):
        reservation = self.search.reserve(self.request)
        self.search.hold(reservation)
        ack = [{'reservation_id': reservation['reservation_id'], 'held_usd': reservation['max_usd']}]
        new_binding = dict(reservation, reservation_id='a' * 32, request_sha256='b' * 64)
        guard = SearchDollarGuard(self.execution, acknowledged_holds=ack)
        guard.reserve(new_binding)
        self.assertEqual(self.execution.status()['reserved_calls'], 2)
        self.assertTrue(self.execution.status()['accounting']['flat_tool_halted'])
        with self.assertRaises(BudgetError):
            self.execution.reserve({'model': 'fixture'}, self.pricing)
        guard.hold(dict(new_binding, observed_credits=1, held_usd=new_binding['max_usd']))
        with self.assertRaises(BudgetError):
            guard.reserve(dict(new_binding, reservation_id='c' * 32))
    def test_wrong_or_stale_hold_acknowledgement_cannot_admit(self):
        reservation = self.search.reserve(self.request)
        self.search.hold(reservation)
        new_binding = dict(reservation, reservation_id='a' * 32)
        for ack in ([], [{'reservation_id': reservation['reservation_id'], 'held_usd': '0'}],
                    [{'reservation_id': 'b' * 32, 'held_usd': reservation['max_usd']}],
                    [{'reservation_id': reservation['reservation_id'], 'held_usd': reservation['max_usd']}] * 2):
            with self.assertRaises(BudgetError):
                self.execution.reserve_flat_tool(new_binding, acknowledged_holds=ack)
        self.assertEqual(self.execution.status()['reserved_calls'], 1)
    def test_shared_reserve_repeat_rejected(self):
        reservation = self.search.reserve(self.request)
        with self.assertRaises(BudgetError):
            self.guard.reserve(reservation)
        self.assertEqual(self.execution.status()['reserved_calls'], 1)

if __name__ == '__main__':
    unittest.main()
