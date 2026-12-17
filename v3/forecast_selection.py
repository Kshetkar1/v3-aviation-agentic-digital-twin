"""Draft-only early-input and target-commitment receipts.

No registry becomes active, no source/model approval is issued, and no provider
or outcome loader is available here. Dependencies record the supplied inputs;
hashes and a timestamp alone do not prove outcome-blind human/model behavior.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import re

from .learning_transport import _read, _write, _safe
from .model_contracts import digest
from .prognosis_review import _source, _task, validate_source_window


class ForecastSelectionError(ValueError):
    pass


def _require(test, message):
    if not test:
        raise ForecastSelectionError(message)


def _text(value, maximum=10000):
    return type(value) is str and 0 < len(value.strip()) <= maximum


def _id(value):
    _require(type(value) is str and re.fullmatch('[a-f0-9]{64}', value), 'Invalid draft receipt identity.')
    return value


def _same(left, right):
    return digest(left) == digest(right)


def _record(kind, data):
    value = {'schema_version': 1, 'kind': kind, 'data': deepcopy(data),
             'approved': False, 'execution_eligible': False,
             'exposure_assessment': 'not_attested'}
    return {**value, 'sha256': digest(value)}


def _validate_record(value, kind):
    _require(type(value) is dict and set(value) == {'schema_version', 'kind', 'data',
        'approved', 'execution_eligible', 'exposure_assessment', 'sha256'}, 'Invalid draft receipt schema.')
    _require(type(value['schema_version']) is int and value['schema_version'] == 1
             and value['kind'] == kind and type(value['data']) is dict
             and value['approved'] is False and value['execution_eligible'] is False
             and value['exposure_assessment'] == 'not_attested',
             'Draft receipts cannot approve execution or attest independence.')
    _require(value['sha256'] == digest({k:v for k,v in value.items() if k != 'sha256'}),
             'Draft receipt integrity differs.')
    return value


PROTOCOL_FIELDS = {'family_id', 'question', 'forecast_event', 'forecast_horizon',
                   'population', 'entry_rule', 'cutoff_rule', 'unknown_rule', 'provenance'}
REVIEW_FIELDS = {'reviewer', 'scope', 'timing_basis', 'identity_checked',
                 'timing_checked', 'outcome_leakage_checked'}


def _protocol(data):
    _require(type(data) is dict and set(data) == PROTOCOL_FIELDS,
             'Supply the complete draft family definition, without approval fields.')
    _require(all(_text(data[k]) for k in PROTOCOL_FIELDS - {'provenance'})
             and type(data['provenance']) is list and 1 <= len(data['provenance']) <= 20
             and all(_text(x, 2000) for x in data['provenance']),
             'Draft rules require explicit meanings and bounded provenance references.')


def _review(data):
    _require(type(data) is dict and set(data) == REVIEW_FIELDS
             and all(_text(data[k]) for k in ('reviewer', 'scope', 'timing_basis'))
             and all(type(data[k]) is bool for k in REVIEW_FIELDS - {'reviewer', 'scope', 'timing_basis'}),
             'Record explicit draft curator checks; they do not approve execution.')


def _source_metadata(source, study):
    """Only scalar identity metadata may cross into the early-only packet."""
    identity = source['source']
    _require(_text(study.get('study_id'), 128)
             and _text(identity.get('source_archive'), 2000)
             and type(identity.get('source_sha256')) is str
             and re.fullmatch('[a-f0-9]{64}', identity['source_sha256']) is not None
             and type(identity.get('aircraft_key')) in (str, int)
             and _text(str(identity['aircraft_key']), 160),
             'Source identity must contain bounded scalar metadata and a SHA256 hash.')


class ForecastSelectionStore:
    def __init__(self, root):
        self.root = _safe(root)

    def _path(self, kind, identity):
        _require(kind in {'protocols', 'releases', 'packets', 'commitments', 'commitment_bindings'},
                 'Unknown draft receipt kind.')
        return _safe(self.root / kind / (_id(identity) + '.json'))

    def _get(self, kind, identity):
        value = _validate_record(_read(self._path(kind, identity)), kind)
        expected = value['data'].get('packet_id') if kind == 'commitment_bindings' else value['sha256']
        _require(expected == identity, 'Draft receipt filename or dependency differs.')
        return value

    def _save(self, kind, data):
        value = _record(kind, data)
        _write(self._path(kind, value['sha256']), value)
        return deepcopy(value)

    def save_protocol_draft(self, payload):
        _protocol(payload)
        return self._save('protocols', payload)

    def _get_protocol(self, identity):
        record = self._get('protocols', identity)
        _protocol(record['data'])
        return record

    def save_early_release_draft(self, protocol_id, study, source, source_window, review):
        """Curator-only input: reuse the trusted two-field source supplied by caller."""
        protocol = self._get_protocol(protocol_id)
        _source(study, source)
        _source_metadata(source, study)
        _review(review)
        rule = protocol['data']
        _require(study['question'] == rule['question']
                 and study.get('forecast_horizon') == {'kind': 'event', 'description': rule['forecast_horizon']},
                 'The draft family question or horizon differs from this study.')
        text = validate_source_window(source, source_window)
        projection = {'study_id': study['study_id'], 'study_config_sha256': study['config_sha256'],
            'task_id': source['task_id'], 'source': deepcopy(source['source']),
            'source_material_sha256': source['sha256'], 'source_window': deepcopy(source_window),
            'source_field_sha256': source['field_sha256'][source_window['field']],
            'observation_text': text, 'protocol_id': protocol_id}
        projection['sha256'] = digest(projection)
        return self._save('releases', {'projection': projection, 'private_review': review})

    def _early(self, identity, study, source):
        record = self._get('releases', identity)
        _require(set(record['data']) == {'projection', 'private_review'}, 'Invalid draft release contents.')
        _review(record['data']['private_review'])
        value = record['data']['projection']
        keys = {'study_id', 'study_config_sha256', 'task_id', 'source', 'source_material_sha256',
                'source_window', 'source_field_sha256', 'observation_text', 'protocol_id', 'sha256'}
        _require(type(value) is dict and set(value) == keys
                 and value['sha256'] == digest({k:v for k,v in value.items() if k != 'sha256'}),
                 'Invalid early-only projection.')
        _source(study, source)
        _source_metadata(source, study)
        _require(value['study_id'] == study['study_id']
                 and value['study_config_sha256'] == study['config_sha256']
                 and value['task_id'] == source['task_id'] and _same(value['source'], source['source'])
                 and value['source_material_sha256'] == source['sha256']
                 and value['source_field_sha256'] == source['field_sha256'][value['source_window']['field']]
                 and value['observation_text'] == validate_source_window(source, value['source_window']),
                 'The early release source, identity or window changed.')
        return deepcopy(value)

    def selector_packet(self, protocol_id, release_id, *, study, source):
        """Return only the exact early release and draft rule; never curator prose."""
        protocol = self._get_protocol(protocol_id)
        early = self._early(release_id, study, source)
        _require(early['protocol_id'] == protocol_id, 'Release belongs to another draft family.')
        return self._save('packets', {'protocol_id': protocol_id, 'release_id': release_id,
                                     'protocol': protocol['data'], 'early': early})

    def _validated_packet(self, identity, study, source):
        record = self._get('packets', identity)
        data = record['data']
        _require(set(data) == {'protocol_id', 'release_id', 'protocol', 'early'}, 'Unexpected selector input.')
        protocol = self._get_protocol(data['protocol_id'])
        early = self._early(data['release_id'], study, source)
        _require(early['protocol_id'] == data['protocol_id'], 'Release belongs to another draft family.')
        current = _record('packets', {'protocol_id': data['protocol_id'], 'release_id': data['release_id'],
                                      'protocol': protocol['data'], 'early': early})
        _require(_same(current, record), 'Selector packet no longer matches its recorded dependencies.')
        return record

    @staticmethod
    def _decision(value, early_text):
        _require(type(value) is dict and set(value) == {'status', 'reason', 'selector', 'evidence_quotes'}
                 and value['status'] in {'eligible', 'unclear', 'unavailable'}
                 and _text(value['reason']) and _text(value['selector'], 500)
                 and type(value['evidence_quotes']) is list and len(value['evidence_quotes']) <= 10
                 and all(_text(q, 2000) and q in early_text for q in value['evidence_quotes']),
                 'A draft decision must cite only its supplied early text.')
        _require(value['status'] != 'eligible' or bool(value['evidence_quotes']),
                 'An eligible declaration needs an exact early-text quote.')

    def commit_draft(self, packet_id, task, decision, *, study, source):
        packet = self._validated_packet(packet_id, study, source)
        data = packet['data']; rule = data['protocol']
        normalized, task_hash = _task(study, task)
        _require(task['forecast_event'] == rule['forecast_event']
                 and task['observation_cutoff'] == rule['cutoff_rule'],
                 'The proposed event or cutoff differs from the fixed draft family.')
        self._decision(decision, data['early']['observation_text'])
        content = {'packet_id': packet_id, 'protocol_id': data['protocol_id'],
                   'release_id': data['release_id'], 'task': normalized, 'task_sha256': task_hash,
                   'decision': deepcopy(decision)}
        binding_path = self._path('commitment_bindings', packet_id)
        if binding_path.exists():
            old = self.get_commitment(packet_id, study=study, source=source)
            _require(_same({k:v for k,v in old['data'].items() if k != 'committed_at'}, content),
                     'The draft is already committed; retargeting needs an explicit new review.')
            return old
        content['committed_at'] = datetime.now(timezone.utc).isoformat()
        record = self._save('commitments', content)
        binding = _record('commitment_bindings', {'packet_id': packet_id,
                                                 'commitment_sha256': record['sha256']})
        _write(binding_path, binding)
        return deepcopy(record)

    def get_commitment(self, packet_id, *, study, source):
        binding = self._get('commitment_bindings', packet_id)
        _require(set(binding['data']) == {'packet_id', 'commitment_sha256'},
                 'Invalid packet-to-commitment binding.')
        record = self._get('commitments', binding['data']['commitment_sha256'])
        data = record['data']
        _require(set(data) == {'packet_id', 'protocol_id', 'release_id', 'task', 'task_sha256',
                              'decision', 'committed_at'} and _text(data['committed_at'], 100),
                 'Invalid draft commitment.')
        _require(data['packet_id'] == packet_id, 'Commitment belongs to another selector packet.')
        packet = self._validated_packet(packet_id, study, source)['data']
        _, task_hash = _task(study, data['task'])
        _require(data['protocol_id'] == packet['protocol_id'] and data['release_id'] == packet['release_id']
                 and data['task_sha256'] == task_hash
                 and data['task']['forecast_event'] == packet['protocol']['forecast_event']
                 and data['task']['observation_cutoff'] == packet['protocol']['cutoff_rule'],
                 'Draft commitment no longer matches its input, event or horizon.')
        self._decision(data['decision'], packet['early']['observation_text'])
        return deepcopy(record)

    def review_candidate(self, packet_id, *, study, source):
        """Project a committed early question for a separate, explicit review.

        Eligibility is a draft selection decision, not approval to execute. The
        projection deliberately excludes decision prose, curator notes and the
        full source. Revalidating every dependency also makes this safe to use
        when reopening a previously linked review.
        """
        commitment = self.get_commitment(packet_id, study=study, source=source)
        packet = self._validated_packet(packet_id, study, source)
        data = commitment['data']
        _require(data['decision']['status'] == 'eligible',
                 'An unclear or unavailable selection cannot become a forecast review candidate.')
        return {'schema_version': 1, 'kind': 'forecast_review_candidate',
                'approved': False, 'execution_eligible': False,
                'task_id': source['task_id'], 'task': deepcopy(data['task']),
                'source_window': deepcopy(packet['data']['early']['source_window']),
                'selection_commitment': {'packet_id': packet_id,
                                         'commitment_sha256': commitment['sha256']},
                'selection_provenance': {'protocol_id': data['protocol_id'],
                                        'release_id': data['release_id']}}
