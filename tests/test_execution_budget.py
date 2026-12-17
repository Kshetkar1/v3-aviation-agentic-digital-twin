import tempfile,unittest
from pathlib import Path
from v3.execution_budget import ExecutionBudget,BudgetError
class BudgetTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.b=ExecutionBudget(Path(self.tmp.name).resolve()/'budget.json')
  self.prices={'rates':[{'model_id':'fixture','rates':{'input':'10','output':'20'}}]}
 def test_no_implicit_budget_or_missing_prices(self):
  with self.assertRaises(BudgetError):self.b.reserve({'model':'fixture'},self.prices)
  self.b.configure('1',2,30)
  with self.assertRaises(BudgetError):self.b.reserve({'model':'other'},self.prices)
 def test_reservations_persist_and_stop_before_call_limit(self):
  self.b.configure('1',1,30);self.b.reserve({'model':'fixture','max_tokens':10},self.prices)
  with self.assertRaises(BudgetError):self.b.reserve({'model':'fixture'},self.prices)
  self.assertEqual(ExecutionBudget(self.b.path).status()['reserved_calls'],1)
 def test_cannot_reset_spent_allowance(self):
  self.b.configure('1',2,30);self.b.reserve({'model':'fixture'},self.prices)
  with self.assertRaises(BudgetError):self.b.configure('1',2,30)
 def test_currency_cap_blocks_before_reserving(self):
  self.b.configure('0.00001',2,30)
  with self.assertRaises(BudgetError):self.b.reserve({'model':'fixture'},self.prices)
  self.assertEqual(self.b.status()['reserved_calls'],0)
