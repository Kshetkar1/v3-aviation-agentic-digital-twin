"""Explicit one-phase adapter for a separately approved three-case comparison.

Import/preflight are offline. No old pilot authority is inherited. A failed or
uncertain invocation cannot be retried through this adapter.
"""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from .model_contracts import digest
from .sol_pilot_execution import (BoundedTrial, PilotError, SolLiveProviders,
    TrialSearchGuard, check_file, read_sealed, require, temporary_allowance,
    preflight_broad_corpus, _reconcile, flat_billing_events)
from .model_cost_adapter import FrozenPricingBudget, exclusive_runtime
from .execution_budget import ExecutionBudget
from .model_cost_benchmark import _write, _seal


class NextThreeTrial(BoundedTrial):
    """Reuse per-call accounting only; replace the old pilot admission contract."""
    def check_static(self):
        require(read_sealed(self.manifest_path) == self.manifest and
                read_sealed(self.authorization_path) == self.auth,
                'Prepared comparison or authorization changed.')
        m, a = self.manifest, self.auth
        require(m.get('kind') == 'next_three_relevance_preparation' and
                m.get('status') == 'ready_for_authorization', 'Comparison is not execution-ready.')
        require(a.get('kind') == 'next_three_execution_authorization' and
                a.get('approved') is True and a.get('manifest_sha256') == m['sha256'],
                'New explicit matching authorization is required.')
        require(a.get('parent_authorization') is None, 'Old pilot authority cannot be reused.')
        require(a.get('max_incremental_usd') == '4' and a.get('max_new_calls') == 200 and
                a.get('max_search_credits') == 20 and a.get('max_seconds') == 3600,
                'Only the separately approved four-dollar bounds are supported.')
        require(type(a.get('baseline_call_count')) is int and a['baseline_call_count'] >= 0 and
                type(a.get('baseline_reservations_sha256')) is str and
                type(a.get('acknowledged_holds')) is list and
                type(a.get('approved_at_epoch')) in (int, float), 'Incomplete accounting baseline.')
        require(Decimal(a['search_usd_per_credit']) == Decimal('0.01'),
                'Search-credit allowance must remain one cent each.')
        self.ledger_authorization_sha = a['sha256']
        require(len(m.get('selected_tasks', [])) == 3 and len({t['task_id'] for t in m['selected_tasks']}) == 3,
                'Exactly three distinct prepared tasks are required.')
        require(m.get('selection_indices') == [7, 8, 9], 'Declared task order changed.')
        require(m.get('outcomes_opened') is False and m.get('new_learning_calls') == 0,
                'No exposed outcomes or new learning are admitted.')
        models=m['candidate_configuration']['models']
        require(models['astra']['model_id'] == 'gpt-6.2-sol' and
                models['fable']['model_id'] == 'claude-fable-5-2' and
                models['jev']['model_id'] == 'jev-1.14.0' and
                m['original_configuration']['models']['astra']['model_id'] == 'gpt-6.2-astra' and
                m['evaluator_identity']['model_id'] == 'gpt-6.2-astra' and
                m['evaluator_identity']['prompt_version'] == 'paired_semantic_review_v4_possible_causes' and
                m['settings']['shared_model_sha256']==digest(models) and
                m['settings']['semantic_evaluator']==m['evaluator_identity'],
                'The frozen predictor or evaluator changed.')
        rev=m.get('relevance_revision', {})
        require(rev.get('method_id') == 'query_topic_body_gate_v1', 'Reviewed relevance identity is missing.')
        check_file(rev['code'])
        for pin in list(m.get('code', {}).values()) + [m['new_plan'], a['pricing']]:
            check_file(pin)
        required_code={'next_three_execution.py','sol_pilot_execution.py','model_cost_adapter.py',
                       'execution_budget.py','search_dollar_guard.py','search_budget.py',
                       'broad_research.py','source_relevance.py','source_gateway.py','source_discovery.py',
                       'broad_query_planner.py','providers.py','study_service.py','study_runner.py',
                       'engine.py','broad_method.py','paired_evaluation.py','tavily_search.py','search_cache.py',
                       'discovery_cache.py','runtime_capabilities.py','evaluation_protocol.py',
                       'source_pdf.py','search_settings.py'}
        require(required_code <= {Path(pin['path']).name for pin in m['code'].values()},
                'Critical execution code must be pinned.')
        budget_path=Path(m['runtime_root'])/'execution_budget.json'
        for pin in m.get('protected_inputs', []):
            if Path(pin['path']) != budget_path: check_file(pin)
        from .costs import validate_pricing
        pricing=validate_pricing(json.loads(Path(a['pricing']['path']).read_text()))
        for config in (m['candidate_configuration'], m['original_configuration']):
            for model in config['models'].values():
                rows=[r for r in pricing['rates'] if r['model_id'] == model['model_id']]
                require(len(rows)==1 and rows[0]['provider']==model['provider'], 'Missing unique frozen model price.')


    def check(self, budget, *, next_body=None, pricing=None):
        if getattr(self, 'port', None) is not None:
            from .model_cost_adapter import app_is_listening
            require(not app_is_listening(self.port), 'The app started during standalone execution.')
        return super().check(budget, next_body=next_body, pricing=pricing)


class PersistentQueryPlanner:
    """Reuse a verified exact shared plan across separate phase invocations.

    Replays no receipt: the original request was charged only in its first arm.
    A raw response without its completed cache marker is not retried.
    """
    def __init__(self, provider, root):
        from .broad_query_planner import BroadQueryPlanner
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.inner=BroadQueryPlanner(provider,self.root/'responses')
        self.method_id=self.inner.method_id
        self.models_sha256=self.inner.models_sha256
        self.last_planning_receipt=None
    def __call__(self, role, context):
        self.last_planning_receipt=None
        require(digest(self.inner.provider.configuration['models']) == self.models_sha256,
                'Research planning model changed before replay.')
        key=digest({'role':role,'task':context.get('task'),'observations':context.get('current_narrative'),
                    'models_sha256':self.models_sha256,'method_id':self.method_id})
        target=self.root/'completed'/(key+'.json')
        if target.exists():
            saved=read_sealed(target)
            require(saved.get('input_sha256')==key and saved.get('models_sha256')==self.models_sha256,
                    'Saved query plan identity changed.')
            check_file(saved['response'])
            packet=json.loads(Path(saved['response']['path']).read_text())
            require(packet.get('data',{}).get('queries')==saved['queries'], 'Saved query plan response changed.')
            return deepcopy(saved['queries'])
        before=set((self.root/'responses').glob('*.json'))
        queries=self.inner(role,deepcopy(context))
        self.last_planning_receipt=deepcopy(self.inner.last_planning_receipt)
        added=set((self.root/'responses').glob('*.json'))-before
        require(len(added)==1,'Query response persistence was not confirmed.')
        path=added.pop()
        _write(target,_seal({'input_sha256':key,'models_sha256':self.models_sha256,'queries':queries,
            'response':{'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}}))
        return queries


def _export(service, state, server, root, manifest, billing_events):
    """Same immutable prediction export mechanism, with truthful fresh-case labels."""
    for pair_id in state.get('pair_ids', []):
        pair=service.runner.pairs.get(pair_id)
        for arm, record in pair.get('predictions', {}).items():
            raw=record.get('prediction', {}).get('raw_output')
            if type(raw) is not dict or not raw.get('events'): continue
            sha=record['prediction_sha256']
            require(type(sha) is str and len(sha)==64 and all(c in '0123456789abcdef' for c in sha), 'Invalid prediction identity.')
            marker=root/'exports'/(sha+'.json'); started=root/'exports'/(sha+'.started.json')
            if marker.exists():
                saved=read_sealed(marker)
                require(saved.get('prediction_sha256')==sha and saved.get('pair_id')==pair_id and saved.get('condition')==arm,
                        'Export marker changed.')
                continue
            require(not started.exists(), 'Export completion is uncertain; inspect before any continuation.')
            _write(started,_seal({'prediction_sha256':sha,'pair_id':pair_id,'condition':arm}))
            value=deepcopy(raw);value['condition']=arm
            value['label']=manifest.get('run_label','Fresh three-case relevance comparison')
            value['events'].extend(deepcopy(billing_events))
            value['next_three_export']={'plan_id':manifest['plan_id'],'pair_id':pair_id,'condition':arm,'prediction_sha256':sha}
            saved=server.save_run(value)
            require(type(saved.get('run_id')) is str, 'Export was not confirmed.')
            _write(marker,_seal({'prediction_sha256':sha,'pair_id':pair_id,'condition':arm,'run_id':saved['run_id']}))


def _single_phase(service, plan_id, root, operation):
    """Reserve local execution identity before invoking any paid operation."""
    require(not (root/'failure.json').exists(), 'This comparison has stopped; no automatic retry.')
    state=service.runner.status(plan_id)
    require(state.get('status')=='ready' and not state.get('in_flight') and not state.get('failures'),
            'Failed, uncertain, or completed plans cannot be dispatched.')
    for prior in (root/'phases').glob('*.started.json'):
        completed=prior.with_name(prior.name.replace('.started.json','.completed.json'))
        require(completed.exists(), 'An earlier phase has unconfirmed completion; no continuation.')
    identity=digest(state)
    marker=root/'phases'/(identity+'.started.json')
    require(not marker.exists(), 'This phase was already attempted; no automatic retry.')
    _write(marker,_seal({'plan_id':plan_id,'state_sha256':identity,'status':'started'}))
    try:
        result=operation(state)
        after=service.runner.status(plan_id)
        require(not after.get('in_flight') and not after.get('failures') and after.get('status') in ('ready','completed'),
                'Phase failed or remains uncertain; no retry.')
        _write(root/'phases'/(identity+'.completed.json'),_seal({'plan_id':plan_id,'state_sha256':identity,'status':'completed'}))
        return result
    except Exception as error:
        _write(root/'failure.json',_seal({'plan_id':plan_id,'status':'stopped','error_type':type(error).__name__,
                                        'no_automatic_retry':True}))
        raise


def run_next_phase(manifest_path, authorization_path, *, port=8763):
    trial=NextThreeTrial(manifest_path,authorization_path);m,a=trial.manifest,trial.auth
    runtime=Path(m['runtime_root']).resolve()
    root=runtime/'full_study_prep/next-three-relevance-v1/live'
    return run_prepared_phase(trial, root, port=port)


def run_prepared_phase(trial, root, *, port=8763, allowance_factory=None,
                       guard_factory=None, max_search_credits=20):
    """Shared checked phase wiring; admissions and ceilings belong to the trial."""
    m,a=trial.manifest,trial.auth
    trial.port=port
    runtime=Path(m['runtime_root']).resolve()
    root=Path(root)
    allowance_factory=allowance_factory or temporary_allowance
    guard_factory=guard_factory or TrialSearchGuard
    require(not (root/'failure.json').exists(), 'This comparison has stopped; new approval and review are required.')
    with exclusive_runtime(runtime,port):
        import server
        from .study_admin import load_source_configuration
        from .source_gateway import FrozenSourceGateway
        from .source_discovery import RawSourceDiscovery
        from .broad_query_planner import BroadQueryPlanner
        from .broad_research import BroadResearch
        from .broad_method import method_record
        from .discovery_cache import DiscoveryCache
        from .search_budget import SearchCreditBudget
        from .search_cache import CachedSearchBackend
        from .tavily_search import TavilySearchBackend
        from .runtime_capabilities import semantic_matcher,table_updater
        server.ROOT=runtime.parent;server.RUNS=runtime/'runs'
        service=server.study_service();budget=ExecutionBudget(runtime/'execution_budget.json')
        trial.check(budget)
        binding,plan,settings,source,_,_,state=service._validated_execution(m['plan_id'])
        require(binding['study_id']==m['study_id'] and binding['learning_plan_id']==m['learning_plan_id'],
                'Prepared study or frozen learning binding changed.')
        require([t['task_id'] for t in plan['tasks']]==[t['task_id'] for t in m['selected_tasks']] and
                plan['shared_settings']==m['settings'], 'Prepared task order or settings changed.')
        require(state['learning_index']==len(plan['learning_reports']), 'New learning is prohibited.')
        require(all(g['ready'] for g in server.study_readiness(m['study_id'])['gates'] if g['id']!='budget'),
                'Non-budget readiness is unresolved.')
        service.validate_parameter_sources(m['plan_id'],server.parameter_source_guard)
        policy=load_source_configuration(runtime)
        gateway=FrozenSourceGateway(policy['policy'],policy['screening'],root=root/'sources',allow_network=True,
                                    corpus_root=runtime/'source_screening/full_corpus')
        require(gateway.policy_sha256==m['source_policy_sha256'] and gateway.index_sha256==m['screening_sha256'], 'Source screening changed.')
        frozen=FrozenPricingBudget(budget,trial.pricing,trial,acknowledged_holds=a['acknowledged_holds'])
        provider=SolLiveProviders(m['candidate_configuration'],frozen)
        evaluator=SolLiveProviders(m['original_configuration'],frozen)
        provider.preflight();evaluator.preflight()
        credit=SearchCreditBudget(root/'search-credits.sqlite',dollar_guard=guard_factory(trial,budget))
        credit.configure(max_credits=max_search_credits,usd_per_credit=a['search_usd_per_credit'],authorization_id=trial.ledger_authorization_sha,enabled=True)
        backend=CachedSearchBackend(TavilySearchBackend(credit,allow_network=True),root/'query-cache','tavily-basic-general-v1')
        discovery=RawSourceDiscovery(gateway,backend,'tavily-basic-general-v1',max_searches=m['broad_research_method']['max_searches'],max_results=m['broad_research_method']['max_results'])
        research=BroadResearch(gateway,discovery,PersistentQueryPlanner(provider,root/'planner'),DiscoveryCache(root/'cache'),
                               corpus_root=runtime/'source_screening/full_corpus',allow_network=True,max_sources=m['broad_research_method']['max_sources'],passage_limit=m['broad_research_method']['passage_limit'])
        preflight_broad_corpus(research)
        require(method_record(research)==m['broad_research_method'], 'Research method changed.')
        def ready(*_):
            trial.check(budget); value=server.study_readiness(m['study_id'])
            return {'ready':value['final_test_ready'],'reasons':[g['reason'] for g in value['gates'] if not g['ready']]}
        def operation(before):
            with allowance_factory(budget,a):
                trial.check(budget);measured=budget.status();committed=Decimal(measured['accounting']['committed_usd'])
                available=Decimal(measured['max_usd'])-committed
                require(available>0,'Comparison allowance exhausted.')
                phase_start=measured['reserved_calls'];_reconcile(service,m['plan_id'],budget)
                try:
                    result=service.run_step(m['plan_id'],provider,budget={'currency':'USD','limit':float(measured['max_usd']),
                        'spent':float(committed),'next_operation_maximum':float(available),'authorized':True},
                        readiness=ready,research=research,retry_unconfirmed=False,
                        semantic_matcher=semantic_matcher(settings,evaluator,runtime),table_updater=table_updater(settings,runtime),
                        parameter_source_guard=server.parameter_source_guard)
                finally:
                    after=_reconcile(service,m['plan_id'],budget)
                    _export(service,after,server,root,m,flat_billing_events(budget,phase_start))
                return result
        return _single_phase(service,m['plan_id'],root,operation)
