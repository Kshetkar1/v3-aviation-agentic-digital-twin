"""Offline usage-settlement invariants; all requests/receipts are invented."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from v3.execution_budget import ExecutionBudget, BudgetError


def prices(input_rate='8', output_rate='40'):
    return {'version': 1, 'rates': [{'provider': 'openai', 'model_id': 'fixture-model',
        'currency': 'USD', 'billing_tier': 'standard', 'source_kind': 'user_provided',
        'source': 'Invented test fixture', 'checked_at': '2026-01-01',
        'rates': {'input': input_rate, 'output': output_rate, 'cached_input': '0.4'}}]}


def response(inputs=10, outputs=5):
    return {'model': 'fixture-model', 'scripted': False, 'service_tier': 'default',
            'usage': {'input_tokens': inputs, 'output_tokens': outputs,
                      'input_tokens_details': {'cached_tokens': 0}}}


SOURCE = {'kind': 'live_provider_response', 'provider': 'openai', 'response_id': 'invented'}


class BudgetSettlementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.b = ExecutionBudget(Path(self.tmp.name).resolve() / 'budget.json')
        self.b.configure('1', 100, 600)
        self.body = {'model': 'fixture-model', 'input': 'Invented request', 'max_output_tokens': 6000}
        self.p = prices()

    def reserve(self):
        return self.b.reserve(self.body, self.p)

    def settle(self, receipt, result=None, **kwargs):
        return self.b.settle(receipt, self.body, response() if result is None else result,
                             source={**SOURCE, 'response_id': 'id-' + receipt['reservation_id']}, **kwargs)

    def test_completed_usage_replaces_hold_without_rewriting_history(self):
        receipt = self.reserve()
        before = json.loads(self.b.path.read_text())
        settled = self.settle(receipt)
        after = json.loads(self.b.path.read_text())
        self.assertEqual(settled['status'], 'settled')
        for name in ('reservations', 'reserved_usd', 'reserved_calls', 'started_at', 'max_calls', 'max_seconds', 'max_usd'):
            self.assertEqual(after[name], before[name])
        stats = self.b.status()['accounting']
        self.assertEqual(Decimal(stats['settled_usage_estimate_usd']), Decimal('0.00028'))
        self.assertEqual(stats['committed_usd'], stats['settled_usage_estimate_usd'])
        self.assertEqual(Decimal(stats['unsettled_reserved_usd']), 0)
        self.assertEqual(stats['settled_calls'], 1)
        self.assertFalse(stats['billing_verified'])

    def test_unconfirmed_partial_scripted_and_unsupported_usage_keep_full_hold(self):
        receipt = self.reserve()
        missing = response(); del missing['usage']['output_tokens']
        partial = response(); partial['usage']['input_tokens_details'] = {}
        scripted = response(); scripted['scripted'] = True
        priority = response(); priority['service_tier'] = 'priority'
        wrong_model = response(); wrong_model['model'] = 'another-model'
        for result in ({}, missing, partial, scripted, priority, wrong_model):
            with self.subTest(result=result):
                self.assertEqual(self.settle(receipt, result)['status'], 'held')
                stats = self.b.status()['accounting']
                self.assertEqual(stats['committed_usd'], receipt['usd'])
                self.assertEqual(stats['settled_calls'], 0)

    def test_idempotent_same_receipt_and_conflicting_complete_receipt_rejected(self):
        r = self.reserve()
        first = self.settle(r)
        again = self.settle(r)
        self.assertTrue(again['reused'])
        self.assertEqual(first['settlement_sha256'], again['settlement_sha256'])
        with self.assertRaises(BudgetError):
            self.settle(r, response(outputs=6))
        with self.assertRaises(BudgetError):
            self.settle(r, {})
        self.assertEqual(self.b.status()['accounting']['settled_calls'], 1)

    def test_wrong_request_and_reservation_identity_are_rejected(self):
        r = self.reserve()
        changed = dict(self.body, input='Different request')
        with self.assertRaises(BudgetError):
            self.b.settle(r, changed, response(), source=SOURCE)
        changed_receipt = dict(r, reservation_index=1)
        with self.assertRaises(BudgetError):
            self.settle(changed_receipt)

    def test_frozen_price_cannot_be_replaced_by_later_cheaper_catalog(self):
        r = self.reserve()
        with self.assertRaises(BudgetError):
            self.settle(r, pricing=prices('1', '1'))
        self.settle(r)
        self.assertEqual(self.b.status()['accounting']['settled_calls'], 1)

    def test_original_reservation_sum_can_exceed_cap_after_real_capacity_released(self):
        # Five raw maximum-output holds exceed the1USD cap, but completed
        # invented usage costs only 0.0014USD and must not reset call counts.
        for _ in range(5):
            self.settle(self.reserve())
        data = self.b.status()
        self.assertGreater(Decimal(data['reserved_usd']), Decimal(data['max_usd']))
        self.assertEqual(data['reserved_calls'], 5)
        self.assertEqual(Decimal(data['accounting']['committed_usd']), Decimal('0.0014'))
        with self.assertRaises(BudgetError):
            self.b.configure('1', 100, 600)

    def test_deleted_or_tampered_journal_fails_closed(self):
        r = self.reserve(); self.settle(r)
        good = self.b.settlement_path.read_bytes()
        self.b.settlement_path.unlink()
        with self.assertRaises(BudgetError): self.b.status()
        with self.assertRaises(BudgetError): self.reserve()
        self.b.settlement_path.write_bytes(good)
        data = json.loads(good); data['entries'][0]['charge_usd'] = '0'
        self.b.settlement_path.write_text(json.dumps(data))
        with self.assertRaises(BudgetError): self.b.status()
        with self.assertRaises(BudgetError): self.reserve()

    def test_unknown_record_retains_hold_while_other_call_is_settled(self):
        unknown = self.reserve(); complete = self.reserve(); self.settle(complete)
        stats = self.b.status()['accounting']
        self.assertEqual(stats['held_calls'], 1)
        self.assertEqual(Decimal(stats['committed_usd']), Decimal(unknown['usd']) + Decimal('0.00028'))

    def test_usage_cost_above_original_hold_is_recorded_and_blocks_next_call(self):
        r = self.reserve(); self.settle(r, response(outputs=100000))
        stats = self.b.status()['accounting']
        self.assertTrue(stats['over_cap'])
        self.assertEqual(Decimal(stats['remaining_usd']), 0)
        with self.assertRaises(BudgetError): self.reserve()

    def test_zero_usage_is_supported_only_with_explicit_complete_receipt(self):
        r = self.reserve(); self.settle(r, response(inputs=0, outputs=0))
        self.assertEqual(Decimal(self.b.status()['accounting']['committed_usd']), 0)
        self.assertEqual(self.b.status()['reserved_calls'], 1)

    def test_legacy_receipt_requires_matching_explicit_prices_and_source(self):
        r = self.reserve()
        ledger = json.loads(self.b.path.read_text())
        del ledger['reservations'][0]['request_sha256']; del ledger['reservations'][0]['pricing_row']
        self.b.path.write_text(json.dumps(ledger))
        old = self.b.receipt(0)
        self.assertEqual(self.settle(old)['status'], 'held')
        result = self.b.settle(old, self.body, response(), pricing=self.p,
            source={'kind': 'reviewed_legacy_response', 'provider': 'openai', 'path': 'invented-response.json', 'sha256': 'a' * 64})
        self.assertEqual(result['status'], 'settled')

    def test_orphan_journal_before_first_anchor_keeps_full_hold_and_recovers(self):
        r = self.reserve()
        with patch.object(self.b, '_write', side_effect=OSError('invented interrupted save')):
            with self.assertRaises(OSError): self.settle(r)
        stats = self.b.status()['accounting']
        self.assertEqual(stats['settled_calls'], 0)
        self.assertEqual(stats['committed_usd'], r['usd'])
        self.assertEqual(self.settle(r)['status'], 'settled')

    def test_orphan_journal_after_existing_anchor_retains_old_verified_prefix(self):
        first = self.reserve(); self.settle(first); second = self.reserve()
        with patch.object(self.b, '_write', side_effect=OSError('invented interrupted save')):
            with self.assertRaises(OSError): self.settle(second)
        stats = self.b.status()['accounting']
        self.assertEqual(stats['settled_calls'], 1)
        self.assertEqual(stats['held_calls'], 1)
        self.assertEqual(Decimal(stats['committed_usd']), Decimal(first['usd'])*0 + Decimal(second['usd']) + Decimal('0.00028'))
        self.assertEqual(self.settle(second)['status'], 'settled')

    def test_reply_lost_after_anchor_write_is_idempotent(self):
        r = self.reserve(); original = self.b._write
        def persisted_then_failed(value):
            original(value)
            raise OSError('invented lost acknowledgement')
        with patch.object(self.b, '_write', side_effect=persisted_then_failed):
            with self.assertRaises(OSError): self.settle(r)
        self.assertEqual(self.b.status()['accounting']['settled_calls'], 1)
        self.assertTrue(self.settle(r)['reused'])

    def test_provider_response_identity_cannot_be_used_for_two_reservations(self):
        a = self.reserve(); b = self.reserve()
        self.b.settle(a, self.body, response(), source=SOURCE)
        with self.assertRaises(BudgetError):
            self.b.settle(b, self.body, response(), source=SOURCE)
        self.assertEqual(self.b.status()['accounting']['held_calls'], 1)

    def test_missing_response_identity_keeps_full_hold(self):
        r = self.reserve()
        result = self.b.settle(r, self.body, response(),
            source={'kind': 'live_provider_response', 'provider': 'openai'})
        self.assertEqual(result['status'], 'held')
        self.assertEqual(self.b.status()['accounting']['committed_usd'], r['usd'])

    def test_duplicate_response_hash_cannot_settle_different_calls(self):
        a = self.reserve(); b = self.reserve()
        source = {'kind': 'live_provider_response', 'provider': 'openai',
                  'response_sha256': 'b' * 64}
        self.assertEqual(self.b.settle(a, self.body, response(), source=source)['status'], 'settled')
        with self.assertRaises(BudgetError):
            self.b.settle(b, self.body, response(), source=source)
        self.assertEqual(self.b.status()['accounting']['held_calls'], 1)

    def test_parallel_idempotent_settlements_do_not_double_release(self):
        r = self.reserve(); errors = []
        def worker():
            try: self.settle(r)
            except Exception as e: errors.append(e)
        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.b.status()['accounting']['settled_calls'], 1)

    def test_new_calls_still_obey_existing_call_and_time_limits(self):
        self.b.path.unlink(); self.b.configure('1', 1, 1)
        r = self.reserve(); self.settle(r)
        with self.assertRaises(BudgetError): self.reserve()
        data = json.loads(self.b.path.read_text()); data['max_calls'] = 10; data['started_at'] -= 10
        # Altering original start invalidates reservation identities too.
        self.b.path.write_text(json.dumps(data))
        with self.assertRaises(BudgetError): self.reserve()
