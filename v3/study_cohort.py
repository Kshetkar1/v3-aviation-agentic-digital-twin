"""Immutable primary/sensitivity disposition overlays; original data stays intact."""
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import tempfile
from hashlib import sha256

from .chronological_cohort import resolve_exposures
from .real_cohort import digest
from .real_research import _id
from .parameters import _safe_runtime_path

GROUPS=('primary','flagged_sensitivity')


class StudyCohortError(ValueError):
    pass


def _require(ok,message):
    if not ok:raise StudyCohortError(message)


def _hash(value):return type(value) is str and re.fullmatch(r'[a-f0-9]{64}',value) is not None


def _read(path):
    path=_safe_runtime_path(path)
    _require(path.stat().st_size<=8_000_000,'Cohort metadata exceeds capacity.')
    return json.loads(path.read_text(),parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite metadata')))


def _sealed(value,key):return {**value,key:digest(value)}


def _verify(value,key):
    _require(type(value) is dict and value.get(key)==digest({k:v for k,v in value.items() if k!=key}),
             'Cohort metadata failed its integrity check.')


class StudyCohortStore:
    def __init__(self,root,packages_root,cohorts_root):
        self.root=_safe_runtime_path(root)
        self.packages_root=_safe_runtime_path(packages_root)
        self.cohorts_root=_safe_runtime_path(cohorts_root)

    def _source(self,package_id):
        _require(type(package_id) is str and re.fullmatch(r'[a-f0-9]{32}',package_id),'Invalid package identity.')
        directory=_safe_runtime_path(self.packages_root/package_id)
        manifest=_read(directory/'manifest.json');_verify(manifest,'manifest_sha256')
        _require(manifest.get('package_id')==package_id and manifest.get('synthetic') is False,'Use a real saved package.')
        candidate_path=_safe_runtime_path(directory/'membership_candidate.json')
        raw=candidate_path.read_bytes()
        _require(sha256(raw).hexdigest()==manifest['files'].get('membership_candidate.json'),'Candidate membership differs from the package.')
        candidate=json.loads(raw);_verify(candidate,'manifest_sha256')
        cohort=None
        for path in sorted(self.cohorts_root.glob('*/cohort.json')):
            value=_read(path).get('cohort',{})
            if value.get('cohort_sha256')==manifest['cohort_sha256']:
                _verify(value,'cohort_sha256');cohort=value;break
        _require(cohort is not None,'The package cohort metadata is unavailable.')
        tasks_path=_safe_runtime_path(directory/'tasks.json');raw=tasks_path.read_bytes()
        _require(sha256(raw).hexdigest()==manifest['files'].get('tasks.json'),'Saved task metadata changed.')
        tasks=json.loads(raw);known={t['task_id'] for t in tasks}
        candidate_groups={e['event_id']:e for e in candidate['events']}
        expected={e['ev_id'] for e in cohort['partitions']['shared_test']}
        _require(expected=={e['event_id'] for e in candidate['events'] if e['group']=='test'},'Candidate and cohort test membership differ.')
        mapped={}
        for row in cohort['eligible_rows']:
            if row['ev_id'] not in expected:continue
            identity={k:row[k] for k in ('ev_id','aircraft_key','source_archive','source_sha256')}
            mapped.setdefault(row['ev_id'],[]).append(_id('task',identity))
        _require({task for ids in mapped.values() for task in ids}==known and sum(map(len,mapped.values()))==len(tasks),
                 'Whole-event task identities do not match the saved task inventory.')
        _require(all(len(mapped[e])==len(candidate_groups[e]['aircraft_keys']) for e in expected),'Aircraft membership differs from tasks.')
        return manifest,candidate,mapped

    def _record(self,package_id,quarantined_event_ids,review):
        manifest,candidate,mapped=self._source(package_id)
        _require(type(review) is dict and set(review)=={'approved','reviewer','scope'} and review['approved'] is True
                 and all(type(review[k]) is str and 0<len(review[k].strip())<=2000 for k in ('reviewer','scope')),
                 'Supply the explicit user-approved disposition reviewer and scope.')
        _require(len(review['reviewer'])<=160,'Reviewer identity exceeds capacity.')
        pending={e['event_id'] for e in candidate['events'] if e['group']=='test' and e['exposure']['status']=='pending'}
        _require(type(quarantined_event_ids) is list and all(type(e) is str for e in quarantined_event_ids)
                 and len(quarantined_event_ids)==len(set(quarantined_event_ids))
                 and set(quarantined_event_ids)==pending and pending,'Disposition must cover the exact pending test flags.')
        changes=[{'event_id':e['event_id'],'status':'quarantined','reviewer':review['reviewer'],
                  'reasons':e['exposure']['reasons']+['User-approved exclusion from primary scoring; retained for separate flagged sensitivity analysis. This is not a finding that every flag is a confirmed leak.']}
                 for e in candidate['events'] if e['event_id'] in pending]
        resolved=resolve_exposures(candidate,changes)
        groups={}
        for group,ids in [('primary',set(mapped)-pending),('flagged_sensitivity',pending)]:
            task_ids=sorted(t for e in ids for t in mapped[e])
            groups[group]={'event_ids':sorted(ids),'task_ids':task_ids,'event_count':len(ids),'task_count':len(task_ids)}
        return _sealed({'schema_version':1,'package_id':package_id,'package_manifest_sha256':manifest['manifest_sha256'],
            'cohort_sha256':manifest['cohort_sha256'],'parent_membership_sha256':candidate['manifest_sha256'],
            'quarantined_event_ids':sorted(pending),'review':deepcopy(review),'membership':resolved,'groups':groups,
            'counts':{'original_test_events':len(mapped),'original_test_tasks':sum(map(len,mapped.values())),
                'primary_events':groups['primary']['event_count'],'primary_tasks':groups['primary']['task_count'],
                'flagged_events':groups['flagged_sensitivity']['event_count'],'flagged_tasks':groups['flagged_sensitivity']['task_count']},
            'records_deleted':0,'records_moved_to_learning':0,'observations_approved':False,'models_approved':False,
            'limitation':'Conservative scoring separation preserves every source record and exposure reason; it does not classify all flags as confirmed answer exposure.'},'sha256')

    def create(self,package_id,quarantined_event_ids,review):
        record=self._record(package_id,quarantined_event_ids,review)
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        target=_safe_runtime_path(self.root/(record['sha256']+'.json'))
        if target.exists():
            _require(self.get(record['sha256'])==record,'Existing disposition differs.');return record
        fd,name=tempfile.mkstemp(prefix='.cohort-',dir=self.root)
        try:
            with os.fdopen(fd,'w') as stream:
                os.fchmod(stream.fileno(),0o600);json.dump(record,stream,sort_keys=True,ensure_ascii=False,allow_nan=False)
                stream.flush();os.fsync(stream.fileno())
            try:os.link(name,target)
            except FileExistsError:_require(self.get(record['sha256'])==record,'Existing disposition differs.')
        finally:Path(name).unlink(missing_ok=True)
        return record

    def get(self,identity):
        _require(_hash(identity),'Invalid disposition identity.')
        record=_read(self.root/(identity+'.json'));_verify(record,'sha256')
        _require(record['sha256']==identity and record==self._record(record['package_id'],record['quarantined_event_ids'],record['review']),
                 'Disposition source or group membership changed.')
        return record

    def list(self,package_id=None):
        rows=[]
        for path in sorted(self.root.glob('*.json')):
            record=self.get(path.stem)
            if package_id is None or record['package_id']==package_id:rows.append(record)
        return rows

    def selection(self,identity,study,group='primary'):
        record=self.get(identity)
        _require(group in GROUPS,'Unknown analysis group.')
        _require(record['package_id']==study['package_id'] and record['package_manifest_sha256']==study['dataset']['manifest_sha256']
                 and record['cohort_sha256']==study['dataset']['cohort_sha256'],'Disposition belongs to a different study package.')
        return _sealed({'cohort_disposition_id':identity,'analysis_group':group,'package_id':record['package_id'],
            'package_manifest_sha256':record['package_manifest_sha256'],'cohort_sha256':record['cohort_sha256'],
            **deepcopy(record['groups'][group])},'selection_sha256')
