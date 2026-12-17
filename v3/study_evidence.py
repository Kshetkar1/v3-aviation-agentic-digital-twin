"""Explicitly reviewed typed observations for saved study tasks.

Only trusted review actions call create. Hashes bind records, not reviewer
authority, and no state labels, probabilities or approval are inferred here.
"""
from .input_limits import MAX_NARRATIVE_CHARACTERS
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

from .evidence_eligibility import validate_packet
from .model_contracts import digest, task_contract, validate_model_contract


class StudyEvidenceError(ValueError):
    pass


def _require(value,message):
    if not value:raise StudyEvidenceError(message)


def _hash(value):
    return type(value) is str and re.fullmatch(r'[a-f0-9]{64}',value) is not None


def _safe(path):
    path=Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path,*path.parents)), 'Evidence storage cannot use symbolic links.')
    return path


def _verified(value,key):
    _require(type(value) is dict and _hash(value.get(key))
             and value[key]==digest({k:v for k,v in value.items() if k!=key}), 'A saved evidence dependency failed its integrity check.')


def requirements(study,task_review,model):
    """Derive case/release identities independently of the imported packet."""
    _verified(study,'config_sha256');_verified(task_review,'review_sha256')
    model=validate_model_contract(model)
    _require('evidence_policy' in model['context'], 'This model has no typed evidence policy.')
    _require(model['task_type']==study['task_type'] and model['question']==study['question'],
             'The typed evidence model does not match the saved study question.')
    _require(task_review.get('approved') is True and type(task_review.get('observation_text')) is str
             and bool(task_review['observation_text'].strip()), 'An approved observation review is required.')
    task_id=task_review.get('task_id')
    _require(type(task_id) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',task_id), 'Invalid reviewed task identity.')
    text=task_review['observation_text']
    _require(len(text)<=MAX_NARRATIVE_CHARACTERS,'Reviewed observations exceed typed evidence capacity.')
    if study['task_type'] == 'prognosis':
        _require(task_review.get('stage_id') == 'approved_forecast',
                 'Prognosis typed evidence needs a separately reviewed early forecast release.')
        task = task_review.get('task')
        task_contract(task)
        horizon = study.get('forecast_horizon')
        _require(type(horizon) is dict and horizon.get('kind') == 'event'
                 and task['task_type'] == 'prognosis' and task['question'] == study['question']
                 and task['forecast_horizon'] == horizon.get('description') == model['horizon']
                 and task['forecast_event'] == model['context'].get('forecast_event'),
                 'Forecast evidence, event, model and study horizon must match exactly.')
    binding={'case_id':task_id,'stage_id':'approved_forecast' if study['task_type'] == 'prognosis' else 'approved_observation',
             'source_plan_sha256':task_review['review_sha256']}
    return {'schema_version':1,'study_id':study['study_id'],'study_config_sha256':study['config_sha256'],
        'task_id':task_id,'task_review_sha256':task_review['review_sha256'],
        'model_contract_sha256':model['sha256'],'narrative_sha256':sha256(text.encode('utf-8')).hexdigest(),
        'evidence_binding':binding,'evidence_policy':deepcopy(model['context']['evidence_policy']),
        'observation_text':text,'approval_required':True}


class StudyEvidenceStore:
    def __init__(self,root):self.root=_safe(root)

    def requirements(self,study,task_review,model):return requirements(study,task_review,model)

    def _path(self,record_id):
        _require(_hash(record_id),'Invalid evidence review identity.')
        return _safe(self.root/(record_id+'.json'))

    def _read(self,record_id):
        path=self._path(record_id)
        _require(path.is_file() and path.stat().st_size<=4_000_000, 'The evidence review is unavailable or exceeds capacity.')
        try:value=json.loads(path.read_text(),parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
        except (ValueError,UnicodeError):raise StudyEvidenceError('The evidence review is unreadable.') from None
        _verified(value,'sha256')
        _require(value['sha256']==record_id,'Evidence review filename and identity differ.')
        return value

    def create(self,study,task_review,model,packet,review):
        expected=requirements(study,task_review,model)
        _require(type(review) is dict and set(review)=={'approved','reviewer','scope'} and review['approved'] is True
                 and all(type(review[k]) is str and review[k].strip() for k in ('reviewer','scope')),
                 'Typed evidence requires an explicit approval action, reviewer and scope.')
        _require(type(packet) is dict and packet.get('review')=={'status':'reviewed','reviewer':review['reviewer'],'scope':review['scope']},
                 'Packet review must match the explicit approval action.')
        valid=validate_packet(packet,model,expected['observation_text'],**expected['evidence_binding'])
        value={k:deepcopy(expected[k]) for k in ('schema_version','study_id','study_config_sha256','task_id',
            'task_review_sha256','model_contract_sha256','narrative_sha256','evidence_binding','observation_text')}
        value.update(evidence_packet=valid,review=deepcopy(review),created_at=datetime.now(timezone.utc).isoformat(),
                     limitation='Source bindings and declared review are checked; semantic state coding is not certified.')
        value['sha256']=digest(value)
        path=self._path(value['sha256']);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd,name=tempfile.mkstemp(dir=self.root,prefix='.pending-')
        try:
            with os.fdopen(fd,'w') as stream:
                os.fchmod(stream.fileno(),0o600);json.dump(value,stream,allow_nan=False,ensure_ascii=False)
                stream.flush();os.fsync(stream.fileno())
            try:os.link(name,path)
            except FileExistsError:_require(self._read(value['sha256'])==value,'An immutable evidence record already differs.')
        finally:Path(name).unlink(missing_ok=True)
        return deepcopy(value)

    def get(self,record_id,study,task_review,model):
        value=self._read(record_id);expected=requirements(study,task_review,model)
        keys={'schema_version','study_id','study_config_sha256','task_id','task_review_sha256','model_contract_sha256',
              'narrative_sha256','evidence_binding','observation_text','evidence_packet','review','created_at','limitation','sha256'}
        _require(set(value)==keys,'The evidence review contains unknown or missing fields.')
        _require(all(value[k]==expected[k] for k in ('schema_version','study_id','study_config_sha256','task_id',
                 'task_review_sha256','model_contract_sha256','narrative_sha256','evidence_binding','observation_text')),
                 'The evidence review is stale or belongs to another study, task, source or model.')
        review=value['review']
        _require(type(review) is dict and set(review)=={'approved','reviewer','scope'} and review['approved'] is True
                 and value['evidence_packet'].get('review')=={'status':'reviewed','reviewer':review['reviewer'],'scope':review['scope']},
                 'The saved explicit review no longer matches the evidence packet.')
        validate_packet(value['evidence_packet'],model,expected['observation_text'],**expected['evidence_binding'])
        return deepcopy(value)

    def list_records(self,study_id,*,task_id=None,model_contract_sha256=None):
        """Metadata only; selected records still require current-source get()."""
        results=[]
        for path in sorted(self.root.glob('*.json')):
            if not _hash(path.stem):continue
            value=self._read(path.stem)
            if (value.get('study_id')!=study_id or task_id is not None and value.get('task_id')!=task_id
                    or model_contract_sha256 is not None and value.get('model_contract_sha256')!=model_contract_sha256):continue
            results.append({k:deepcopy(value[k]) for k in ('sha256','study_id','study_config_sha256','task_id',
                'task_review_sha256','model_contract_sha256','narrative_sha256','review','created_at')})
        return results
