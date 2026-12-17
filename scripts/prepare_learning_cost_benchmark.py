"""Prepare a private, offline comparison of three saved learning requests.

No provider is imported or called. Explicit input paths only; no dataset scan,
active-plan change, automatic retry or production adoption occurs here.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LABELS = ('short', 'long', 'context-heavy')
MAX_INPUT_BYTES = 8_000_000
MAX_MANIFEST_BYTES = 64_000_000
# Versioned offline capacity check matching the current application's HTTP encoder.
# No provider module is imported by this preparation tool.
MAX_PROVIDER_WIRE_BYTES = 400_000
REPRESENTATION_VERSION = 'prior_note_reference_instruction_v1'
REPRESENTATION_INSTRUCTION = (
    'In task.context.prior_note_ids, each value is a zero-based index into '
    'task.context.prior_specialist_knowledge.notes. Resolve that index to read '
    'the complete, unchanged prior note. The map keys are the original prior '
    'note IDs. When returning a revision, previous_note_id must be that map '
    'KEY exactly; never return an array index or invent a new ID. Preserve all '
    'original task instructions, quotations, qualifiers, sources and conflicts.'
)


class BenchmarkPreparationError(ValueError):
    pass


def _require(ok, message):
    if not ok:
        raise BenchmarkPreparationError(message)


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                             ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _safe_path(value):
    path = Path(value).absolute()
    _require(not any(item.is_symlink() for item in (path, *path.parents)), 'Benchmark paths cannot use symbolic links.')
    return path


def _object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, 'An input JSON object contains duplicate keys.')
        result[key] = value
    return result


def _read(path):
    path = _safe_path(path)
    _require(path.is_file() and path.stat().st_size <= MAX_INPUT_BYTES, 'A selected input is unavailable or exceeds capacity.')
    raw = path.read_bytes()
    _require(len(raw) <= MAX_INPUT_BYTES, 'A selected input changed size beyond capacity.')
    try:
        value = json.loads(raw, object_pairs_hook=_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
    except (ValueError, UnicodeError):
        raise BenchmarkPreparationError('A selected input is not valid finite, unambiguous JSON.') from None
    _require(type(value) is dict, 'Each input must be a saved JSON object.')
    return value, {'path': str(path), 'file_sha256': sha256(raw).hexdigest(), 'bytes': len(raw)}


def _identity(value):
    _require(type(value) is dict and set(value) == {'actor', 'provider', 'model_id'}
             and all(type(v) is str and v.strip() and len(v) <= 200 for v in value.values()),
             'A saved request must declare its exact actor, provider and model identity.')
    return deepcopy(value)


def _quality_checklist():
    return {
        'status': 'not_run',
        'judgments': ['pass', 'fail', 'inconclusive'],
        'reviewer_view': 'Present original and candidate responses under opaque randomized labels. Do not disclose packing method, cost, latency or which response is the saved baseline until judgments are locked.',
        'reference': 'The same complete current report and prior notes, with source identity, are the reference for both responses. Do not consult held-out test cases.',
        'axes': [
            {'id': 'source_exactness', 'rule': 'Every supporting quotation is exact in its identified report field; no invented observations, sources or numerical facts.'},
            {'id': 'qualifier_retention', 'rule': 'Preserve limitations, attribution, missingness and uncertainty; a historical example is not a universal rule.'},
            {'id': 'useful_retention', 'rule': 'Preserve useful existing notes and source identities; omissions or duplicate notes must not masquerade as learning.'},
            {'id': 'conflicts', 'rule': 'Retain contradictions and their sources; do not silently choose the more confident account.'},
            {'id': 'revisions', 'rule': 'Each revision names a supplied prior note ID, a valid replacement and a source-supported reason; unrelated prior notes are not deleted.'}
        ],
        'strict_success_assertions': [
            'Every revision.previous_note_id is a string exactly present among original task.context.prior_note_ids keys; numeric indexes and invented IDs fail.',
            'Both responses pass the same original learning-output schema and source-quotation checks; successful JSON alone is insufficient.',
            'Candidate input unpacks to the exact original task; complete current reports and full prior notes are unchanged.'
        ],
        'adoption_rule': 'Preparation is not approval. Require lossless input restoration, no failed quality axis, reviewed inconclusive judgments, and measured real usage before considering a separate production change.',
        'cost_rule': 'Record real input/output usage and pricing separately after authorized runs. JSON byte savings are not token savings, billed cost, model quality or a guarantee of lower cost.',
        'limitations': ['The baseline is one previously saved output, not a deterministic expectation.',
                        'A three-request benchmark cannot establish full-study quality, accuracy or population-level savings.']
    }


def _provider_wire(baseline, identity, task, candidate):
    """Measure a proposed body without importing an executor or making calls."""
    body = baseline.get('request')
    _require(type(body) is dict and body.get('model') == identity['model_id'],
             'The saved provider request body must match the requested model.')
    family = identity['provider']
    if family == 'openai':
        _require(type(body.get('input')) is str, 'Unsupported saved OpenAI prompt shape.')
        prompt = body['input']
    elif family == 'anthropic':
        messages = body.get('messages')
        _require(type(messages) is list and len(messages) == 1 and type(messages[0]) is dict
                 and messages[0].get('role') == 'user' and type(messages[0].get('content')) is str,
                 'Unsupported saved Anthropic prompt shape.')
        prompt = messages[0]['content']
    else:
        raise BenchmarkPreparationError('Unsupported saved provider family for offline wire measurement.')
    try:
        decoded = json.loads(prompt, object_pairs_hook=_object,
                             parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError):
        raise BenchmarkPreparationError('Saved provider prompt is not a valid complete task.') from None
    _require(decoded == task, 'Saved provider prompt differs from the controller task.')
    proposed = deepcopy(body)
    proposed_prompt = json.dumps({'candidate_representation_instruction': {
        'version': REPRESENTATION_VERSION, 'text': REPRESENTATION_INSTRUCTION},
        'task': candidate}, ensure_ascii=False, allow_nan=False)
    if family == 'openai':
        proposed['input'] = proposed_prompt
    else:
        proposed['messages'][0]['content'] = proposed_prompt
    original_wire = json.dumps(body, allow_nan=False).encode('utf-8')
    candidate_wire = json.dumps(proposed, allow_nan=False).encode('utf-8')
    _require(max(len(original_wire), len(candidate_wire)) <= MAX_PROVIDER_WIRE_BYTES,
             'A complete saved or proposed provider body exceeds offline wire capacity; no truncation occurred.')
    return {'measurement_version': 'v3_json_http_encoder_v1',
            'limit_bytes': MAX_PROVIDER_WIRE_BYTES,
            'baseline_body': deepcopy(body), 'candidate_proposed_body': proposed,
            'baseline_body_sha256': sha256(original_wire).hexdigest(),
            'candidate_body_sha256': sha256(candidate_wire).hexdigest(),
            'baseline_body_bytes': len(original_wire), 'candidate_body_bytes': len(candidate_wire),
            'baseline_prompt_sha256': sha256(prompt.encode('utf-8')).hexdigest(),
            'candidate_prompt_sha256': sha256(proposed_prompt.encode('utf-8')).hexdigest(),
            'baseline_prompt_task_matches_controller': True,
            'note': 'Saved body serialization is reproduced with the current HTTP encoder; historical raw network bytes were not captured. Candidate body is a proposal only.'}


def prepare_benchmark(cases, output_path):
    """Save one immutable proposal from explicit saved request/response pairs.

    cases: [{label, request_path, response_path}], exactly short/long/context-heavy.
    Packing is experimental and opt-in; this function never changes a live task.
    """
    from v3.learning_prompt_packing import VERSION, pack, unpack, validate

    _require(type(cases) is list and len(cases) == len(LABELS)
             and all(type(c) is dict and set(c) == {'label', 'request_path', 'response_path'} for c in cases)
             and all(type(c['label']) is str for c in cases)
             and {c['label'] for c in cases} == set(LABELS),
             'Supply exactly three distinct labeled pairs: short, long and context-heavy.')
    path = _safe_path(output_path)
    _require('runtime' in path.parts and path.suffix == '.json', 'Benchmark manifests must be private JSON artifacts under runtime/.')
    _require(not path.exists(), 'Refusing to overwrite an existing benchmark manifest.')
    rows, common_identity, seen_requests, seen_tasks = [], None, set(), set()
    indexed = {c['label']: c for c in cases}
    for label in LABELS:
        case = indexed[label]
        request, request_file = _read(case['request_path'])
        baseline, response_file = _read(case['response_path'])
        request_path, response_path = Path(request_file['path']), Path(response_file['path'])
        _require(request_path.name.endswith('-request.json') and response_path.name.endswith('-response.json')
                 and request_path.parent == response_path.parent
                 and request_path.name.removesuffix('-request.json') == response_path.name.removesuffix('-response.json'),
                 'A baseline response must be the matching saved request call, in the same directory.')
        _require(request_file['file_sha256'] not in seen_requests, 'Choose three distinct saved requests.')
        seen_requests.add(request_file['file_sha256'])
        _require(request.get('stage') == 'historical_learning' and type(request.get('task')) is dict,
                 'Each benchmark input must be an already saved historical-learning request.')
        task_hash = _digest(request['task'])
        _require(task_hash not in seen_tasks, 'Choose three distinct logical learning tasks, not repeat attempts.')
        seen_tasks.add(task_hash)
        identity = _identity(request.get('model_identity'))
        _require(request.get('actor') == identity['actor'], 'The saved request actor differs from its model identity.')
        if common_identity is None:
            common_identity = identity
        _require(identity == common_identity, 'All benchmark requests must use the same saved model identity.')
        context = request['task'].get('context')
        _require(type(context) is dict and type(context.get('complete_historical_reports')) is list
                 and bool(context['complete_historical_reports']), 'A complete saved historical-report task is required.')
        _require(type(baseline.get('data')) is dict and type(baseline['data'].get('notes')) is list
                 and type(baseline['data'].get('limitations')) is list and type(baseline.get('response')) is dict
                 and type(baseline['response'].get('model')) is str and bool(baseline['response']['model'].strip()),
                 'Each baseline needs its saved learning response and served-model receipt.')
        envelope = validate(pack(deepcopy(request['task'])), original_task=request['task'])
        _require(unpack(envelope) == request['task'], 'Candidate packing did not restore the exact original learning task.')
        candidate = envelope['packed_task']
        wire = _provider_wire(baseline, identity, request['task'], candidate)
        source_hashes = [{'report_id': report.get('report_id'), 'report_sha256': _digest(report)}
                         for report in context['complete_historical_reports'] if type(report) is dict]
        _require(len(source_hashes) == len(context['complete_historical_reports'])
                 and all(type(r['report_id']) is str and r['report_id'] for r in source_hashes),
                 'Every supplied historical report needs its saved report identity.')
        rows.append({'label': label, 'request_file': request_file, 'baseline_response_file': response_file,
                     'model_identity': identity, 'actor': request['actor'], 'stage': request['stage'],
                     'source_reports': source_hashes,
                     'original_request': request, 'original_task': deepcopy(request['task']),
                     'candidate_task': deepcopy(candidate), 'packing': envelope,
                     'provider_wire': wire,
                     'baseline_saved_response': baseline,
                     'baseline_quality_status': 'unverified_saved_response_not_an_accepted_quality_standard',
                     'baseline_served_model': baseline['response']['model'],
                     'baseline_saved_usage': deepcopy(baseline['response'].get('usage')),
                     'candidate_response': None, 'candidate_usage': None, 'quality_review': None,
                     'request_pair_binding_sha256': _digest({'request_file_sha256':request_file['file_sha256'],
                                                            'response_file_sha256':response_file['file_sha256']}),
                     'comparison_status': 'prepared_only_not_run', 'restoration_verified': True})
    value = {'schema_version': 2, 'kind': 'offline_learning_cost_benchmark',
             'created_at': datetime.now(timezone.utc).isoformat(), 'packing_version': VERSION,
             'candidate_representation_instruction': {'version': REPRESENTATION_VERSION,
                                                       'text': REPRESENTATION_INSTRUCTION},
             'model_identity': common_identity, 'provider_calls': 0, 'approved_for_production': False,
             'active_plan_changed': False, 'dataset_changed': False, 'cases': rows,
             'quality_checklist': _quality_checklist(),
             'cost_status': 'No new model usage or billing measured; saved baseline usage is reproduced only.',
             'selection_scope': 'Caller-provided already-used requests; labels do not assert statistically representative size strata.'}
    value['sha256'] = _digest(value)
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2).encode()
    _require(len(raw) <= MAX_MANIFEST_BYTES, 'The private benchmark manifest exceeds capacity.')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _safe_path(path)
    fd, temporary = tempfile.mkstemp(prefix='.benchmark-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), 0o600); stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise BenchmarkPreparationError('Refusing to overwrite an existing benchmark manifest.') from None
    finally:
        Path(temporary).unlink(missing_ok=True)
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', action='append', nargs=3, metavar=('LABEL', 'REQUEST', 'RESPONSE'), required=True,
                        help='Repeat for short, long and context-heavy saved request/response paths.')
    parser.add_argument('--output', required=True, help='New private manifest JSON path under runtime/.')
    args = parser.parse_args(argv)
    try:
        value = prepare_benchmark([dict(zip(('label','request_path','response_path'), row)) for row in args.case], args.output)
    except (BenchmarkPreparationError, OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({'manifest_path': str(Path(args.output).absolute()), 'sha256': value['sha256'],
                      'cases': len(value['cases']), 'provider_calls': 0, 'approved_for_production': False}))


if __name__ == '__main__':
    main()
