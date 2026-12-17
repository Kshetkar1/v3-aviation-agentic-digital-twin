"""Read-only token/cost projections from verified shared-ledger receipts.

Run exports only attach labels through exact reservation receipts; they never add
charges or replace provider usage. No provider calls or runtime writes occur.
"""
from collections import defaultdict
from decimal import Decimal
from datetime import datetime, timezone
from copy import deepcopy
import json
import hashlib
from pathlib import Path
import re

from .costs import _usage, cost_summary
from .execution_budget import ExecutionBudget, _LOCK, _request_binding

DIMENSIONS = ('model', 'provider', 'stage', 'role', 'run_id')
TOKEN_NAMES = ('uncached_input', 'cached_input', 'cache_write_30m', 'cache_write_12h',
               'cache_write_5m', 'cache_write_1h', 'output')
ROLES = {'general', 'mechanical', 'electrical', 'avionics', 'weather', 'operations',
         'human_factors', 'materials', 'maintenance', 'structural', 'aerodynamics', 'structures', 'airports_atc', 'astra', 'fable', 'jev'}


def _label(value):
    if (type(value) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', value)
            and not value.lower().startswith(('sk-', 'tvly-', 'api_key'))):
        return value
    return 'unavailable'


def _metrics(calls):
    tokens = {k: sum(c['tokens'][k] for c in calls) for k in TOKEN_NAMES}
    return {'call_count': len(calls), 'settled_calls': sum(c['status'] == 'settled' for c in calls),
            'held_calls': sum(c['status'] == 'held' for c in calls), 'tokens': tokens,
            'input_tokens': sum(v for k, v in tokens.items() if k != 'output'),
            'output_tokens': tokens['output'], 'total_tokens': sum(tokens.values()),
            'unknown_token_calls': sum(c['tokens_known'] is False for c in calls if c['provider'] != 'tavily'),
            'estimated_cost_usd': str(sum((Decimal(c['estimated_cost_usd'] or '0') for c in calls), Decimal(0))),
            'unresolved_hold_usd': str(sum((Decimal(c['unresolved_hold_usd']) for c in calls), Decimal(0))),
            'search_credits': sum(c['search_credits'] for c in calls),
            'search_credits_held': sum(c['search_credits_held'] for c in calls)}


def _attribution(runs, receipts):
    labels = defaultdict(lambda: {'run_id': set(), 'stage': set(), 'role': set()})
    # Inputs are saved envelopes, never fetched or inferred from text.
    for run in runs:
        if type(run) is not dict:
            continue
        run_id = _label(run.get('id', run.get('run_id')))
        for event in run.get('events', []) if type(run.get('events')) is list else []:
            if type(event) is not dict:
                continue
            output = event.get('output') if type(event.get('output')) is dict else {}
            response = event.get('response') if type(event.get('response')) is dict else output.get('provider', {})
            response = response if type(response) is dict else {}
            envelope = response.get('budget_receipt', {})
            receipt = envelope.get('reservation') if type(envelope) is dict else None
            if type(receipt) is not dict:
                continue
            call_id = receipt.get('reservation_id')
            if call_id not in receipts or receipt != receipts[call_id]:
                continue
            values = labels[call_id]
            if run_id != 'unavailable': values['run_id'].add(run_id)
            stage = _label(event.get('stage'))
            if stage != 'unavailable': values['stage'].add(stage)
            role = str(event.get('role', event.get('actor', ''))).lower()
            if role in ROLES: values['role'].add(role)
    return labels


def _run_label(run, run_id):
    if run_id.startswith('learning:'):
        return 'Learning attempt ' + run_id.split(':', 1)[1][:12]
    condition = {'with_history': 'with history', 'without_history': 'without history'}.get(run.get('condition'))
    for field, prefix in (('created_at', 'Run'), ('saved_at', 'Saved run')):
        value = run.get(field)
        if type(value) is not str or len(value) > 64:
            continue
        try:
            stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                continue
            label = prefix + ' ' + stamp.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
            return label + (' · ' + condition if condition else '')
        except ValueError:
            continue
    return 'Saved run ' + run_id[:12] + (' · ' + condition if condition else '')


def usage_report(budget_path, *, runs=(), group_by='model', filters=None):
    """Return safe JSON data. Filters map dimensions to lists of exact IDs.

    Missing or conflicting labels remain unavailable. Repeated run exports or
    reused answers cannot double-count a ledger reservation. ``run_id`` matching
    is any selected ID; all other filter dimensions combine with logical AND.
    """
    if group_by not in DIMENSIONS:
        raise ValueError('Unsupported usage grouping.')
    filters = filters or {}
    if (type(filters) is not dict or set(filters) - set(DIMENSIONS)
            or any(type(v) not in (list, tuple) or any(_label(x) != x for x in v) for v in filters.values())):
        raise ValueError('Usage filters require exact safe IDs.')
    budget = budget_path if isinstance(budget_path, ExecutionBudget) else ExecutionBudget(budget_path)
    with _LOCK, budget._process_lock():
        state = budget._read()
        entries = budget._journal(state)
        flat = budget._flat_state(state)
        accounting = budget._accounting(state, entries)
        receipts = {budget._receipt(state, i)['reservation_id']: budget._receipt(state, i)
                    for i in range(len(state['reservations']))}
    runs = list(runs)
    labels = _attribution(runs, receipts)
    label_candidates = defaultdict(set)
    for run in runs:
        if type(run) is dict:
            run_id = _label(run.get('id', run.get('run_id')))
            if run_id != 'unavailable':
                label_candidates[run_id].add(_run_label(run, run_id))
    entries_by_index = {e['reservation_index']: e for e in entries}
    calls = []
    for index, row in enumerate(state['reservations']):
        receipt = budget._receipt(state, index)
        call_id = receipt['reservation_id']
        attribution = labels.get(call_id, {})
        stage_values, role_values = attribution.get('stage', set()), attribution.get('role', set())
        item = {'call_id': call_id, 'provider': 'unavailable', 'model': _label(row.get('model')),
                'stage': next(iter(stage_values)) if len(stage_values) == 1 else 'unavailable',
                'role': next(iter(role_values)) if len(role_values) == 1 else 'unavailable',
                'run_ids': sorted(attribution.get('run_id', set())), 'status': 'held',
                'tokens': {k: 0 for k in TOKEN_NAMES}, 'tokens_known': False,
                'estimated_cost_usd': None, 'unresolved_hold_usd': row['usd'],
                'search_credits': 0, 'search_credits_held': 0, 'cost_components': []}
        if index in flat:
            value = flat[index]
            item.update(provider='tavily', model='not_applicable', stage='web_search', role='unavailable',
                        status='settled' if value['state'] == 'settled' else 'held', tokens_known=True, unresolved_hold_usd=value['usd'],
                        search_credits_held=int(Decimal(value['usd']) / Decimal(value['binding']['max_usd'])))
            if value['state'] == 'settled':
                item.update(estimated_cost_usd=value['usd'], unresolved_hold_usd='0',
                            search_credits=value['receipt']['credits'], search_credits_held=0)
        else:
            pricing = row.get('pricing_row', {})
            item['provider'] = _label(pricing.get('provider')) if type(pricing) is dict else 'unavailable'
            entry = entries_by_index.get(index)
            if entry:
                counts = _usage(entry['pricing_row']['provider'], entry['response']['usage'])
                tokens = {k: counts.get('input' if k == 'uncached_input' else k, 0) for k in TOKEN_NAMES}
                summary = cost_summary({'events': [{'id': call_id, 'provider': entry['pricing_row']['provider'],
                    'request': entry['request_billing'], 'response': entry['response']}]},
                    {'version': 1, 'rates': [entry['pricing_row']]})
                item.update(status='settled', provider=entry['pricing_row']['provider'], tokens=tokens,
                            tokens_known=True, estimated_cost_usd=entry['charge_usd'], unresolved_hold_usd='0',
                            cost_components=[{'name': c['name'], 'tokens': c['tokens'], 'cost_usd': c['cost_usd']}
                                             for c in summary['items'][0]['components']])
        item.update({k: v for k, v in _metrics([item]).items() if k not in item})
        calls.append(item)
    available = {key: sorted({value for c in calls for value in
                   (c['run_ids'] if key == 'run_id' else [c[key]])}) for key in DIMENSIONS}
    selected = [c for c in calls if all(not values or any(value in values for value in
                  (c['run_ids'] if key == 'run_id' else [c[key]])) for key, values in filters.items())]
    grouped = defaultdict(list)
    for call in selected:
        key = call[group_by] if group_by != 'run_id' else (call['run_ids'][0] if len(call['run_ids']) == 1 else
              'multiple_runs' if call['run_ids'] else 'unavailable')
        grouped[key].append(call)
    groups = [dict(key=key, label=key, **_metrics(grouped[key])) for key in sorted(grouped)]
    totals = _metrics(selected)
    return {'schema_version': 1, 'status': 'partial' if totals['held_calls'] else 'complete',
            'group_by': group_by, 'totals': totals, 'overall_totals': _metrics(calls), 'groups': groups,
            'calls': selected, 'available_filters': available,
            'run_labels': {run_id: next(iter(label_candidates[run_id])) if len(label_candidates[run_id]) == 1
                           else _run_label({}, run_id) for run_id in available['run_id']},
            'budget_remaining_usd': accounting['remaining_usd'], 'billing_verified': False,
            'limitations': ['Costs are receipt-based estimates or conservative holds, not provider invoices.',
                'Token totals include only verified settled receipts; unresolved calls have unknown tokens.',
                'Unlinked or conflicting run, stage and role labels remain unavailable.',
                'Reused answers and duplicate exports never create extra ledger charges.',
                'The ledger records token buckets, not which passages were reread.']}


def _project_run(run):
    """Internal attribution envelope: never forward directly from an API route."""
    if type(run) is not dict:
        return None
    result = {'run_id': _label(run.get('run_id', run.get('id'))), 'events': []}
    for key in ('created_at', 'saved_at', 'condition'):
        if type(run.get(key)) is str:
            result[key] = run[key]
    for event in run.get('events', []) if type(run.get('events')) is list else []:
        if type(event) is not dict:
            continue
        output = event.get('output') if type(event.get('output')) is dict else {}
        response = event.get('response') if type(event.get('response')) is dict else output.get('provider', {})
        envelope = response.get('budget_receipt') if type(response) is dict else None
        if type(envelope) is not dict or type(envelope.get('reservation')) is not dict:
            continue
        result['events'].append({'stage': _label(event.get('stage')),
            'role': event.get('role', event.get('actor', 'unavailable')) if event.get('role', event.get('actor')) in ROLES else 'unavailable',
            'response': {'budget_receipt': {'reservation': deepcopy(envelope['reservation'])}}})
    return result


def _sidecar_projection(value, root, read, hashes, receipts):
    """Validate attribution evidence without changing a saved answer or charge."""
    fields = {'schema_version', 'kind', 'run_id', 'plan_id', 'pair_id', 'condition',
              'prediction_sha256', 'source_relative_path', 'source_sha256', 'reservation', 'sha256'}
    from .model_contracts import digest
    def require(ok):
        if not ok:
            raise ValueError('Usage attribution evidence failed validation.')
    require(type(value) is dict and set(value) == fields and type(value['schema_version']) is int and value['schema_version'] == 1
            and value['kind'] == 'planner_usage_attribution'
            and value['sha256'] == digest({k:v for k,v in value.items() if k != 'sha256'}))
    require(type(value['run_id']) is str and re.fullmatch(r'[a-f0-9-]{36}', value['run_id'])
            and type(value['plan_id']) is str and re.fullmatch(r'[a-f0-9]{64}', value['plan_id'])
            and type(value['pair_id']) is str and re.fullmatch(r'[a-f0-9]{32}', value['pair_id'])
            and value['condition'] in ('without_history', 'with_history'))
    relative = value['source_relative_path']
    require(type(relative) is str and re.fullmatch(
        r'full_study_prep/sol-budget-pilot-v1/live/planner/[a-f0-9]{64}\.json', relative))
    source_path = root / relative
    packet = read(source_path)
    run = read(root / 'runs' / (value['run_id'] + '.json'))
    pair_root = root / 'study_execution/runner/pairs' / value['pair_id']
    prediction = read(pair_root / (value['condition'] + '.json'))
    pair = read(pair_root / 'pair.json')
    plan_record = read(root / 'study_execution/runner/study_plans' / (value['plan_id'] + '.json'))
    require(all(type(x) is dict for x in (packet, run, prediction, pair, plan_record)))
    require(hashes.get(source_path) == value['source_sha256'])
    require(prediction.get('prediction_sha256') == value['prediction_sha256'] ==
            digest({k:v for k,v in prediction.items() if k != 'prediction_sha256'})
            and prediction.get('pair_id') == value['pair_id']
            and prediction.get('condition') == value['condition'])
    require(pair.get('record_sha256') == digest({k:v for k,v in pair.items() if k != 'record_sha256'})
            and pair.get('pair_id') == value['pair_id'])
    plan = plan_record.get('plan', {})
    require(plan_record.get('sha256') == value['plan_id'] ==
            digest({k:v for k,v in plan_record.items() if k != 'sha256'})
            and pair['contract']['shared_settings_sha256'] == plan['frozen']['shared_settings_sha256'])
    export = run.get('pilot_export', {})
    require(run.get('run_id') == value['run_id'] and all(export.get(k) == value[k]
            for k in ('plan_id', 'pair_id', 'condition', 'prediction_sha256')))
    receipt = value['reservation']
    require(type(receipt) is dict and receipt == receipts.get(receipt.get('reservation_id'))
            and packet.get('response', {}).get('budget_receipt', {}).get('reservation') == receipt)
    request_binding = _request_binding(packet.get('request'))
    require(all(receipt.get(k) == v for k, v in request_binding.items()))
    projection = _project_run(run)
    projection['events'] = [{'stage': 'source_research_plan', 'role': 'unavailable',
                            'response': {'budget_receipt': {'reservation': deepcopy(receipt)}}}]
    return projection


def load_usage_runs(runtime, *, max_files=2500, max_file_bytes=8_000_000, max_total_bytes=128_000_000):
    """Bounded, fixed-layout attribution loading; never recurse arbitrary files.

    Return ``runs`` for usage_report and safe scan counts. Older unlinked receipts
    remain unavailable. Response text, task instructions and source narratives
    are not copied into the projection. No provider IDs are guessed from content.
    """
    if any(type(v) is not int or v < 1 for v in (max_files, max_file_bytes, max_total_bytes)):
        raise ValueError('Positive attribution scan bounds required.')
    root = Path(runtime).resolve()
    projections = []
    scan = {'files_read': 0, 'files_examined': 0, 'files_skipped': 0, 'bytes_read': 0, 'limited': False}
    seen = set()
    cached = {}
    hashes = {}
    def read(path):
        if path in seen:
            return cached.get(path)
        seen.add(path)
        if scan['files_examined'] >= max_files:
            scan['limited'] = True
            return None
        scan['files_examined'] += 1
        try:
            if not path.is_file() or any(p.is_symlink() for p in (path, *path.parents)) or not path.resolve().is_relative_to(root):
                raise ValueError()
            size = path.stat().st_size
            if size > max_file_bytes or scan['bytes_read'] + size > max_total_bytes:
                scan['limited'] = True
                raise ValueError()
            with path.open('rb') as stream:
                raw = stream.read(max_file_bytes + 1)
            if len(raw) > max_file_bytes:
                scan['limited'] = True
                raise ValueError()
            scan['files_read'] += 1
            scan['bytes_read'] += len(raw)
            value = json.loads(raw)
            cached[path] = value if type(value) is dict else None
            hashes[path] = hashlib.sha256(raw).hexdigest()
            return cached[path]
        except (OSError, ValueError, TypeError):
            scan['files_skipped'] += 1
            return None
    for pattern, embedded in (('runs/*.json', False), ('cases/*/stages/*.json', True)):
        for path in sorted(root.glob(pattern)):
            if scan['files_examined'] >= max_files:
                scan['limited'] = True
                break
            value = read(path)
            if value is not None:
                source = value.get('run') if embedded else value
                if embedded and type(source) is dict and not source.get('created_at') and type(value.get('created_at')) is str:
                    source = dict(source, created_at=value['created_at'])
                projection = _project_run(source)
                if projection is not None and projection['events']:
                    projections.append(projection)
    for path in sorted(root.glob('study_learning/*/attempts/*/*-response.json')):
        if scan['files_examined'] >= max_files:
            scan['limited'] = True
            break
        packet = read(path)
        response = packet.get('response') if type(packet) is dict else None
        envelope = response.get('budget_receipt') if type(response) is dict else None
        if type(envelope) is not dict or type(envelope.get('reservation')) is not dict:
            continue
        request = read(path.with_name(path.name.replace('-response.json', '-request.json')))
        if request is None:
            continue
        context = request.get('task', {}).get('context', {}) if type(request.get('task')) is dict else {}
        role = context.get('role', {}) if type(context) is dict else {}
        role = role.get('id') if type(role) is dict else None
        attempt_id = _label(path.parent.name)
        if attempt_id == 'unavailable':
            continue
        projections.append({'run_id': 'learning:' + attempt_id, 'events': [{
            'stage': _label(request.get('stage')),
            'role': role if role in ROLES else _label(request.get('actor')),
            'response': {'budget_receipt': {'reservation': deepcopy(envelope['reservation'])}}}]})
    sidecars = sorted((root / 'usage_tracker/attributions').glob('*.json'))
    if sidecars:
        budget = ExecutionBudget(root / 'execution_budget.json')
        with _LOCK, budget._process_lock():
            state = budget._read()
            budget._journal(state)
            budget._flat_state(state)
            receipts = {budget._receipt(state, i)['reservation_id']: budget._receipt(state, i)
                        for i in range(len(state['reservations']))}
        for path in sidecars:
            try:
                projections.append(_sidecar_projection(read(path), root, read, hashes, receipts))
            except (ValueError, TypeError, KeyError, AttributeError):
                raise ValueError('Usage attribution evidence failed validation.') from None
        scan['attribution_sidecars'] = len(sidecars)
    scan['envelopes_loaded'] = len(projections)
    return {'runs': projections, 'scan': scan}
