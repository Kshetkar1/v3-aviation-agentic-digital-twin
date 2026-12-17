"""Explicit, checkpoint-bound admission for experimental lossless transport.

No provider, credentials or production defaults live here. The original plan,
task and source reports remain unchanged. Admission and selection are separate
review actions; a saved record alone never activates the representation.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from .model_contracts import digest
from .learning_prompt_packing import VERSION as PACKING_VERSION, pack, unpack, validate
from .learning_cost_benchmark import validate_manifest, LearningCostBenchmarkRunner
from .real_learning import _notes
from scripts.prepare_learning_cost_benchmark import (
    REPRESENTATION_VERSION, REPRESENTATION_INSTRUCTION, _provider_wire)

VERSION = 'checkpoint_bound_learning_transport_v1'
MAX_RECORD_BYTES = 8_000_000


class LearningTransportError(ValueError):
    pass


def _require(ok, message):
    if not ok:
        raise LearningTransportError(message)


def _same(a, b):
    return json.dumps(a, sort_keys=True, ensure_ascii=False, allow_nan=False) == json.dumps(
        b, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _safe(path):
    result = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (result, *result.parents)),
             'Learning transport paths cannot contain symbolic links.')
    return result


def _id(value, length=64):
    _require(type(value) is str and re.fullmatch('[a-f0-9]{'+str(length)+'}', value) is not None,
             'Invalid learning transport identity.')
    return value


def _seal(value):
    return {**value, 'sha256': digest(value)}


def _verified(value):
    _require(type(value) is dict and value.get('sha256') == digest({k:v for k,v in value.items() if k!='sha256'}),
             'Learning transport record failed its integrity check.')
    return value


def _read(path):
    path = _safe(path)
    _require(path.is_file() and path.stat().st_size <= MAX_RECORD_BYTES,
             'A learning transport dependency is missing or too large.')
    def pairs(items):
        value = {}
        for k,v in items:
            _require(k not in value, 'Learning transport JSON has duplicate keys.')
            value[k] = v
        return value
    try:
        raw = path.read_bytes()
        _require(len(raw)<=MAX_RECORD_BYTES, 'A learning transport dependency exceeds capacity.')
        value = json.loads(raw, object_pairs_hook=pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        digest(value)
    except (ValueError, UnicodeError):
        raise LearningTransportError('A learning transport dependency is not finite JSON.') from None
    _require(type(value) is dict, 'A learning transport dependency must be an object.')
    return value


def _write(path, value, replace=False):
    path = _safe(path)
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True).encode()
    _require(len(raw)<=MAX_RECORD_BYTES, 'Learning transport record exceeds capacity.')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix='.transport-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(),0o600); stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        if replace:
            os.replace(temporary,path)
        else:
            try: os.link(temporary,path)
            except FileExistsError:
                _require(_same(_read(path),value), 'An immutable learning transport record differs.')
    finally:
        Path(temporary).unlink(missing_ok=True)


def _snapshot(learning, plan_id, expected_version=None, *, clean=False):
    plan = learning._plan(plan_id)
    state = learning._state(plan)
    version = learning._knowledge(plan, state['latest_version_id'])
    _require(version is not None and version.get('status') == 'completed',
             'Transport admission needs a completed learning checkpoint.')
    ids = version.get('processed_report_ids')
    _require(type(ids) is list and ids and state['completed_reports'] == len(ids)
             and ids == [r['report_id'] for r in plan['reports'][:len(ids)]]
             and version.get('plan_id') == plan_id and version.get('plan_sha256') == plan['plan_sha256']
             and version.get('model_identity') == plan['model_identity'],
             'The completed checkpoint does not match the original plan, prefix or model.')
    if expected_version is not None:
        _require(version['version_id'] == _id(expected_version), 'The selected starting checkpoint changed.')
    if clean:
        _require(state['status'] in ('completed_batch','learning_complete')
                 and state.get('resume_required') is False and not state.get('unconfirmed_calls')
                 and not learning._unconfirmed(plan),
                 'Finish or reconcile failed, running or uncertain learning before transport admission.')
    return plan, state, version


def _anchor(learning, plan, anchor_id, latest):
    current = latest
    while current is not None:
        ids = current.get('processed_report_ids')
        _require(current.get('status') == 'completed' and type(ids) is list and ids
                 and ids == [r['report_id'] for r in plan['reports'][:len(ids)]]
                 and current.get('model_identity') == plan['model_identity']
                 and current.get('plan_id') == plan['plan_id']
                 and current.get('plan_sha256') == plan['plan_sha256'],
                 'The learning checkpoint lineage changed.')
        entry = plan['reports'][len(ids)-1]
        _require(all(current.get('report_receipt',{}).get(k)==entry.get(k)
                     for k in ('report_id','source','field_sha256')),
                 'The completed checkpoint source receipt changed.')
        if current['version_id'] == anchor_id:
            # The exact completed anchor is immutable and hash-bound in admission.
            # Reopen only descendants and this anchor, not its entire old history.
            return current
        parent = learning._knowledge(plan,current.get('parent_version_id'))
        _require((parent is None and len(ids)==1)
                 or (parent is not None and parent['processed_report_ids'] == ids[:-1]),
                 'The learning checkpoint lineage skips or repeats a report.')
        current = parent
    raise LearningTransportError('The current checkpoint does not descend from the admitted checkpoint.')


def _admission_shape(record):
    _verified(record)
    fields={'schema_version','kind','transport_version','packing_version','instruction_version',
            'created_at','plan_id','plan_sha256','start_version_id','start_completed_reports',
            'completed_prefix_sha256','ordered_reports_sha256','roles','roles_sha256','model_identity',
            'dataset_sha256','benchmark_evidence','review','experimental_only',
            'full_study_accuracy_established','selection_scope','limitations','sha256'}
    _require(set(record)==fields, 'Unexpected learning transport admission fields.')
    _require(record.get('schema_version') == 1 and type(record.get('schema_version')) is int
             and record.get('kind') == 'experimental_learning_transport_admission'
             and record.get('transport_version') == VERSION
             and record.get('packing_version') == PACKING_VERSION
             and record.get('instruction_version') == REPRESENTATION_VERSION,
             'Unknown learning transport admission version.')
    _require(record.get('experimental_only') is True and record.get('full_study_accuracy_established') is False,
             'Experimental admission cannot claim full-study accuracy.')
    _id(record.get('plan_id'),32); _id(record.get('plan_sha256')); _id(record.get('start_version_id'))
    _require(type(record.get('start_completed_reports')) is int and record['start_completed_reports']>0,
             'A nonempty completed prefix is required.')
    _require(type(record['roles']) is list and record['roles']
             and record['roles_sha256']==digest(record['roles']), 'The admitted specialist roster changed.')
    _approval(record['review'])
    return record


def _approval(review):
    _require(type(review) is dict and set(review)=={'reviewer','decision','reason'}
             and review.get('decision')=='approve_experimental_transport'
             and all(type(review[k]) is str and 0<len(review[k].strip())<=10000
                     for k in ('reviewer','reason')),
             'An explicit named experimental transport approval and reason are required.')


def _body_template(body, provider):
    _require(type(body) is dict, 'A complete configured provider body is required.')
    template=deepcopy(body)
    if provider=='openai':
        _require(type(template.get('input')) is str, 'Unexpected configured OpenAI prompt shape.')
        template['input']=None
    elif provider=='anthropic':
        messages=template.get('messages')
        _require(type(messages) is list and len(messages)==1 and type(messages[0]) is dict
                 and messages[0].get('role')=='user' and type(messages[0].get('content')) is str,
                 'Unexpected configured Anthropic prompt shape.')
        messages[0]['content']=None
    else:
        raise LearningTransportError('Unsupported provider in admitted transport.')
    return template


def build(original_task, admission, body_builder):
    """Pure task/body construction; caller resolves the admission before use."""
    _admission_shape(admission)
    _require(callable(body_builder), 'Selected learning transport requires a pure request-body builder.')
    source = deepcopy(original_task)
    _require(type(source) is dict and type(source.get('context')) is dict
             and any(_same(source['context'].get('role'),role) for role in admission['roles']),
             'The learning task role is outside the admitted specialist roster.')
    envelope = validate(pack(source), original_task=source)
    _require(_same(unpack(envelope),source), 'Packed learning task does not restore its exact source.')
    wire_task = {'candidate_representation_instruction': {
        'version':REPRESENTATION_VERSION,'text':REPRESENTATION_INSTRUCTION},
        'task':deepcopy(envelope['packed_task'])}
    original_arg = deepcopy(source); wire_arg = deepcopy(wire_task)
    original_body = body_builder(original_arg)
    _require(_same(original_arg,source), 'Request-body builder changed the original task.')
    _require(_same(_body_template(original_body,admission['model_identity']['provider']),
                   admission['benchmark_evidence']['provider_body_template']),
             'Provider options differ from the reviewed benchmark configuration.')
    body = body_builder(wire_arg)
    _require(_same(wire_arg,wire_task), 'Request-body builder changed the proposed task.')
    measured = _provider_wire({'request':original_body},admission['model_identity'],source,envelope['packed_task'])
    _require(_same(body,measured['candidate_proposed_body']),
             'The configured provider body differs from the reviewed transport representation.')
    receipt = {'schema_version':1,'kind':'learning_transport_request',
        'admission_sha256':admission['sha256'],'plan_id':admission['plan_id'],
        'plan_sha256':admission['plan_sha256'],'start_version_id':admission['start_version_id'],
        'packing_version':PACKING_VERSION,'instruction_version':REPRESENTATION_VERSION,
        'original_task_sha256':digest(source),'wire_task_sha256':digest(wire_task),
        'packing_receipt_sha256':envelope['receipt']['receipt_sha256'],
        'provider_body_sha256':measured['candidate_body_sha256'],
        'provider_body_bytes':measured['candidate_body_bytes']}
    receipt['receipt_sha256'] = digest(receipt)
    return {'original_task':source,'wire_task':wire_task,'body':deepcopy(body),'receipt':receipt}


QUALITY_AXES = {'source_exactness','unsupported_claims','qualifier_retention','conflicts','valid_revisions'}
COMPLETENESS_PASS = {'No material omission identified.',
                     'No material omission identified for these operational lessons.'}


def _quality(benchmark_path, runner_root, bundles, plan, completed_reports):
    model,roles=plan['model_identity'],plan['roles']
    manifest, file_hash = validate_manifest(benchmark_path)
    _require(_same(manifest['model_identity'],model), 'Benchmark and learning-plan model identities differ.')
    _require(type(bundles) is list and len(bundles)==3
             and all(type(b) is dict and set(b)=={'label','package_path','review_path'} for b in bundles)
             and [b['label'] for b in bundles]==[r['label'] for r in manifest['cases']],
             'Supply the three ordered explicit benchmark quality packages and reviews.')
    runner = LearningCostBenchmarkRunner(runner_root)
    result = []
    template=None
    completed={entry['report_id']:entry for entry in plan['reports'][:completed_reports]}
    for row,bundle in zip(manifest['cases'],bundles):
        current_template=_body_template(row['baseline_saved_response']['request'],model['provider'])
        if template is None:
            template=current_template
        _require(_same(template,current_template),
                 'The three benchmark requests used different provider options.')
        status = runner.status(benchmark_path,row['label'])
        _require(status.get('acceptance_status')=='accepted' and status.get('status')=='completed_candidate',
                 'Each benchmark candidate needs a saved source-valid accepted result.')
        response = _verified(_read(status['response_path']))
        package = _verified(_read(bundle['package_path']))
        review = _verified(_read(bundle['review_path']))
        context = row['original_task']['context']
        for source in row['source_reports']:
            entry=completed.get(source['report_id'])
            _require(entry is not None and entry.get('report_sha256')==source['report_sha256'],
                     'Benchmark sources must be exact already-completed reports from the admitted plan.')
        _require(all(note.get('report_id') in completed
                     for note in context['prior_specialist_knowledge']['notes']),
                 'Benchmark prior notes refer to reports outside the completed plan prefix.')
        _require(any(_same(context.get('role'),role) for role in roles),
                 'A benchmark specialist role is outside the original learning roster.')
        _require(_same(package.get('source_reports'),context['complete_historical_reports'])
                 and _same(package.get('existing_notes'),context['prior_specialist_knowledge']),
                 'Blind quality package uses different current reports or prior notes.')
        scope = package.get('evaluation_scope')
        _require(type(scope) is dict and set(scope)=={'specialist_role','original_instructions','original_output_schema','scope_note'}
                 and _same(scope['specialist_role'],context['role'])
                 and _same(scope['original_instructions'],row['original_task']['instructions'])
                 and _same(scope['original_output_schema'],row['original_task']['output_schema'])
                 and type(scope['scope_note']) is str and bool(scope['scope_note'].strip()),
                 'Blind quality review does not preserve the original role and output scope.')
        pair = package.get('responses')
        _require(type(pair) is dict and set(pair)=={'A','B'}, 'Blind review needs both opaque response labels.')
        baseline,candidate = row['baseline_saved_response']['data'], response['packet']['data']
        _require(row['baseline_saved_response'].get('response',{}).get('scripted') is not True,
                 'Invented baseline responses cannot admit live learning transport.')
        _notes(baseline,context['complete_historical_reports'])
        _require(all(revision['previous_note_id'] in context['prior_note_ids']
                     for revision in baseline.get('revisions',[])),
                 'A baseline revision uses an unsupported prior note identity.')
        _require((_same(pair['A'],baseline) and _same(pair['B'],candidate))
                 or (_same(pair['B'],baseline) and _same(pair['A'],candidate)),
                 'Blind review responses differ from the exact saved baseline and candidate.')
        axes = review.get('axes')
        _require(type(package.get('review_axes')) is list and set(package['review_axes'])==QUALITY_AXES,
                 'The blind quality package uses different review axes.')
        _require(review.get('schema_version')==1 and type(review.get('schema_version')) is int
                 and review.get('package_sha256')==package['sha256']
                 and review.get('approved_for_production') is False
                 and type(review.get('review_type')) is str and review['review_type'].strip()
                 and type(axes) is dict and set(axes)==QUALITY_AXES
                 and all(type(v) is dict and v=={'A':'pass','B':'pass'} for v in axes.values())
                 and type(review.get('within_role_completeness')) is str
                 and review['within_role_completeness'] in COMPLETENESS_PASS
                 and review.get('material_difference')=='Neither response materially worse on this example.',
                 'All source-grounded quality axes and within-role comparisons must pass the exact package.')
        result.append({'label':row['label'],'candidate_id':status['candidate_id'],
            'source_reports_sha256':digest(row['source_reports']),
            'package_path':str(_safe(bundle['package_path'])),'package_sha256':package['sha256'],
            'review_path':str(_safe(bundle['review_path'])),'review_sha256':review['sha256'],
            'accepted_response_sha256':response['sha256'],
            'specialist_role_sha256':digest(context['role'])})
    return {'benchmark_path':str(_safe(benchmark_path)), 'benchmark_sha256':manifest['sha256'],
            'benchmark_file_sha256':file_hash,'runner_root':str(_safe(runner_root)),
            'provider_body_template':template,'quality_evidence':result}


class LearningTransportStore:
    def __init__(self, root):
        self.root = _safe(root)

    def _record(self, identity):
        return _safe(self.root/'admissions'/(_id(identity)+'.json'))

    def create(self, learning, plan_id, *, expected_start_version_id, benchmark_path,
               benchmark_runner_root, quality_evidence, review):
        """Save reviewed experimental admission without selecting or changing a plan."""
        _id(plan_id,32)
        _approval(review)
        with learning._lock(plan_id):
            plan,state,version = _snapshot(learning,plan_id,expected_start_version_id,clean=True)
            _anchor(learning,plan,version['version_id'],version)
            evidence = _quality(benchmark_path,benchmark_runner_root,quality_evidence,plan,len(version['processed_report_ids']))
            record = _seal({'schema_version':1,'kind':'experimental_learning_transport_admission',
                'transport_version':VERSION,'packing_version':PACKING_VERSION,
                'instruction_version':REPRESENTATION_VERSION,
                'created_at':datetime.now(timezone.utc).isoformat(),
                'plan_id':plan_id,'plan_sha256':plan['plan_sha256'],
                'start_version_id':version['version_id'],'start_completed_reports':len(version['processed_report_ids']),
                'completed_prefix_sha256':digest(version['processed_report_ids']),
                'ordered_reports_sha256':digest(plan['reports']), 'roles_sha256':digest(plan['roles']),
                'roles':deepcopy(plan['roles']),
                'model_identity':deepcopy(plan['model_identity']), 'dataset_sha256':digest(plan['dataset']),
                'benchmark_evidence':evidence,'review':deepcopy(review),'experimental_only':True,
                'full_study_accuracy_established':False,
                'selection_scope':'Lossless reference representation only; existing bounded prior-note selection stays unchanged.',
                'limitations':['Three reviewed benchmark requests do not establish full-study accuracy or universal cost savings.',
                               'Per-request source, ID, schema, body-capacity and budget checks remain required.']})
            _write(self._record(record['sha256']),record)
            return deepcopy(record)

    def get(self, learning, admission_id):
        record = _admission_shape(_read(self._record(admission_id)))
        _require(record['sha256']==admission_id, 'Admission filename differs from its content.')
        plan,state,latest = _snapshot(learning,record['plan_id'])
        anchor = _anchor(learning,plan,record['start_version_id'],latest)
        _require(record['plan_sha256']==plan['plan_sha256']
                 and record['ordered_reports_sha256']==digest(plan['reports'])
                 and record['roles_sha256']==digest(plan['roles'])
                 and _same(record['model_identity'],plan['model_identity'])
                 and record['dataset_sha256']==digest(plan['dataset'])
                 and record['start_completed_reports']==len(anchor['processed_report_ids'])
                 and record['completed_prefix_sha256']==digest(anchor['processed_report_ids']),
                 'Admission no longer matches the original learning plan or completed prefix.')
        evidence = record['benchmark_evidence']
        bundles = [{k:b[k] for k in ('label','package_path','review_path')} for b in evidence['quality_evidence']]
        fresh = _quality(evidence['benchmark_path'],evidence['runner_root'],bundles,plan,record['start_completed_reports'])
        _require(_same(fresh,evidence), 'Admitted benchmark or quality evidence changed.')
        return deepcopy(record)

    def select(self, learning, plan_id, admission_id, *, expected_start_version_id):
        """Select explicitly under the original controller lock; retain selection history."""
        _id(plan_id,32)
        with learning._lock(plan_id):
            plan,state,version = _snapshot(learning,plan_id,expected_start_version_id,clean=True)
            record = self.get(learning,admission_id)
            _require(record['plan_id']==plan_id and record['start_version_id']==version['version_id'],
                     'A transport can only be selected at its exact admitted completed checkpoint.')
            selected_path = _safe(self.root/'selected'/(plan_id+'.json'))
            previous = _verified(_read(selected_path)) if selected_path.exists() else None
            selection = _seal({'schema_version':1,'kind':'learning_transport_selection',
                'plan_id':plan_id,'plan_sha256':plan['plan_sha256'],'admission_sha256':admission_id,
                'start_version_id':version['version_id'],'previous_selection_sha256':previous['sha256'] if previous else None,
                'selected_at':datetime.now(timezone.utc).isoformat()})
            _write(self.root/'selections'/(selection['sha256']+'.json'),selection)
            _write(selected_path,selection,replace=True)
            return deepcopy(selection)

    def resolve(self, learning, plan_id):
        """Read-only; caller may already hold the source controller lock."""
        _id(plan_id,32)
        path = _safe(self.root/'selected'/(plan_id+'.json'))
        if not path.exists():
            return None
        selection = _verified(_read(path))
        _require(selection.get('kind')=='learning_transport_selection' and selection.get('schema_version')==1
                 and selection.get('plan_id')==plan_id,
                 'The selected transport belongs to another plan or version.')
        archived = _verified(_read(self.root/'selections'/(selection['sha256']+'.json')))
        _require(_same(archived,selection), 'The selected transport is not its immutable history record.')
        record = self.get(learning,selection['admission_sha256'])
        _require(record['plan_id']==plan_id and record['plan_sha256']==selection.get('plan_sha256')
                 and record['start_version_id']==selection.get('start_version_id'),
                 'The selected transport admission differs from its checkpoint.')
        return record

    def list_records(self, learning, plan_id):
        """Safe version metadata, without reports, note text or reviewer prose."""
        _id(plan_id,32)
        records=[]
        for path in sorted((self.root/'admissions').glob('*.json')):
            record = _admission_shape(_read(path))
            if record['plan_id']!=plan_id:
                continue
            record=self.get(learning,path.stem)
            records.append({k:deepcopy(record[k]) for k in ('sha256','plan_id','plan_sha256',
                'start_version_id','start_completed_reports','created_at','transport_version',
                'packing_version','instruction_version','experimental_only','selection_scope','limitations')})
        selected=self.resolve(learning,plan_id)
        return {'records':records,'selected_admission_sha256':selected['sha256'] if selected else None}
