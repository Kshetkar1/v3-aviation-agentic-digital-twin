"""A pilot's remaining money cannot authorize a full study by itself."""
import json
from pathlib import Path
import tempfile
import unittest
import time

from v3.real_cohort import digest
from v3.study_readiness import GATES, readiness


class StudyBudgetScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.reviews = self.root / 'study_readiness'
        self.reviews.mkdir()
        self.study = {'study_id': 'a' * 32, 'config_sha256': 'b' * 64,
                      'dataset': {'counts': {'learning_reports': 1}}}
        self.budget('120', '117')

    def budget(self, maximum, reserved):
        (self.root / 'execution_budget.json').write_text(json.dumps(
            {'max_usd': maximum, 'reserved_usd': reserved,'max_calls':10,'max_seconds':600,
             'reserved_calls':1,'reservations':[{'usd':reserved}], 'started_at':None,
             'meaning':'Invented fixture allowance'}))

    def review(self, approved):
        gates = {k: {'ready': False, 'evidence': ''} for k in GATES}
        gates['budget'] = {'ready': approved, 'evidence': 'Explicit full-study budget review' if approved else ''}
        record = {'study_id': self.study['study_id'], 'config_sha256': self.study['config_sha256'],
                  'gates': gates}
        record['record_sha256'] = digest(record)
        (self.reviews / (self.study['study_id'] + '.json')).write_text(json.dumps(record))

    def gate(self):
        return next(g for g in readiness(self.study, self.reviews)['gates'] if g['id'] == 'budget')

    def test_remaining_pilot_allowance_does_not_approve_full_study(self):
        self.assertFalse(self.gate()['ready'])
        self.review(False)
        self.assertFalse(self.gate()['ready'])

    def test_explicit_study_review_also_requires_remaining_capacity(self):
        self.review(True)
        self.assertTrue(self.gate()['ready'])
        self.budget('120', '120')
        self.assertFalse(self.gate()['ready'])
        (self.root / 'execution_budget.json').unlink()
        self.assertFalse(self.gate()['ready'])

    def test_altered_review_cannot_authorize_spending(self):
        self.review(True)
        p = self.reviews / (self.study['study_id'] + '.json')
        record = json.loads(p.read_text())
        record['gates']['budget']['evidence'] = 'Altered after approval'
        p.write_text(json.dumps(record))
        self.assertFalse(self.gate()['ready'])

    def test_invalid_budget_is_not_ready(self):
        self.review(True)
        for maximum, reserved in [('broken', '1'), ('120', '-1'), ('NaN', '1')]:
            with self.subTest(maximum=maximum, reserved=reserved):
                self.budget(maximum, reserved)
                self.assertFalse(self.gate()['ready'])

    def test_exhausted_call_or_time_limit_and_corrupt_ledger_are_not_ready(self):
        self.review(True)
        path = self.root / 'execution_budget.json'
        for change in ({'max_calls':1}, {'started_at':time.time()-1000}, {'reserved_usd':'0'}):
            with self.subTest(change=change):
                self.budget('120','117')
                data=json.loads(path.read_text());data.update(change);path.write_text(json.dumps(data))
                self.assertFalse(self.gate()['ready'])
