"""Bounded mixed-stage development screen; no implicit budget activation."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .model_contracts import digest
from .model_cost_benchmark import (_read, _write, _seal, _verify, _safe, _budget_gate,
                                   validate_manifest, ModelCostBenchmarkError)
from .model_cost_adapter import (prepare_screen, preflight_screen, _entry,
    _check_runtime_files, configuration_from_runtime, exclusive_runtime,
    app_is_listening, engine_task_input, FrozenPricingBudget)
from .stage_model_policy import stage_model_profile, validate_stage_model_profile
from .execution_budget import ExecutionBudget, _LOCK, _price_amount, _request_binding


def require(ok, message):
    if not ok:
        raise ModelCostBenchmarkError(message)


def prepare_mixed(runtime, plan, pair, output, anchor_manifest, historical_engine_backup):
    runtime, output = _safe(runtime), _safe(output)
    require('runtime' in output.parts, 'Store private screens under runtime.')
    prepared = prepare_screen(runtime, plan, pair, output / 'source-admission', candidate='gpt-6.2-sol')
    adapter, base = preflight_screen(prepared['adapter_manifest'], runtime_root=runtime)
    anchor, _ = _read(anchor_manifest); _verify(anchor)
    # Historical code is recorded, not substituted for the code actually run.
    for key in ('case_id', 'original_configuration', 'inputs'):
        require(anchor[key] == base[key], 'Historical control inputs/configuration differ.')
    for key in base['dependencies']:
        if key != 'engine':
            require(anchor['dependencies'][key]['sha256'] == base['dependencies'][key]['sha256'],
                    'Historical control dependencies differ.')
    backup = _entry(historical_engine_backup)
    require(backup['sha256'] == anchor['dependencies']['engine']['sha256'],
            'Historical engine backup differs from the saved control identity.')
    profile = stage_model_profile(base['original_configuration'], 'mixed_candidate_v1')
    code = {name: _entry(runtime.parent / 'v3' / name) for name in
            ('engine.py', 'mixed_model_adapter.py', 'mixed_model_runner.py', 'stage_model_policy.py')}
    value = _seal({'schema_version': 1, 'kind': 'mixed_stage_development_screen',
        'runtime_root': str(runtime), 'source_adapter': _entry(prepared['adapter_manifest']),
        'base_manifest_sha256': base['sha256'], 'profile': profile,
        'historical_anchor': _entry(anchor_manifest),
        'historical_engine_sha256': anchor['dependencies']['engine']['sha256'],
        'historical_engine_backup': backup,
        'executed_code': code, 'max_calls_per_arm': 40,
        'scope': 'Exposed saved-control comparison; no model adoption, learning, or fresh accuracy claim.'})
    _write(output / 'mixed-manifest.json', value)
    return {'manifest': str(output / 'mixed-manifest.json'), 'sha256': value['sha256'], 'provider_calls': 0}


def validate_mixed(path, runtime):
    value, _ = _read(path); _verify(value)
    fields = {'schema_version', 'kind', 'runtime_root', 'source_adapter', 'base_manifest_sha256',
              'profile', 'historical_anchor', 'historical_engine_sha256', 'historical_engine_backup', 'executed_code',
              'max_calls_per_arm', 'scope', 'sha256'}
    require(set(value) == fields and type(value['schema_version']) is int and value['schema_version'] == 1
            and value['kind'] == 'mixed_stage_development_screen'
            and type(value['max_calls_per_arm']) is int and value['max_calls_per_arm'] == 40,
            'Invalid mixed screen manifest.')
    require(_safe(value['runtime_root']) == _safe(runtime), 'Runtime substitution is forbidden.')
    require(type(value['executed_code']) is dict and set(value['executed_code']) ==
            {'engine.py','mixed_model_adapter.py','mixed_model_runner.py','stage_model_policy.py'},
            'The complete executed-code identities are required.')
    require(all(_safe(entry['path']) == _safe(runtime).parent / 'v3' / name
                for name,entry in value['executed_code'].items()), 'Executed-code paths differ.')
    validate_stage_model_profile(value['profile'])
    require(value['profile']['profile_id'] == 'mixed_candidate_v1', 'Use the reviewed mixed profile.')
    for entry in [value['source_adapter'], value['historical_anchor'], value['historical_engine_backup'], *value['executed_code'].values()]:
        require(_entry(entry['path']) == entry, 'A pinned mixed-screen dependency changed.')
    adapter, base = preflight_screen(value['source_adapter']['path'], runtime_root=runtime)
    require(base['sha256'] == value['base_manifest_sha256'] and
            stage_model_profile(base['original_configuration'], 'mixed_candidate_v1') == value['profile'],
            'Source admission/profile binding changed.')
    anchor, _ = _read(value['historical_anchor']['path']); _verify(anchor)
    require(anchor['dependencies']['engine']['sha256'] == value['historical_engine_sha256'] == value['historical_engine_backup']['sha256'],
            'Historical engine identity changed.')
    for key in ('case_id', 'original_configuration', 'inputs'):
        require(anchor[key] == base[key], 'Historical inputs changed.')
    for key in base['dependencies']:
        if key != 'engine':
            require(anchor['dependencies'][key]['sha256'] == base['dependencies'][key]['sha256'],
                    'Historical control dependencies changed.')
    return value, adapter, base


class MixedAllowance:
    def __init__(self, path, runtime, manifest):
        self.path = _safe(path); self.value, self.file_hash = _read(path); _verify(self.value)
        v = self.value
        require(set(v) == {'schema_version', 'kind', 'approved', 'budget_path', 'manifest_sha256',
            'baseline_reservation_count', 'max_new_calls', 'incremental_cap_usd', 'sha256'},
            'Use a complete explicit mixed trial authorization.')
        require(type(v['schema_version']) is int and v['schema_version'] == 1
            and v['kind'] == 'mixed_stage_trial' and v['approved'] is True
            and _safe(v['budget_path']) == _safe(runtime) / 'execution_budget.json'
            and v['manifest_sha256'] == manifest['sha256']
            and type(v['baseline_reservation_count']) is int and v['baseline_reservation_count'] >= 0
            and type(v['max_new_calls']) is int and v['max_new_calls'] == 80 and v['incremental_cap_usd'] == '3',
            'Mixed trial authorization does not match this scope.')

    def check(self, budget, next_body=None, pricing=None):
        require(_read(self.path)[1] == self.file_hash, 'Mixed authorization changed.')
        with _LOCK, budget._process_lock():
            ledger = budget._read(); entries = budget._journal(ledger)
        start = self.value['baseline_reservation_count']
        require(len(ledger['reservations']) >= start, 'Budget history was truncated.')
        settled = {e['reservation_index']: Decimal(e['charge_usd']) for e in entries}
        amount = sum((settled.get(i, Decimal(row['usd'])) for i, row in enumerate(ledger['reservations'])
                      if i >= start), Decimal(0)); count = len(ledger['reservations']) - start
        if next_body is not None:
            binding = _request_binding(next_body)
            rows = [r for r in pricing.get('rates', []) if r.get('model_id') == binding['model']]
            require(len(rows) == 1, 'A unique frozen price is required.')
            amount += _price_amount(binding['input_byte_bound'], binding['output_token_bound'], rows[0]); count += 1
        require(amount <= Decimal('3') and count <= 80, 'Mixed trial allowance would be exceeded.')
        return {'incremental_committed_usd': str(amount), 'new_calls': count}


def run_mixed(path, arm, runtime, authorization):
    runtime, path = _safe(runtime), _safe(path)
    require(arm in ('without_history', 'with_history'), 'Unknown condition.')
    budget_path = runtime / 'execution_budget.json'; _budget_gate(budget_path)
    with exclusive_runtime(runtime, 8763):
        value, adapter, base = validate_mixed(path, runtime)
        allowance = MixedAllowance(authorization, runtime, value)
        pricing, _ = _read(base['dependencies']['pricing']['path'])
        budget = FrozenPricingBudget(ExecutionBudget(budget_path), pricing, trial=allowance)
        allowance.check(budget.delegate)
        from . import engine
        from .mixed_model_adapter import StagePolicyProvider
        from .research_tools import from_runtime
        require(_safe(engine.__file__) == _safe(value['executed_code']['engine.py']['path']),
                'Run the installed pinned engine.')
        directory = path.parent / 'runs' / arm
        require(not (directory / 'attempt.json').exists(), 'No automatic retry of a previous arm.')
        attempt = _seal({'kind': 'mixed_stage_attempt', 'manifest_sha256': value['sha256'],
            'condition': arm, 'created_at': datetime.now(timezone.utc).isoformat(), 'production_admission': False})
        _write(directory / 'attempt.json', attempt)
        def guard():
            allowance.check(budget.delegate)
            require(not app_is_listening(8763), 'The app started during the exclusive trial.')
            latest, _ = _read(path); require(latest == value, 'Mixed manifest changed.')
            _check_runtime_files(adapter['runtime_files'])
            for entry in value['executed_code'].values():
                require(_entry(entry['path']) == entry, 'Executed code changed.')
            require(digest(configuration_from_runtime(runtime)) == adapter['original_admission']['original_configuration_sha256'],
                    'Production configuration changed.')
            validate_manifest(adapter['manifest_path'])
        def record(number, packet):
            _write(directory / 'calls' / f'{number:04d}.json', _seal(packet))
        provider = StagePolicyProvider(base['original_configuration'], value['profile'], budget,
            guard=guard, recorder=record, max_calls=40)
        inputs = deepcopy(base['inputs'])
        if arm == 'without_history': inputs.pop('historical_knowledge')
        try:
            research = from_runtime(runtime, provider)
            require(research.gateway.policy_sha256 == adapter['original_admission']['source_policy_sha256']
                and research.gateway.index_sha256 == adapter['original_admission']['screening_sha256'],
                'Source gateway differs from admission.')
            raw = engine.run(inputs['narrative'], mode='live', condition=arm, providers=provider,
                task=engine_task_input(inputs['task']), shared_references=inputs['shared_references'],
                historical_knowledge=inputs.get('historical_knowledge'), research=research, cancel_check=guard)
            result = _seal({'attempt_sha256': attempt['sha256'], 'raw_result': deepcopy(raw)})
            _write(directory / 'result.json', result)
            guard(); validate_mixed(path, runtime)
            require(raw.get('status') == 'completed' and raw.get('condition') == arm
                    and raw.get('narrative') == inputs['narrative'] and raw.get('task') == inputs['task']
                    and provider.calls > 0
                    and len(list((directory / 'calls').glob('*.json'))) == provider.calls,
                    'The mixed arm did not complete.')
            accepted = _seal({'attempt_sha256': attempt['sha256'], 'result_sha256': result['sha256'],
                'status': 'transport_checks_passed', 'calls': provider.calls, 'quality_status': 'not_reviewed',
                'production_admission': False})
            _write(directory / 'acceptance.json', accepted)
            return accepted
        except Exception as error:
            partial = getattr(error, 'partial', None)
            if type(partial) is dict:
                _write(directory / 'partial-result.json', _seal({'attempt_sha256': attempt['sha256'], 'raw_result': partial}))
            _write(directory / 'failure.json', _seal({'attempt_sha256': attempt['sha256'],
                'error_type': type(error).__name__, 'automatic_retry': False, 'status': 'stopped'}))
            raise
