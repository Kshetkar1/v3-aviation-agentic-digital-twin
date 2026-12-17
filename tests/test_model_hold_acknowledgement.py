"""Explicit trial admission keeps all unresolved search exposure intact."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from v3.execution_budget import ExecutionBudget, BudgetError
from v3.model_cost_adapter import FrozenPricingBudget
from v3.model_cost_benchmark import ModelCostBenchmarkError
from v3.search_budget import SearchCreditBudget
from v3.search_dollar_guard import SearchDollarGuard


class ModelHoldAcknowledgementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name).resolve() / 'budget.json'
        self.budget = ExecutionBudget(self.path)
        self.budget.configure('.02', 10, 60)
        self.search = SearchCreditBudget(self.path.with_name('credits.sqlite'),
                                        dollar_guard=SearchDollarGuard(self.budget))
        self.search.configure(max_credits=5, usd_per_credit='.008', authorization_id='fixture', enabled=True)
        request = dict(query='invented engineering question', search_depth='basic', auto_parameters=False,
                       topic='general', max_results=3, include_usage=True)
        self.old = self.search.reserve(request)
        self.search.hold(self.old)
        self.ack = [{'reservation_id': self.old['reservation_id'], 'held_usd': self.old['max_usd']}]
        self.pricing = {'rates': [{'model_id': 'fixture', 'rates': {'input': '10', 'output': '20'}}]}
        self.body = {'model': 'fixture', 'max_tokens': 10, 'input': 'invented'}

    def flat_journal(self):
        state = self.budget.status()
        path = self.budget._flat_journal_file(state['flat_tool_state']['head_sha256'])
        return path.read_bytes()

    def test_default_remains_blocked_and_exact_ack_keeps_original_receipts(self):
        before = self.budget.status()
        journal = self.flat_journal()
        with self.assertRaises(BudgetError):
            self.budget.reserve(self.body, self.pricing)
        receipt = self.budget.reserve(self.body, self.pricing, acknowledged_holds=self.ack)
        after = self.budget.status()
        self.assertEqual(receipt['reservation_index'], 1)
        self.assertEqual(before['reservations'][0], after['reservations'][0])
        self.assertEqual(before['flat_tool_state'], after['flat_tool_state'])
        self.assertEqual(journal, self.flat_journal())
        self.assertTrue(after['accounting']['flat_tool_halted'])
        self.assertGreaterEqual(Decimal(after['accounting']['committed_usd']), Decimal('.008'))
        self.assertEqual(after['max_usd'], before['max_usd'])

    def test_ack_never_bypasses_shared_cap(self):
        before = self.path.read_bytes()
        with self.assertRaises(BudgetError):
            self.budget.reserve(dict(self.body, max_tokens=10000), self.pricing, acknowledged_holds=self.ack)
        self.assertEqual(before, self.path.read_bytes())

    def test_wrong_amount_or_new_hold_blocks(self):
        bad = deepcopy(self.ack); bad[0]['held_usd'] = '0'
        with self.assertRaises(BudgetError):
            self.budget.reserve(self.body, self.pricing, acknowledged_holds=bad)
        self.search.hold(self.old, observed_credits=2)
        with self.assertRaises(BudgetError):
            self.budget.reserve(self.body, self.pricing, acknowledged_holds=self.ack)
        self.assertEqual(self.budget.status()['reserved_calls'], 1)

    def test_new_separate_hold_invalidates_pinned_set(self):
        binding = dict(self.old, reservation_id='a' * 32, request_sha256='b' * 64)
        SearchDollarGuard(self.budget, acknowledged_holds=self.ack).reserve(binding)
        SearchDollarGuard(self.budget).hold(dict(binding, observed_credits=1, held_usd=binding['max_usd']))
        with self.assertRaises(BudgetError):
            self.budget.reserve(self.body, self.pricing, acknowledged_holds=self.ack)
        self.assertEqual(self.budget.status()['reserved_calls'], 2)

    def test_frozen_adapter_requires_trial_pins_copy_and_checks_mutation(self):
        with self.assertRaises(ModelCostBenchmarkError):
            FrozenPricingBudget(self.budget, self.pricing, acknowledged_holds=self.ack)
        trial = Mock()
        supplied = deepcopy(self.ack)
        proxy = FrozenPricingBudget(self.budget, self.pricing, trial, acknowledged_holds=supplied)
        supplied[0]['held_usd'] = '0'
        proxy.reserve(self.body)
        trial.check.assert_called_once()
        proxy._acknowledged_holds[0]['held_usd'] = '0'
        with self.assertRaises(ModelCostBenchmarkError):
            proxy.reserve(self.body)

    def test_default_adapter_does_not_send_new_keyword(self):
        class LegacyBudget:
            path = 'unused'
            def reserve(self, body, pricing=None):
                return 'legacy-compatible'
        self.assertEqual(FrozenPricingBudget(LegacyBudget(), self.pricing).reserve(self.body), 'legacy-compatible')


if __name__ == '__main__':
    unittest.main()
