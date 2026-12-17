from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from v3.execution_budget import ExecutionBudget, BudgetError


class RestoredCapTests(unittest.TestCase):
    def test_lower_restored_cap_preserves_history_and_blocks_new_calls(self):
        with TemporaryDirectory() as tmp:
            budget=ExecutionBudget(Path(tmp).resolve()/'budget.json')
            budget.configure('1',2,60)
            prices={'rates':[{'model_id':'fixture','rates':{'input':'1','output':'1'}}]}
            request={'model':'fixture','max_tokens':10}
            budget.reserve(request,prices);budget.reserve(request,prices)
            with budget._process_lock():
                value=budget._read();value['max_calls']=1;budget._write(value)
            self.assertEqual(budget.status()['reserved_calls'],2)
            with self.assertRaises(BudgetError):budget.reserve(request,prices)
            self.assertEqual(len(budget.status()['reservations']),2)
