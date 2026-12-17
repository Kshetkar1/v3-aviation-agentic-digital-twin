"""Invented fixtures only: no credentials, live sources, or model calls."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_model_cost_benchmark as fixtures
from v3.execution_budget import ExecutionBudget
from v3.model_contracts import digest
from v3.model_cost_benchmark import ModelCostBenchmarkError, _seal, _write
from v3.model_cost_adapter import (FrozenPricingBudget, configuration_from_runtime,
                                 TrialAllowance, exclusive_runtime, preflight_screen, run_screen,
                                 _runtime_files, prepare_screen, _experiment_pricing, engine_task_input)


class ModelCostAdapterTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelCostBenchmarkTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        shared_path = self.root / "execution_budget.json"
        shared_path.write_bytes(self.fixture.budget.path.read_bytes())
        self.fixture.budget = ExecutionBudget(shared_path)
        self.fixture.manifest["budget_path"] = str(shared_path)
        self.fixture.manifest['candidate_configuration']['models']['astra']['model_id'] = 'gpt-6.2-sol'
        self.fixture.save()
        self.admission = _seal({"original_plan_id": "a" * 64, "original_pair_id": "b" * 32,
                               "source_policy_sha256": "c" * 64, "screening_sha256": "d" * 64,
                               "original_configuration_sha256": digest(self.fixture.manifest["original_configuration"])})
        self.adapter = _seal({"schema_version": 1, "kind": "explicit_engine_model_screen_adapter",
            "runtime_root": str(self.root), "manifest_path": str(self.fixture.path),
            "manifest_sha256": self.fixture.manifest["sha256"], "original_admission": self.admission,
            "runtime_files": _runtime_files(self.root, {}),
            "application_port": 8763, "live_run_approved": False,
            "scope": "Invented development fixture only"})
        self.path = self.root / "adapter-manifest.json"
        _write(self.path, self.adapter)
        self.trial = self.root / 'trial.json'
        _write(self.trial, _seal({'schema_version': 1, 'kind': 'shared_model_screen_trial', 'approved': True,
            'budget_path': str(shared_path), 'original_pair_id': 'b' * 32,
            'candidate_manifests': {'gpt-6.2-sol': self.fixture.manifest['sha256'], 'gpt-6.1-terra': 'e' * 64},
            'baseline_reservation_count': 0, 'max_new_calls': 80, 'incremental_cap_usd': '3'}))

    def test_preflight_rechecks_runtime_source_and_lineage(self):
        with patch("v3.model_cost_adapter._experiment_pricing", return_value={"invented": "pricing"}), \
             patch("v3.model_cost_adapter.runtime_evidence", return_value={
                "admission": self.admission, "sources": {"policy": {"invented": "source_policy"},
                                                          "screening": {"invented": "screening"}}}) as check:
            adapter, manifest = preflight_screen(self.path, runtime_root=self.root)
        self.assertEqual(adapter, self.adapter)
        self.assertEqual(manifest, self.fixture.manifest)
        check.assert_called_once()

    def test_changed_runtime_admission_is_rejected(self):
        with patch("v3.model_cost_adapter.runtime_evidence", return_value={"admission": {}}):
            with self.assertRaisesRegex(ModelCostBenchmarkError, "admission changed"):
                preflight_screen(self.path, runtime_root=self.root)

    def test_manifest_cannot_choose_different_runtime(self):
        with patch("v3.model_cost_adapter.runtime_evidence") as check:
            with self.assertRaisesRegex(ModelCostBenchmarkError, "another runtime"):
                preflight_screen(self.path, runtime_root=self.root / "different")
        check.assert_not_called()

    def test_changed_copied_source_is_rejected(self):
        with patch("v3.model_cost_adapter.runtime_evidence", return_value={
                "admission": self.admission, "sources": {"policy": {"invented": "different"}, "screening": {}}}):
            with self.assertRaisesRegex(ModelCostBenchmarkError, "source configuration differs"):
                preflight_screen(self.path, runtime_root=self.root)

    def test_over_cap_stops_before_provider_or_engine(self):
        budget = ExecutionBudget(self.root / "execution_budget.json")
        budget.configure(1, 20, 1000)
        data = json.loads(budget.path.read_text())
        data["max_usd"] = "0.01"
        # Use genuine reservations so the gate is tested against actual accounting.
        data["max_usd"] = "1"
        budget.path.write_text(json.dumps(data))
        budget.reserve({"model": "fixture", "max_output_tokens": 100, "input": "x"}, pricing={
            "rates": [{"model_id": "fixture", "rates": {"input": "1000", "output": "1000"}}]})
        data = json.loads(budget.path.read_text()); data["max_usd"] = data["reserved_usd"]
        budget.path.write_text(json.dumps(data))
        before = budget.path.read_bytes()
        with patch("v3.providers.LiveProviders") as provider, patch("v3.engine.run") as engine:
            with self.assertRaisesRegex(ModelCostBenchmarkError, "budget blocks"):
                run_screen(self.path, "without_history", runtime_root=self.root)
        provider.assert_not_called(); engine.assert_not_called()
        self.assertEqual(budget.path.read_bytes(), before)

    def test_exclusive_runtime_refuses_running_app(self):
        with patch("v3.model_cost_adapter.app_is_listening", return_value=True):
            with self.assertRaisesRegex(ModelCostBenchmarkError, "Stop the local app"):
                with exclusive_runtime(self.root, 8763):
                    self.fail("must not enter")

    def test_exclusive_runtime_lock_rejects_second_run(self):
        with patch("v3.model_cost_adapter.app_is_listening", return_value=False):
            with exclusive_runtime(self.root, 8763):
                with self.assertRaisesRegex(ModelCostBenchmarkError, "Another standalone"):
                    with exclusive_runtime(self.root, 8763):
                        self.fail("must not enter")

    def test_frozen_pricing_uses_same_ledger_and_cannot_be_overridden(self):
        budget = Mock(); budget.path = self.root / "budget.json"
        pricing = {"rates": [{"model_id": "candidate"}]}
        proxy = FrozenPricingBudget(budget, pricing)
        pricing["rates"].clear()
        proxy.reserve({"model": "candidate"})
        self.assertEqual(proxy.path, budget.path)
        self.assertEqual(budget.reserve.call_args.kwargs["pricing"]["rates"], [{"model_id": "candidate"}])
        proxy.settle("receipt", {"model": "candidate"}, {}, source={"fixture": True})
        self.assertIn("pricing", budget.settle.call_args.kwargs)
        with self.assertRaisesRegex(ModelCostBenchmarkError, "cannot be overridden"):
            proxy.settle(None, None, None, pricing={})

    def test_both_candidate_prices_preserve_original_catalog(self):
        original = {'version': 1, 'rates': []}
        with patch('v3.costs.load_pricing', return_value=original):
            sol = _experiment_pricing(self.root, 'gpt-6.2-sol')
            terra = _experiment_pricing(self.root, 'gpt-6.1-terra')
        self.assertEqual(original['rates'], [])
        self.assertEqual(sol['rates'][0]['rates']['input'], '2')
        self.assertEqual(terra['rates'][0]['rates']['input'], '1')
        self.assertEqual(terra['rates'][0]['rates']['cache_write_12h'], '2.5')
        self.assertEqual(sol['rates'][0]['max_input_tokens'], terra['rates'][0]['max_input_tokens'])

    def test_shared_trial_counts_new_holds_not_old_releases(self):
        price = {'version': 1, 'rates': [{'provider': 'openai', 'model_id': 'fixture',
            'currency': 'USD', 'billing_tier': 'standard', 'source_kind': 'user_provided',
            'source': 'Invented test fixture', 'checked_at': '2026-01-01',
            'rates': {'input': '0', 'output': '10', 'cached_input': '0'}}]}
        body = {'model': 'fixture', 'input': 'Invented', 'max_output_tokens': 200000}
        budget = self.fixture.budget
        old = budget.reserve(body, price)
        budget.reserve(body, price)
        record = json.loads(self.trial.read_text()); record.pop('sha256')
        record['baseline_reservation_count'] = 1
        self.trial.unlink(); _write(self.trial, _seal(record))
        trial = TrialAllowance(self.trial, runtime=self.root,
            manifest_sha256=self.fixture.manifest['sha256'], original_pair_id='b' * 32,
            candidate='gpt-6.2-sol')
        response = {'model': 'fixture', 'scripted': False, 'service_tier': 'default',
            'usage': {'input_tokens': 1, 'output_tokens': 1, 'input_tokens_details': {'cached_tokens': 0}}}
        budget.settle(old, body, response, source={'kind': 'live_provider_response',
            'provider': 'openai', 'response_id': 'old-invented'})
        self.assertEqual(trial.check(budget)['incremental_committed_usd'], '2')
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'shared \\$3'):
            FrozenPricingBudget(budget, price, trial).reserve(body)
        self.assertEqual(budget.status()['reserved_calls'], 2)
        # Terra shares the identical allowance rather than starting another $3.
        terra = TrialAllowance(self.trial, runtime=self.root, manifest_sha256='e' * 64,
            original_pair_id='b' * 32, candidate='gpt-6.1-terra')
        self.assertEqual(terra.check(budget)['incremental_committed_usd'], '2')

    def test_shared_trial_requires_explicit_unchanged_approval(self):
        record = json.loads(self.trial.read_text()); record.pop('sha256'); record['approved'] = False
        self.trial.unlink(); _write(self.trial, _seal(record))
        args = dict(runtime=self.root, manifest_sha256=self.fixture.manifest['sha256'],
                    original_pair_id='b' * 32, candidate='gpt-6.2-sol')
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'approved shared'):
            TrialAllowance(self.trial, **args)
        record['approved'] = True; self.trial.unlink(); _write(self.trial, _seal(record))
        trial = TrialAllowance(self.trial, **args)
        self.trial.write_text(self.trial.read_text() + ' ')
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'authorization changed'):
            trial.check(self.fixture.budget)

    def test_configuration_loads_only_public_model_choices(self):
        (self.root.parent / "config").mkdir(exist_ok=True)
        config = deepcopy(self.fixture.manifest["original_configuration"])
        config["models"]["astra"]["environment_override"] = "V3_ASTRA_MODEL"
        config["models"]["fable"]["environment_override"] = "V3_FABLE_MODEL"
        (self.root.parent / "config/models.json").write_text(json.dumps(config))
        (self.root / "settings.json").write_text(json.dumps({"models": {"astra": "saved-choice"}}))
        with patch.dict("os.environ", {"V3_ASTRA_MODEL": "environment-choice"}):
            self.assertEqual(configuration_from_runtime(self.root)["models"]["astra"]["model_id"], "environment-choice")
        with patch.dict("os.environ", {"V3_ASTRA_MODEL": "https://not-a-model"}):
            with self.assertRaisesRegex(ModelCostBenchmarkError, "Invalid public"):
                configuration_from_runtime(self.root)

    def test_configuration_cannot_read_a_secret_environment_name(self):
        (self.root.parent / "config").mkdir(exist_ok=True)
        config = deepcopy(self.fixture.manifest["original_configuration"])
        config["models"]["astra"]["environment_override"] = "OPENAI_API_KEY"
        (self.root.parent / "config/models.json").write_text(json.dumps(config))
        with patch.dict("os.environ", {"OPENAI_API_KEY": "invented-secret-shaped-value"}):
            with self.assertRaisesRegex(ModelCostBenchmarkError, "public model-override"):
                configuration_from_runtime(self.root)

    def test_saved_task_envelope_round_trips_through_actual_engine_validator(self):
        from v3.model_contracts import task_contract
        saved = self.fixture.manifest['inputs']['task']
        caller = engine_task_input(saved)
        self.assertEqual(set(caller), {'task_type', 'question', 'observation_cutoff',
                                      'forecast_event', 'forecast_horizon'})
        self.assertEqual(task_contract(caller), saved)
        self.assertEqual(saved, self.fixture.manifest['inputs']['task'])
        for change in ({**saved, 'sha256': '0' * 64}, {**saved, 'schema_version': 2},
                       {**saved, 'schema_version': True}, {**saved, 'schema_version': 1.0},
                       {**saved, 'unknown': 'not silently stripped'}, caller):
            with self.subTest(fields=sorted(change)):
                with self.assertRaises(ModelCostBenchmarkError):
                    engine_task_input(change)

    def test_preflight_validates_engine_task_before_admission_or_provider(self):
        with patch('v3.model_cost_adapter.engine_task_input', side_effect=ModelCostBenchmarkError('Invalid engine input')) as check, \
             patch('v3.model_cost_adapter.runtime_evidence') as source, \
             patch('v3.providers.LiveProviders') as provider:
            with self.assertRaisesRegex(ModelCostBenchmarkError, 'Invalid engine input'):
                preflight_screen(self.path, runtime_root=self.root)
        check.assert_called_once_with(self.fixture.manifest['inputs']['task'])
        source.assert_not_called()
        provider.assert_not_called()

    def test_live_adapter_routes_engine_and_research_through_one_guard(self):
        expected_config = self.fixture.manifest["candidate_configuration"]
        class Provider:
            def __init__(self, **kwargs):
                self.configuration = {}
            def complete(self, actor, stage, task):
                from v3.providers import completion_request_body
                return {"request": completion_request_body(self.configuration, actor, task),
                        "data": {"fixture": "answer"},
                        "response": {"model": self.configuration["models"][actor]["model_id"],
                                     "scripted": True, "usage": {"input_tokens": 1, "output_tokens": 1}}}
        research = Mock()
        research.gateway.policy_sha256 = self.admission["source_policy_sha256"]
        research.gateway.index_sha256 = self.admission["screening_sha256"]
        def engine(narrative, **kwargs):
            from v3.model_contracts import task_contract
            # Use the exact validator called by the real engine, rather than
            # accepting any mock argument shape. Its normalization stays equal
            # to the original saved control envelope and downstream inputs.
            self.assertEqual(task_contract(kwargs['task']), self.fixture.manifest['inputs']['task'])
            self.assertEqual(kwargs["providers"].configuration, expected_config)
            self.assertIs(kwargs["research"], research)
            self.assertIsNone(kwargs["historical_knowledge"])
            kwargs["cancel_check"]()
            kwargs["providers"].complete("astra", "decode", {"fixture": "input"})
            return {"status": "completed", "condition": kwargs["condition"]}
        current = {"admission": self.admission,
                   "sources": {"policy": {"invented": "source_policy"}, "screening": {"invented": "screening"}}}
        engine_path = self.fixture.manifest["dependencies"]["engine"]["path"]
        with patch("v3.model_cost_adapter.runtime_evidence", return_value=current), \
             patch("v3.model_cost_adapter._experiment_pricing", return_value={"invented": "pricing"}), \
             patch("v3.model_cost_adapter.app_is_listening", return_value=False), \
             patch("v3.model_cost_adapter.configuration_from_runtime", return_value=self.fixture.manifest["original_configuration"]), \
             patch("v3.providers.LiveProviders", Provider), \
             patch("v3.engine.__file__", engine_path), \
             patch("v3.engine.run", side_effect=engine), \
             patch("v3.research_tools.from_runtime", return_value=research) as factory:
            result = run_screen(self.path, "without_history", runtime_root=self.root, trial_path=self.trial)
        self.assertEqual(result["calls"], 1)
        self.assertEqual(factory.call_args.args[1].configuration, expected_config)
        result_record = json.loads((self.root / "candidate-runs/without_history/result.json").read_text())
        acceptance = json.loads((self.root / "candidate-runs/without_history/acceptance.json").read_text())
        self.assertEqual(acceptance["result_sha256"], result_record["sha256"])

    def test_rehashed_arbitrary_pricing_is_rejected(self):
        current = {"admission": self.admission,
                   "sources": {"policy": {"invented": "source_policy"}, "screening": {"invented": "screening"}}}
        with patch("v3.model_cost_adapter.runtime_evidence", return_value=current), \
             patch("v3.model_cost_adapter._experiment_pricing", return_value={"different": "rates"}):
            with self.assertRaisesRegex(ModelCostBenchmarkError, "Experiment pricing differs"):
                preflight_screen(self.path, runtime_root=self.root)

    def test_prepare_builds_source_bound_manifest_without_changing_budget(self):
        _, _, predictions = self.fixture.store._locked(self.fixture.pair['pair_id'])
        version_path = Path(self.fixture.manifest['dependencies']['frozen_history']['path'])
        version = json.loads(version_path.read_text())
        code = self.root.parent / 'v3'; code.mkdir()
        (code / 'engine.py').write_text('# Invented source file for offline binding.\n')
        info = {'configuration': self.fixture.manifest['original_configuration'],
                'sources': {'policy': {'invented': 'source_policy'}, 'screening': {'invented': 'screening'}},
                'plan': {'shared_settings': {'evaluation_protocol': {'invented': 'protocol'}}},
                'predictions': predictions, 'version': version, 'version_path': version_path,
                'pair': self.fixture.pair, 'pair_directory': self.fixture.store.root / self.fixture.pair['pair_id'],
                'admission': self.admission}
        before = self.fixture.budget.path.read_bytes()
        with patch('v3.model_cost_adapter.runtime_evidence', return_value=info), \
             patch('v3.model_cost_adapter._experiment_pricing', return_value={'rates': []}):
            result = prepare_screen(self.root, 'a'*64, 'b'*32, self.root / 'prepared')
        self.assertEqual(result['provider_calls'], 0)
        self.assertEqual(before, self.fixture.budget.path.read_bytes())
        from v3.model_cost_benchmark import validate_manifest
        manifest, _ = validate_manifest(self.root / 'prepared/gpt-6.2-sol/manifest.json')
        self.assertEqual(manifest['candidate_configuration']['models']['astra']['model_id'], 'gpt-6.2-sol')
        self.assertEqual(manifest['inputs']['narrative'], self.fixture.manifest['inputs']['narrative'])

    def test_changed_full_admission_after_engine_preserves_returned_result(self):
        config = self.fixture.manifest['candidate_configuration']
        class Provider:
            def __init__(self, **kwargs): self.configuration = {}
            def complete(self, actor, stage, task):
                from v3.providers import completion_request_body
                return {'request': completion_request_body(self.configuration, actor, task),
                        'data': {'fixture': True},
                        'response': {'model': self.configuration['models'][actor]['model_id'], 'scripted': True}}
        research = Mock()
        research.gateway.policy_sha256 = self.admission['source_policy_sha256']
        research.gateway.index_sha256 = self.admission['screening_sha256']
        raw = {'status': 'completed', 'condition': 'without_history', 'fixture_result': True}
        def engine(narrative, **kwargs):
            kwargs['providers'].complete('astra', 'decode', {'fixture': True})
            return deepcopy(raw)
        admission_calls = []
        def preflight(*args, **kwargs):
            admission_calls.append(True)
            if len(admission_calls) == 2:
                raise ModelCostBenchmarkError('Full ancestry changed')
            return self.adapter, self.fixture.manifest
        engine_path = self.fixture.manifest['dependencies']['engine']['path']
        with patch('v3.model_cost_adapter.preflight_screen', side_effect=preflight), \
             patch('v3.model_cost_adapter.app_is_listening', return_value=False), \
             patch('v3.model_cost_adapter.configuration_from_runtime', return_value=self.fixture.manifest['original_configuration']), \
             patch('v3.providers.LiveProviders', Provider), \
             patch('v3.engine.__file__', engine_path), \
             patch('v3.engine.run', side_effect=engine), \
             patch('v3.research_tools.from_runtime', return_value=research):
            with self.assertRaisesRegex(ModelCostBenchmarkError, 'Full ancestry changed'):
                run_screen(self.path, 'without_history', runtime_root=self.root, trial_path=self.trial)
        saved = json.loads((self.root / 'candidate-runs/without_history/partial-result.json').read_text())
        self.assertEqual(saved['raw_result'], raw)
        self.assertFalse((self.root / 'candidate-runs/without_history/acceptance.json').exists())
        self.assertEqual(len(admission_calls), 2, 'Do not reload full ancestry at every stage')

    def test_runtime_guard_after_internal_call_preserves_packet(self):
        from v3.model_cost_benchmark import ModelCostBenchmarkRunner
        changed = []
        def guard():
            if changed: raise ModelCostBenchmarkError('Runtime changed')
        parent = self
        def execute(inputs, arm, config, factory):
            class Provider:
                configuration = deepcopy(config)
                budget = parent.fixture.budget
                def complete(self, actor, stage, task):
                    from v3.providers import completion_request_body
                    changed.append(True)
                    return {'request': completion_request_body(self.configuration, actor, task),
                            'data': {'fixture': True},
                            'response': {'model': self.configuration['models'][actor]['model_id'], 'scripted': True}}
            factory(Provider()).complete('astra', 'research_plan', {'fixture': True})
        runner = ModelCostBenchmarkRunner(self.root / 'guard-run', budget_path=self.fixture.budget.path)
        with self.assertRaisesRegex(ModelCostBenchmarkError, 'Runtime changed'):
            runner.run_arm(self.fixture.path, 'without_history', execute, runtime_guard=guard)
        call = json.loads((self.root / 'guard-run/without_history/calls/0001.json').read_text())
        self.assertEqual(call['status'], 'returned_unverified')
        self.assertEqual(call['packet']['data'], {'fixture': True})
        self.assertFalse((self.root / 'guard-run/without_history/acceptance.json').exists())


if __name__ == "__main__":
    unittest.main()
