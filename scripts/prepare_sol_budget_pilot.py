#!/usr/bin/env python3
"""Prepare one exposed practice and three next diagnosis cases; never run calls."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))
BASE_PLAN = '763a18f62d1e8e4b1cf5c05fe16dd7e354f7851503d1177b38835af619fcdbc5'
SELECTED_INDICES = (1, 4, 5, 6)
DISCOVERY_INVOCATION_CAP = 100
ACTUAL_SEARCH_CREDIT_CAP = 20


def pin(path):
    path = Path(path)
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def select_settings(plan, binding, original, knowledge):
    from v3.model_contracts import digest
    tasks = [plan['tasks'][i] for i in SELECTED_INDICES]
    if any('input_disposition' in task or task['task_id'] not in binding['approved_reviews'] for task in tasks):
        raise ValueError('All four selected observations must be reviewed and runnable.')
    if binding.get('learning_lineage', {}).get('mode') != 'frozen_snapshot' or len(knowledge['processed_report_ids']) != 100:
        raise ValueError('Use the exact frozen 100-report checkpoint.')
    candidate = deepcopy(original)
    candidate['models']['astra']['model_id'] = 'gpt-6.2-sol'
    settings = deepcopy(plan['shared_settings'])
    settings.update(mode='live', task_scope='reviewed_tasks_only', pilot_task_ids=[t['task_id'] for t in tasks],
                    shared_model_sha256=digest(candidate['models']))
    chosen = set(settings['pilot_task_ids'])
    for field in ('task_model_bindings', 'evidence_review_ids', 'input_disposition_ids', 'prognosis_review_ids'):
        if isinstance(settings.get(field), dict):
            settings[field] = {key: value for key, value in settings[field].items() if key in chosen}
    settings['semantic_reference_review'] = {'approved': True,
        'reviewer': 'Current user-authorized bounded Sol practice and three-case pilot; procedural scope only',
        'scope': 'Only these four task IDs: ' + ', '.join(settings['pilot_task_ids']) +
                 '. Assess reference suitability only after both predictions are saved and locked. '
                 'First task is an exposed practice case; remaining three follow the original unused cursor. '
                 'This is not advance approval of any reference, result or score. Preserve ambiguity and independent review.'}
    return settings, candidate, tasks


def prepare(runtime, *, revision=2):
    import server
    from v3.model_contracts import digest
    from v3.model_cost_adapter import configuration_from_runtime
    from v3.model_cost_benchmark import _write, _seal
    from v3.study_admin import load_source_configuration
    from v3.source_gateway import FrozenSourceGateway
    from v3.source_discovery import RawSourceDiscovery
    from v3.broad_query_planner import BroadQueryPlanner
    from v3.broad_research import BroadResearch
    from v3.discovery_cache import DiscoveryCache
    from v3.broad_method import method_record

    runtime = Path(runtime).resolve()
    output = runtime / 'full_study_prep/sol-budget-pilot-v1'
    if revision not in (1, 2):
        raise ValueError('Only original or reviewed invocation-bound revision is supported.')
    manifest_path = output / ('manifest.json' if revision == 1 else 'manifest-v2.json')
    parent_manifest = None
    if revision == 2:
        from v3.model_cost_benchmark import _verify
        parent_manifest = json.loads((output / 'manifest.json').read_text())
        _verify(parent_manifest)
    if manifest_path.exists():
        raise ValueError('Prepared pilot is immutable; inspect the existing manifest instead of replacing it.')
    server.ROOT = runtime.parent
    service = server.study_service()
    base = service.runner.get_plan(BASE_PLAN)['plan']
    binding = service._binding(BASE_PLAN)
    state = service.runner.status(BASE_PLAN)
    if state['task_index'] != 4:
        raise ValueError('Original comparison cursor no longer matches the approved next three.')
    original = configuration_from_runtime(runtime)
    if digest(original['models']) != base['shared_settings']['shared_model_sha256']:
        raise ValueError('Original model configuration changed.')
    knowledge = service.learning.get_version(binding['learning_plan_id'], base['frozen']['initial_history_knowledge_sha256'])
    settings, candidate, tasks = select_settings(base, binding, original, knowledge)
    learning_plan = service.learning.status(binding['learning_plan_id'])['plan']
    settings['frozen_learning_predictor'] = {
        'schema_version': 1, 'learning_lineage_id': settings['learning_lineage_id'],
        'knowledge_version': knowledge['version_id'], 'completed_reports': 100,
        'source_model_identity': deepcopy(learning_plan['model_identity']),
        'original_models': deepcopy(original['models']), 'predictor_models': deepcopy(candidate['models']),
        'semantic_evaluator': deepcopy(settings['semantic_evaluator'])}
    source = load_source_configuration(runtime)
    gateway = FrozenSourceGateway(source['policy'], source['screening'], root=output / 'offline-receipts',
        allow_network=False, corpus_root=runtime / 'source_screening/full_corpus')
    class NoCalls:
        configuration = candidate
        def complete(self, *args, **kwargs):
            raise AssertionError('Offline preparation must not make model calls.')
    def no_search(*args, **kwargs):
        raise AssertionError('Offline preparation must not search.')
    planner = BroadQueryPlanner(NoCalls(), output / 'offline-planner')
    discovery = RawSourceDiscovery(gateway, no_search, 'tavily-basic-general-v1', max_searches=DISCOVERY_INVOCATION_CAP, max_results=3)
    research = BroadResearch(gateway, discovery, planner, DiscoveryCache(output / 'offline-cache'),
                             allow_network=False, max_sources=2, passage_limit=12000)
    settings['broad_research_method'] = method_record(research)
    protected = [runtime / 'execution_budget.json', runtime.parent / 'config/models.json',
                 runtime / 'study_execution/runner/study_plans' / (BASE_PLAN + '.json')]
    if (runtime / 'settings.json').exists(): protected.append(runtime / 'settings.json')
    before = {str(p): pin(p)['sha256'] for p in protected}
    prepared = service.prepare(binding['study_id'], binding['learning_plan_id'], settings)
    plan_id = prepared['plan']['sha256']
    validated = service._validated_execution(plan_id)
    if [t['task_id'] for t in validated[1]['tasks']] != [t['task_id'] for t in tasks]:
        raise ValueError('Prepared task order differs from the approved selection.')
    if before != {str(p): pin(p)['sha256'] for p in protected}:
        raise ValueError('Protected original settings changed during preparation.')
    metadata = [{k: t[k] for k in ('task_id', 'case_id', 'event_id', 'observations_sha256')} for t in tasks]
    code_names = ['engine.py', 'study_service.py', 'runtime_capabilities.py', 'broad_method.py',
                  'broad_query_planner.py', 'broad_research.py', 'source_discovery.py', 'source_gateway.py',
                  'execution_budget.py', 'search_budget.py', 'search_dollar_guard.py', 'tavily_search.py']
    manifest = _seal({'schema_version': 1, 'kind': 'sol_budget_bounded_pilot', 'status': 'awaiting_budget',
        'runtime_root': str(runtime), 'base_plan_id': BASE_PLAN, 'plan_id': plan_id,
        'revision': revision, 'parent_manifest_sha256': parent_manifest['sha256'] if parent_manifest else None,
        'search_credit_cap': ACTUAL_SEARCH_CREDIT_CAP,
        'search_invocation_bound_meaning': 'Counts all discovery requests including cache hits; not billed credits.',
        'study_id': binding['study_id'], 'learning_plan_id': binding['learning_plan_id'],
        'practice_task_id': metadata[0]['task_id'], 'fresh_task_ids': [t['task_id'] for t in metadata[1:]],
        'selected_tasks': metadata, 'candidate_configuration': candidate, 'original_configuration': original,
        'evaluator_identity': settings['semantic_evaluator'],
        'frozen_learning_predictor': settings['frozen_learning_predictor'],
        'broad_research_method': settings['broad_research_method'],
        'protected_inputs': [pin(p) for p in protected], 'code': {name: pin(CODE / 'v3' / name) for name in code_names},
        'preparation_script': pin(__file__), 'source_policy_sha256': gateway.policy_sha256,
        'screening_sha256': gateway.index_sha256,
        'limitations': ['First task is exposed practice, not fresh accuracy evidence.',
                       'Broader research is explicit development mode and still needs live validation.',
                       'No spending authority is created by this manifest.'],
        'provider_calls': 0, 'outcomes_opened': False, 'new_learning_calls': 0,
        'original_settings_unchanged': True})
    _write(manifest_path, manifest)
    return {'status': 'awaiting_budget', 'plan_id': plan_id, 'manifest_sha256': manifest['sha256'],
            'tasks': len(metadata), 'practice_tasks': 1, 'fresh_tasks': 3, 'provider_calls': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', required=True)
    parser.add_argument('--revision', type=int, choices=(1, 2), default=2)
    args = parser.parse_args()
    print(json.dumps(prepare(args.runtime, revision=args.revision), indent=2))

if __name__ == '__main__': main()
