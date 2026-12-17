"""Trusted registered development pilots; no raw client model/packet admission.

A registry is server-owned configuration, not an authorization sent by a browser.
Each explicit start runs one frozen stage in both conditions. Failure, stop or an
unknown response ends that attempt; this module never retries or reads answers.
"""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import threading
import uuid

from .model_contracts import digest, validate_model_contract, model_readiness, task_contract
from .evidence_eligibility import validate_packet
from .model_service import ModelService
from .execution_budget import ExecutionBudget
from . import progress

ARMS = ('without_history', 'with_history')
TERMINAL = {'completed','failed','cancelled','unconfirmed','interrupted'}

class TypedPilotError(ValueError):
    pass


def _require(test, message):
    if not test: raise TypedPilotError(message)


def _now(): return datetime.now(timezone.utc).isoformat()


def _identity(value, length=64):
    _require(type(value) is str and re.fullmatch(r'[a-f0-9]{'+str(length)+'}',value), 'Invalid pilot record identity.')
    return value


def _safe(path):
    path=Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path,*path.parents)), 'Pilot storage cannot use symbolic links.')
    return path


def _read(path):
    path=_safe(path)
    _require(path.is_file() and path.stat().st_size<=16_000_000,'A required pilot record is unavailable.')
    try: value=json.loads(path.read_text(),parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
    except (ValueError,UnicodeError): raise TypedPilotError('A pilot record is unreadable.') from None
    _require(type(value) is dict,'A pilot record must be an object.')
    return value


def _verify(value, field='sha256'):
    _require(value.get(field)==digest({k:v for k,v in value.items() if k!=field}), 'A pilot record failed its integrity check.')
    return value


def _write(path, value):
    import os,tempfile
    path=_safe(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd,name=tempfile.mkstemp(dir=path.parent,prefix='.pending-')
    try:
        with os.fdopen(fd,'w') as stream:
            os.fchmod(stream.fileno(),0o600);json.dump(value,stream,ensure_ascii=False,allow_nan=False);stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally: Path(name).unlink(missing_ok=True)


def _prognosis_source_window(path, expected_hash, case_id, window, narrative):
    """Verify only the declared input slice; later outcome record stays closed."""
    path=_safe(path)
    _require(path.is_file() and path.stat().st_size<=16_000_000,'The prognosis source artifact is unavailable.')
    raw=path.read_bytes()
    _require(sha256(raw).hexdigest()==expected_hash,'The prognosis source artifact changed.')
    try:
        document=json.loads(raw,parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
    except (ValueError,UnicodeError):
        raise TypedPilotError('The prognosis source artifact is unreadable.') from None
    _require(type(document) is dict and document.get('source',{}).get('ev_id')==case_id,
             'The prognosis source belongs to another event.')
    spans=document.get('spans')
    _require(type(spans) is list and 0<len(spans)<=100 and all(type(s) is dict for s in spans),
             'The prognosis source span inventory is invalid.')
    labels=[s.get('label') for s in spans]
    _require(all(type(label) is str for label in labels) and len(labels)==len(set(labels)),
             'The prognosis source span identities are ambiguous.')
    original=next((s for s in spans if s['label']==window['span_id']),None)
    _require(original is not None and original.get('field')==window['field']
             and type(original.get('start')) is int and type(original.get('end')) is int
             and type(original.get('text')) is str
             and original['end']-original['start']==len(original['text'])
             and original['start']<=window['start']<window['end']<=original['end']
             and original['text'][window['start']-original['start']:window['end']-original['start']]==narrative,
             'The forecast input is not its declared exact source window.')
    return document


def _request_task(request):
    """Decode only the saved provider envelope; never infer a missing prompt."""
    _require(type(request) is dict, 'A saved provider request is required for recovery.')
    if type(request.get('input')) is str:
        text=request['input']
    elif (type(request.get('messages')) is list and len(request['messages'])==1
          and request['messages'][0].get('role')=='user'):
        text=request['messages'][0].get('content')
    else:raise TypedPilotError('The saved request is not a recoverable generative prompt.')
    _require(type(text) is str, 'A complete saved prompt is required.')
    try:value=json.loads(text,parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
    except (ValueError,TypeError):raise TypedPilotError('The saved prompt is not recoverable JSON.') from None
    _require(type(value) is dict, 'The saved prompt must be an object.')
    return value


def _event_without_replay_marker(event):
    value=deepcopy(event)
    if 'replayed' in value:
        _require(type(value['replayed']) is bool,'A replay marker must be a boolean.')
        del value['replayed']
    return value


def _completed_provider_calls(result):
    """Count original successful provider events, including previously replayed ones."""
    return sum(e.get('status')=='completed'
               and type((e.get('output') or {}).get('provider')) is dict
               and type(e['output']['provider'].get('model')) is str
               for e in result.get('events',[]))


class _RecoveryReplay:
    """Reuse a verified successful prefix; no guessed outputs or silent retries."""
    def __init__(self, partial, private_plans, live, models, *, max_live_calls=5, on_replay=None):
        events=partial.get('events',[])
        _require(bool(events) and events[-1].get('stage')=='encode' and events[-1].get('status')=='failed'
                 and 'result' not in (events[-1].get('output') or {}) and not events[-1].get('validation_error'),
                 'Recovery currently supports transport failure at encoding only.')
        failure=events[-1].get('output',{}).get('error','')
        _require(type(failure) is str and (re.fullmatch(r'The provider returned HTTP [1-5][0-9]{2}\. The run stopped without retry\.',failure)
                 or failure=='The provider connection failed or timed out. The run stopped without retry.'),
                 'The saved failure is not an identifiable provider transport failure.')
        _require(all(e.get('status') not in {'failed','rejected','cancelled','running'} for e in events[:-1]),
                 'An earlier failed or rejected event cannot be replayed.')
        self.partial=deepcopy(partial);self.live=live;self.models=models;self.max_live_calls=max_live_calls
        self.on_replay=on_replay or (lambda:None);self.queue=[];self.sources=[];self.index=0;self.source_index=0
        self.live_calls=0;self.replayed_ids=set();self.started=False;self.failed=events[-1]
        pending_plan=None
        for event in events[:-1]:
            out=event.get('output') or {}
            if event.get('stage')=='source_research_plan':
                _require(pending_plan is None, 'A saved research plan has no matching source result.')
                request_hash=event.get('input',{}).get('request_sha256')
                response_hash=out.get('provider',{}).get('response_sha256')
                matches=[p for p in private_plans if digest(p.get('request'))==request_hash
                         and digest(p.get('response'))==response_hash]
                _require(bool(matches), 'A complete private research-plan receipt is unavailable.')
                pending_plan=(event,_request_task(matches[0]['request']),matches[0])
            elif event.get('stage')=='source_research':
                _require(pending_plan is not None, 'A saved source result has no bound research plan.')
                urls={item['url'] for item in pending_plan[2].get('data',{}).get('sources',[])}
                _require(all(ref.get('url') in urls for ref in out.get('references',[])),
                         'A saved reference is absent from its original source plan.')
                self.sources.append((pending_plan[0],pending_plan[1],event));pending_plan=None
            elif type(out.get('provider')) is dict and 'result' in out:
                self.queue.append(event)
        _require(pending_plan is None and bool(self.queue), 'Recovery requires an intact completed provider prefix.')
        _request_task(self.failed.get('input'))

    def preflight(self):return self.live.preflight()

    def complete(self, actor, stage, task):
        if self.index<len(self.queue):
            event=self.queue[self.index]
            _require(event['stage']==stage and event.get('actor')==actor.capitalize()
                     and event['input'].get('model')==self.models[actor]['model_id']
                     and _request_task(event['input'])==task, 'Recovery prompt or operation differs from the frozen successful prefix.')
            self.index+=1;self.replayed_ids.add(event['id']);self.on_replay()
            return {'request':deepcopy(event['input']),'response':deepcopy(event['output']['provider']),
                    'data':deepcopy(event['output']['result'])}
        if not self.started:
            _require(self.source_index==len(self.sources) and stage=='encode' and self.failed.get('actor')==actor.capitalize()
                     and self.failed['input'].get('model')==self.models[actor]['model_id']
                     and _request_task(self.failed['input'])==task,
                     'The recovery boundary or failed encoding prompt changed.')
            self.started=True
        sequence=(('astra','encode'),('astra','decode'),('fable','final_review'),
                  ('astra','decode_revision'),('fable','final_review_recheck'))
        _require(self.live_calls<min(self.max_live_calls,len(sequence))
                 and (actor,stage)==sequence[self.live_calls], 'Recovery exceeded or changed its bounded downstream operations.')
        self.live_calls+=1
        return self.live.complete(actor,stage,task)

    def score(self, task):
        _require(not self.started and self.index<len(self.queue), 'Recovery cannot repeat a new scoring operation.')
        event=self.queue[self.index]
        _require(event['stage']=='score' and event.get('actor')=='Jev' and event['input'].get('state')==task
                 and event['input'].get('model')==self.models['jev']['model_id'], 'The frozen Jev request changed.')
        self.index+=1;self.replayed_ids.add(event['id']);self.on_replay()
        return {'request':deepcopy(event['input']),'response':deepcopy(event['output']['provider']),
                'data':deepcopy(event['output']['result'])}

    def research(self, role, context):
        _require(not self.started and self.source_index<len(self.sources), 'Recovery cannot perform new source research.')
        plan,task,event=self.sources[self.source_index]
        old=task.get('context',{})
        _require(event.get('actor')==role and old.get('role')==role
                 and old.get('narrative')==context.get('current_narrative')
                 and old.get('task')==context.get('task'), 'The frozen research context changed.')
        self.source_index+=1;self.replayed_ids.update((plan['id'],event['id']));self.on_replay()
        return {**deepcopy(event['output']), 'planning_receipt':{'request':deepcopy(plan['input']),
                'response':deepcopy(plan['output']['provider'])}}

    def annotate(self, result, *, failed=False):
        original={e['id']:e for e in self.partial['events']}
        current={e['id']:e for e in result.get('events',[])}
        mismatches=sorted(identifier for identifier in self.replayed_ids
                          if identifier not in current
                          or _event_without_replay_marker(current[identifier])!=_event_without_replay_marker(original[identifier]))
        _require(failed or not mismatches,'The replayed event differs from its saved original.')
        for identifier in self.replayed_ids:
            if identifier in current:current[identifier]['replayed']=True
        result['recovery_replay']={'replayed_event_ids':sorted(self.replayed_ids),
                                  'new_provider_calls':self.live_calls,'prefix_only':True,
                                  'verification_status':'failed' if mismatches else 'matched',
                                  'mismatched_event_ids':mismatches,
                                  'original_run_id':self.partial.get('run_id'),
                                  'original_run_sha256':digest(self.partial)}
        return result


class TypedPilotService:
    def __init__(self, root, capacity_lock, saver, *, provider_factory=None, engine_runner=None,
                 source_loader=None, models_loader=None, source_guard=None, research_factory=None, gateway_factory=None,
                 run_loader=None):
        self.root=_safe(root);self.directory=self.root/'runtime/typed_pilot'
        self.capacity=capacity_lock;self.saver=saver
        self.provider_factory=provider_factory;self.engine_runner=engine_runner
        self.source_loader=source_loader;self.models_loader=models_loader;self.source_guard=source_guard
        self.research_factory=research_factory;self.gateway_factory=gateway_factory
        self.run_loader=run_loader
        self.lock=threading.RLock();self.active={};self.stops={};self.states={}

    def _path(self,relative):
        _require(type(relative) is str and relative.startswith('runtime/') and not Path(relative).is_absolute()
                 and '..' not in Path(relative).parts,'Use a registered relative runtime path.')
        return _safe(self.root/relative)

    def _reference(self,ref):
        _require(type(ref) is dict and set(ref)=={'path','sha256'},'A bound runtime reference is required.')
        _identity(ref['sha256']);value=_verify(_read(self._path(ref['path'])))
        _require(value['sha256']==ref['sha256'],'A registered reference changed.')
        return value

    def _registered(self,pilot_id):
        _identity(pilot_id)
        value=_verify(_read(self.directory/'registered'/f'{pilot_id}.json'))
        _require(set(value)=={'schema_version','pilot_id','manifest','history','config','sha256'}
                 and type(value['schema_version']) is int and value['schema_version'] in (1,2)
                 and value['pilot_id']==pilot_id==value['manifest']['sha256'], 'Invalid server-owned pilot registration.')
        return value

    def _prepare(self,pilot_id):
        registered=self._registered(pilot_id);manifest=self._reference(registered['manifest'])
        _require(set(manifest)=={'schema_version','kind','model','source_packet_manifest','source_stage_plan','conditions','sha256'}
                 and type(manifest['schema_version']) is int and manifest['conditions']==list(ARMS)
                 and ((manifest['schema_version']==1 and manifest['kind']=='typed_evidence_development_pilot')
                      or (manifest['schema_version']==2 and manifest['kind']=='typed_prognosis_development_pilot'))
                 and registered['schema_version']==manifest['schema_version'], 'Invalid pilot manifest.')
        prognosis=manifest['schema_version']==2
        model=validate_model_contract(self._reference(manifest['model']))
        if prognosis:_require(model['task_type']=='prognosis','A v2 prognosis pilot requires a prognosis model.')
        source=self._reference(manifest['source_stage_plan']);packets=self._reference(manifest['source_packet_manifest'])
        _require(packets.get('model_contract_sha256')==model['sha256'] and packets.get('pilot_plan_sha256')==source['sha256'], 'Pilot source inventory binding differs.')
        case_id=source['case_source']['event_id'];artifact_hash=source['case_source']['source_plan_sha256']
        artifact=self._path(packets['source_artifact_path'])
        _require(artifact.is_file() and artifact.stat().st_size<=16_000_000
                 and sha256(artifact.read_bytes()).hexdigest()==artifact_hash==packets['source_artifact_file_sha256'], 'The reviewed pilot source artifact changed.')
        descriptions=packets['packets'];by_stage={row['stage_id']:row for row in descriptions}
        _require(len(descriptions)==len(by_stage)==len(source['stages'])==(1 if prognosis else 3),
                 'The pilot requires one forecast stage or three legacy diagnosis stages.')
        stages={};previous=''
        for stage in source['stages']:
            sid=stage['stage_id'];_require(type(sid) is str and re.fullmatch(r'[a-z][a-z0-9_]{0,63}',sid),'Invalid stage identity.')
            text=stage['narrative'];ref=by_stage[sid]
            _require(sha256(text.encode()).hexdigest()==stage['narrative_sha256'] and stage['same_narrative_for_both_conditions'] is True
                     and (prognosis or stage['physical_crack_truth']=='unknown_to_predictor')
                     and (not previous or text.startswith(previous)), 'The staged source release changed.')
            previous=text;binding={'case_id':case_id,'stage_id':sid,'source_plan_sha256':artifact_hash}
            _require(ref['independent_binding']==binding,'The independent source binding differs.')
            packet=self._reference({'path':ref['packet_path'],'sha256':ref['packet_sha256']})
            validate_packet(packet,model,text,**binding)
            expected=stage.get('expected_evidence')
            observation_nodes={node['id']:node for node in model['nodes'] if node['kind']=='observation'}
            _require(type(expected) is dict and all(node in observation_nodes and state in observation_nodes[node]['states'] for node,state in expected.items()), 'Invalid post-run development expectation.')
            rules={rule['node_id']:rule for rule in model['context']['evidence_policy']['rules']}
            expected_effective={node:state for node,state in expected.items() if state not in rules[node]['excluded_states']}
            stages[sid]={'narrative':text,'packet':packet,'binding':binding,'cutoff':stage['purpose'],'label':stage.get('label',sid),
                         'expected_original':deepcopy(expected),'expected_effective':expected_effective,'packet_reference':{'path':ref['packet_path'],'sha256':ref['packet_sha256']}}
            if prognosis:
                _require(set(stage)=={'stage_id','label','narrative','narrative_sha256','same_narrative_for_both_conditions',
                         'purpose','expected_evidence','task','forecast_state','source_window','outcome_reference'},
                         'The prognosis stage has unexpected fields; outcome labels must remain in a separate record.')
                task=task_contract(stage['task'])
                _require(task['task_type']=='prognosis' and task['question']==model['question']
                         and task['forecast_horizon']==model['horizon']
                         and task['forecast_event']==model['context'].get('forecast_event'),
                         'The exact prognosis task, event and model horizon differ.')
                target=next(n for n in model['nodes'] if n['id']==model['target'])
                _require(target['kind']=='outcome' and len(target['states'])==2
                         and stage['forecast_state'] in target['states'], 'The forecast needs a named binary outcome state.')
                window=stage['source_window']
                _require(type(window) is dict and set(window)=={'span_id','field','start','end'}
                         and type(window['span_id']) is str and bool(window['span_id'])
                         and window['field'] in ('narr_accp','narr_accf')
                         and type(window['start']) is int and type(window['end']) is int
                         and 0<=window['start']<window['end'] and window['end']-window['start']==len(text),
                         'A prognosis input must name its exact contiguous source window.')
                _prognosis_source_window(artifact,artifact_hash,case_id,window,text)
                outcome=stage['outcome_reference']
                _require(type(outcome) is dict and set(outcome)=={'path','sha256'}, 'A separate outcome reference is required.')
                self._path(outcome['path']);_identity(outcome['sha256'])
                stages[sid].update(task=deepcopy(stage['task']),forecast_state=stage['forecast_state'],
                                  source_window=deepcopy(window),outcome_reference=deepcopy(outcome),cutoff=task['observation_cutoff'])
        history=self._reference(registered['history'])
        frozen=source['history_treatment']['frozen_development_snapshot']
        _require(all(history[k]==frozen[k] for k in ('learning_plan_id','version_id','source_report_ids','source_event_ids')), 'Frozen historical learning differs.')
        plan_id=_identity(history['learning_plan_id'],32);version_id=_identity(history['version_id'])
        plan=_verify(_read(self.root/'runtime/study_learning'/plan_id/'plan.json'),'plan_sha256')
        version=_verify(_read(self.root/'runtime/study_learning'/plan_id/'versions'/f'{version_id}.json'),'version_id')
        _require(version['version_id']==version_id and version['plan_id']==plan_id and version['plan_sha256']==plan['plan_sha256']
                 and set(version['processed_report_ids'])==set(history['source_report_ids']), 'Frozen historical version differs.')
        reports={r['report_id']:r for r in plan['reports']}
        events={reports[r]['source']['ev_id'] for r in version['processed_report_ids']}
        _require(events==set(history['source_event_ids']) and case_id not in events
                 and source['case_source']['report_id'] not in version['processed_report_ids'], 'The current case entered historical learning.')
        for role in version['role_states'].values():
            _require(set(role['after']['report_ids'])<=set(history['source_report_ids'])
                     and all(n['report_id'] in history['source_report_ids'] for n in role['after']['notes']), 'A historical note has an unassigned source.')
        return {'registered':registered,'manifest':manifest,'model':model,'stages':stages,'history':version,'case_id':case_id,
                'protocol_version':manifest['schema_version'],'source_artifact_path':packets['source_artifact_path'],
                'source_artifact_sha256':artifact_hash}

    def _sources(self):
        if self.source_loader:return self.source_loader()
        from .study_admin import load_source_configuration
        return load_source_configuration(self.root/'runtime')

    def _models(self):
        if self.models_loader:return self.models_loader()
        from .providers import model_configuration
        return model_configuration()['models']

    def _inputs(self,pilot_id):
        data=self._prepare(pilot_id);cfg=data['registered']['config'];gates=[]
        def gate(name,ok,reason):gates.append({'id':name,'ready':bool(ok),'reason':reason});return bool(ok)
        gate('source_packets',True,'One source-bound forecast stage is available.' if data['protocol_version']==2 else 'Three source-bound reviewed evidence stages are available.')
        gate('model_definition',model_readiness(data['model'])['status']=='ready_for_parameter_review','Model definitions require complete review.')
        expected={'schema_version','pilot_manifest_sha256','model_contract_sha256','source_packet_manifest_sha256','baseline_snapshot_id','baseline_admission_id','source_configuration_sha256','source_policy_sha256','screening_sha256','shared_model_sha256','budget_path'}
        valid=type(cfg) is dict and set(cfg)==expected and type(cfg.get('schema_version')) is int and cfg.get('schema_version')==1
        valid=valid and cfg.get('pilot_manifest_sha256')==pilot_id and cfg.get('model_contract_sha256')==data['model']['sha256'] and cfg.get('source_packet_manifest_sha256')==data['manifest']['source_packet_manifest']['sha256']
        complete=valid and all(type(cfg.get(k)) is str and re.fullmatch(r'[a-f0-9]{64}',cfg[k]) for k in expected-{'schema_version','budget_path'})
        gate('configuration',complete,'New saved parameter/admission and frozen execution identities are required.')
        models=ModelService(self.root/'runtime/model_workbench')
        try:
            _require(complete,'Missing execution configuration.')
            snap=models.get_snapshot(cfg['baseline_snapshot_id']);admission=models.get_admission(cfg['baseline_admission_id'])
            _require(snap['model_contract_sha256']==data['model']['sha256'] and snap['condition']=='without_history'
                     and snap['parent_version'] is None and not snap['counted_event_ids'] and not snap['initial_source_event_ids']
                     and all(s['kind']=='shared_background' and s['event_id'] is None for s in snap['source_context']['sources'])
                     and admission['snapshot_id']==snap['sha256'] and admission['package']['model']==snap['model'],'Initial parameter/admission mismatch.')
            data.update(snapshot=snap,admission=admission['package']);parameters=True
        except (ValueError,OSError,KeyError,TypeError):parameters=False
        gate('parameters',parameters,'A matching new reviewed shared-background initial table is required; old-model tables cannot be reused.')
        try:
            _require(complete,'Missing frozen source configuration.')
            active=self._sources();policy=deepcopy(active['policy']);policy.setdefault('mode','frozen');policy.setdefault('discovery_hosts',[])
            _require(complete and active['record_sha256']==cfg['source_configuration_sha256']
                     and digest(policy)==cfg['source_policy_sha256'] and digest(active['screening'])==cfg['screening_sha256']
                     and active['review']['approved'] is True and active['screening']['coverage_status']=='reviewed'
                     and policy['mode']=='frozen' and not policy['discovery_hosts']
                     and data['case_id'] in policy.get('context_exclusions',{}).get('identifiers',[]), 'Source identity/review mismatch.')
            if parameters:_require(snap['source_context']['policy_sha256']==cfg['source_policy_sha256'],'Parameter-source policy mismatch.')
            data['source']=active;sources=True
        except (ValueError,OSError,KeyError,TypeError):sources=False
        gate('sources',sources,'The reviewed source policy, screening index and current-case exclusion must match the frozen registration.')
        try: model_match=complete and digest(self._models())==cfg.get('shared_model_sha256')
        except (ValueError,OSError,KeyError,TypeError):model_match=False
        gate('provider_models',model_match,'Configured provider models must match the frozen registration.')
        try:
            _require(valid and cfg['budget_path']=='runtime/execution_budget.json','Use the existing shared budget.')
            budget=ExecutionBudget(self.root/cfg['budget_path']).status()
            import time
            committed=budget.get('accounting',{}).get('committed_usd',budget['reserved_usd'])
            budget_ok=(float(committed)<float(budget['max_usd']) and budget['reserved_calls']<budget['max_calls']
                       and (budget['started_at'] is None or time.time()-budget['started_at']<budget['max_seconds']))
        except (ValueError,OSError,KeyError,TypeError):budget_ok=False
        gate('budget',budget_ok,'The existing shared execution budget needs remaining capacity.')
        readiness={'ready':all(g['ready'] for g in gates),'blockers':[g['reason'] for g in gates if not g['ready']],'gates':gates}
        return data,readiness

    @staticmethod
    def _forecast_probability(result,stage,model):
        """Validate the exact forecast; never derive a thresholded decision."""
        import math
        task=task_contract(stage['task'])
        _require(result.get('task')==task and result.get('model_contract',{}).get('sha256')==model['sha256'],
                 'The saved forecast task or numerical model differs.')
        calculation=result.get('bayesian',{})
        forecast=calculation.get('forecast_contract',{})
        _require(calculation.get('status')=='computed' and forecast.get('origin')==task['observation_cutoff']
                 and forecast.get('horizon_text')==task['forecast_horizon'] and 'horizon_seconds' not in forecast,
                 'The forecast origin or event horizon differs.')
        target=next(n for n in model['nodes'] if n['id']==model['target'])
        values=calculation.get('target_marginals',{}).get(target['id'])
        _require(type(values) is dict and set(values)==set(target['states'])
                 and all(type(v) in (int,float) and math.isfinite(v) and 0<=v<=1 for v in values.values())
                 and abs(sum(values.values())-1)<=1e-9, 'A complete normalized outcome marginal is required.')
        _require(target['id'] not in result.get('encoding',{}).get('evidence',{}),
                 'The forecast outcome cannot be supplied as observed evidence.')
        expected=[{'node_id':target['id'],'state':state,'event':task['forecast_event']+' — '+state}
                  for state in target['states']]
        _require(forecast.get('targets')==expected,'Forecast event states differ from the reviewed task.')
        return target['id']+':'+stage['forecast_state'],values[stage['forecast_state']]

    def _prognosis_reference(self,data,stage,contract):
        """Only evaluate_prognosis calls this, inside the paired post-lock loader."""
        value=self._reference(stage['outcome_reference'])
        required={'schema_version','kind','case_id','stage_id','model_contract_sha256','task_sha256',
                  'observations_sha256','source_plan_sha256','horizon','target','source_spans','review','sha256'}
        _require(set(value)==required and type(value['schema_version']) is int and value['schema_version']==1
                 and value['kind']=='reviewed_prognosis_outcome', 'Invalid private prognosis outcome record.')
        _require(value['case_id']==data['case_id'] and value['stage_id']==stage['binding']['stage_id']
                 and value['model_contract_sha256']==data['model']['sha256']
                 and value['task_sha256']==contract['task_sha256']
                 and value['observations_sha256']==contract['observations_sha256']
                 and value['source_plan_sha256']==data['source_artifact_sha256']
                 and value['horizon']==contract['horizon'], 'The outcome reference belongs to a different task, source or horizon.')
        review=value['review']
        _require(type(review) is dict and set(review)=={'status','reviewer','scope'} and review['status']=='reviewed'
                 and all(type(review[k]) is str and review[k].strip() for k in ('reviewer','scope')),
                 'The private outcome requires an explicit source/outcome review.')
        target=value['target'];model_target=data['model']['target']
        _require(type(target) is dict and set(target)=={'node_id','state','observed'}
                 and target['node_id']==model_target and target['state']==stage['forecast_state']
                 and type(target['observed']) is bool, 'The outcome state or binary label differs.')
        window=stage['source_window']
        document=_prognosis_source_window(self._path(data['source_artifact_path']),data['source_artifact_sha256'],
                                         data['case_id'],window,stage['narrative'])
        originals={span['label']:span for span in document['spans']}
        spans=value['source_spans']
        _require(type(spans) is list and len(spans)==2
                 and {span.get('role') for span in spans}=={'outcome','follow_up'},
                 'Both the later outcome and follow-through to the horizon need source support.')
        texts={};positions={}
        for span in spans:
            _require(type(span) is dict and set(span)=={'role','span_id','field','start','end','text','text_sha256'},
                     'Invalid outcome source span.')
            source=originals.get(span['span_id'])
            _require(source is not None and span['field']==source['field']==window['field']
                     and span['span_id']==window['span_id']
                     and type(span['start']) is int and type(span['end']) is int
                     and window['end']<=span['start']<span['end']<=source['end']
                     and type(span['text']) is str and bool(span['text'].strip())
                     and source['text'][span['start']-source['start']:span['end']-source['start']]==span['text']
                     and sha256(span['text'].encode()).hexdigest()==span['text_sha256'],
                     'Later outcome text must be source-exact and strictly outside the predictor window.')
            texts[span['role']]=span['text'];positions[span['role']]=(span['start'],span['end'])
        _require(positions['outcome'][1]<=positions['follow_up'][0], 'Outcome and horizon follow-up order differs.')
        key=model_target+':'+target['state']
        return {'task_type':'prognosis','reviewed':True,'scorable':True,'accepted_targets':[],
                'contradicted_targets':[],'answer_space_complete':False,'binary_labels':{key:target['observed']},
                'categorical_target':None,'horizon':value['horizon'],
                'source_receipt':{'outcome_review_sha256':value['sha256'],'source_plan_sha256':value['source_plan_sha256'],
                                  'scope':'Source-reviewed reported future outcome; exposed development case, not independent accuracy.'},
                'text':'[outcome] '+texts['outcome']+'\n[follow_up] '+texts['follow_up']}

    def evaluate_prognosis(self,pilot_id,attempt_id,*,retry_failed=False):
        """No provider calls. Outcome bytes stay closed until both predictions lock."""
        from .paired_evaluation import PairedEvaluationStore
        data,ready=self._inputs(pilot_id)
        _require(data['protocol_version']==2,'This outcome path applies only to prognosis v2 pilots.')
        _require(all(g['ready'] for g in ready['gates'] if g['id']!='budget'),
                 'The bound prognosis artifacts changed or are not reviewed.')
        state=self.status(pilot_id,attempt_id)
        _require(state['registered_sha256']==data['registered']['sha256']
                 and state['model_contract_sha256']==data['model']['sha256']
                 and state['initial_snapshot_sha256']==data['snapshot']['sha256']
                 and not state['active'] and state['status']=='completed' and state.get('acceptance_status')=='passed',
                 'Both forecast arms must complete and pass before outcome access.')
        pairs=PairedEvaluationStore(self.directory/'pairs');view=pairs.get(state['pair_id'])
        _require(view['locked'] and view['pair']['contract']['task_type']=='prognosis',
                 'The matching prognosis pair must be locked before outcome access.')
        stage=data['stages'][state['stage_id']]
        contract=view['pair']['contract']
        _require(contract['task_sha256']==task_contract(stage['task'])['sha256']
                 and contract['observations_sha256']==sha256(stage['narrative'].encode()).hexdigest(),
                 'The locked forecast differs from the registered source/task.')
        if view['evaluated']:return pairs.evaluation(state['pair_id'])
        def load(locked_contract):
            _require(locked_contract==contract,'The outcome loader received another pair contract.')
            saved=_verify(_read(self.directory/'attempts'/pilot_id/f'{attempt_id}.json'))
            saved['reference_accessed']=True;self._persist(saved)
            return self._prognosis_reference(data,stage,locked_contract)
        try:
            result=pairs.evaluate(state['pair_id'],load,retry_failed=retry_failed)
        except Exception:
            saved=_verify(_read(self.directory/'attempts'/pilot_id/f'{attempt_id}.json'))
            saved['outcome_evaluation']={'status':'failed','pair_id':state['pair_id'],
                'reason':'Outcome evaluation did not complete; locked predictions remain unchanged.'}
            self._persist(saved)
            raise
        saved=_verify(_read(self.directory/'attempts'/pilot_id/f'{attempt_id}.json'))
        saved['outcome_evaluation']={'status':'completed','pair_id':state['pair_id'],
            'evaluation_sha256':result['evaluation_sha256'],
            'scope':'Reported binary outcome and probability metrics only; no thresholded categorical decision or blind accuracy claim.'}
        self._persist(saved)
        return result

    def catalog(self):
        folder=self.directory/'registered';rows=[]
        if folder.exists():
            for path in sorted(folder.glob('*.json')):
                try:rows.append(self.get(path.stem))
                except (ValueError,OSError,KeyError,TypeError):pass
        return {'pilots':rows}

    def _attempts(self,pilot_id):
        folder=self.directory/'attempts'/pilot_id
        if not folder.exists():return []
        return sorted([_verify(_read(p)) for p in folder.glob('*.json')],key=lambda x:x['created_at'])

    def get(self,pilot_id):
        data,ready=self._inputs(pilot_id);attempts=self._attempts(pilot_id);stages=[];previous=True
        for sid,stage in data['stages'].items():
            matches=[a for a in attempts if a['stage_id']==sid and a['registered_sha256']==data['registered']['sha256']]
            latest=matches[-1] if matches else None
            reasons=list(ready['blockers'])
            if not previous:reasons.append('Complete the preceding stage before starting this one.')
            if latest:reasons.append('This stage already has a saved attempt; review it. Automatic retry is disabled.')
            stages.append({'stage_id':sid,'label':stage['label'],'status':latest['status'] if latest else 'not_started','acceptance_status':latest.get('acceptance_status') if latest else None,'latest_attempt_id':latest['attempt_id'] if latest else None,
                           'readiness':{'ready':not reasons,'blockers':reasons,'gates':ready['gates']}})
            previous=bool(latest and latest['status']=='completed' and latest.get('acceptance_status')=='passed')
        return {'pilot_id':pilot_id,'label':data['model']['label'],'model_id':data['model']['model_id'],'model_contract_sha256':data['model']['sha256'],
                'readiness':ready,'stages':stages,'development_only':True,'full_study_ready':False,
                'task_type':data['model']['task_type'],'protocol_version':data['protocol_version']}

    def status(self,pilot_id,attempt_id):
        _identity(pilot_id);_identity(attempt_id,32)
        with self.lock:
            state=_verify(_read(self.directory/'attempts'/pilot_id/f'{attempt_id}.json'))
            _require(state['pilot_id']==pilot_id,'Attempt belongs to another pilot.')
            active=attempt_id in self.active
        result=deepcopy(state);result['record_sha256']=result.pop('sha256');result['saved_status']=state['status'];result['active']=active
        if not active and state['status'] in {'queued','running','stopping'}:result['status']='interrupted'
        result['unconfirmed_calls']=1 if result.get('in_flight') and not active else 0
        result['review_required']=result['status'] in {'failed','unconfirmed','interrupted'}
        peers=[a for a in self._attempts(pilot_id) if a['stage_id']==state['stage_id'] and a['registered_sha256']==state['registered_sha256']]
        result['retry_allowed']=(not active and not state.get('in_flight') and bool(peers)
            and peers[-1]['attempt_id']==attempt_id and self._retryable(state))
        if self._registered(pilot_id)['schema_version']==2:
            from .paired_evaluation import PairedEvaluationStore
            view=PairedEvaluationStore(self.directory/'pairs').get(state['pair_id']) if state.get('pair_id') else {}
            result['paired_predictions_locked']=bool(view.get('locked'))
            result['outcome_evaluated']=bool(view.get('evaluated'))
            result['outcome_evaluation_available']=(not active and state['status']=='completed'
                and state.get('acceptance_status')=='passed' and result['paired_predictions_locked']
                and not result['outcome_evaluated'] and state.get('outcome_evaluation',{}).get('status')!='failed')
        return result

    def _persist(self,state):
        with self.lock:
            state['updated_at']=_now();state['sha256']=digest({k:v for k,v in state.items() if k!='sha256'})
            _write(self.directory/'attempts'/state['pilot_id']/f"{state['attempt_id']}.json",state)

    @staticmethod
    def _retryable(state):
        return state['status']=='failed' or (state['status']=='completed' and state.get('acceptance_status')=='failed')

    def retry(self,pilot_id,attempt_id):
        old=self.status(pilot_id,attempt_id)
        _require(old['retry_allowed'],'Only the latest confirmed failed attempt can be retried explicitly.')
        return self.start(pilot_id,old['stage_id'],_retry_of=attempt_id)

    def start(self,pilot_id,stage_id,*,_retry_of=None,_recovery_plan=None,_acknowledge_unknown=False):
        with self.lock:
            if not self.capacity.acquire(blocking=False):raise TypedPilotError('Another execution is active.')
            try:
                data,ready=self._inputs(pilot_id);view=self.get(pilot_id)
                stage=next((s for s in view['stages'] if s['stage_id']==stage_id),None)
                _require(stage is not None,'Unknown registered stage.')
                if _recovery_plan is not None:
                    _require(_retry_of is None and ready['ready'],'The frozen recovery configuration is not ready.')
                    _require(_recovery_plan['stage_id']==stage_id and _recovery_plan['pilot_id']==pilot_id,
                             'The recovery stage differs from its plan.')
                    _require(not _recovery_plan['unknown_request_ack_required'] or _acknowledge_unknown,
                             'Explicit acknowledgement of the original unknown request is required.')
                    data['recovery']=self._validate_recovery(_recovery_plan,data)
                    self._check_recovery_sources(data,data['recovery']['partial'])
                elif _retry_of is None:
                    _require(stage['readiness']['ready'],' '.join(stage['readiness']['blockers']))
                else:
                    old=self.status(pilot_id,_retry_of)
                    _require(old['retry_allowed'] and old['stage_id']==stage_id
                             and old['registered_sha256']==data['registered']['sha256'], 'The failed attempt or configuration changed.')
                    _require(ready['ready'],' '.join(ready['blockers']))
                    earlier=view['stages'][:view['stages'].index(stage)]
                    _require(all(s['status']=='completed' and s.get('acceptance_status')=='passed' for s in earlier),
                             'Earlier stages must still pass before retrying this stage.')
                attempt=uuid.uuid4().hex;state={'schema_version':1,'attempt_id':attempt,'pilot_id':pilot_id,'stage_id':stage_id,'registered_sha256':data['registered']['sha256'],
                    'status':'queued','acceptance_status':'not_evaluated','retry_of':_retry_of,'initial_snapshot_sha256':data['snapshot']['sha256'],'model_contract_sha256':data['model']['sha256'],'created_at':_now(),'updated_at':_now(),'arms':{a:{'status':'not_started','acceptance_status':'not_evaluated','run_id':None,'progress_id':None} for a in ARMS},
                    'progress_id':None,'history_run_ids':{},'provider_calls_started':0,'in_flight':None,'stop_requested':False,'reference_accessed':False,'development_only':True,'pair_id':None}
                if _recovery_plan is not None:
                    state.update(recovery_plan_sha256=_recovery_plan['sha256'],recovery_of=_recovery_plan['original_attempt_id'],
                                 acknowledged_unknown=bool(_acknowledge_unknown),reused_provider_calls=0)
                self._persist(state);event=threading.Event();thread=threading.Thread(target=self._work,args=(data,state,event),daemon=True)
                self.active[attempt]=thread;self.states[attempt]=state;self.stops[attempt]=event;thread.start()
            except Exception:
                if 'attempt' in locals():
                    self.active.pop(attempt,None);self.states.pop(attempt,None);self.stops.pop(attempt,None)
                self.capacity.release();raise
        return self.status(pilot_id,attempt)

    def stop(self,pilot_id,attempt_id):
        state=self.status(pilot_id,attempt_id)
        with self.lock:
            if attempt_id in self.active:
                self.stops[attempt_id].set();live=self.states[attempt_id];live['stop_requested']=True;live['status']='stopping';self._persist(live)
                if live['progress_id']:progress.request_stop(live['progress_id'])
        return self.status(pilot_id,attempt_id)

    def _assert_current(self,data):
        current=self._registered(data['registered']['pilot_id'])
        _require(current['sha256']==data['registered']['sha256'],'Pilot configuration changed; no next call is permitted.')
        model=self._reference(data['manifest']['model'])
        _require(model==data['model'],'The frozen model contract changed.')
        _require(self._reference(data['manifest']['source_packet_manifest'])['model_contract_sha256']==data['model']['sha256'],'The source packet manifest changed.')
        for stage in data['stages'].values():
            _require(self._reference(stage['packet_reference'])==stage['packet'],'A frozen evidence packet changed.')
        service=ModelService(self.root/'runtime/model_workbench')
        _require(service.get_snapshot(data['snapshot']['sha256'])==data['snapshot'],'The frozen parameter snapshot changed.')
        active=self._sources();cfg=data['registered']['config'];policy=deepcopy(active['policy']);policy.setdefault('mode','frozen');policy.setdefault('discovery_hosts',[])
        _require(active['record_sha256']==cfg['source_configuration_sha256'] and digest(policy)==cfg['source_policy_sha256']
                 and digest(active['screening'])==cfg['screening_sha256'] and digest(self._models())==cfg['shared_model_sha256'], 'Source or provider configuration changed; no next call is permitted.')
        if 'recovery' in data:
            self._validate_recovery(data['recovery']['plan'],data,latest=False)

    def _runtime_hash(self):
        files=sorted((self.root/'v3').glob('*.py'))
        _require(bool(files),'Recovery requires an identifiable installed runtime.')
        for name in ('server.py','config/models.json'):
            path=self.root/name
            if path.is_file():files.append(path)
        hashes={str(p.relative_to(self.root)):sha256(_safe(p).read_bytes()).hexdigest() for p in files}
        return digest(hashes)

    def _run_record(self,run_id):
        _require(type(run_id) is str and re.fullmatch(r'[a-f0-9-]{32,36}',run_id)
                 and uuid.UUID(run_id).hex==run_id.replace('-',''), 'Invalid saved run identity.')
        value=self.run_loader(run_id) if self.run_loader else _read(self.root/'runtime/runs'/f'{run_id}.json')
        _require(type(value) is dict and value.get('run_id')==run_id,'A saved recovery run is unavailable.')
        return deepcopy(value)

    def _private_plans(self):
        paths=sorted((self.root/'runtime/research_access/receipts/private_plans').glob('*.json'))
        _require(len(paths)<=10000,'The private plan inventory exceeds the recovery bound.')
        return [_read(p) for p in paths]

    def _check_recovery_sources(self,data,partial):
        """Rescreen pinned cached sources before allowing their saved reuse."""
        from .research_tools import _reference_parts
        gateway=None;checked=set();retrieved={};handoffs=[]
        policy_hash=data['registered']['config']['source_policy_sha256']
        for event in partial.get('events',[]):
            if event.get('stage')=='source_research_plan':
                handoffs=event.get('input',{}).get('source_handoffs',[])
                _require(type(handoffs) is list and len(handoffs)<=5,'Invalid saved source handoff inventory.')
                continue
            if event.get('stage')!='source_research':continue
            output=event.get('output',{});receipts=output.get('receipts',[])
            _require(type(receipts) is list and all(r.get('policy_sha256')==policy_hash for r in receipts),
                     'Saved source receipts differ from the frozen policy.')
            references=output.get('references',[])
            _require(type(references) is list and len(references)<=20
                     and len(json.dumps(references,ensure_ascii=False).encode('utf-8'))<=250000
                     and all(type(ref.get('text')) is str and ref['text'].strip()
                             and len(ref['text'])<=50000 for ref in references),
                     'Saved source references exceed context capacity.')
            by_id={ref.get('id'):ref for ref in references}
            _require(len(by_id)==len(references),'Saved source reference IDs are duplicated.')
            chunk_sources={}
            for handoff in handoffs:
                _require(type(handoff) is dict and type(handoff.get('parts')) is list
                         and 1<len(handoff['parts'])<=20,'Invalid saved source chunk metadata.')
                for part in handoff['parts']:
                    identifier=part.get('reference_id')
                    _require(identifier in by_id and identifier not in chunk_sources,
                             'Saved source chunks are missing or repeated.')
                    chunk_sources[identifier]=handoff
            handoffs=[]
            allowed={r['source_id'] for r in receipts if r.get('status')=='allowed'}
            for reference in references:
                _require(reference.get('id') in allowed,'A replayed source lacks an allowed receipt.')
                identity=(reference.get('id'),reference.get('url'),digest(reference.get('text')))
                handoff=chunk_sources.get(reference.get('id'))
                # Validate each occurrence's metadata, even when retrieval for
                # the same source or reference was already checked.
                if identity in checked and handoff is None:continue
                if gateway is None:
                    from .source_gateway import FrozenSourceGateway
                    gateway=FrozenSourceGateway(data['source']['policy'],data['source']['screening'],
                        root=self.root/'runtime/research_access/receipts',allow_network=False,
                        corpus_root=self.root/'runtime/source_screening/full_corpus')
                url=reference['url']
                if url not in retrieved:retrieved[url]=gateway.retrieve(url,'with_history')
                result=retrieved[url]
                content=result.get('content',{})
                if handoff is None:
                    _require(result.get('decision')=='allowed' and content.get('source_id')==reference['id']
                             and content.get('url')==url and content.get('text')==reference['text'],
                             'The frozen cached source no longer matches its saved permitted content.')
                else:
                    original=handoff.get('source_receipt')
                    _require(type(original) is dict,'The saved chunk source receipt is unavailable.')
                    _verify(original,'receipt_sha256')
                    _require(result.get('decision')=='allowed'
                             and original.get('decision')=='allowed'
                             and original.get('policy_sha256')==policy_hash
                             and original.get('screening_sha256')==data['registered']['config']['screening_sha256']
                             and original.get('content_sha256')==result.get('receipt',{}).get('content_sha256')
                             and handoff.get('canonical_source_id')==handoff.get('source_id')==content.get('source_id')
                             and original.get('source_ref_sha256')==digest(content.get('source_id'))
                             and handoff.get('url')==content.get('url')==url
                             and type(content.get('text')) is str,
                             'The frozen cached chunk source no longer matches its saved permitted content.')
                    parts,expected=_reference_parts(content['source_id'],url,content['text'],original)
                    _require(expected==handoff and all(by_id.get(part['id'])==part for part in parts),
                             'The saved source chunk hashes, offsets or reconstruction differ.')
                checked.add(identity)

    def prepare_recovery(self,pilot_id,attempt_id):
        """Save a no-call continuation plan; never reclassify the original failure."""
        data,ready=self._inputs(pilot_id)
        _require(data['protocol_version']==1,'Exact-prefix transport recovery is not yet supported for prognosis pilots.')
        _require(ready['ready'],' '.join(ready['blockers']))
        old=_verify(_read(self.directory/'attempts'/pilot_id/f'{_identity(attempt_id,32)}.json'))
        _require(old['pilot_id']==pilot_id and old['registered_sha256']==data['registered']['sha256'], 'Recovery registration differs.')
        _require(self._attempts(pilot_id)[-1]['attempt_id']==attempt_id and attempt_id not in self.active,
                 'Only the latest inactive attempt can be continued.')
        _require(old['status'] in {'failed','unconfirmed','interrupted'}
                 and old['arms']['without_history']['status']=='completed'
                 and old['arms']['without_history'].get('acceptance_status')=='passed'
                 and old['arms']['with_history']['status'] in {'failed','unconfirmed','interrupted'},
                 'Recovery requires a passed saved control arm and an incomplete history arm.')
        baseline=self._run_record(old['arms']['without_history']['run_id'])
        partial=self._run_record(old['arms']['with_history']['run_id'])
        for arm,result in (('without_history',baseline),('with_history',partial)):
            provenance=result.get('development_provenance',{})
            _require(provenance.get('pilot_id')==pilot_id and provenance.get('attempt_id')==attempt_id
                     and provenance.get('stage_id')==old['stage_id'] and provenance.get('condition')==arm
                     and provenance.get('evidence_packet_sha256')==data['stages'][old['stage_id']]['packet']['sha256']
                     and result.get('model_contract',{}).get('sha256')==data['model']['sha256']
                     and result.get('parameter_service',{}).get('snapshot',{}).get('sha256')==data['snapshot']['sha256'],
                     'Saved recovery evidence or model binding differs.')
        replay=_RecoveryReplay(partial,self._private_plans(),None,self._models())
        self._check_recovery_sources(data,partial)
        from .paired_evaluation import PairedEvaluationStore
        pair=PairedEvaluationStore(self.directory/'pairs').get(old['pair_id'])
        prediction=pair['predictions']['without_history']
        _require(prediction['prediction']['raw_output'].get('run_id')==baseline['run_id'],
                 'The saved control prediction does not match its original pair.')
        budget=ExecutionBudget(self.root/'runtime/execution_budget.json')._read()
        baseline_calls=_completed_provider_calls(baseline)
        parent_plan_id=old.get('recovery_plan_sha256');chain=[]
        if parent_plan_id is not None:
            _identity(parent_plan_id)
            parent=_verify(_read(self.directory/'recovery_plans'/f'{parent_plan_id}.json'))
            _require(parent['sha256']==parent_plan_id and parent['pilot_id']==pilot_id
                     and parent['original_attempt_id']==old.get('recovery_of'),
                     'The previous recovery provenance changed.')
            chain=deepcopy(parent.get('recovery_chain',[parent['original_attempt_id']]))
        _require(type(chain) is list and len(chain)<32 and attempt_id not in chain,
                 'The recovery ancestry is invalid or exceeds capacity.')
        for identifier in chain:_identity(identifier,32)
        chain.append(attempt_id)
        plan={'schema_version':1,'pilot_id':pilot_id,'original_attempt_id':attempt_id,
              'original_attempt_sha256':old['sha256'],'registered_sha256':old['registered_sha256'],
              'stage_id':old['stage_id'],'baseline_run_id':baseline['run_id'],'baseline_sha256':digest(baseline),
              'partial_run_id':partial['run_id'],'partial_sha256':digest(partial),'runtime_sha256':self._runtime_hash(),
              'resume_arm':'with_history','resume_stage':'encode','max_new_provider_calls':5,
              'parent_recovery_plan_sha256':parent_plan_id,'recovery_chain':chain,
              'original_pair_id':old['pair_id'],'baseline_prediction_sha256':prediction['prediction_sha256'],
              'baseline_context_id':prediction['prediction']['provenance']['fresh_context_id'],
              'baseline_reused_provider_calls':baseline_calls,'history_prefix_reused_provider_calls':len(replay.queue)+len(replay.sources),
              'reused_provider_calls':baseline_calls+len(replay.queue)+len(replay.sources),
              'budget_prefix_length':len(budget['reservations']),'budget_prefix_sha256':digest(budget['reservations']),
              'budget_limits':{k:budget[k] for k in ('max_usd','max_calls','max_seconds')},
              'unknown_request_ack_required':bool(old.get('in_flight')),
              'usage_status':'Original missing usage and reservations remain unchanged.',
              'created_at':_now()}
        plan['sha256']=digest(plan)
        _write(self.directory/'recovery_plans'/f"{plan['sha256']}.json",plan)
        return deepcopy(plan)

    def _validate_recovery(self,plan,data,*,latest=True):
        _verify(plan)
        _require(plan['registered_sha256']==data['registered']['sha256']
                 and plan['runtime_sha256']==self._runtime_hash(), 'The recovery configuration or installed code changed.')
        old=_verify(_read(self.directory/'attempts'/plan['pilot_id']/f"{plan['original_attempt_id']}.json"))
        _require(old['sha256']==plan['original_attempt_sha256'],'The original recovery attempt changed.')
        parent_id=plan.get('parent_recovery_plan_sha256')
        if parent_id is not None:
            parent=_verify(_read(self.directory/'recovery_plans'/f'{_identity(parent_id)}.json'))
            expected_chain=parent.get('recovery_chain',[parent['original_attempt_id']])+[old['attempt_id']]
            _require(parent['sha256']==parent_id and old.get('recovery_plan_sha256')==parent_id
                     and plan.get('recovery_chain')==expected_chain,
                     'The previous recovery chain changed.')
        if latest:_require(self._attempts(plan['pilot_id'])[-1]['attempt_id']==old['attempt_id'], 'Recovery was already superseded.')
        baseline=self._run_record(plan['baseline_run_id']);partial=self._run_record(plan['partial_run_id'])
        _require(digest(baseline)==plan['baseline_sha256'] and digest(partial)==plan['partial_sha256'], 'A saved recovery run changed.')
        from .paired_evaluation import PairedEvaluationStore
        prediction=PairedEvaluationStore(self.directory/'pairs').get(plan['original_pair_id'])['predictions']['without_history']
        _require(prediction['prediction_sha256']==plan['baseline_prediction_sha256'], 'The original control prediction changed.')
        budget=ExecutionBudget(self.root/'runtime/execution_budget.json')._read()
        _require({k:budget[k] for k in ('max_usd','max_calls','max_seconds')}==plan['budget_limits']
                 and digest(budget['reservations'][:plan['budget_prefix_length']])==plan['budget_prefix_sha256'],
                 'The recovery budget limits or original reservations changed.')
        return {'plan':deepcopy(plan),'baseline':baseline,'partial':partial}

    def recover(self,pilot_id,plan_id,*,acknowledge_unknown=False):
        _identity(plan_id)
        plan=_verify(_read(self.directory/'recovery_plans'/f'{plan_id}.json'))
        _require(plan['sha256']==plan_id and plan['pilot_id']==pilot_id,'The recovery plan identity differs from its requested ID.')
        _require(type(acknowledge_unknown) is bool and (not plan['unknown_request_ack_required'] or acknowledge_unknown),
                 'Explicit acknowledgement of the original unknown request is required.')
        return self.start(pilot_id,plan['stage_id'],_recovery_plan=plan, _acknowledge_unknown=acknowledge_unknown)

    def get_recovery(self,pilot_id,plan_id):
        _identity(plan_id)
        plan=_verify(_read(self.directory/'recovery_plans'/f'{plan_id}.json'))
        _require(plan['sha256']==plan_id and plan['pilot_id']==pilot_id,'The recovery plan identity differs from its requested ID.')
        data,ready=self._inputs(pilot_id)
        blockers=list(ready['blockers'])
        try:self._validate_recovery(plan,data)
        except (ValueError,OSError,KeyError,TypeError):
            blockers.append('The saved recovery plan is stale, superseded or its bound artifacts changed.')
        return {**deepcopy(plan),'readiness':{'ready':not blockers,'blockers':blockers},
                'development_only':True,'full_study_ready':False}

    def _work(self,data,state,stop):
        arm=None
        def check():
            if stop.is_set():raise progress.RunCancelled('Stopped by user.')
            self._assert_current(data)
        try:
            from .paired_evaluation import PairedEvaluationStore
            from .study_service import history_context
            from .research_tools import SpecialistResearch
            from .source_gateway import FrozenSourceGateway
            from .providers import LiveProviders
            from .engine import run
            check();cfg=data['registered']['config'];stage=data['stages'][state['stage_id']]
            models=ModelService(self.root/'runtime/model_workbench')
            prepared=models.prepare(data['model']['sha256'],data['snapshot']['source_context'])
            _require(callable(self.source_guard),'The server source guard is unavailable.')
            guard=self.source_guard(prepared)
            _require(type(guard) is dict and guard.get('status')=='allowed'
                     and guard.get('configuration_sha256')==cfg['source_configuration_sha256']
                     and guard.get('policy_sha256')==cfg['source_policy_sha256']
                     and guard.get('screening_sha256')==cfg['screening_sha256'], 'Parameter source guard did not confirm the frozen configuration.')
            check()
            provider=self.provider_factory() if self.provider_factory else LiveProviders(require_budget=True)
            _require(digest(provider.configuration['models'])==cfg['shared_model_sha256'],'Provider models changed before execution.')
            _require(Path(provider.budget.path).absolute()==(self.root/'runtime/execution_budget.json').absolute(),'Provider must use the existing shared budget.')
            history,history_receipt=history_context(data['history'],stage['narrative'])
            task=(deepcopy(stage['task']) if data['protocol_version']==2 else
                  {'task_type':data['model']['task_type'],'question':data['model']['question'],'observation_cutoff':stage['cutoff'],'forecast_event':None,'forecast_horizon':None})
            contract={'study_id':'typed-pilot-'+state['pilot_id'][:16],'case_id':data['case_id']+':'+state['stage_id'],
                'task_type':task['task_type'],'target_id':data['model']['target'],
                'horizon':{'kind':'event','description':task['forecast_horizon']} if data['protocol_version']==2 else None,'task_sha256':task_contract(task)['sha256'],
                'observations_sha256':sha256(stage['narrative'].encode()).hexdigest(),'shared_settings_sha256':digest({'registration':data['registered']['sha256'],'packet':stage['packet']['sha256'],'attempt_id':state['attempt_id'],'retry_of':state.get('retry_of'),
                    **({'recovery_plan_sha256':state['recovery_plan_sha256']} if state.get('recovery_plan_sha256') else {})}),
                'source_policy_sha256':cfg['source_policy_sha256'],'shared_model_sha256':cfg['shared_model_sha256'],
                'history_knowledge_sha256':data['history']['version_id'],'baseline_table_sha256':data['snapshot']['sha256'],'history_table_sha256':data['snapshot']['sha256']}
            pairs=PairedEvaluationStore(self.directory/'pairs');pair=pairs.create(contract);state['pair_id']=pair['pair_id'];self._persist(state)
            service=self
            class Tracked:
                def preflight(self):check();return provider.preflight()
                def invoke(self,method,*args):
                    check();state['provider_calls_started']+=1;state['in_flight']={'arm':arm,'method':method};service._persist(state)
                    try:packet=getattr(provider,method)(*args)
                    except Exception as error:
                        if getattr(error,'request_sent',None) is False:state['in_flight']=None;service._persist(state)
                        raise
                    state['in_flight']=None;service._persist(state);return packet
                def complete(self,*args):return self.invoke('complete',*args)
                def score(self,*args):return self.invoke('score',*args)
            tracked=Tracked()
            gateway=(self.gateway_factory(data['source']) if self.gateway_factory else FrozenSourceGateway(data['source']['policy'],data['source']['screening'],root=self.root/'runtime/research_access/receipts',allow_network=True,corpus_root=self.root/'runtime/source_screening/full_corpus'))
            research=self.research_factory(gateway,tracked) if self.research_factory else SpecialistResearch(gateway,tracked)
            runner=self.engine_runner or run
            for arm in ARMS:
                check();pid=uuid.uuid4().hex;fresh=uuid.uuid4().hex
                if 'recovery' in data:
                    fresh=(data['recovery']['plan']['baseline_context_id'] if arm=='without_history'
                           else 'continued:'+data['recovery']['plan']['original_attempt_id']+':with_history')
                state['progress_id']=pid;state['arms'][arm].update(status='running',progress_id=pid);state['status']='running';self._persist(state);progress.begin(pid)
                replay=None
                try:
                    if 'recovery' in data and arm=='without_history':
                        result=deepcopy(data['recovery']['baseline'])
                        for event in result.get('events',[]):event['replayed']=True
                        result['recovery_reuse']={'original_run_id':data['recovery']['plan']['baseline_run_id'],
                            'original_run_sha256':data['recovery']['plan']['baseline_sha256'],'completed_arm_reused':True,
                            'context_reused':True,'original_context_id':fresh}
                        state['reused_provider_calls']+=data['recovery']['plan']['baseline_reused_provider_calls']
                    else:
                        if 'recovery' in data:
                            def reused():
                                state['reused_provider_calls']+=1;self._persist(state)
                            replay=_RecoveryReplay(data['recovery']['partial'],self._private_plans(),tracked,self._models(),
                                max_live_calls=data['recovery']['plan']['max_new_provider_calls'],on_replay=reused)
                        with progress.track(pid):
                            result=runner(stage['narrative'],mode='live',condition=arm,providers=replay or tracked,historical_reports=[],
                            historical_knowledge=deepcopy(history) if arm=='with_history' else None,shared_references=[],research=replay.research if replay else research,
                            task=deepcopy(task),model_contract=deepcopy(data['model']),parameter_snapshot=deepcopy(data['snapshot']),admitted_model=deepcopy(data['admission']),
                            shared_initial_parameters=arm=='with_history',evidence_packet=deepcopy(stage['packet']),evidence_binding=deepcopy(stage['binding']),cancel_check=check)
                        if replay:replay.annotate(result)
                    _require(result.get('status')=='completed','The stage did not complete.');progress.finish(pid,success=True)
                except Exception as error:
                    partial=getattr(error,'partial',None)
                    progress.finish(pid,success=False,cancelled=stop.is_set() or isinstance(error,progress.RunCancelled))
                    if isinstance(partial,dict):
                        if replay:replay.annotate(partial,failed=True)
                        self._save_result(partial,state,arm,stage,failed=True)
                    raise
                result=self._save_result(result,state,arm,stage)
                provenance={'contract_sha256':pair['contract_sha256'],'observations_sha256':contract['observations_sha256'],
                    'shared_settings_sha256':contract['shared_settings_sha256'],'source_policy_sha256':contract['source_policy_sha256'],
                    'shared_model_sha256':contract['shared_model_sha256'],'knowledge_sha256':None if arm=='without_history' else contract['history_knowledge_sha256'],
                    'table_sha256':data['snapshot']['sha256'],'fresh_context_id':fresh}
                forecast=self._forecast_probability(result,stage,data['model']) if data['protocol_version']==2 else None
                pairs.save_prediction(pair['pair_id'],arm,{'status':'completed','leading':None,'candidates':[],
                    'probabilities':{forecast[0]:forecast[1]} if forecast else {},'probability_kind':'binary' if forecast else 'none',
                    'text':result.get('after',{}).get('text',''),'raw_output':result,'provenance':provenance})
                state['arms'][arm]['status']='completed';self._persist(state)
            check();locked=pairs.lock(pair['pair_id']);state['lock_sha256']=locked['lock_sha256'];state['status']='completed';state['acceptance_status']='passed' if all(state['arms'][a]['acceptance_status']=='passed' for a in ARMS) else 'failed';self._persist(state)
        except Exception:
            state['status']='cancelled' if stop.is_set() else 'unconfirmed' if state['in_flight'] else 'failed'
            if data.get('protocol_version')==2 and any(a.get('acceptance_status')=='failed' for a in state['arms'].values()):
                state['acceptance_status']='failed'
            state['error']='The typed pilot stopped. Inspect saved progress and retained results; no automatic retry was made.'
            if arm is not None and state['arms'][arm]['status']=='running':state['arms'][arm]['status']=state['status']
            self._persist(state)
        finally:
            with self.lock:self.active.pop(state['attempt_id'],None);self.stops.pop(state['attempt_id'],None);self.states.pop(state['attempt_id'],None)
            self.capacity.release()

    def _save_result(self,result,state,arm,stage,failed=False):
        result['label']='Development typed pilot / '+state['stage_id']+' / '+arm+(' / failed' if failed else '')
        result['development_provenance']={'pilot_id':state['pilot_id'],'attempt_id':state['attempt_id'],'stage_id':state['stage_id'],
            'condition':arm,'reference_accessed':False,'not_a_held_out_score':True,'same_initial_table':True,'evidence_packet_sha256':stage['packet']['sha256']}
        if state.get('recovery_plan_sha256'):
            result['development_provenance'].update(recovery_of=state['recovery_of'],recovery_plan_sha256=state['recovery_plan_sha256'])
        checks={'status':'not_evaluated' if failed else 'failed','scope':'Development workflow conformance only, not physical truth or held-out accuracy.'}
        if not failed:
            eligibility=result.get('encoding',{}).get('eligibility',{})
            valid_receipt=False
            try:
                _verify(eligibility)
                valid_receipt=(eligibility['model_contract_sha256']==state['model_contract_sha256']
                               and eligibility['packet_sha256']==stage['packet']['sha256'])
            except (ValueError,KeyError,TypeError):pass
            actual_original=eligibility.get('original_evidence')
            actual_effective=result.get('encoding',{}).get('evidence')
            checks.update(expected_original_evidence=deepcopy(stage['expected_original']),
                          expected_effective_evidence=deepcopy(stage['expected_effective']),
                          actual_original_evidence=deepcopy(actual_original),actual_effective_evidence=deepcopy(actual_effective),
                          original_matches=actual_original==stage['expected_original'],
                          effective_matches=actual_effective==stage['expected_effective'] and eligibility.get('effective_evidence')==actual_effective,
                          eligibility_receipt_verified=valid_receipt,
                          bayesian_computed=result.get('bayesian',{}).get('status')=='computed',
                          initial_table_matches=result.get('parameter_service',{}).get('snapshot',{}).get('sha256')==state['initial_snapshot_sha256'])
            if 'task' in stage:
                try:
                    model=validate_model_contract(result['model_contract'])
                    self._forecast_probability(result,stage,model)
                    checks['forecast_target_and_horizon_match']=True
                except (ValueError,KeyError,TypeError):checks['forecast_target_and_horizon_match']=False
            keys=['original_matches','effective_matches','eligibility_receipt_verified','bayesian_computed','initial_table_matches']
            if 'task' in stage:keys.append('forecast_target_and_horizon_match')
            checks['status']='passed' if all(checks[key] for key in keys) else 'failed'
        result['pilot_checks']=checks
        state['arms'][arm]['acceptance_status']=checks['status']
        if state.get('recovery_plan_sha256'):
            from .costs import safe_cost_summary
            result['cost_summary']=safe_cost_summary(result)
        saved=self.saver(result)
        rid=saved.get('run_id',result.get('run_id'));state['arms'][arm]['run_id']=rid;state['history_run_ids'][arm]=rid;self._persist(state)
        return saved
