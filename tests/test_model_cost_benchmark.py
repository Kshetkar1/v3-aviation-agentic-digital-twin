"""Invented local fixtures only; no providers, credentials or real cases."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from v3.execution_budget import ExecutionBudget
from v3.model_contracts import digest, task_contract
from v3.paired_evaluation import PairedEvaluationStore
from v3.study_service import history_context
from v3.model_cost_benchmark import (ModelCostBenchmarkError, ModelCostBenchmarkRunner,
    validate_manifest)
from v3.providers import ProviderError, completion_request_body


class ModelCostBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / 'runtime'; self.root.mkdir()
        self.budget = ExecutionBudget(self.root / 'budget.json')
        self.budget.configure(10, 20, 1000)
        original = {'models': {'astra': {'provider': 'openai', 'model_id': 'fictional-original'},
            'fable': {'provider': 'anthropic', 'model_id': 'fictional-other'},
            'jev': {'provider': 'jev', 'model_id': 'jev-1.14.0'}}, 'setting': 'unchanged'}
        candidate = deepcopy(original); candidate['models']['astra']['model_id'] = 'fictional-candidate'
        narrative = 'Invented observation only.'
        task = task_contract({'task_type': 'diagnosis', 'question': 'What explains the observation?',
            'observation_cutoff': 'Invented supplied clues only.', 'forecast_event': None, 'forecast_horizon': None})
        version = {'status': 'completed', 'processed_report_ids': ['invented-' + str(i) for i in range(100)],
            'role_states': {'general': {'after': {'notes': [{'text': 'An invented observation lesson.',
                'quote': 'Invented observation.', 'report_id': 'invented-0'}]}, 'limitations': ['Invented caveat.']}}}
        version['version_id'] = digest(version)
        history, selection = history_context(version, narrative)
        self.store = PairedEvaluationStore(self.root / 'original_pairs')
        contract = {'study_id': 'invented-study', 'case_id': 'invented-only', 'task_type': 'diagnosis',
            'target_id': 'invented-target', 'horizon': None, 'observations_sha256': digest(narrative),
            'shared_settings_sha256': 'b' * 64, 'source_policy_sha256': 'c' * 64,
            'shared_model_sha256': digest(original['models']), 'history_knowledge_sha256': version['version_id'],
            'baseline_table_sha256': None, 'history_table_sha256': None}
        self.pair = self.store.create(contract)
        for arm in ('without_history', 'with_history'):
            raw = {'status': 'completed', 'condition': arm, 'narrative': narrative,
                   'task': deepcopy(task), 'shared_refs': [], 'historical_reports': []}
            if arm == 'with_history':
                raw.update(historical_learning=deepcopy(history), historical_context_selection=deepcopy(selection))
            pred = {'status': 'completed', 'leading': None, 'candidates': [], 'probabilities': {},
                    'probability_kind': 'none', 'text': 'Invented possible cause.', 'raw_output': raw,
                    'provenance': {'contract_sha256': self.pair['contract_sha256'],
                        **{k: contract[k] for k in ('observations_sha256', 'shared_settings_sha256',
                            'source_policy_sha256', 'shared_model_sha256')},
                        'knowledge_sha256': version['version_id'] if arm == 'with_history' else None,
                        'table_sha256': None, 'fresh_context_id': 'invented-fresh-' + arm}}
            self.store.save_prediction(self.pair['pair_id'], arm, pred)
        self.store.lock(self.pair['pair_id'])
        deps = {}
        import hashlib
        for name in ('engine', 'source_policy', 'screening', 'frozen_history',
                     'control_pair', 'control_lock', 'control_without_history', 'control_with_history',
                     'pricing', 'evaluation_protocol'):
            if name.startswith('control_'):
                filenames = {'control_pair': 'pair.json', 'control_lock': 'lock.json',
                    'control_without_history': 'without_history.json', 'control_with_history': 'with_history.json'}
                dep_path = self.store.root / self.pair['pair_id'] / filenames[name]
            else:
                dep_path = self.root / (name + '.json')
                dep_path.write_text(json.dumps(version if name == 'frozen_history' else {'invented': name}))
            deps[name] = {'path': str(dep_path), 'sha256': hashlib.sha256(dep_path.read_bytes()).hexdigest(),
                          'bytes': dep_path.stat().st_size}
        self.manifest = {'schema_version': 1, 'kind': 'saved_control_model_development_screen',
            'case_id': 'invented-only', 'exposed_development_case': True,
            'history_report_count': 100, 'dependencies': deps,
            'original_configuration': original, 'candidate_configuration': candidate,
            'evaluator_configuration': deepcopy(original),
            'inputs': {'narrative': narrative, 'task': task,
                       'shared_references': [], 'historical_knowledge': history},
            'budget_path': str(self.budget.path), 'max_calls_per_arm': 3}
        self.path = self.root / 'manifest.json'; self.save()
        self.runner = ModelCostBenchmarkRunner(self.root / 'candidate', budget_path=self.budget.path)
        self.received = []

    def save(self):
        self.manifest.pop('sha256', None)
        self.manifest['sha256'] = digest(self.manifest)
        self.path.write_text(json.dumps(self.manifest))

    def execute(self, inputs, arm, config, factory):
        self.received.append((deepcopy(inputs), arm, deepcopy(config)))
        parent = self
        class Provider:
            configuration = deepcopy(config)
            budget = parent.budget
            def complete(self, actor, stage, task):
                return {'request': completion_request_body(self.configuration, actor, task),
                        'data': {'invented': True},
                        'response': {'model': self.configuration['models'][actor]['model_id'],
                                     'scripted': True, 'usage': {'input_tokens': 1, 'output_tokens': 1}}}
        provider = factory(Provider())
        provider.complete('astra', 'specialist', {'invented': 'task'})
        return {'status': 'completed', 'condition': arm, 'invented': True}

    def test_valid_and_baseline_receives_no_history(self):
        validated, _ = validate_manifest(self.path)
        self.assertEqual(validated, self.manifest)
        result = self.runner.run_arm(self.path, 'without_history', self.execute)
        self.assertEqual(result['status'], 'transport_checks_passed')
        self.assertFalse(result['production_admission'])
        self.assertNotIn('historical_knowledge', self.received[0][0])
        saved = json.loads((self.runner.root / 'without_history/result.json').read_text())
        accepted = json.loads((self.runner.root / 'without_history/acceptance.json').read_text())
        self.assertEqual(accepted['result_sha256'], saved['sha256'])
        self.runner.run_arm(self.path, 'with_history', self.execute)
        self.assertEqual(self.received[1][0]['historical_knowledge'], self.manifest['inputs']['historical_knowledge'])
        self.assertEqual(self.budget.status()['reserved_calls'], 0)

    def test_changed_source_rejected_before_adapter(self):
        Path(self.manifest['dependencies']['source_policy']['path']).write_text('changed')
        with self.assertRaises(ModelCostBenchmarkError):
            self.runner.run_arm(self.path, 'with_history', self.execute)
        self.assertFalse(self.received)

    def test_only_prediction_model_may_change(self):
        self.manifest['candidate_configuration']['setting'] = 'changed'; self.save()
        with self.assertRaises(ModelCostBenchmarkError): validate_manifest(self.path)

    def test_evaluator_and_other_actor_must_remain_original(self):
        self.manifest['evaluator_configuration']['models']['astra']['model_id'] = 'fictional-cheaper'; self.save()
        with self.assertRaises(ModelCostBenchmarkError): validate_manifest(self.path)
        self.manifest['evaluator_configuration'] = deepcopy(self.manifest['original_configuration'])
        self.manifest['candidate_configuration']['models']['fable']['model_id'] = 'changed'; self.save()
        with self.assertRaises(ModelCostBenchmarkError): validate_manifest(self.path)

    def test_rehashed_unrelated_inputs_do_not_match_original_controls(self):
        original = deepcopy(self.manifest)
        for field, value in [('narrative', 'A changed invented narrative.'),
                             ('task', {**original['inputs']['task'], 'question': 'Changed question?'}),
                             ('shared_references', [{'id': 'extra', 'text': 'Unapproved extra source'}])]:
            with self.subTest(field=field):
                self.manifest = deepcopy(original)
                self.manifest['inputs'][field] = value; self.save()
                with self.assertRaises(ModelCostBenchmarkError): validate_manifest(self.path)

    def test_rehashed_arbitrary_history_is_rejected(self):
        self.manifest['inputs']['historical_knowledge']['historical_notes'][0]['text'] = 'Invented replacement note.'
        self.save()
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'Historical input differs'):
            validate_manifest(self.path)

    def test_missing_original_lock_blocks_preparation(self):
        Path(self.manifest['dependencies']['control_lock']['path']).unlink()
        with self.assertRaises(ModelCostBenchmarkError): validate_manifest(self.path)

    def test_resealed_failed_original_control_is_not_accepted(self):
        import hashlib
        path = Path(self.manifest['dependencies']['control_without_history']['path'])
        record = json.loads(path.read_text()); record['prediction']['status'] = 'failed'
        record['prediction_sha256'] = digest({k: v for k, v in record.items() if k != 'prediction_sha256'})
        path.write_text(json.dumps(record))
        lock_path = Path(self.manifest['dependencies']['control_lock']['path'])
        lock = json.loads(lock_path.read_text())
        lock['prediction_hashes']['without_history'] = record['prediction_sha256']
        lock['includes_failures'] = True
        lock['lock_sha256'] = digest({k: v for k, v in lock.items() if k != 'lock_sha256'})
        lock_path.write_text(json.dumps(lock))
        for name in ('control_without_history', 'control_lock'):
            source = Path(self.manifest['dependencies'][name]['path'])
            self.manifest['dependencies'][name].update(
                sha256=hashlib.sha256(source.read_bytes()).hexdigest(), bytes=source.stat().st_size)
        self.save()
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'completed controls'):
            validate_manifest(self.path)

    def test_scope_and_history_count_are_explicit(self):
        self.manifest['exposed_development_case'] = False; self.save()
        with self.assertRaises(ModelCostBenchmarkError): validate_manifest(self.path)
        self.manifest['exposed_development_case'] = True
        self.manifest['history_report_count'] = 99; self.save()
        with self.assertRaises(ModelCostBenchmarkError): validate_manifest(self.path)

    def test_budget_block_happens_before_provider_factory(self):
        # Exhaust a real temporary call allotment without dropping its reservation.
        self.budget.reserve({'model': 'fictional-original', 'max_output_tokens': 1},
            pricing={'rates': [{'model_id': 'fictional-original', 'rates': {'input': '1', 'output': '1'}}]})
        data = self.budget._read(); data['max_calls'] = data['reserved_calls']
        self.budget._write(data)
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'shared budget blocks'):
            self.runner.run_arm(self.path, 'with_history', self.execute)
        self.assertFalse(self.received)
        self.assertFalse((self.runner.root / 'with_history/attempt.json').exists())

    def test_dollar_cap_below_settled_usage_blocks_before_adapter(self):
        price = {'version': 1, 'rates': [{'provider': 'openai', 'model_id': 'fictional-original',
            'currency': 'USD', 'billing_tier': 'standard', 'source_kind': 'user_provided',
            'source': 'Invented test fixture', 'checked_at': '2026-01-01',
            'rates': {'input': '1', 'output': '1', 'cached_input': '0'}}]}
        body = {'model': 'fictional-original', 'input': 'Invented', 'max_output_tokens': 1}
        receipt = self.budget.reserve(body, price)
        response = {'model': 'fictional-original', 'scripted': False, 'service_tier': 'default',
                    'usage': {'input_tokens': 20, 'output_tokens': 1,
                              'input_tokens_details': {'cached_tokens': 0}}}
        self.budget.settle(receipt, body, response, source={'kind': 'live_provider_response',
            'provider': 'openai', 'response_id': 'invented-fixture-only'})
        data = self.budget._read(); data['max_usd'] = '0.000001'; self.budget._write(data)
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'shared budget blocks'):
            self.runner.run_arm(self.path, 'with_history', self.execute)
        self.assertFalse(self.received)
        self.assertFalse((self.runner.root / 'with_history/attempt.json').exists())

    def test_manifest_cannot_choose_a_new_budget(self):
        self.manifest['budget_path'] = str(self.root / 'other-budget.json'); self.save()
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'substitute another'):
            self.runner.run_arm(self.path, 'with_history', self.execute)
        self.assertFalse(self.received)

    def test_relabel_or_manifest_change_cannot_repeat_attempt(self):
        self.runner.run_arm(self.path, 'with_history', self.execute)
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'already has an attempt'):
            self.runner.run_arm(self.path, 'with_history', self.execute)
        self.manifest['case_id'] = 'invented-relabeled'; self.save()
        with self.assertRaises(ModelCostBenchmarkError):
            self.runner.run_arm(self.path, 'without_history', self.execute)
        self.assertEqual(len(self.received), 1)

    def test_failure_persists_and_cannot_retry(self):
        def fail(*args): raise RuntimeError('Do not serialize a potentially sensitive error message.')
        with self.assertRaises(RuntimeError): self.runner.run_arm(self.path, 'with_history', fail)
        failure = json.loads((self.runner.root / 'with_history/failure.json').read_text())
        self.assertEqual(failure['error_type'], 'RuntimeError')
        self.assertNotIn('sensitive', json.dumps(failure))
        with self.assertRaises(ModelCostBenchmarkError):
            self.runner.run_arm(self.path, 'with_history', self.execute)

    def test_partial_engine_failure_is_preserved(self):
        class PartialError(RuntimeError):
            partial = {'status': 'failed', 'events': [{'invented_saved_answer': True}]}
        def fail(*args): raise PartialError('Never serialize this message')
        with self.assertRaises(PartialError):
            self.runner.run_arm(self.path, 'with_history', fail)
        record = json.loads((self.runner.root / 'with_history/partial-result.json').read_text())
        self.assertEqual(record['raw_result'], PartialError.partial)
        failure = json.loads((self.runner.root / 'with_history/failure.json').read_text())
        self.assertEqual(failure['partial_result_status'], 'saved')

    def test_wrong_served_model_is_saved_then_rejected(self):
        def execute(inputs, arm, config, factory):
            parent = self
            class Provider:
                configuration = deepcopy(config)
                budget = parent.budget
                def complete(self, actor, stage, task):
                    return {'request': completion_request_body(self.configuration, actor, task),
                            'data': {}, 'response': {'model': 'wrong-model', 'scripted': True}}
            factory(Provider()).complete('astra', 'specialist', {})
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'Returned model'):
            self.runner.run_arm(self.path, 'with_history', execute)
        packet = json.loads((self.runner.root / 'with_history/calls/0001.json').read_text())
        self.assertEqual(packet['packet']['response']['model'], 'wrong-model')
        self.assertTrue((self.runner.root / 'with_history/failure.json').exists())

    def test_research_plan_provider_failure_preserves_bound_safe_evidence(self):
        def execute(inputs, arm, config, factory):
            parent = self
            class Provider:
                configuration = deepcopy(config)
                budget = parent.budget
                def complete(self, actor, stage, task):
                    body = completion_request_body(self.configuration, actor, task)
                    raise ProviderError('PRIVATE EXCEPTION TEXT', body, {
                        'model': config['models'][actor]['model_id'], 'text': 'Invented incomplete output.',
                        'usage': {'input_tokens': 10, 'output_tokens': 4, 'input_tokens_details': {'cached_tokens': 0}},
                        'scripted': False, 'unknown_private_field': 'NEVER SAVE',
                        'budget_receipt': {'reservation': {'reservation_id': 'a' * 64, 'reservation_index': 1,
                            'usd': '0.05', 'secret': 'NEVER SAVE'},
                            'reconciliation': {'status': 'settled', 'settlement_sha256': 'b' * 64,
                            'charged_estimate_usd': '0.01', 'reason': 'NEVER SAVE'}}})
            factory(Provider()).complete('astra', 'research_plan', {'invented': 'source plan'})
        with self.assertRaises(ProviderError):
            self.runner.run_arm(self.path, 'with_history', execute)
        record = json.loads((self.runner.root / 'with_history/calls/0001.json').read_text())
        self.assertEqual(record['packet']['response']['text'], 'Invented incomplete output.')
        self.assertEqual(record['packet']['response']['usage']['input_tokens'], 10)
        self.assertEqual(record['packet']['response']['budget_receipt']['reconciliation']['status'], 'settled')
        self.assertNotIn('PRIVATE EXCEPTION TEXT', json.dumps(record))
        self.assertNotIn('NEVER SAVE', json.dumps(record))
        self.assertFalse((self.runner.root / 'with_history/acceptance.json').exists())

    def test_unbound_or_arbitrary_failure_cannot_supply_a_response(self):
        for mismatch in (True, False):
            with self.subTest(mismatch=mismatch):
                runner = ModelCostBenchmarkRunner(self.root / ('bad-' + str(mismatch)), budget_path=self.budget.path)
                def execute(inputs, arm, config, factory):
                    parent = self
                    class Provider:
                        configuration = deepcopy(config)
                        budget = parent.budget
                        def complete(self, actor, stage, task):
                            body = completion_request_body(self.configuration, actor, task)
                            if mismatch:
                                body['model'] = 'another-request'
                                raise ProviderError('HIDDEN', body, {'text': 'UNBOUND'})
                            error = RuntimeError('HIDDEN')
                            error.request, error.response = body, {'text': 'UNBOUND'}
                            raise error
                    factory(Provider()).complete('astra', 'research_plan', {})
                with self.assertRaises((ProviderError, RuntimeError)):
                    runner.run_arm(self.path, 'with_history', execute)
                record = json.loads((runner.root / 'with_history/calls/0001.json').read_text())
                self.assertNotIn('packet', record)
                self.assertNotIn('UNBOUND', json.dumps(record))

    def test_changed_configuration_rejected_before_delegate(self):
        def execute(inputs, arm, config, factory):
            parent = self
            class Provider:
                configuration = deepcopy(config)
                budget = parent.budget
                def complete(self, *args): parent.fail('delegate must not run')
            raw = Provider(); wrapped = factory(raw)
            raw.configuration['models']['astra']['model_id'] = 'changed'
            wrapped.complete('astra', 'specialist', {})
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'configuration changed'):
            self.runner.run_arm(self.path, 'with_history', execute)

    def test_changed_manifest_after_response_preserves_packet(self):
        def execute(inputs, arm, config, factory):
            parent = self
            class Provider:
                configuration = deepcopy(config)
                budget = parent.budget
                def complete(self, actor, stage, task):
                    body = completion_request_body(self.configuration, actor, task)
                    parent.manifest['case_id'] = 'changed-after-call'; parent.save()
                    return {'request': body, 'data': {},
                            'response': {'model': self.configuration['models'][actor]['model_id']}}
            factory(Provider()).complete('astra', 'specialist', {})
        with self.assertRaises(ModelCostBenchmarkError):
            self.runner.run_arm(self.path, 'with_history', execute)
        self.assertTrue((self.runner.root / 'with_history/calls/0001.json').exists())
        self.assertTrue((self.runner.root / 'with_history/failure.json').exists())

    def test_wrong_condition_result_is_saved_before_failure(self):
        def execute(*args):
            self.execute(*args)
            return {'status': 'completed', 'condition': 'wrong'}
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'did not complete'):
            self.runner.run_arm(self.path, 'with_history', execute)
        self.assertTrue((self.runner.root / 'with_history/result.json').exists())

    def test_symlink_dependency_and_unknown_fields_rejected(self):
        source = Path(self.manifest['dependencies']['engine']['path'])
        link = self.root / 'linked'; link.symlink_to(source)
        self.manifest['dependencies']['engine']['path'] = str(link); self.save()
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'symbolic links'):
            validate_manifest(self.path)
        self.manifest['dependencies']['engine']['path'] = str(source)
        self.manifest['unexpected'] = True; self.save()
        with self.assertRaises(ModelCostBenchmarkError): validate_manifest(self.path)


if __name__ == '__main__': unittest.main()
