"""Read-only evidence exports from saved real-study objects.

No loaders, provider calls or readiness mutations live here. Reference text is
released only when supplied prediction, lock and evaluation receipts agree.
"""
from copy import deepcopy
from html import escape
import json

from .real_cohort import digest
from .paired_evaluation import ARMS, CATEGORIES
import re

PARTS = ('p1', 'p2', 'p3', 'p4', 'combined')
ANALYSIS_LABELS = {
    'primary': 'Primary analysis · quarantined events excluded',
    'flagged_sensitivity': 'Flagged sensitivity analysis · quarantined, not confirmed leakage',
    'legacy_unclassified': 'Legacy results · no verified cohort disposition; not classified as primary',
}
NUMERICAL_LABELS = {
    'qualitative_only': 'Qualitative reasoning only; numerical inference unavailable',
    'numerical_computed': 'Numerical calculation recorded; applicability needs separate review',
    'numerical_not_run': 'Numerical calculation not reached or not run',
    'not_recorded': 'Numerical availability not recorded',
}
PAIR_OUTCOMES=('both_correct','history_only_correct','baseline_only_correct','neither_correct',
               'unresolved','unscorable','missing')
_PRIVATE = {'screening_index', 'source_index', 'private_index', 'text_fingerprints', 'held_out', 'assigned_history',
            'api_key', 'authorization', 'secret', 'password', 'access_token', 'refresh_token', 'request', 'response', 'headers'}


class StudyReportError(ValueError):
    pass


def _require(ok, message):
    if not ok: raise StudyReportError(message)


def _verified(value, field):
    return (type(value) is dict and type(value.get(field)) is str
            and value[field] == digest({k:v for k,v in value.items() if k != field}))


def _safe(value):
    if type(value) is dict:
        return {k:_safe(v) for k,v in value.items() if k.casefold() not in _PRIVATE}
    if type(value) is list: return [_safe(v) for v in value]
    return deepcopy(value)


def _pick(value, fields):
    return {key:_safe(value[key]) for key in fields if key in value}


def _numerical_availability(raw):
    """Describe saved calculation status, never infer model applicability."""
    bayesian=raw.get('bayesian') if type(raw.get('bayesian')) is dict else {}
    status=bayesian.get('status')
    if type(status) is not str:status=None
    mode={'computed':'numerical_computed','unavailable':'qualitative_only',
          'not_run':'numerical_not_run'}.get(status,'not_recorded')
    reason=bayesian.get('reason')
    if type(reason) is not str or not reason.strip():
        reason={
            'qualitative_only':'The saved run marks Bayesian inference unavailable; its text and Jev estimates are not a numerical diagnosis or forecast.',
            'numerical_computed':'A calculation is saved. Its existence does not establish a scientifically validated or applicable model.',
            'numerical_not_run':'No completed numerical calculation is saved for this attempt.',
            'not_recorded':'The saved output does not identify whether numerical inference was available.',
        }[mode]
    return {'mode':mode,'label':NUMERICAL_LABELS[mode],'saved_bayesian_status':status,
            'reason':reason,'scientific_validation_claim':False}


def _pair(value, study_id):
    _require(type(value) is dict and type(value.get('predictions')) is dict, 'Invalid saved paired result.')
    pair=value.get('pair',{})
    _require(_verified(pair,'record_sha256') and pair.get('contract_sha256')==digest(pair.get('contract'))
             and pair.get('rubric_sha256')==digest(pair.get('rubric')), 'Paired contract failed its saved integrity check.')
    contract=pair['contract'];identity=pair['pair_id']
    _require(contract.get('study_id')==study_id, 'A report cannot include another study’s results.')
    predictions={}
    for arm,record in value['predictions'].items():
        _require(arm in ARMS and _verified(record,'prediction_sha256') and record.get('pair_id')==identity
                 and record.get('condition')==arm, 'Prediction failed its saved integrity check.')
        prediction=record['prediction']
        _require(prediction.get('provenance',{}).get('contract_sha256')==pair['contract_sha256'],
                 'Prediction does not belong to its paired contract.')
        raw=prediction.get('raw_output') or {}
        predictions[arm]={'status':prediction['status'], 'saved_at':record['saved_at'],
            'prediction_sha256':record['prediction_sha256'],
            'numerical_availability':_numerical_availability(raw),
            **_pick(prediction,('text','leading','candidates','probabilities','probability_kind','provenance','failure_reason')),
            'run':_pick(raw,('run_id','status','mode','narrative','task','model_readiness','model_admission',
                'bayesian','shared_inverse_receipt','specialist_updates','requested_answer','before','after',
                'outcomes','decision_support','warnings','cost_summary','events','routing','assessments',
                'synthesis','rankings','selected','candidate_handoff','encoding','final_review','final_explanation',
                'historical_context_selection'))}
    lock=value.get('lock_receipt',{})
    locked=(_verified(lock,'lock_sha256') and lock.get('pair_id')==identity
        and lock.get('contract_sha256')==pair['contract_sha256'] and lock.get('rubric_sha256')==pair['rubric_sha256']
        and set(value['predictions'])==set(ARMS)
        and lock.get('prediction_hashes')=={arm:value['predictions'][arm]['prediction_sha256'] for arm in ARMS}
        and value['predictions'][ARMS[0]]['prediction']['provenance'].get('fresh_context_id') !=
            value['predictions'][ARMS[1]]['prediction']['provenance'].get('fresh_context_id'))
    evaluation=value.get('evaluation',{})
    evaluated=(locked and _verified(evaluation,'evaluation_sha256') and evaluation.get('pair_id')==identity
        and evaluation.get('lock_sha256')==lock['lock_sha256'] and evaluation.get('rubric_sha256')==pair['rubric_sha256']
        and evaluation.get('reference_sha256')==digest(evaluation.get('reference')))
    analysis_group=contract.get('analysis_group','legacy_unclassified')
    if analysis_group!='legacy_unclassified' or 'cohort_disposition_id' in contract:
        _require(analysis_group in ('primary','flagged_sensitivity') and
                 type(contract.get('cohort_disposition_id')) is str and
                 re.fullmatch(r'[a-f0-9]{64}',contract['cohort_disposition_id']),
                 'Paired analysis group has no valid cohort disposition.')
    result={'pair_id':identity, 'contract':_safe(contract), 'predictions':predictions,
        'analysis_group':analysis_group, 'analysis_label':ANALYSIS_LABELS[analysis_group],
        'lock_verified':bool(locked), 'evaluation_verified':bool(evaluated),
        'reference_status':'Available after verified lock and evaluation' if evaluated else 'Withheld: verified lock and evaluation receipts not supplied.'}
    if evaluated:
        result['evaluation']=_pick(evaluation,('evaluation_sha256','evaluated_at','reference','reference_sha256','scores','semantic_review'))
        adjudications=value.get('adjudications',[])
        _require(type(adjudications) is list,'Adjudications must be explicit saved receipts.')
        from .paired_evaluation import PairedEvaluationStore, PairedEvaluationError
        from .evaluation_protocol import VERSION as SEMANTIC_V3, POSSIBLE_CAUSES_VERSION as SEMANTIC_V4
        from .prognosis_evaluation_protocol import VERSION as FORECAST_SEMANTIC
        if contract.get('semantic_evaluator',{}).get('prompt_version') in (SEMANTIC_V3, SEMANTIC_V4, FORECAST_SEMANTIC):
            try:
                PairedEvaluationStore._protocol_contract(contract)
            except ValueError as error:
                raise StudyReportError(str(error)) from None
            common=(evaluation.get('semantic_review') or {}).get('reference_assessment',{}).get('status')
            _require(common not in ('unscorable','pending_review') or
                     all(s['category']==common for s in evaluation['scores'].values()),
                     'Unresolved common reference suitability cannot produce a scored winner.')
        effective=deepcopy(evaluation['scores'])
        for record in adjudications:
            try:
                PairedEvaluationStore._adjudication_scope(contract,evaluation,record.get('category'),record.get('condition'))
            except PairedEvaluationError as error:
                raise StudyReportError(str(error)) from None
            _require(_verified(record,'adjudication_sha256') and
                set(record)=={'adjudication_id','pair_id','condition','category','reason','reviewer','created_at','evaluation_sha256','adjudication_sha256'}
                and record['pair_id']==identity and record['evaluation_sha256']==evaluation['evaluation_sha256']
                and record['condition'] in ARMS and record['category'] in CATEGORIES
                and type(record['adjudication_id']) is str and re.fullmatch(r'[a-f0-9]{32}',record['adjudication_id'])
                and all(type(record[k]) is str and 0<len(record[k].strip())<=4000 for k in ('reason','reviewer','created_at')),
                'An adjudication is invalid or belongs to another pair/evaluation.')
            _require(type(effective.get(record['condition'])) is dict,'The adjudicated score is missing from its original evaluation.')
        _require(len({r['adjudication_id'] for r in adjudications})==len(adjudications),'Duplicate adjudication identities cannot be resolved implicitly.')
        for record in sorted(adjudications,key=lambda r:(r['created_at'],r['adjudication_id'])):
            effective[record['condition']].update(category=record['category'],reason=record['reason'],adjudication_id=record['adjudication_id'])
        qc_records=value.get('quality_control',[])
        from .evaluation_qc import apply_records
        try:
            qc_effective,qc_common,qc_latest=apply_records(pair,lock,value['predictions'],evaluation,qc_records)
        except ValueError as error:
            raise StudyReportError(str(error)) from None
        if qc_latest is not None:
            effective=qc_effective
        result['evaluation'].update(effective_scores=_safe(effective),adjudications=_safe(adjudications),
            quality_control=_safe(qc_records),effective_reference_assessment=_safe(qc_common),
            qc_adjudication_sha256=qc_latest,
            score_basis=('verified_whole_pair_qc_applied' if qc_latest else
                         'verified_adjudications_applied' if adjudications else 'original_evaluation'))
    return result


def _version(version, plan):
    _require(_verified(version,'version_id') and version.get('plan_sha256')==plan['plan_sha256'],
             'Learning checkpoint failed its saved integrity check.')
    result=_pick(version,('version_id','parent_version_id','processed_report_ids','report_receipt',
        'status','foundation_weights_trained','probability_parameters_learned','limitations','transport_lineage'))
    result['specialists']={role:_pick(state,('before','after','added_notes','revisions','status','limitations','limitation_sources'))
        for role,state in version.get('role_states',{}).items()}
    return result


def _qc_coverage(pairs):
    from .evaluation_protocol import DIAGNOSIS_VERSIONS
    from .prognosis_evaluation_protocol import VERSION as FORECAST_SEMANTIC
    from .prognosis_evaluation_protocol import semantic_version
    evaluated=[p for p in pairs if p.get('evaluation_verified')]
    applicable=[p for p in evaluated if semantic_version(p.get('contract',{})) in (*DIAGNOSIS_VERSIONS, FORECAST_SEMANTIC)]
    forecast_unsupported=sum(p.get('contract',{}).get('task_type')=='prognosis'
        and semantic_version(p.get('contract',{}))!=FORECAST_SEMANTIC for p in evaluated)
    reviewed=sum(any(r.get('kind')=='independent_qc_review' for r in p.get('evaluation',{}).get('quality_control',[])) for p in applicable)
    adjudicated=sum(p.get('evaluation',{}).get('qc_adjudication_sha256') is not None for p in applicable)
    pending=len(applicable)-adjudicated
    unresolved=sum(any(s.get('category')=='pending_review' for s in _scores(p).values()) for p in applicable)
    return {'evaluated_pairs':len(evaluated),'qc_applicable_pairs':len(applicable),
        'independent_review_pairs':reviewed,'whole_pair_adjudicated_pairs':adjudicated,
        'pending_qc_pairs':pending,'unresolved_review_pairs':unresolved,'legacy_qc_not_applicable_pairs':len(evaluated)-len(applicable)-forecast_unsupported,
        'forecast_independent_qc_unsupported_pairs':forecast_unsupported,
        'diagnosis_qc_applicable_pairs':sum(semantic_version(p.get('contract',{}))in DIAGNOSIS_VERSIONS for p in applicable),
        'forecast_qc_applicable_pairs':sum(semantic_version(p.get('contract',{}))==FORECAST_SEMANTIC for p in applicable),
        'research_review_status':'pending_independent_qc' if pending else 'pending_research_judgment' if unresolved else 'reviewed_effective' if applicable else 'not_applicable_or_not_evaluated',
        'basis':'Supported diagnosis and forecast protocols permit independent QC. Original automated scores remain separate from reviewed effective scores; independent reviews are candidates until an explicit whole-pair adjudication. Forecast probability-only language is not converted to categorical correctness. Unavailable-input tasks have no pair and are outside this denominator.'}


def _separate_clarified_protocol(pairs):
    from .evaluation_protocol import POSSIBLE_CAUSES_VERSION
    selected = [pair.get('contract', {}).get('semantic_evaluator', {}).get('prompt_version')
                for pair in pairs]
    _require(all(version is None or type(version) is str for version in selected),
             'Invalid evaluator version for reporting.')
    versions = set(selected)
    _require(POSSIBLE_CAUSES_VERSION not in versions or len(versions) == 1,
             'The possible-causes protocol must be reported separately from older evaluator versions.')


def _counts(pairs):
    _separate_clarified_protocol(pairs)
    categories={arm:{category:0 for category in CATEGORIES} for arm in ARMS}
    availability={mode:{'label':label,'saved_predictions':{arm:0 for arm in ARMS},
        'failed_predictions':{arm:0 for arm in ARMS},'verified_evaluations':{arm:0 for arm in ARMS},
        'categories':{arm:{category:0 for category in CATEGORIES} for arm in ARMS}}
        for mode,label in NUMERICAL_LABELS.items()}
    for pair in pairs:
        for arm,prediction in pair['predictions'].items():
            group=availability[prediction['numerical_availability']['mode']]
            group['saved_predictions'][arm]+=1
            group['failed_predictions'][arm]+=prediction.get('status')=='failed'
            if pair['evaluation_verified'] and arm in _scores(pair):
                category=_scores(pair)[arm].get('category')
                if category in group['categories'][arm]:
                    group['verified_evaluations'][arm]+=1;group['categories'][arm][category]+=1
        if pair['evaluation_verified']:
            for arm,score in _scores(pair).items():
                if arm in categories and score.get('category') in categories[arm]:
                    categories[arm][score['category']]+=1
    return {'saved_pairs':len(pairs),'verified_evaluations':sum(p['evaluation_verified'] for p in pairs),
        'pending_pairs':sum(not p['evaluation_verified'] for p in pairs),
        'failed_predictions':{arm:sum(p['predictions'].get(arm,{}).get('status')=='failed' for p in pairs) for arm in ARMS},
        'categories':categories,'by_numerical_availability':availability,'quality_control':_qc_coverage(pairs),
        'descriptive_paired_outcomes':_paired_outcomes(pairs)}


def _scores(pair):
    evaluation=pair.get('evaluation',{})
    return evaluation.get('effective_scores',evaluation.get('scores',{}))


def _paired_outcomes(pairs):
    """Strict saved-category comparison; no fractional credit or new scoring."""
    _separate_clarified_protocol(pairs)
    counts=dict.fromkeys(PAIR_OUTCOMES,0);rows=[];partial=dict.fromkeys(ARMS,0)
    for pair in pairs:
        scores=_scores(pair) if pair.get('evaluation_verified') else {}
        categories={arm:scores.get(arm,{}).get('category') for arm in ARMS}
        if (any(arm not in pair.get('predictions',{}) for arm in ARMS)
                or pair.get('evaluation_verified') and any(arm not in scores for arm in ARMS)):outcome='missing'
        elif not pair.get('evaluation_verified') or any(categories[a] not in CATEGORIES for a in ARMS):outcome='unresolved'
        elif 'unscorable' in categories.values():outcome='unscorable'
        elif 'pending_review' in categories.values():outcome='unresolved'
        else:
            baseline=categories['without_history']=='correct';history=categories['with_history']=='correct'
            outcome=('both_correct' if baseline and history else 'baseline_only_correct' if baseline
                     else 'history_only_correct' if history else 'neither_correct')
        for arm in ARMS:partial[arm]+=categories[arm]=='partly_correct'
        counts[outcome]+=1;rows.append({'pair_id':pair['pair_id'],'outcome':outcome,'effective_categories':categories,
            'original_categories':{arm:pair.get('evaluation',{}).get('scores',{}).get(arm,{}).get('category') for arm in ARMS},
            'score_basis':pair.get('evaluation',{}).get('score_basis','original_evaluation')})
    return {'basis':'Descriptive comparison of verified effective categories, including any verified adjudications, within this execution/group only. Correct means exactly correct; partial answers receive no fractional credit.',
            'saved_pair_denominator':len(pairs),'counts':counts,'partly_correct_by_arm':partial,'pairs':rows}


def _event_cluster_summary(tasks,pairs,input_dispositions=None):
    """Expose clustered task membership; do not manufacture event-level accuracy."""
    by_task={};events={};definitions={}
    for task in tasks:
        task_id,event_id=task.get('task_id'),task.get('event_id')
        _require(type(task_id) is str and type(event_id) is str and task_id not in by_task,
                 'Event-cluster reporting requires unique saved task IDs and event IDs.')
        by_task[task_id]=event_id;definitions[task_id]=task;events.setdefault(event_id,[]).append(task_id)
    attached={task_id:[] for task_id in by_task};unmapped=[]
    dispositions=[] if input_dispositions is None else input_dispositions
    _require(type(dispositions) is list and all(type(r) is dict and
             r.get('status')=='not_run_input_unavailable' and r.get('task_id') in by_task
             for r in dispositions) and len({r['task_id'] for r in dispositions})==len(dispositions),
             'Input-unavailable event accounting needs unique saved task receipts.')
    unavailable={r['task_id'] for r in dispositions}
    for pair in pairs:
        case_id=pair['contract'].get('case_id')
        candidates=[task_id for task_id,task in definitions.items()
                    if case_id in (task_id,task.get('case_id'))]
        if len(candidates)>1 and pair['contract'].get('task_sha256'):
            candidates=[t for t in candidates if digest(definitions[t].get('task'))==pair['contract']['task_sha256']]
        if len(candidates)!=1:unmapped.append(pair['pair_id'])
        else:attached[candidates[0]].append(pair)
    clusters=[]
    for event_id,task_ids in sorted(events.items()):
        members=[pair for task_id in task_ids for pair in attached[task_id]]
        clusters.append({'event_id':event_id,'planned_task_count':len(task_ids),'saved_pair_count':len(members),
            'missing_task_ids':[task_id for task_id in task_ids if not attached[task_id] and task_id not in unavailable],
            'not_run_input_unavailable_task_ids':[task_id for task_id in task_ids if task_id in unavailable],
            'task_pairs':{task_id:[p['pair_id'] for p in attached[task_id]] for task_id in task_ids},
            'task_pair_outcomes':_paired_outcomes(members)})
    return {'basis':'Task-to-event mapping from this saved execution plan only. Multiple aircraft remain separate tasks in the same event cluster; no event accuracy or independence claim is assigned.',
        'planned_task_denominator':len(by_task),'planned_event_denominator':len(events),
        'events_with_saved_pairs':sum(c['saved_pair_count']>0 for c in clusters),
        'events_with_multiple_tasks':sum(c['planned_task_count']>1 for c in clusters),
        'missing_planned_tasks':sum(not attached[t] and t not in unavailable for t in attached),
        'not_run_input_unavailable_tasks':len(unavailable),
        'events_with_input_unavailable_tasks':sum(any(t in unavailable for t in ids) for ids in events.values()),
        'events_with_all_inputs_unavailable':sum(all(t in unavailable for t in ids) for ids in events.values()),
        'unmapped_pair_ids':unmapped,
        'tasks_with_multiple_pairs':[t for t in attached if len(attached[t])>1],'events':clusters}


def _input_disposition_summary(plan_id,plan,state,pairs):
    from .study_runner import input_disposition, input_unavailable_receipt, StudyRunnerError
    from .study_dispositions import INPUT_UNAVAILABLE_REASONS, PROGNOSIS_INPUT_UNAVAILABLE_REASONS
    tasks=plan.get('tasks',[])
    receipts=state.get('input_dispositions',[])
    _require(type(receipts) is list,'Input-unavailable receipts must be a saved list.')
    _require(type(state.get('task_index')) is int and 0<=state['task_index']<=len(tasks),
             'Invalid saved task position for input-availability reporting.')
    indexes=set()
    try:
        planned={i for i,t in enumerate(tasks) if input_disposition(t) is not None}
        for receipt in receipts:
            _require(type(receipt) is dict and type(receipt.get('task_index')) is int,
                     'Invalid input-unavailable receipt.')
            index=receipt['task_index']
            _require(index in planned and index not in indexes and index<state.get('task_index',0),
                     'Duplicate or uncompleted input-unavailable receipt.')
            _require(receipt==input_unavailable_receipt(plan_id,plan,index),
                     'Input-unavailable receipt differs from its frozen task.')
            indexes.add(index)
    except StudyRunnerError as error:
        raise StudyReportError(str(error)) from None
    _require(indexes=={i for i in planned if i<state.get('task_index',0)},
             'Completed input-unavailable task is missing its receipt.')
    unavailable_tasks={(tasks[i]['case_id'],tasks[i]['target_id'],digest(tasks[i]['task'])) for i in planned}
    _require(not any((p['contract']['case_id'],p['contract']['target_id'],p['contract'].get('task_sha256'))
                     in unavailable_tasks for p in pairs),
             'An input-unavailable task cannot also have a prediction pair.')
    forecast_indexes={i for i in planned if tasks[i]['input_disposition'].get('schema_version') == 2}
    forecast_cases={tasks[i]['case_id'] for i in forecast_indexes}
    _require(not any(p['contract']['case_id'] in forecast_cases for p in pairs),
             'A forecast with unavailable input and no defined target cannot have any prediction pair.')
    reasons = tuple(dict.fromkeys((*INPUT_UNAVAILABLE_REASONS,*PROGNOSIS_INPUT_UNAVAILABLE_REASONS))) if forecast_indexes else INPUT_UNAVAILABLE_REASONS
    return {'planned_tasks':len(tasks),'planned_events':len({t['event_id'] for t in tasks}),
            'planned_forecast_input_unavailable_tasks':len(forecast_indexes),
            'forecast_targets_not_defined':len(forecast_indexes),
            'planned_input_unavailable_tasks':len(planned),
            'not_run_input_unavailable_tasks':len(receipts),
            'pending_input_unavailable_tasks':len(planned)-len(receipts),
            'runnable_input_tasks':len(tasks)-len(planned),
            'planned_counts_by_reason':{reason:sum(tasks[i]['input_disposition']['reason_code']==reason for i in planned)
                                        for reason in reasons},
            'not_run_counts_by_reason':{reason:sum(r['reason_code']==reason for r in receipts)
                                        for reason in reasons},
            'reason_labels':{'no_usable_observations':'No usable observation text for the study question',
                             'source_binding_unresolved':'Source cannot be confidently matched to this event or aircraft',
                             **({'no_usable_forecast_observations':'No usable early observations for a forecast',
                                 'forecast_ordering_unresolved':'Earlier observations and later outcome cannot be ordered confidently',
                                 'forecast_horizon_unresolved':'No defensible forecast horizon can be defined from the early observations'} if forecast_indexes else {})},
            'label':'Not run: reviewed input unavailable. No prediction, failure, unanswered answer or score is fabricated.',
            'numerical_scope':'Input-unavailable tasks have no forecast target or numerical result; runnable qualitative-only cases remain separate in numerical-availability coverage.',
            'receipts':_safe(receipts)}


def _unavailable_forecast_accounting(value, study, input_summary):
    plan, binding, state = value['plan']['plan'], value['binding'], value['state']
    derived = (study.get('task_type') == 'prognosis' and plan.get('mode') == 'offline'
               and bool(plan.get('tasks')) and input_summary['planned_forecast_input_unavailable_tasks'] == len(plan['tasks']))
    requested = binding.get('unavailable_accounting_only') is True
    _require(not requested or derived, 'Forecast accounting-only binding includes runnable tasks or the wrong execution mode.')
    if not derived:
        return None
    _require(requested and not plan.get('learning_reports') and not state.get('learning_receipts')
             and state.get('learning_index') == 0 and not state.get('pair_ids'),
             'Unavailable forecast accounting cannot claim learning execution or prediction results.')
    result = {'scope':'input_accounting_only', 'accounting_complete':state.get('task_index') == len(plan['tasks']),
              'execution_status':state.get('status'), 'full_study_completed':False,
              'new_learning_reports':0, 'prediction_pairs':0,
              'label':'Accounting complete does not mean the learning study or forecast comparison is complete.',
              'source_learning_status':'not_supplied', 'source_learning_completed_reports':None,
              'source_learning_total_reports':None, 'source_learning_complete':None}
    source = value.get('source_learning')
    if source is not None:
        lp, progress, knowledge = source.get('plan',{}), source.get('progress',{}), source.get('knowledge')
        _require(_verified(lp,'plan_sha256') and lp.get('plan_sha256') == binding.get('learning_plan_sha256')
                 and lp.get('plan_id') == binding.get('learning_plan_id'), 'Source learning metadata differs from the bound plan.')
        completed, total = progress.get('completed_reports'), lp.get('report_count')
        source_reports = lp.get('reports')
        _require(type(source_reports) is list and type(total) is int and len(source_reports) == total
                 and all(type(r) is dict and type(r.get('report_id')) is str for r in source_reports)
                 and len({r['report_id'] for r in source_reports}) == total,
                 'Source learning plan has no complete ordered report inventory.')
        _require(type(completed) is int and type(total) is int and 0 <= completed <= total,
                 'Invalid actual source-learning progress.')
        if completed:
            _require(_verified(knowledge,'version_id') and knowledge.get('plan_sha256') == lp['plan_sha256']
                     and knowledge.get('version_id') == progress.get('latest_version_id')
                     and type(knowledge.get('processed_report_ids')) is list
                     and len(knowledge['processed_report_ids']) == completed
                     and knowledge['processed_report_ids'] == [r['report_id'] for r in source_reports[:completed]],
                     'Source learning progress has no matching verified checkpoint.')
        else:
            _require(knowledge is None and progress.get('latest_version_id') is None,
                     'An empty source-learning count cannot include a learned checkpoint.')
        result.update(source_learning_status='complete' if completed == total else 'incomplete',
                      source_learning_completed_reports=completed, source_learning_total_reports=total,
                      source_learning_complete=completed == total,
                      source_learning_plan_sha256=lp['plan_sha256'],
                      source_learning_version_id=progress.get('latest_version_id'))
    return result


def _execution(value, study):
    plan,binding,state=value['plan'],value['binding'],value['state']
    _require(_verified(plan,'sha256') and _verified(binding,'sha256') and
        plan['sha256']==binding.get('plan_id') and plan['plan'].get('study_id')==study['study_id'] and
        binding.get('study_id')==study['study_id'] and binding.get('study_config_sha256')==study['config_sha256'],
        'Execution plan or study binding failed verification.')
    if 'checkpoint_sha256' in state:
        _require(_verified(state,'checkpoint_sha256'),'Execution checkpoint failed verification.')
    _require(state.get('plan_id')==plan['sha256'],'Execution state belongs to another plan.')
    pairs=[_pair(p,study['study_id']) for p in value.get('pairs',[])]
    _require(len({p['pair_id'] for p in pairs})==len(pairs)
             and type(state.get('pair_ids',[])) is list
             and len(set(state.get('pair_ids',[])))==len(state.get('pair_ids',[])),
             'An execution must contain unique saved pair IDs and checkpoint pair IDs.')
    _require(set(p['pair_id'] for p in pairs)==set(state.get('pair_ids',[])),
             'Execution pairs differ from the saved checkpoint.')
    for pair in pairs:pair['execution_id']=plan['sha256']
    selection=binding.get('cohort_selection')
    configured=plan['plan'].get('shared_settings',{}).get('cohort_selection')
    analysis_group='legacy_unclassified'
    if selection is not None or configured is not None:
        _require(selection==configured and _verified(selection,'selection_sha256'),
                 'Execution cohort selection differs from its frozen binding.')
        analysis_group=selection.get('analysis_group')
        _require(analysis_group in ('primary','flagged_sensitivity') and
                 type(selection.get('cohort_disposition_id')) is str and
                 re.fullmatch(r'[a-f0-9]{64}',selection['cohort_disposition_id']) and
                 selection.get('package_id')==study.get('package_id') and
                 selection.get('package_manifest_sha256')==study['dataset'].get('manifest_sha256') and
                 selection.get('cohort_sha256')==study['dataset'].get('cohort_sha256'),
                 'Execution cohort selection belongs to another package or analysis group.')
        allowed_tasks=set(selection.get('task_ids',[]));allowed_events=set(selection.get('event_ids',[]))
        _require(all(t['task_id'] in allowed_tasks and t['event_id'] in allowed_events
                     for t in plan['plan']['tasks']), 'Execution includes a task outside its selected analysis group.')
        _require(all(p['analysis_group']==analysis_group and
                     p['contract'].get('cohort_disposition_id')==selection['cohort_disposition_id'] and
                     p['contract']['case_id'] in allowed_tasks for p in pairs),
                 'Paired results do not match the frozen analysis group.')
    else:
        _require(all(p['analysis_group']=='legacy_unclassified' for p in pairs),
                 'Grouped pairs require their original cohort selection binding.')
    input_summary=_input_disposition_summary(plan['sha256'],plan['plan'],state,pairs)
    forecast_unavailable=[t for t in plan['plan']['tasks'] if t.get('input_disposition',{}).get('schema_version') == 2]
    if forecast_unavailable:
        from .study_runner import unavailable_prognosis_descriptor
        from .study_dispositions import PROGNOSIS_RECORD_FIELDS
        bound=binding.get('input_dispositions',{})
        _require(type(bound) is dict, 'Forecast-unavailable records must remain in the execution binding.')
        for task in forecast_unavailable:
            record=bound.get(task['task_id'])
            _require(_verified(record,'sha256') and set(record) == PROGNOSIS_RECORD_FIELDS and type(record.get('schema_version')) is int and record.get('schema_version') == 2
                     and {'source_material_sha256','source_identity','question','forecast_horizon','study_config_sha256'} <= set(record)
                     and record.get('kind') == 'reviewed_prognosis_input_disposition' and record.get('task_type') == 'prognosis'
                     and record.get('approved') is True and record.get('status') == 'input_unavailable'
                     and record.get('study_id') == study['study_id'] and record.get('study_config_sha256') == study['config_sha256']
                     and record.get('package_id') == study['package_id']
                     and record.get('package_manifest_sha256') == study['dataset']['manifest_sha256']
                     and record.get('question') == study['question'] and record.get('forecast_horizon') == study['forecast_horizon']
                     and record.get('task_id') == task['task_id'] and record.get('event_id') == task['event_id']
                     and record.get('sha256') == task['input_disposition']['record_sha256']
                     and record.get('reason') == task['input_disposition']['reason']
                     and record.get('reason_code') == task['input_disposition']['reason_code']
                     and task['task'] == unavailable_prognosis_descriptor(record),
                     'Forecast-unavailable source, study or descriptor differs from its saved record.')
    accounting=_unavailable_forecast_accounting(value,study,input_summary)
    from .parameters import validate_parameter_snapshot
    tables=[]
    for saved in value.get('tables',[]):
        table=validate_parameter_snapshot(saved)
        tables.append(_safe(table))
    from .admission import admit
    admissions=[]
    by_hash={table['sha256']:table for table in tables}
    for saved in value.get('admissions',[]):
        admission=admit(saved['package'])
        snapshot=by_hash.get(saved['snapshot_id'])
        if snapshot is None:
            admissions.append({'snapshot_id':saved['snapshot_id'],'status':'unverified_missing_snapshot'})
            continue
        _require(admission['model']==snapshot['model'] and
                 'parameter-snapshot:'+snapshot['sha256'] in admission['review']['parameter_sources'],
                 'Admission does not identify the exported table.')
        admissions.append(_safe(saved))
    return {'execution_id':plan['sha256'], 'analysis_group':analysis_group,
        'analysis_label':ANALYSIS_LABELS[analysis_group], 'cohort_selection':_safe(selection),
        'plan':_pick(plan['plan'],('mode','frozen','learning_reports','tasks','shared_settings')),
        'binding':_safe(binding),'state':_pick(state,('status','learning_index','task_index','knowledge_sha256','history_table_sha256',
            'frozen_history','learning_receipts','failures','cancellations','in_flight','budget_audit','reserved_budget',
            'budget_limit','budget_currency','retry_acknowledgements','input_dispositions','checkpoint_sha256')),
        'tables':tables,'admissions':admissions,'missing_artifacts':_safe(value.get('missing_artifacts',[])),
        'pairs':pairs,'counts':{**_counts(pairs),**{k:v for k,v in input_summary.items() if k not in ('receipts','label')}},
        'input_availability':input_summary,
        **({'unavailable_accounting':accounting} if accounting is not None else {}),
        'event_clusters':_event_cluster_summary(plan['plan'].get('tasks',[]),pairs,input_summary['receipts'])}


def _saved_pairs(store, identities):
    result=[]
    for identity in identities:
        saved=store.get(identity)
        if saved['locked']:
            saved['lock_receipt']=store._locked(identity)[1]
            if saved['evaluated']:
                saved['evaluation']=store.evaluation(identity)
                if callable(getattr(store,'reviewed_evaluation',None)):
                    reviewed=store.reviewed_evaluation(identity)
                    _require(reviewed['evaluation_sha256']==saved['evaluation']['evaluation_sha256'],
                             'The adjudication source differs from the saved evaluation.')
                    saved['adjudications']=deepcopy(reviewed.get('adjudications',[]))
                    saved['quality_control']=deepcopy(reviewed.get('quality_control',[]))
        result.append(saved)
    return result


def gather_study_report_inputs(study, learning_store, execution_service, legacy_paired_store=None):
    """Read saved evidence only, preserving execution-version boundaries.

    No engine, learning step, table update, admission or evaluator is invoked.
    Existing evaluated references are read only after rechecking their locks.
    """
    _require(_verified(study,'config_sha256'),'Supply a verified saved study.')
    learning=[]
    for row in learning_store.list_plans(study['study_id']):
        saved=learning_store.status(row['plan_id'])
        saved['versions']=[learning_store.get_version(row['plan_id'],v['version_id'])
                           for v in learning_store.list_versions(row['plan_id'])]
        learning.append(saved)
    executions=[]
    for path in sorted((execution_service.io.root/'bindings').glob('*.json')):
        candidate=execution_service.io._read('bindings',path.stem)
        if candidate.get('study_id')!=study['study_id']:continue
        binding=execution_service._binding(path.stem)
        plan=execution_service.runner.get_plan(path.stem)
        state=execution_service.runner.status(path.stem)
        settings=plan['plan']['shared_settings']
        table_ids=set()
        for key in ('baseline_parameter_snapshot','history_parameter_snapshot'):
            if settings.get(key):table_ids.add(settings[key]['sha256'])
        for receipt in state.get('learning_receipts',[]):
            if receipt.get('table_sha256'):table_ids.add(receipt['table_sha256'])
        tables=[];admissions=[];missing=[]
        for identity in sorted(table_ids):
            try:tables.append(execution_service.io.snapshots.load(identity))
            except FileNotFoundError:missing.append({'type':'table','sha256':identity})
        for prefix in ('baseline','history'):
            package=settings.get(prefix+'_admitted_model');snapshot=settings.get(prefix+'_parameter_snapshot')
            if package and snapshot:admissions.append({'snapshot_id':snapshot['sha256'],'package':package,'source':'frozen_settings'})
        policy=settings.get('table_update_policy')
        if policy:
            for identity in sorted(table_ids):
                key=digest({'snapshot':identity,'policy':policy['sha256']})
                try:
                    value=execution_service.io._read('table_admissions',key)
                    admissions.append({'snapshot_id':identity,**value})
                except FileNotFoundError:pass
        source_learning = learning_store.status(binding['learning_plan_id']) if binding.get('unavailable_accounting_only') is True else None
        executions.append({'plan':plan,'binding':binding,'state':state,'tables':tables,'admissions':admissions,
            **({'source_learning':source_learning} if source_learning is not None else {}),
            'missing_artifacts':missing,'pairs':_saved_pairs(execution_service.runner.pairs,state.get('pair_ids',[]))})
    pairs=[]
    if legacy_paired_store is not None:
        assigned={pair['pair']['pair_id'] for group in executions for pair in group['pairs']}
        pairs=_saved_pairs(legacy_paired_store,[p['pair_id'] for p in legacy_paired_store.list_pairs(study['study_id'])
                                               if p['pair_id'] not in assigned])
    return {'learning_plans':learning,'pairs':pairs,'executions':executions}


def study_evidence_bundle(study, learning_plans, pairs, readiness, *, executions=None):
    """Build an explicit projection, never a dump of private runtime objects."""
    _require(_verified(study,'config_sha256'), 'Supply a verified saved study configuration.')
    _require(type(learning_plans) is list and type(pairs) is list and type(readiness) is dict,
             'Supply saved learning, paired results and readiness objects.')
    _require(readiness.get('study_id')==study['study_id'], 'Readiness belongs to another study.')
    learning=[]
    for saved in learning_plans:
        plan=saved.get('plan',{})
        _require(_verified(plan,'plan_sha256') and plan.get('study_id')==study['study_id']
                 and plan.get('study_config_sha256')==study['config_sha256'], 'Learning plan does not match the saved study.')
        item={'plan':_pick(plan,('plan_id','plan_sha256','report_count','available_training_report_count','method',
            'model_identity','source_policy','processing_order','explicit_development_exclusions','limitations')),
            'progress':_pick(saved.get('progress',{}),('status','completed_reports','total_reports','current_report_id',
                'current_role','latest_version_id','unconfirmed_calls','reason','provider_calls','total_provider_calls'))}
        if 'request_transport' in saved:
            item['request_transport']=_pick(saved['request_transport'],('status','selected','admission_sha256','packing_version','instruction_version','start_version_id','start_completed_reports','latest_attempt_admission_sha256','limitation'))
        version=saved.get('knowledge')
        if version is not None:item['knowledge']=_version(version,plan)
        item['versions']=[_version(v,plan) for v in saved.get('versions',[])]
        learning.append(item)
    results=[_pair(pair,study['study_id']) for pair in pairs]
    _require(len({p['pair_id'] for p in results})==len(results),
             'Unassigned results must contain unique saved pair IDs.')
    legacy_results=[p for p in results if p['analysis_group']=='legacy_unclassified']
    failures={arm:sum(p['predictions'].get(arm,{}).get('status')=='failed' for p in legacy_results) for arm in ARMS}
    counts={arm:{category:0 for category in CATEGORIES} for arm in ARMS}
    for pair in legacy_results:
        if not pair['evaluation_verified']:continue
        for arm,score in _scores(pair).items():
            if arm in counts and score.get('category') in counts[arm]:counts[arm][score['category']]+=1
    groups=[_execution(value, study) for value in (executions or [])]
    _require(len({g['execution_id'] for g in groups})==len(groups), 'Execution versions must be exported once.')
    output={'schema_version':2,'export_kind':'saved_real_study_evidence',
        'coursework_completion':'Not certified; requirements and scientific evidence still require review.',
        'study':_pick(study,('study_id','title','task_type','question','forecast_horizon','created_at','config_sha256','dataset','policies')),
        'readiness':_pick(readiness,('study_id','final_test_ready','gates','limitations','readiness_sha256')),
        'learning':learning,'pairs':results,'executions':groups,
        'analysis_groups':{name:{'label':label,
            'executions':[{'execution_id':g['execution_id'],'counts':g['counts']} for g in groups if g['analysis_group']==name],
            'unassigned_pairs':[{'pair_id':p['pair_id'],'counts':_counts([p])} for p in results if p['analysis_group']==name]}
            for name,label in ANALYSIS_LABELS.items()},
        'aggregation_policy':'Primary, flagged sensitivity and unclassified legacy results are never pooled. Execution versions remain separate; unassigned grouped pairs also retain separate denominators. Top-level counts cover only unassigned unclassified legacy pairs. Numerical availability has separate per-arm denominators; evaluator categories do not imply probability calibration.',
        'counts':{'saved_pairs':len(legacy_results),
            'verified_evaluations':sum(p['evaluation_verified'] for p in legacy_results),
            'pending_pairs':sum(not p['evaluation_verified'] for p in legacy_results),'failed_predictions':failures,'categories':counts,
            'by_numerical_availability':_counts(legacy_results)['by_numerical_availability'],
            'quality_control':_qc_coverage(legacy_results)},
        'limitations':['An exported report is not evidence that P1–P4 are complete.',
            'Learning notes are source-linked interpretations; they do not establish calibrated probabilities.',
            'Missing arithmetic, forecasts, decisions and evaluations remain unavailable; no examples are invented.']}
    output['limitations'].append('Quarantine is a conservative analysis decision, not a finding that every flagged case has confirmed leakage.')
    output['evidence_sha256']=digest(output)
    return output


def _block(title, value):
    return '<section><h3>'+escape(title)+'</h3><pre>'+escape(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False))+'</pre></section>'


def render_study_report(study, learning_plans, pairs, readiness, part='combined', *, executions=None):
    _require(part in PARTS, 'Choose p1, p2, p3, p4 or combined.')
    bundle=study_evidence_bundle(study,learning_plans,pairs,readiness,executions=executions)
    all_pairs=bundle['pairs']+[pair for group in bundle['executions'] for pair in group['pairs']]
    selected=set(PARTS[:-1]) if part=='combined' else {part}
    body=['<h1>'+escape(study.get('title','Saved study'))+'</h1>',
        '<p>Saved study evidence · '+escape(part.upper())+'</p>',
        '<p><strong>Coursework completion is not certified.</strong> Missing work stays visible below.</p>',
        _block('Readiness and evidence fingerprint',{'readiness':bundle['readiness'],'evidence_sha256':bundle['evidence_sha256']})]
    if 'p1' in selected:
        body+=['<h2>P1 · Question, model and assumptions</h2>',_block('Saved task',_pick(bundle['study'],('task_type','question','forecast_horizon'))),
            '<p>The saved question defines the target. A configured model is not proof of an applicable or validated aviation model.</p>']
        for group in bundle['executions']:
            body.append(_block('Execution '+group['execution_id']+' · saved model and assumptions',
                _pick(group['plan'].get('shared_settings',{}),('model_contract','baseline_parameter_snapshot',
                                                             'history_parameter_snapshot','table_update_policy'))))
        for pair in all_pairs:
            body.append(_block('Frozen paired contract',pair['contract']))
            for arm,prediction in pair['predictions'].items():
                body.append(_block(arm+' · model evidence',_pick(prediction['run'],('task','model_readiness','model_admission'))))
                body.append(_block(arm+' · numerical availability',prediction['numerical_availability']))
        if not all_pairs:body.append('<p>No saved prediction model evidence is available.</p>')
    if 'p2' in selected:
        body+=['<h2>P2 · Data, split and exclusions</h2>',
               '<p>The dataset metadata below is the preserved snapshot from study creation. Older setup-only blocker text describes that snapshot, not the current software. Current readiness and recorded execution evidence are shown separately in this report.</p>',
               _block('Saved dataset and source policy',_pick(bundle['study'],('dataset','policies')))]
        for plan in bundle['learning']:body.append(_block('Learning inventory and exclusions',plan['plan']))
        body.append(_block('Separate primary and flagged sensitivity groups',bundle['analysis_groups']))
        for group in bundle['executions']:
            body.append(_block(group['analysis_label']+' · saved cohort selection',group['cohort_selection']))
            body.append(_block('Input availability · original task and event denominators',group['input_availability']))
            if group.get('unavailable_accounting') is not None:
                body.append(_block('Unavailable-input accounting only · learning and study completion are separate',group['unavailable_accounting']))
        body.append('<p>Data counts describe the saved package. They do not imply the exposure review or final test is complete.</p>')
    if 'p3' in selected:
        body+=['<h2>P3 · Saved updates and arithmetic</h2>',
            '<p>Specialist notebook changes and numerical model updates are separate evidence. A note-count change is not a Bayesian calculation.</p>']
        if not bundle['learning']:body.append('<p>No saved learning checkpoints were supplied.</p>')
        for plan in bundle['learning']:
            body.append(_block('Learning progress',plan['progress']))
            if 'knowledge' in plan:body.append(_block('Actual notebook before/after and source-backed changes',plan['knowledge']))
            else:body.append('<p>No completed notebook update is saved for this plan.</p>')
            if plan['versions']:body.append(_block('All saved notebook checkpoints',plan['versions']))
        for group in bundle['executions']:
            if group.get('unavailable_accounting') is not None:
                body.append(_block('Actual source learning · no new learning was run for unavailable inputs',group['unavailable_accounting']))
            body.append(_block('Execution '+group['execution_id']+' · saved table updates and admissions',
                _pick(group,('execution_id','plan','binding','state','tables','admissions'))))
        for pair in all_pairs:
            body.append('<h3>'+escape('Execution '+pair.get('execution_id','unassigned')+' · pair '+pair['pair_id'])+'</h3>')
            for arm,prediction in pair['predictions'].items():
                raw=prediction['run'];math=_pick(raw,('bayesian','shared_inverse_receipt'))
                body.append(_block(arm+' · numerical availability',prediction['numerical_availability']))
                body.append(_block(arm+' · saved calculation',math) if math else '<p>'+escape(arm)+': no saved numerical calculation.</p>')
                body.append(_block(arm+' · before/after explanation',_pick(raw,('before','after'))))
                body.append(_block(arm+' · original agent, Jev and source stages',
                    _pick(raw,('events','routing','assessments','synthesis','rankings','selected','candidate_handoff','encoding','final_review'))))
        if not all_pairs:body.append('<p>No saved numerical update or arithmetic is available.</p>')
    if 'p4' in selected:
        body+=['<h2>P4 · Next evidence, decisions and comparison</h2>',
            '<p>Saved predictions and comparisons are shown as evidence, not as confirmation that the P4 assignment is complete.</p>',
            '<p>Original automated scores are separate from reviewed effective scores. A mechanically completed evaluation with pending independent QC remains unfinished research review; unavailable inputs are not in the QC denominator.</p>',
            '<p>Primary and flagged sensitivity results are separate. Quarantine does not mean confirmed leakage; legacy results without a disposition are not classified as primary.</p>',
            _block('Unassigned legacy denominators and failures only',bundle['counts']),
            _block('Analysis groups · separate execution denominators, never pooled',bundle['analysis_groups'])]
        for pair in all_pairs:
            body.append(_block('Paired predictions and reference access',pair))
        for group in bundle['executions']:
            body.append(_block(group['analysis_label']+' · execution '+group['execution_id']+' · separate comparison counts', group['counts']))
            body.append(_block('Not run: input unavailable · saved reasons, not model failures',group['input_availability']))
            body.append(_block('Same-event aircraft tasks · descriptive clusters for execution '+group['execution_id'],group['event_clusters']))
        body.append('<p>Next-clue recommendations or decision analysis are unavailable unless explicitly present in the saved result. No missing recommendation is filled in here.</p>')
    body.append(_block('Limitations',bundle['limitations']))
    return '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+escape(study.get('title','Saved study'))+'</title><style>body{font:16px system-ui,sans-serif;line-height:1.55;max-width:980px;margin:32px auto;padding:0 20px;color:#17313a}h2{border-top:2px solid #cbd7d1;padding-top:18px}section{break-inside:avoid}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:13px ui-monospace,monospace;background:#f1f5f2;padding:16px;border-radius:8px}@media print{body{margin:0;max-width:none}pre{font-size:10px}h2{break-before:page}}</style></head><body>'+''.join(body)+'</body></html>'
