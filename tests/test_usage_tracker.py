import json
from pathlib import Path
import tempfile
import unittest

from v3.execution_budget import ExecutionBudget
from v3.search_budget import SearchCreditBudget
from v3.search_dollar_guard import SearchDollarGuard
from v3.usage_tracker import usage_report, load_usage_runs
from test_budget_settlement import prices, response, SOURCE


class UsageTrackerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.budget = ExecutionBudget(self.root / 'budget.json')
        self.budget.configure('5', 100, 600)
        self.body = {'model': 'fixture-model', 'max_output_tokens': 1000}
        self.receipt = self.budget.reserve(self.body, prices())
        self.budget.settle(self.receipt, self.body, response(), source=SOURCE)
        self.run = {'id': 'run-1', 'events': [{'actor': 'astra', 'stage': 'synthesis',
             'output': {'provider': {'budget_receipt': {'reservation': self.receipt},
                                     'text': 'SECRET ANSWER', 'api_key': 'SECRET KEY'}}}]}
    def test_verified_tokens_and_price(self):
        report = usage_report(self.budget, runs=[self.run])
        self.assertEqual(report['totals']['total_tokens'], 15)
        self.assertEqual(report['totals']['tokens']['uncached_input'], 10)
        self.assertEqual(report['totals']['estimated_cost_usd'], '0.00028')
        self.assertEqual(report['calls'][0]['input_tokens'], 10)
        self.assertEqual(report['calls'][0]['call_count'], 1)
        self.assertEqual(report['groups'][0]['key'], 'fixture-model')
    def test_duplicate_exports_and_reused_response_count_once(self):
        second = dict(self.run, id='run-2')
        report = usage_report(self.budget, runs=[self.run, self.run, second],
                              filters={'run_id': ['run-1', 'run-2']}, group_by='run_id')
        self.assertEqual(report['totals']['call_count'], 1)
        self.assertEqual(report['groups'][0]['key'], 'multiple_runs')
        self.assertEqual(report['calls'][0]['run_ids'], ['run-1', 'run-2'])
    def test_unsettled_tokens_are_unknown_and_holds_separate(self):
        self.budget.reserve(dict(self.body, input='other'), prices())
        report = usage_report(self.budget)
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['totals']['unknown_token_calls'], 1)
        self.assertEqual(report['totals']['total_tokens'], 15)
        self.assertGreater(float(report['totals']['unresolved_hold_usd']), 0)
    def test_untrusted_attribution_cannot_match_by_id_alone(self):
        forged = dict(self.receipt, usd='0')
        run = {'id': 'forged', 'events': [{'actor': 'astra', 'stage': 'synthesis',
                'response': {'budget_receipt': {'reservation': forged}}}]}
        report = usage_report(self.budget, runs=[run])
        self.assertEqual(report['calls'][0]['run_ids'], [])
        self.assertEqual(report['calls'][0]['stage'], 'unavailable')
    def test_filter_only_matches_selected_run(self):
        report = usage_report(self.budget, runs=[self.run], filters={'run_id': ['missing']})
        self.assertEqual(report['totals']['call_count'], 0)
        self.assertEqual(report['overall_totals']['call_count'], 1)
    def test_output_excludes_prompt_answers_keys_paths(self):
        output = json.dumps(usage_report(self.budget, runs=[self.run]))
        for text in ('SECRET', str(self.root), 'budget_receipt', 'request_sha256', 'input_tokens_details'):
            self.assertNotIn(text, output)
    def test_disjoint_cache_buckets_do_not_double_count(self):
        result = response(inputs=100, outputs=5)
        result['usage']['input_tokens_details'] = {'cached_tokens': 20, 'cache_write_tokens': 30,
              'cache_write_tokens_details': {'ttl_30m_tokens': 10, 'ttl_12h_tokens': 20}}
        catalog = prices()
        catalog['rates'][0]['rates'].update(cache_write_30m='10', cache_write_12h='20')
        receipt = self.budget.reserve(dict(self.body, input='caching'), catalog)
        self.budget.settle(receipt, dict(self.body, input='caching'), result,
                           source=dict(SOURCE, response_id='second'))
        report = usage_report(self.budget)
        self.assertEqual(report['totals']['total_tokens'], 120)
        self.assertEqual(report['totals']['tokens']['cached_input'], 20)
        self.assertEqual(report['totals']['tokens']['uncached_input'], 60)
    def test_search_credits_are_separate_from_tokens(self):
        credit = SearchCreditBudget(self.root / 'credit.sqlite', dollar_guard=SearchDollarGuard(self.budget))
        credit.configure(max_credits=1, usd_per_credit='.01', authorization_id='fixture', enabled=True)
        request = dict(query='engineering', search_depth='basic', auto_parameters=False,
                       topic='general', include_usage=True, max_results=1)
        reservation = credit.reserve(request)
        credit.settle(reservation, request, dict(provider='tavily', operation='search',
            request_sha256=reservation['request_sha256'], response_id='search1', credits=1))
        report = usage_report(self.budget)
        self.assertEqual(report['totals']['search_credits'], 1)
        self.assertEqual(report['totals']['total_tokens'], 15)
        self.assertEqual(report['totals']['call_count'], 2)
        self.assertEqual(report['totals']['unknown_token_calls'], 0)
    def test_read_only(self):
        before = {p: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        usage_report(self.budget, runs=[self.run])
        after = {p: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        self.assertEqual(before, after)
    def test_fixed_layout_loader_adds_learning_and_case_metadata(self):
        runs = self.root / 'runs'; runs.mkdir()
        (runs / 'one.json').write_text(json.dumps(self.run))
        stages = self.root / 'cases' / 'case1' / 'stages'; stages.mkdir(parents=True)
        (stages / 'stage1.json').write_text(json.dumps({'run': self.run, 'submitted_evidence': 'DO NOT COPY'}))
        attempt = self.root / 'study_learning' / 'plan1' / 'attempts' / 'attempt1'; attempt.mkdir(parents=True)
        packet = {'response': {'budget_receipt': {'reservation': self.receipt}, 'text': 'DO NOT COPY'}}
        (attempt / 'call-response.json').write_text(json.dumps(packet))
        (attempt / 'call-request.json').write_text(json.dumps({'stage': 'historical_learning', 'actor': 'astra',
            'task': {'instructions': 'DO NOT COPY', 'context': {'role': {'id': 'aerodynamics'}}}}))
        (self.root / 'answers.json').write_text(json.dumps(self.run))
        loaded = load_usage_runs(self.root)
        self.assertEqual(loaded['scan']['envelopes_loaded'], 3)
        self.assertNotIn('DO NOT COPY', json.dumps(loaded))
        report = usage_report(self.budget, runs=loaded['runs'], filters={'run_id': ['learning:attempt1']})
        self.assertEqual(report['totals']['call_count'], 1)
        self.assertEqual(report['calls'][0]['run_ids'], ['learning:attempt1', 'run-1'])
    def test_loader_bounds_and_roster_roles(self):
        directory = self.root / 'runs'; directory.mkdir()
        run = json.loads(json.dumps(self.run)); run['events'][0]['actor'] = 'structures'
        (directory / 'one.json').write_text(json.dumps(run))
        (directory / 'two.json').write_text(json.dumps(run))
        loaded = load_usage_runs(self.root, max_files=1)
        self.assertTrue(loaded['scan']['limited'])
        report = usage_report(self.budget, runs=loaded['runs'])
        self.assertEqual(report['calls'][0]['role'], 'structures')
    def test_safe_run_picker_labels(self):
        run = dict(self.run, created_at='2026-11-29T14:30:00-06:00', condition='with_history',
                   label='SECRET NARRATIVE TITLE')
        report = usage_report(self.budget, runs=[run])
        self.assertEqual(report['run_labels']['run-1'], 'Run 2026-11-29 20:30 UTC · with history')
        self.assertNotIn('SECRET', json.dumps(report))
        run['created_at'] = 'not a date'
        self.assertEqual(usage_report(self.budget, runs=[run])['run_labels']['run-1'], 'Saved run run-1 · with history')
    def test_learning_labels_do_not_invent_report_number(self):
        run = dict(self.run, id='learning:abc123def456789')
        self.assertEqual(usage_report(self.budget, runs=[run])['run_labels'][run['id']],
                         'Learning attempt abc123def456')
    def test_invalid_group_and_filter(self):
        with self.assertRaises(ValueError): usage_report(self.budget, group_by='prompt')
        with self.assertRaises(ValueError): usage_report(self.budget, filters={'run_id': 'one'})

if __name__ == '__main__': unittest.main()
