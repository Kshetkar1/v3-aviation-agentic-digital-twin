"""Offline receipt-bound sidecars; invented records, no provider calls."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from v3.execution_budget import ExecutionBudget
from v3.model_contracts import digest
from v3.usage_tracker import load_usage_runs, usage_report
from test_budget_settlement import prices, response, SOURCE


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.budget = ExecutionBudget(self.root / 'execution_budget.json')
        self.budget.configure('5', 10, 600)
        body = {'model': 'fixture-model', 'max_output_tokens': 100}
        self.receipt = self.budget.reserve(body, prices())
        self.budget.settle(self.receipt, body, response(), source=SOURCE)
        self.run_id = '11111111-1111-1111-1111-111111111111'
        self.pair_id = 'a' * 32
        plan = {'frozen': {'shared_settings_sha256': 'b' * 64}}
        plan_record = {'schema_version': 1, 'plan': plan}
        self.plan_id = digest(plan_record)
        self.write('study_execution/runner/study_plans/' + self.plan_id + '.json',
                   dict(plan_record, sha256=self.plan_id))
        pair = {'pair_id': self.pair_id, 'contract': {'shared_settings_sha256': 'b' * 64}}
        self.write('study_execution/runner/pairs/' + self.pair_id + '/pair.json',
                   dict(pair, record_sha256=digest(pair)))
        prediction = {'pair_id': self.pair_id, 'condition': 'without_history',
                      'prediction': {'status': 'failed', 'raw_output': {'text': 'PRIVATE ANSWER'}}}
        self.prediction_sha = digest(prediction)
        self.write('study_execution/runner/pairs/' + self.pair_id + '/without_history.json',
                   dict(prediction, prediction_sha256=self.prediction_sha))
        self.write('runs/' + self.run_id + '.json', {'run_id': self.run_id, 'events': [],
            'pilot_export': {'plan_id': self.plan_id, 'pair_id': self.pair_id,
                             'condition': 'without_history', 'prediction_sha256': self.prediction_sha}})
        self.relative = 'full_study_prep/sol-budget-pilot-v1/live/planner/' + 'c' * 64 + '.json'
        source = self.write(self.relative, {'request': body,
            'response': {'budget_receipt': {'reservation': self.receipt}, 'text': 'PRIVATE RESPONSE'}})
        self.record = {'schema_version': 1, 'kind': 'planner_usage_attribution',
            'run_id': self.run_id, 'plan_id': self.plan_id, 'pair_id': self.pair_id,
            'condition': 'without_history', 'prediction_sha256': self.prediction_sha,
            'source_relative_path': self.relative, 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
            'reservation': self.receipt}
        self.sidecar = 'usage_tracker/attributions/planner.json'

    def write(self, name, value):
        path = self.root / name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value)); return path

    def save(self, record=None, name=None):
        value = deepcopy(self.record if record is None else record)
        return self.write(name or self.sidecar, dict(value, sha256=digest(value)))

    def test_sidecar_adds_only_attribution_and_duplicates_do_not_add_cost(self):
        before = usage_report(self.budget)
        self.save(); self.save(name='usage_tracker/attributions/duplicate.json')
        loaded = load_usage_runs(self.root)
        report = usage_report(self.budget, runs=loaded['runs'], filters={'run_id': [self.run_id]})
        self.assertEqual(report['totals']['call_count'], 1)
        self.assertEqual(report['overall_totals'], before['overall_totals'])
        self.assertEqual(report['calls'][0]['stage'], 'source_research_plan')
        self.assertEqual(report['totals']['estimated_cost_usd'], '0.00028')
        self.assertNotIn('PRIVATE', json.dumps(loaded))
        self.assertNotIn(self.relative, json.dumps(report))

    def test_tampered_receipt_source_or_target_fails_closed(self):
        for field, value in [('source_sha256', 'd' * 64), ('run_id', '22222222-2222-2222-2222-222222222222'),
                             ('reservation', dict(self.receipt, usd='0')),
                             ('source_relative_path', '../outside.json')]:
            record = deepcopy(self.record); record[field] = value; self.save(record)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'attribution evidence'):
                load_usage_runs(self.root)

    def test_source_change_and_symlink_fail_closed_without_touching_budget(self):
        self.save(); original = self.budget.path.read_bytes()
        source = self.root / self.relative; saved = source.read_bytes()
        source.write_bytes(saved + b' ')
        with self.assertRaises(ValueError): load_usage_runs(self.root)
        source.unlink(); target = self.root / 'other.json'; target.write_bytes(saved); source.symlink_to(target)
        with self.assertRaises(ValueError): load_usage_runs(self.root)
        self.assertEqual(self.budget.path.read_bytes(), original)


if __name__ == '__main__': unittest.main()
