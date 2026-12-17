"""Pure study scheduling and honest UI projections; no provider or source access."""
from copy import deepcopy
from .real_cohort import digest


class StudyProtocolError(ValueError):
    pass


def stage_schedule(reports, count=5):
    """Group whole events chronologically, then divide event counts evenly."""
    if type(count) is not int or not 1 <= count <= 20 or type(reports) is not list:
        raise StudyProtocolError('A report list and valid stage count are required.')
    events, seen = {}, set()
    for report in reports:
        rid = report.get('report_id')
        source = report.get('source', {})
        eid, date = source.get('ev_id'), report.get('event_date')
        if not all(type(v) is str and v for v in (rid, eid, date)) or rid in seen:
            raise StudyProtocolError('Reports need unique identities and event dates.')
        seen.add(rid)
        if eid in events and events[eid]['date'] != date:
            raise StudyProtocolError('Reports from an event disagree on its date.')
        event = events.setdefault(eid, {'date': date, 'reports': []})
        event['reports'].append(rid)
    ordered = sorted(events, key=lambda eid: (events[eid]['date'], eid))
    quotient, remainder = divmod(len(ordered), count)
    stages, cursor, cumulative = [], 0, 0
    for index in range(count):
        size = quotient + int(index < remainder)
        eids = ordered[cursor:cursor+size]
        ids = [rid for eid in eids for rid in sorted(events[eid]['reports'])]
        cumulative += len(ids)
        stages.append({'stage': index+1, 'event_count': len(eids), 'report_count': len(ids),
                       'event_ids': eids, 'report_ids': ids, 'cumulative_reports': cumulative,
                       'first_date': events[eids[0]]['date'] if eids else None,
                       'last_date': events[eids[-1]]['date'] if eids else None})
        cursor += size
    return stages


def project_learning(plan, progress, knowledge):
    """Describe only persisted work; no synthetic actors or numerical claims."""
    stages = stage_schedule(plan['reports'])
    completed = set((knowledge or {}).get('processed_report_ids', []))
    for stage in stages:
        stage['completed_reports'] = len(completed.intersection(stage['report_ids']))
        stage['status'] = ('finished' if stage['report_ids'] and stage['completed_reports'] == stage['report_count']
                           else 'empty' if not stage['report_ids'] else 'active' if stage['completed_reports'] else 'waiting')
    events = []
    if knowledge:
        receipt = knowledge['report_receipt']
        events.append({'id': 'learning', 'stage': 'historical_report', 'actor': 'Replay controller',
                       'status': 'completed', 'input': deepcopy(receipt),
                       'output': {'report_id': receipt['report_id']},
                       'rationale': 'A complete assigned report produced this saved checkpoint.'})
        for role, state in knowledge['role_states'].items():
            if state['status'] == 'unchanged_no_selected_reports':
                continue
            events.append({'id': 'learnroles-' + role, 'stage': 'learning_notes', 'actor': role,
                           'status': 'completed', 'input': deepcopy(state['before']),
                           'output': deepcopy(state), 'sources': [deepcopy(receipt)],
                           'rationale': 'Actual saved source-linked historical learning; no model-weight training claim.'})
        events.append({'id': 'notebook', 'stage': 'knowledge_saved', 'actor': 'Knowledge store',
                       'status': 'completed', 'output': {'version_id': knowledge['version_id'],
                       'parent_version_id': knowledge['parent_version_id'], 'processed_report_ids': sorted(completed)}})
        events.append({'id': 'parameters', 'stage': 'table_update', 'actor': 'Table updater',
                       'status': 'unavailable', 'output': {'reason': 'No admitted table-update receipt is attached to this notebook checkpoint.'}})
    if progress.get('current_report_id') and progress.get('status') == 'running':
        events.append({'id': 'current-learning', 'stage': 'learning_notes',
                       'actor': progress.get('current_role') or 'Replay controller', 'status': 'running',
                       'input': {'report_id': progress['current_report_id']}, 'output': None})
    return {'stages': stages, 'events': events, 'projection_sha256': digest({'stages': stages, 'events': events})}
