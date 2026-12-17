"""Explicit, bounded development pilot. Importing or inspecting never makes calls."""
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import time

from .execution_budget import ExecutionBudget, _LOCK, _request_binding, _price_amount
from .model_contracts import digest
from .model_cost_adapter import FrozenPricingBudget, exclusive_runtime
from .providers import LiveProviders


class PilotError(ValueError):
    pass


def require(value, message):
    if not value:
        raise PilotError(message)


def read_sealed(path):
    value = json.loads(Path(path).read_text())
    require(type(value) is dict and value.get('sha256') == digest({k:v for k,v in value.items() if k != 'sha256'}),
            'Pilot record seal mismatch.')
    return value


def check_file(pin):
    path = Path(pin['path'])
    require(not path.is_symlink() and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == pin['sha256'],
            'A pinned pilot dependency changed.')


class BoundedTrial:
    """Rechecks approval, dependencies and incremental exposure before every call."""
    def __init__(self, manifest_path, authorization_path):
        self.manifest_path, self.authorization_path = Path(manifest_path), Path(authorization_path)
        self.manifest, self.auth = read_sealed(manifest_path), read_sealed(authorization_path)
        self.check_static()
        self.pricing = json.loads(Path(self.auth['pricing']['path']).read_text())

    def check_static(self):
        require(read_sealed(self.authorization_path) == self.auth and read_sealed(self.manifest_path) == self.manifest,
                'Pilot approval or manifest changed.')
        a, m = self.auth, self.manifest
        require(m.get('kind') == 'sol_budget_bounded_pilot' and a.get('kind') == 'sol_budget_pilot_authorization'
                and a.get('approved') is True and a.get('manifest_sha256') == m['sha256'],
                'An explicit matching pilot approval is required.')
        require(a.get('max_incremental_usd') == '4' and a.get('max_new_calls') == 200
                and a.get('max_search_credits') == 20 and a.get('max_seconds') == 3600,
                'Pilot allowance differs from the approved bounds.')
        require(type(a.get('acknowledged_holds')) is list and type(a.get('baseline_call_count')) is int
                and type(a.get('baseline_reservations_sha256')) is str, 'Pilot baseline is missing.')
        require(Decimal(a['search_usd_per_credit']) > 0, 'Search credit price is required.')
        self.ledger_authorization_sha = a['sha256']
        recovery = m.get('recovery')
        require(m.get('continuation') is None or recovery is not None, 'Continuation requires its original authority lineage.')
        if recovery is not None:
            parent_pin = a.get('parent_authorization')
            require(parent_pin == recovery.get('original_authorization'), 'Recovery must pin its exact original authority.')
            check_file(parent_pin)
            parent = read_sealed(parent_pin['path'])
            check_file(recovery['parent_manifest'])
            prior = read_sealed(recovery['parent_manifest']['path'])
            require(parent.get('approved') is True and parent.get('manifest_sha256') == prior['sha256'] ==
                    recovery['parent_manifest_sha256'] and prior['plan_id'] == recovery['failed_plan_id'],
                    'Recovery authority does not match the failed pilot lineage.')
            for key in ('baseline_call_count','baseline_reservations_sha256','baseline_committed_usd',
                        'max_incremental_usd','max_new_calls','max_search_credits','max_seconds',
                        'search_usd_per_credit','acknowledged_holds','original_limits'):
                require(a.get(key) == parent.get(key), 'Recovery may not reset the original allowance or holds.')
            for key in ('runtime_root','base_plan_id','study_id','learning_plan_id','practice_task_id',
                        'candidate_configuration','original_configuration','evaluator_identity',
                        'frozen_learning_predictor','broad_research_method','source_policy_sha256','screening_sha256'):
                require(m.get(key) == prior.get(key), 'Recovery changed the original experiment identity.')
            continuation = m.get('continuation')
            if continuation is None:
                require(m['selected_tasks'] == prior['selected_tasks'] and m['fresh_task_ids'] == prior['fresh_task_ids'],
                        'Recovery changed its task selection.')
            else:
                require(continuation.get('original_indices') == [2, 3] and
                        m['selected_tasks'] == prior['selected_tasks'][2:4] and
                        m['fresh_task_ids'] == [prior['selected_tasks'][3]['task_id']],
                        'Continuation must select only original tasks two and three.')
                require(continuation.get('exposed_retry_task_id') == m['selected_tasks'][0]['task_id'] and
                        continuation.get('fresh_task_id') == m['selected_tasks'][1]['task_id'],
                        'Continuation exposure labels do not match the selected tasks.')
                check_file(continuation['parent_manifest'])
                completed_parent = read_sealed(continuation['parent_manifest']['path'])
                require(completed_parent['selected_tasks'] == prior['selected_tasks'] and
                        completed_parent['study_id'] == m['study_id'] and
                        completed_parent['candidate_configuration'] == m['candidate_configuration'] and
                        completed_parent['original_configuration'] == m['original_configuration'] and
                        completed_parent['frozen_learning_predictor'] == m['frozen_learning_predictor'] and
                        completed_parent['source_policy_sha256'] == m['source_policy_sha256'] and
                        completed_parent['screening_sha256'] == m['screening_sha256'] and
                        completed_parent['evaluator_identity'] == m['evaluator_identity'] and
                        completed_parent['broad_research_method'] == m['broad_research_method'],
                        'Continuation parent changes the experiment identity.')
                check_file(continuation['parent_state'])
                check_file(continuation['practice_gate'])
            check_file(recovery['completed_smoke'])
            smoke = read_sealed(recovery['completed_smoke']['path'])
            require(smoke.get('status') == 'passed' and smoke.get('authorization_sha256') == parent['sha256'],
                    'Recovery may reuse only the original completed search check.')
            for receipt in (smoke.get('first_receipt', {}), smoke.get('repeat_receipt', {})):
                require(receipt.get('policy_sha256') == m['source_policy_sha256'] and
                        receipt.get('screening_sha256') == m['screening_sha256'] and
                        receipt.get('query_sha256') == digest('aircraft engine cylinder fatigue inspection principles'),
                        'Original search check does not match this recovery.')
            self.ledger_authorization_sha = parent['sha256']
        else:
            require(a.get('parent_authorization') is None, 'Unexpected parent authority on an original pilot.')

        check_file(a['execution_manifest'])
        overlay = read_sealed(a['execution_manifest']['path'])
        require(overlay.get('parent_manifest_sha256') == m['sha256'] and type(overlay.get('code')) is list,
                'Execution overlay does not match the prepared pilot.')
        overrides = {pin['path']: pin for pin in overlay['code']}
        for pin in list(m['code'].values()) + [m['preparation_script'], a['pricing']]:
            check_file(overrides.get(pin['path'], pin))
        for pin in overlay['code']:
            check_file(pin)
        # Admission must cover every configured candidate and evaluator before
        # even the cheaper search smoke can run.
        from .costs import validate_pricing
        catalog = validate_pricing(json.loads(Path(a['pricing']['path']).read_text()))
        for configuration in (m['candidate_configuration'], m['original_configuration']):
            require(type(configuration.get('models')) is dict and bool(configuration['models']),
                    'Pilot model configuration is missing.')
            for model in configuration['models'].values():
                rows = [row for row in catalog['rates'] if row['model_id'] == model.get('model_id')]
                require(len(rows) == 1 and rows[0]['provider'] == model.get('provider'),
                        'A unique frozen price for every pilot model is required before any search or model call.')
                rates = rows[0]['rates']
                require({'input', 'output'} <= set(rates) and Decimal(rates['input']) > 0
                        and Decimal(rates['output']) >= 0,
                        'Every pilot model needs applicable input and output prices.')
        budget_path = Path(m['runtime_root']) / 'execution_budget.json'
        for pin in m['protected_inputs']:
            if Path(pin['path']) != budget_path:
                check_file(pin)

    def check(self, budget, *, next_body=None, pricing=None):
        self.check_static()
        state = budget.status(); a = self.auth
        start = a['baseline_call_count']
        require(len(state['reservations']) >= start and digest(state['reservations'][:start]) == a['baseline_reservations_sha256'],
                'Original ledger reservations changed.')
        require(time.time() <= a['approved_at_epoch'] + a['max_seconds'], 'Pilot time allowance expired.')
        with _LOCK, budget._process_lock():
            current = budget._read()
            budget._acknowledge_flat_holds(current, a['acknowledged_holds'])
            settled = {entry['reservation_index'] for entry in budget._journal(current)}
            flat = budget._flat_state(current)
            require(all(index in settled or (index in flat and flat[index]['state'] == 'settled')
                        for index in range(start, len(current['reservations']))),
                    'A new pilot request has unresolved usage; no further request is permitted.')
        incremental = Decimal(state['accounting']['committed_usd']) - Decimal(a['baseline_committed_usd'])
        count = len(state['reservations']) - start
        if next_body is not None:
            binding = _request_binding(next_body)
            rows = [row for row in pricing.get('rates', []) if row.get('model_id') == binding['model']]
            require(len(rows) == 1, 'A unique frozen pilot price is required.')
            incremental += _price_amount(binding['input_byte_bound'], binding['output_token_bound'], rows[0])
            count += 1
        require(incremental <= Decimal('4') and count <= 200, 'Pilot dollar or call allowance exhausted.')
        return state


class SolLiveProviders(LiveProviders):
    def __init__(self, configuration, budget):
        super().__init__(require_budget=False)
        self.configuration = deepcopy(configuration)
        self.budget = budget


class TrialSearchGuard:
    def __init__(self, trial, budget):
        from .search_dollar_guard import SearchDollarGuard
        self.trial, self.budget = trial, budget
        self.delegate = SearchDollarGuard(budget, acknowledged_holds=trial.auth['acknowledged_holds'])
    def reserve(self, binding):
        self.trial.check(self.budget)
        state = self.budget.status()
        require(Decimal(state['accounting']['committed_usd']) + Decimal(binding['max_usd']) <=
                Decimal(self.trial.auth['baseline_committed_usd']) + Decimal('4'), 'Search exceeds pilot allowance.')
        return self.delegate.reserve(binding)
    def settle(self, binding): return self.delegate.settle(binding)
    def hold(self, binding): return self.delegate.hold(binding)


def verify_practice_gate(path, manifest):
    require(path is not None, 'Fresh cases require a reviewed practice gate.')
    gate = read_sealed(path)
    require(gate.get('kind') == 'sol_pilot_practice_gate' and gate.get('approved_for_fresh_tasks') is True
            and gate.get('manifest_sha256') == manifest['sha256'] and gate.get('plan_id') == manifest['plan_id']
            and gate.get('practice_task_id') == manifest['practice_task_id']
            and gate.get('source_checks') == 'passed' and gate.get('quality_status') == 'passed'
            and type(gate.get('prediction_pair_id')) is str and bool(gate['prediction_pair_id'])
            and type(gate.get('reviewer')) is str and bool(gate['reviewer'].strip()),
            'Practice gate is missing independent approval or matching identities.')
    return gate


def validate_completed_parent_prefix(service, manifest, state):
    """Read only the two completed parent pairs, never the remaining answers."""
    plan=service.runner.get_plan(manifest['plan_id'])['plan']
    require(state['task_index']==2 and len(state.get('pair_ids',[]))>=2,
            'The completed parent prefix is missing.')
    for index, pair_id in enumerate(state['pair_ids'][:2]):
        saved=service.runner.pairs.get(pair_id);contract=saved['pair']['contract'];task=plan['tasks'][index]
        require(saved['locked'] and saved['evaluated'] and len(saved['predictions'])==2 and
                all(record['prediction']['status']=='completed' for record in saved['predictions'].values()) and
                contract['case_id']==task['case_id'] and contract['observations_sha256']==task['observations_sha256'] and
                contract['shared_settings_sha256']==plan['frozen']['shared_settings_sha256'] and
                contract['shared_model_sha256']==plan['shared_settings']['shared_model_sha256'] and
                contract['source_policy_sha256']==plan['shared_settings']['source_policy_sha256'],
                'A completed parent pair no longer matches its frozen inputs.')
        evaluation=service.runner.pairs.evaluation(pair_id)
        require(evaluation.get('semantic_review',{}).get('identity') == manifest['evaluator_identity'],
                'Completed parent evaluator identity changed.')


def _reconcile(service, plan_id, budget):
    state = service.runner.status(plan_id)
    measured = budget.status()
    state['reserved_budget'] = float(measured['accounting']['committed_usd'])
    state['budget_audit'].append({'reconciled_to_effective_commitment': measured['accounting']['committed_usd'],
                                 'meaning':'Receipt estimates and unresolved reservations; not a provider invoice.'})
    service.runner._persist(state)
    return state


@contextmanager
def temporary_allowance(budget, auth):
    """Restore only admission limits; retain every reservation and usage receipt."""
    with _LOCK, budget._process_lock():
        saved = budget._read()
        require({key:saved[key] for key in ('max_usd','max_calls','max_seconds')} == auth['original_limits'],
                'Global limits changed before pilot admission.')
        saved.update(max_usd=str(Decimal(auth['baseline_committed_usd']) + Decimal('4')),
                     max_calls=auth['baseline_call_count'] + 200,
                     max_seconds=max(saved['max_seconds'], math.ceil(time.time() - (saved['started_at'] or time.time()) + 3600)))
        budget._write(saved)
    try:
        yield
    finally:
        with _LOCK, budget._process_lock():
            saved = budget._read()
            saved.update(auth['original_limits'])
            budget._write(saved)


def search_smoke(root, authorization_sha256, discovery, backend, budget):
    """One screened search and one cache hit, before any model execution."""
    smoke_path = root/'smoke-passed.json'
    smoke_started = root/'smoke-started.json'
    if smoke_path.exists():
        smoke = read_sealed(smoke_path)
        require(smoke.get('status') == 'passed' and smoke.get('authorization_sha256') == authorization_sha256,
                'Previous search smoke is incomplete or failed; no automatic retry.')
    else:
        from .model_cost_benchmark import _write, _seal
        require(not smoke_started.exists(), 'Previous smoke did not finish; no automatic retry.')
        _write(smoke_started, _seal({'status':'started','authorization_sha256':authorization_sha256}))
        query = 'aircraft engine cylinder fatigue inspection principles'
        first = discovery.search('general', query, 'without_history')
        before_repeat = budget.status()['reserved_calls']
        second = discovery.search('general', query, 'without_history')
        require(first['status'] == second['status'] == 'completed' and
                budget.status()['reserved_calls'] == before_repeat and backend.last_receipt.get('cache_hit') is True,
                'Search smoke or identical-query reuse failed; model calls remain stopped.')
        # Save only bounded receipts; raw metadata remains in the private cache.
        _write(smoke_path, _seal({'status':'passed','authorization_sha256':authorization_sha256,
                                  'first_receipt':first['receipt'],'repeat_receipt':second['receipt']}))


def flat_billing_events(budget, start):
    """Exact ledger identities only; usage remains owned by the shared ledger."""
    state=budget.status()
    return [{'id':'search-'+str(index),'stage':'web_search','actor':'general',
             'response':{'budget_receipt':{'reservation':budget.receipt(index)}}}
            for index in range(start,len(state['reservations']))
            if state['reservations'][index].get('kind') == 'flat_tool']


def export_predictions(service, state, server, root, manifest, billing_events=()):
    """Export saved raw runs once, without changing immutable paired answers."""
    from .model_cost_benchmark import _write, _seal
    index = root/'exports'
    for pair_id in state.get('pair_ids', []):
        pair = service.runner.pairs.get(pair_id)
        for arm, record in pair.get('predictions', {}).items():
            raw = record.get('prediction', {}).get('raw_output')
            if type(raw) is not dict or not raw or not raw.get('events'):
                continue
            sha = record['prediction_sha256']
            require(type(sha) is str and len(sha) == 64 and all(c in '0123456789abcdef' for c in sha),
                    'Invalid saved prediction identity.')
            complete, started = index/(sha+'.json'), index/(sha+'.started.json')
            if complete.exists():
                marker=read_sealed(complete)
                require(marker.get('prediction_sha256') == sha and marker.get('pair_id') == pair_id and
                        marker.get('condition') == arm, 'Prediction export marker changed.')
                continue
            if started.exists():
                marker=read_sealed(started)
                require(marker.get('prediction_sha256') == sha, 'Prediction export identity changed.')
                # A save may have succeeded before the process stopped. Recover
                # its identity rather than issuing the same export twice.
                matches=[]
                for path in server.RUNS.glob('*.json'):
                    if path.is_symlink(): continue
                    value=json.loads(path.read_text())
                    if value.get('pilot_export', {}).get('prediction_sha256') == sha:
                        matches.append(value)
                require(len(matches) == 1, 'Previous export is uncertain; inspect it before retrying.')
                saved=matches[0]
            else:
                _write(started,_seal({'prediction_sha256':sha,'pair_id':pair_id,'condition':arm}))
                copied=deepcopy(raw)
                copied['events'].extend(deepcopy(list(billing_events)))
                practice=manifest.get('continuation') is None and pair['pair']['contract']['case_id'] == manifest['selected_tasks'][0]['case_id']
                case_index=next((i for i,t in enumerate(manifest['selected_tasks'])
                                 if t['case_id']==pair['pair']['contract']['case_id']),None)
                require(case_index is not None, 'Export is not a selected pilot case.')
                copied['condition']=arm
                original_index = manifest.get('continuation', {}).get('original_indices', list(range(len(manifest['selected_tasks']))))[case_index]
                copied['label']='Sol pilot practice' if practice else (
                    'Sol pilot case 2 retry (exposed)' if manifest.get('continuation') is not None and original_index == 2
                    else f'Sol pilot case {original_index}')
                copied['pilot_export']={'plan_id':manifest['plan_id'],'pair_id':pair_id,'condition':arm,
                                        'prediction_sha256':sha,'practice':practice,'original_task_index':original_index,
                                        'retry_exposed':manifest.get('continuation') is not None and original_index == 2}
                saved=server.save_run(copied)
            require(type(saved.get('run_id')) is str, 'Saved export has no run identity.')
            _write(complete,_seal({'prediction_sha256':sha,'pair_id':pair_id,'condition':arm,'run_id':saved['run_id']}))


def preflight_broad_corpus(research):
    """Construct the actual child gateway offline before search/model dispatch."""
    require(research.corpus_root is not None, 'Broad research requires the configured private corpus path.')
    # BroadResearch creates this same child gateway after search finds a source.
    # Construction validates the private fingerprint store without fetching.
    child=research._gateway('https://example.org/aviation-engineering-reference', None)
    require(child.policy_sha256 is not None and child.index_sha256 == research.gateway.index_sha256,
            'Broad research child screening differs from its configured gateway.')
    return child


def run_pilot(manifest_path, authorization_path, *, practice_gate=None, port=8763):
    """Run at most one complete pair. Any failure stops with records preserved."""
    trial = BoundedTrial(manifest_path, authorization_path)
    m, a = trial.manifest, trial.auth
    runtime = Path(m['runtime_root']).resolve()
    with exclusive_runtime(runtime, port):
        import server
        from .study_admin import load_source_configuration
        from .source_gateway import FrozenSourceGateway
        from .source_discovery import RawSourceDiscovery
        from .broad_query_planner import BroadQueryPlanner
        from .broad_research import BroadResearch
        from .broad_method import method_record
        from .discovery_cache import DiscoveryCache
        from .search_budget import SearchCreditBudget
        from .tavily_search import TavilySearchBackend
        from .search_cache import CachedSearchBackend
        from .runtime_capabilities import semantic_matcher, table_updater
        server.ROOT = runtime.parent
        server.RUNS = runtime/'runs'
        service = server.study_service(); budget = ExecutionBudget(runtime / 'execution_budget.json')
        original = budget.status()
        require({key: original[key] for key in ('max_usd','max_calls','max_seconds')} == a['original_limits'],
                'Global limits no longer match the approved baseline.')
        trial.check(budget)
        binding, plan, settings, source, _, _, state = service._validated_execution(m['plan_id'])
        require(binding['study_id'] == m['study_id'] and plan['shared_settings']['shared_model_sha256'] == digest(m['candidate_configuration']['models']),
                'Prepared pilot binding changed.')
        require(not state.get('in_flight') and not state.get('failures') and state['status'] == 'ready',
                'Stopped, failed, or uncertain work cannot be retried by this pilot.')
        start = state['task_index']; require(start < len(m['selected_tasks']), 'All prepared pilot pairs are already complete.')
        require(len(plan['tasks']) == len(m['selected_tasks']), 'Prepared pilot task count changed.')
        require(plan['tasks'][start]['task_id'] == m['selected_tasks'][start]['task_id'], 'Pilot task order changed.')
        continuation = m.get('continuation')
        if start or continuation is not None:
            gate_manifest = m
            gate_state = state
            if continuation is not None:
                require(practice_gate is not None and Path(practice_gate).resolve() == Path(continuation['practice_gate']['path']).resolve(),
                        'Use the exact pinned completed-parent practice gate.')
                gate_manifest = read_sealed(continuation['parent_manifest']['path'])
                gate_state = service.runner.status(gate_manifest['plan_id'])
                require(gate_state['status'] == 'failed' and gate_state['task_index'] == 2,
                        'Completed parent state changed; continuation is no longer applicable.')
                validate_completed_parent_prefix(service, gate_manifest, gate_state)
            gate = verify_practice_gate(practice_gate, gate_manifest)
            require(gate['prediction_pair_id'] in gate_state.get('pair_ids', []), 'Practice gate does not identify a saved pilot pair.')
            parent_plan = service.runner.get_plan(gate_manifest['plan_id'])['plan']
            practice = service.runner.pairs.get(gate['prediction_pair_id'])
            require(practice['locked'] and practice['evaluated'] and
                    practice['pair']['contract']['case_id'] == gate_manifest['selected_tasks'][0]['case_id'] and
                    practice['pair']['contract']['observations_sha256'] == gate_manifest['selected_tasks'][0]['observations_sha256'] and
                    practice['pair']['contract']['shared_settings_sha256'] == parent_plan['frozen']['shared_settings_sha256'] and
                    practice['pair']['contract']['shared_model_sha256'] == parent_plan['shared_settings']['shared_model_sha256'] and
                    practice['pair']['contract']['source_policy_sha256'] == parent_plan['shared_settings']['source_policy_sha256'] and
                    all(value['prediction']['status'] == 'completed' for value in practice['predictions'].values()) and
                    len(practice['predictions']) == 2, 'Practice gate does not match a completed locked practice pair.')
        require(state['learning_index'] == len(plan['learning_reports']), 'Pilot must not execute learning.')
        gates = server.study_readiness(m['study_id'])
        require(all(gate['ready'] for gate in gates['gates'] if gate['id'] != 'budget'),
                'Non-budget study readiness gates remain unresolved; no paid request was made.')
        service.validate_parameter_sources(m['plan_id'], server.parameter_source_guard)
        policy = load_source_configuration(runtime)
        root = runtime / 'full_study_prep/sol-budget-pilot-v1/live'
        gateway = FrozenSourceGateway(policy['policy'], policy['screening'], root=root/'sources', allow_network=True,
                                      corpus_root=runtime/'source_screening/full_corpus')
        require(gateway.policy_sha256 == m['source_policy_sha256'] and gateway.index_sha256 == m['screening_sha256'],
                'Pilot source screening changed.')
        frozen = FrozenPricingBudget(budget, trial.pricing, trial, acknowledged_holds=a['acknowledged_holds'])
        provider = SolLiveProviders(m['candidate_configuration'], frozen)
        evaluator = SolLiveProviders(m['original_configuration'], frozen)
        provider.preflight(); evaluator.preflight()
        credit = SearchCreditBudget(root/'search-credits.sqlite', dollar_guard=TrialSearchGuard(trial,budget))
        credit.configure(max_credits=20, usd_per_credit=a['search_usd_per_credit'], authorization_id=trial.ledger_authorization_sha, enabled=True)
        backend = CachedSearchBackend(TavilySearchBackend(credit, allow_network=True), root/'query-cache', 'tavily-basic-general-v1')
        discovery = RawSourceDiscovery(gateway, backend, 'tavily-basic-general-v1', max_searches=m['broad_research_method']['max_searches'], max_results=m['broad_research_method']['max_results'])
        research = BroadResearch(gateway, discovery, BroadQueryPlanner(provider,root/'planner'/m['plan_id']), DiscoveryCache(root/'cache'),
                                 corpus_root=runtime/'source_screening/full_corpus',
                                 allow_network=True,max_sources=2,passage_limit=12000)
        preflight_broad_corpus(research)
        require(method_record(research) == m['broad_research_method'], 'Pilot broad-search method changed.')
        def ready(plan, phase, checkpoint):
            trial.check(budget)
            value = server.study_readiness(m['study_id'])
            return {'ready': value['final_test_ready'], 'reasons':[g['reason'] for g in value['gates'] if not g['ready']]}
        with temporary_allowance(budget, a):
            readiness = server.study_readiness(m['study_id'])
            require(readiness['final_test_ready'], 'Study readiness gates remain unresolved; no paid request was made.')
            search_smoke(root, trial.ledger_authorization_sha, discovery, backend, budget)
            while state['task_index'] == start:
                measured=trial.check(budget); committed=Decimal(measured['accounting']['committed_usd'])
                available=Decimal(measured['max_usd'])-committed
                require(available > 0, 'Pilot allowance exhausted.')
                _reconcile(service,m['plan_id'],budget)
                phase_start=budget.status()['reserved_calls']
                try:
                    service.run_step(m['plan_id'],provider,budget={'currency':'USD','limit':float(measured['max_usd']),
                        'spent':float(committed),'next_operation_maximum':float(available),'authorized':True},
                        readiness=ready,research=research,retry_unconfirmed=False,
                        semantic_matcher=semantic_matcher(settings,evaluator,runtime),
                        table_updater=table_updater(settings,runtime),parameter_source_guard=server.parameter_source_guard)
                finally:
                    state=_reconcile(service,m['plan_id'],budget)
                    export_predictions(service,state,server,root,m,flat_billing_events(budget,phase_start))
                require(not state.get('in_flight') and not state.get('failures') and state['status'] in ('ready','completed'),
                        'Pilot stopped on a failed or uncertain phase. No retry was made.')
            return {'status':'pair_complete_review_required','plan_id':m['plan_id'],'completed_task_index':start,
                    'next_task_index':state['task_index'],'practice':start==0 and continuation is None,'provider_calls':budget.status()['reserved_calls']-a['baseline_call_count']}
