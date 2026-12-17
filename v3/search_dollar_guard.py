"""Flat search charges sharing the real ExecutionBudget lock, cap and history."""
from copy import deepcopy
from .execution_budget import ExecutionBudget


class SearchDollarGuard:
    def __init__(self, execution_budget, *, acknowledged_holds=None):
        if not isinstance(execution_budget, ExecutionBudget):
            raise TypeError('An actual ExecutionBudget is required')
        self.budget = execution_budget
        self.acknowledged_holds = deepcopy(acknowledged_holds)

    def reserve(self, binding):
        return self.budget.reserve_flat_tool(binding, acknowledged_holds=self.acknowledged_holds)

    def settle(self, binding):
        return self.budget.settle_flat_tool(binding)

    def hold(self, binding):
        return self.budget.hold_flat_tool(binding)
