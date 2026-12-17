"""Read numeric usage events from explicitly selected local Codex logs only."""
import json
import re
from pathlib import Path

FIELDS = ('input_tokens', 'cached_input_tokens', 'cache_write_input_tokens',
          'output_tokens', 'reasoning_output_tokens', 'total_tokens')


def _counts(value):
    if type(value) is not dict:
        return None
    if not {'input_tokens', 'output_tokens', 'total_tokens'} <= set(value):
        return None
    result = {k: value.get(k) for k in FIELDS}
    if any((v is not None and (type(v) is not int or v < 0)) for v in result.values()):
        return None
    if any(type(result[k]) is not int for k in ('input_tokens', 'output_tokens', 'total_tokens')):
        return None
    if (result['input_tokens'] + result['output_tokens'] != result['total_tokens']
            or (result['cached_input_tokens'] is not None and result['cached_input_tokens'] > result['input_tokens'])
            or (result['reasoning_output_tokens'] is not None and result['reasoning_output_tokens'] > result['output_tokens'])):
        return None
    return result


def session_usage(runtime, *, allowed_root=None):
    result = {'status': 'unavailable', 'sessions': [], 'billing_verified': False,
              'limitations': ['Local conversation logs are separate from application API receipts.',
                             'Child agents, other chats and missing log history are not included.',
                             'Cached input is part of input; reasoning is part of output.',
                             'No dollar charge can be inferred from these token counts.']}
    config = Path(runtime) / 'usage_tracker' / 'session_sources.json'
    if (not config.is_file() or any(p.is_symlink() for p in (config, *config.parents))
            or config.stat().st_size > 16000):
        return result
    root = (Path(allowed_root) if allowed_root else Path.home() / '.codex' / 'sessions').resolve()
    try:
        sources = json.loads(config.read_text())['sources']
        if type(sources) is not list or len(sources) > 8:
            return result
    except (OSError, ValueError, KeyError):
        return result
    for source in sources:
        try:
            path = Path(source['path'])
            if any(p.is_symlink() for p in (path, *path.parents)) or not path.resolve().is_relative_to(root):
                continue
            with path.open('rb') as stream:
                size = stream.seek(0, 2)
                start = max(0, size - 4_000_000)
                stream.seek(start)
                lines = stream.read().splitlines()
            if start:
                lines = lines[1:]
            events = []
            for line in lines:
                if b'"token_count"' not in line or len(line) > 200_000:
                    continue
                try:
                    record = json.loads(line)
                    payload = record.get('payload', {})
                    if record.get('type') != 'event_msg' or payload.get('type') != 'token_count':
                        continue
                    info = payload.get('info') or {}
                    total = _counts(info.get('total_token_usage'))
                    if total is None or (events and events[-1]['total'] == total):
                        continue
                    stamp = record.get('timestamp')
                    stamp = stamp if type(stamp) is str and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})', stamp) else None
                    events.append({'timestamp': stamp,
                                   'total': total, 'last_request': _counts(info.get('last_token_usage'))})
                except (ValueError, TypeError, AttributeError):
                    continue
            if events:
                latest = events[-1]
                intervals = []
                for previous, current in zip(events, events[1:]):
                    delta = {k: current['total'][k] - previous['total'][k]
                             if current['total'][k] is not None and previous['total'][k] is not None else None
                             for k in FIELDS}
                    if _counts(delta) is not None:
                        intervals.append({'timestamp': current['timestamp'], 'tokens': delta})
                result['sessions'].append({'label': 'Current Codex conversation',
                    'updated_at': latest['timestamp'], 'cumulative_tokens': latest['total'],
                    'last_request_tokens': latest['last_request'], 'recent_intervals': intervals[-20:],
                    'coverage': 'Selected local log only; recent intervals may be incomplete',
                    'estimated_cost_usd': None})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if result['sessions']:
        result['status'] = 'partial'
    return result
