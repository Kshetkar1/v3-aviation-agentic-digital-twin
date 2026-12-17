import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from v3.search_budget import SearchCreditBudget, SearchBudgetError, request_digest


class Guard:
    def __init__(self):
        self.calls = []
    def reserve(self, value):
        self.calls.append(('reserve', copy.deepcopy(value)))
        return dict(value, status='reserved')
    def settle(self, value):
        self.calls.append(('settle', copy.deepcopy(value)))
        return dict(value, status='settled')
    def hold(self, value):
        self.calls.append(('hold', copy.deepcopy(value)))
        return dict(value, status='held')


class SearchBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'search.sqlite'
        self.guard = Guard()
        self.budget = SearchCreditBudget(self.path, dollar_guard=self.guard)
        self.budget.configure(max_credits=2, usd_per_credit='0.008', authorization_id='test', enabled=False)
        self.request = dict(query='aerodynamic stall principles', search_depth='basic', auto_parameters=False,
                            topic='general', max_results=3, include_usage=True, include_answer=False)
    def enable(self):
        self.budget.set_enabled(True, authorization_id='test')
    def receipt(self, request=None, response_id='response-1', credits=1):
        return dict(provider='tavily', operation='search', request_sha256=request_digest(request or self.request),
                    response_id=response_id, credits=credits)
    def test_disabled_and_missing_guard(self):
        with self.assertRaises(SearchBudgetError):
            self.budget.reserve(self.request)
        self.assertEqual(self.guard.calls, [])
        self.enable()
        for guard in (None, lambda request: None):
            other = SearchCreditBudget(self.path, dollar_guard=guard)
            with self.assertRaises(SearchBudgetError):
                other.reserve(self.request)
        self.assertEqual(self.budget.status()['committed_credits'], 0)
    def test_success_and_idempotent_settlement(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        receipt = self.receipt()
        self.budget.settle(reservation, self.request, receipt)
        self.budget.settle(reservation, self.request, receipt)
        self.assertEqual([x[0] for x in self.guard.calls], ['reserve', 'settle'])
        self.assertEqual(self.budget.status()['remaining_credits'], 1)
        with self.assertRaises(SearchBudgetError):
            self.budget.reserve(self.request)
    def test_persistent_cap_cannot_reset(self):
        self.enable()
        self.budget.settle(self.budget.reserve(self.request), self.request, self.receipt())
        request2 = dict(self.request, query='second generic topic')
        self.budget.settle(self.budget.reserve(request2), request2, self.receipt(request2, 'response-2'))
        other = SearchCreditBudget(self.path, dollar_guard=self.guard)
        other.configure(max_credits=2, usd_per_credit='0.008', authorization_id='test', enabled=True)
        with self.assertRaises(SearchBudgetError):
            other.configure(max_credits=10, usd_per_credit='0.008', authorization_id='new')
        with self.assertRaises(SearchBudgetError):
            other.reserve(dict(self.request, query='third topic'))
    def test_incomplete_admission_blocks_other_instances(self):
        self.enable()
        self.budget.reserve(self.request)
        other = SearchCreditBudget(self.path, dollar_guard=self.guard)
        with self.assertRaises(SearchBudgetError):
            other.reserve(dict(self.request, query='another topic'))
    def test_missing_usage_holds_and_survives_restart(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(reservation, self.request, {})
        other = SearchCreditBudget(self.path, dollar_guard=self.guard)
        self.assertTrue(other.status()['halted'])
        with self.assertRaises(SearchBudgetError):
            other.set_enabled(True, authorization_id='test')
        self.assertEqual(other.status()['committed_credits'], 1)
    def test_mutation_binds_every_option(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        changed = dict(self.request, include_answer=True)
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(reservation, changed, self.receipt())
        self.assertTrue(self.budget.status()['halted'])
    def test_unexpected_credits_record_exposure(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(reservation, self.request, self.receipt(credits=2))
        self.assertEqual(self.budget.status()['committed_credits'], 2)
    def test_invalid_or_unknown_dollar_ack_holds(self):
        self.enable()
        self.guard.reserve = lambda value: None
        with self.assertRaises(SearchBudgetError):
            self.budget.reserve(self.request)
        self.assertTrue(self.budget.status()['halted'])
        self.assertEqual(self.budget.status()['committed_credits'], 1)
    def test_dollar_settlement_failure_keeps_hold(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        self.guard.settle = lambda value: None
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(reservation, self.request, self.receipt())
        self.assertTrue(self.budget.status()['halted'])
    def test_failed_write_prevents_guard(self):
        self.enable()
        with patch.object(self.budget, '_save', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.budget.reserve(self.request)
        self.assertEqual(self.guard.calls, [])
        self.assertEqual(self.budget.status()['committed_credits'], 0)
    def test_hold_during_reserve_cannot_be_overwritten(self):
        self.enable()
        original = self.guard.reserve
        def concurrent_hold(binding):
            other = SearchCreditBudget(self.path, dollar_guard=self.guard)
            other.hold(binding)
            return original(binding)
        self.guard.reserve = concurrent_hold
        with self.assertRaises(SearchBudgetError):
            self.budget.reserve(self.request)
        self.assertTrue(self.budget.status()['halted'])
        self.assertEqual(self.budget.status()['unresolved'], 1)
    def test_hold_during_settle_cannot_be_overwritten(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        original = self.guard.settle
        def concurrent_hold(binding):
            other = SearchCreditBudget(self.path, dollar_guard=self.guard)
            other.hold(reservation)
            return original(binding)
        self.guard.settle = concurrent_hold
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(reservation, self.request, self.receipt())
        self.assertTrue(self.budget.status()['halted'])
        self.assertEqual(self.budget.status()['unresolved'], 1)
    def test_invalid_mutated_request_retains_hold(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(reservation, dict(self.request, search_depth='advanced'), self.receipt())
        self.assertTrue(self.budget.status()['halted'])
    def test_observed_higher_cost_is_sent_to_dollar_guard(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(reservation, self.request, self.receipt(credits=2))
        self.assertEqual(self.guard.calls[-1][1]['held_usd'], '0.016')
    def test_repeated_hold_cannot_reduce_known_exposure(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        self.budget.hold(reservation, observed_credits=2)
        self.budget.hold(reservation, observed_credits=1)
        self.assertEqual(self.budget.status()['committed_credits'], 2)
        self.assertEqual(self.guard.calls[-1][1]['held_usd'], '0.016')
    def test_simultaneous_instances_only_admit_once(self):
        from concurrent.futures import ThreadPoolExecutor
        self.enable()
        def attempt(i):
            other = SearchCreditBudget(self.path, dollar_guard=Guard())
            try:
                other.reserve(dict(self.request, query=f'generic engineering {i}'))
                return True
            except SearchBudgetError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(attempt, range(2))), 1)
        self.assertEqual(self.budget.status()['committed_credits'], 1)
    def test_request_restrictions_and_no_secrets(self):
        self.enable()
        for request in (dict(self.request, search_depth='advanced'), dict(self.request, auto_parameters=True),
                        dict(self.request, api_key='secret'), dict(self.request, max_results=True)):
            with self.assertRaises(SearchBudgetError):
                self.budget.reserve(request)
        self.assertEqual(self.guard.calls, [])
    def test_forged_reservation_and_receipt_conflict(self):
        self.enable()
        reservation = self.budget.reserve(self.request)
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(dict(reservation, max_usd='0'), self.request, self.receipt())
        self.budget.settle(reservation, self.request, self.receipt())
        with self.assertRaises(SearchBudgetError):
            self.budget.settle(reservation, self.request, self.receipt(response_id='different'))


if __name__ == '__main__':
    unittest.main()
