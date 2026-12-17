#!/usr/bin/env python3
"""Prepare a private ten-task observation review draft; no calls by default."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from v3.studies import StudyStore
from v3.real_research import RealResearchStore
from v3.study_cohort import StudyCohortStore
from v3.observation_drafts import ObservationDraftStore, ObservationDraftError, _read, _verify
from v3.providers import model_configuration, LiveProviders
from v3.execution_budget import ExecutionBudget


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study-id',required=True)
    parser.add_argument('--actor',choices=('astra','fable'),default='astra')
    parser.add_argument('--max-tasks',type=int,default=10)
    parser.add_argument('--task-id',action='append')
    parser.add_argument('--analysis-group',choices=('primary','flagged_sensitivity'),default='primary')
    parser.add_argument('--batch-id')
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--resume',action='store_true',help='Explicitly continue confirmed completed drafts; never retries unknown calls.')
    parser.add_argument('--budget-approval-id')
    args=parser.parse_args(argv)
    try:
        runtime=ROOT/'runtime';studies=StudyStore(runtime/'studies',runtime/'real_research')
        study=studies.get(args.study_id);source=RealResearchStore(runtime/'real_research'/study['package_id'])
        store=ObservationDraftStore(runtime/'observation_drafts',source)
        configured=model_configuration()['models'][args.actor]
        identity={'actor':args.actor,'provider':configured['provider'],'model_id':configured['model_id']}
        if args.execute:
            if not args.batch_id or not args.budget_approval_id:
                raise ObservationDraftError('Execution requires an existing batch ID and separately approved batch budget ID.')
            if len(args.budget_approval_id)!=64 or any(c not in '0123456789abcdef' for c in args.budget_approval_id):
                raise ObservationDraftError('Invalid budget approval identity.')
            approval=_verify(_read(runtime/'observation_drafts/approvals'/(args.budget_approval_id+'.json')))
            if approval['sha256']!=args.budget_approval_id:raise ObservationDraftError('Budget approval filename differs from its identity.')
            def budget_check(plan,approved):
                live=model_configuration()['models'][args.actor]
                budget=ExecutionBudget(runtime/'execution_budget.json').status()
                return (identity==plan['model_identity'] and live['provider']==identity['provider'] and live['model_id']==identity['model_id']
                        and float(budget['reserved_usd'])<float(budget['max_usd']))
            provider=LiveProviders(require_budget=True)
            result=store.execute_batch(args.batch_id,provider.complete,execute=True,approval=approval,
                                       model_identity=identity,budget_check=budget_check,resume=args.resume)
        elif args.batch_id:
            result=store.get_batch(args.batch_id)
        else:
            cohorts=StudyCohortStore(runtime/'study_cohorts',runtime/'real_research',runtime/'real_data')
            dispositions=cohorts.list(study['package_id'])
            if len(dispositions)!=1:raise ObservationDraftError('Choose a package with one explicit approved cohort disposition before drafting.')
            selection=cohorts.selection(dispositions[0]['sha256'],study,args.analysis_group)
            result=store.prepare_batch(study,identity,max_tasks=args.max_tasks,task_ids=args.task_id,
                eligible_task_ids=selection['task_ids'],cohort_selection=selection)
        plan=result['plan']
        print(json.dumps({'batch_id':plan['sha256'],'status':result['state']['status'],
            'task_count':len(plan['items']),'prepared_count':sum(i['status']=='prepared' for i in plan['items']),
            'blocked_count':sum(i['status']!='prepared' for i in plan['items']),
            'model_identity':plan['model_identity'],'proposed_request_bytes':sum(i['provider_request_bytes'] for i in plan['items']),
            'prompt_version':plan['prompt_version'],
            'max_output_tokens_per_call':6000,'model_calls_started':result['model_calls_started'],
            'approval_status':'draft_not_approved'},indent=2))
    except (ValueError,OSError,KeyError) as error:
        print(json.dumps({'status':'blocked','reason':str(error) if isinstance(error,ObservationDraftError) else 'Draft preparation or execution could not be verified.'}))
        return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
