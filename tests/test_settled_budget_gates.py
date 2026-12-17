"""Budget gates use reconciled commitments without resetting other limits."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from v3.real_cohort import digest
from v3.study_execution_jobs import StudyExecutionJobs
from v3.study_readiness import GATES, readiness


class SettledBudgetGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / 'study_readiness'; self.root.mkdir()
        self.study = {'study_id':'a'*32, 'config_sha256':'b'*64,
                      'dataset':{'counts':{'learning_reports':1}}}
        review = {'config_sha256':self.study['config_sha256'],
                  'gates':{key:{'ready':True,'evidence':'Invented explicit review'} for key in GATES}}
        review['record_sha256'] = digest(review)
        (self.root / (self.study['study_id']+'.json')).write_text(json.dumps(review))
        self.budget = {'max_usd':'10', 'reserved_usd':'100', 'reserved_calls':5,
                       'max_calls':10, 'started_at':None, 'max_seconds':60,
                       'accounting':{'committed_usd':'2','remaining_usd':'8'}}

    def gate(self, budget):
        with patch('v3.execution_budget.ExecutionBudget.status', return_value=budget):
            result = readiness(self.study,self.root)
        return next(g for g in result['gates'] if g['id']=='budget')

    def test_settled_usage_replaces_historical_reservation_total_for_capacity(self):
        self.assertTrue(self.gate(self.budget)['ready'])
        for changes in ({'accounting':{'committed_usd':'10'}}, {'reserved_calls':10},
                        {'started_at':time.time()-61}, {'accounting':{'committed_usd':'NaN'}}):
            value = {**self.budget, **changes}
            with self.subTest(changes=changes):self.assertFalse(self.gate(value)['ready'])

    def test_legacy_budget_still_uses_full_unsettled_reservations(self):
        value = deepcopy(self.budget); value.pop('accounting')
        self.assertFalse(self.gate(value)['ready'])
        value['reserved_usd']='2'
        self.assertTrue(self.gate(value)['ready'])

    def test_study_checkpoint_reconciliation_keeps_both_totals(self):
        service = MagicMock()
        state = {'reserved_budget':100,'budget_audit':[]}
        service.runner.status.return_value=state
        jobs=StudyExecutionJobs(lambda:service, threading.Lock(), self.root/'budget.json', lambda _:None)
        with patch('v3.study_execution_jobs.ExecutionBudget.status', return_value=self.budget):
            result=jobs._reconcile_budget(service,'test-plan')
        self.assertEqual(result['reserved_budget'],2.0)
        self.assertEqual(result['budget_audit'][-1]['reconciled_to_provider_reservations'],'100')
        self.assertEqual(result['budget_audit'][-1]['reconciled_to_effective_commitment'],'2')
        service.runner._persist.assert_called_once_with(state)


if __name__=='__main__':unittest.main()
