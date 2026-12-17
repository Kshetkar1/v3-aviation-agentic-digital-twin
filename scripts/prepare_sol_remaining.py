#!/usr/bin/env python3
"""Prepare only the last two original pilot cases, without authorizing calls."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
CODE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))


def pin(path):
    path=Path(path)
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def remaining_settings(settings, tasks, parent_id):
    result=deepcopy(settings)
    chosen={task['task_id'] for task in tasks[2:4]}
    if len(tasks)!=4 or len(chosen)!=2:raise ValueError('Only the original four-task pilot is supported.')
    result['pilot_task_ids']=[task['task_id'] for task in tasks[2:4]]
    for key in ('task_model_bindings','evidence_review_ids','input_disposition_ids','prognosis_review_ids'):
        if isinstance(result.get(key),dict):result[key]={k:v for k,v in result[key].items() if k in chosen}
    result['semantic_reference_review']['reviewer']+=' | remaining-case continuation'
    result['semantic_reference_review']['scope']+=(' Continue only original cases two and three from '+parent_id+
        '. Case two is an exposed retry after a writer-guard failure; case three remains unused. '
        'Preserve completed practice and case one and the failed attempt; no new budget or grading rule is created.')
    return result


def prepare(parent_manifest_path,parent_authorization_path,practice_gate_path):
    import server
    from v3.sol_pilot_execution import read_sealed,require,verify_practice_gate,validate_completed_parent_prefix
    from v3.model_cost_benchmark import _seal,_write
    from v3.model_contracts import digest
    parent_manifest_path,parent_authorization_path,practice_gate_path=map(lambda p:Path(p).resolve(),
        (parent_manifest_path,parent_authorization_path,practice_gate_path))
    m=read_sealed(parent_manifest_path);a=read_sealed(parent_authorization_path)
    require(a['manifest_sha256']==m['sha256'],'Parent authorization does not match completed/failed pilot.')
    gate=verify_practice_gate(practice_gate_path,m)
    runtime=Path(m['runtime_root']).resolve();server.ROOT=runtime.parent
    service=server.study_service();old=service.runner.get_plan(m['plan_id'])['plan'];state=service.runner.status(m['plan_id'])
    require(state['status']=='failed' and state['task_index']==2,'Continue only the failed original case two.')
    require(gate['prediction_pair_id'] in state['pair_ids'],'Practice gate is not in parent plan.')
    validate_completed_parent_prefix(service,m,state)
    for pair_id,task in zip(state['pair_ids'][:2],old['tasks'][:2]):
        pair=service.runner.pairs.get(pair_id)
        require(pair['locked'] and pair['evaluated'] and pair['pair']['contract']['case_id']==task['case_id']
                and len(pair['predictions'])==2 and all(r['prediction']['status']=='completed' for r in pair['predictions'].values()),
                'Both completed parent pairs must remain saved and locked.')
    output=runtime/'full_study_prep/sol-remaining-after-writer-fix/manifest.json'
    require(not output.exists(),'Remaining-case preparation exists; do not replace it.')
    protected=[parent_manifest_path,parent_authorization_path,practice_gate_path,runtime/'execution_budget.json',
               runtime/'full_study_prep/sol-budget-pilot-v1/live/search-credits.sqlite',
               runtime/'study_execution/runner/study_states'/(m['plan_id']+'.json')]
    for pair_id in state['pair_ids']:
        protected.extend(p for p in (service.runner.pairs.root/pair_id).glob('*.json') if p.is_file())
    before={str(p):pin(p)['sha256'] for p in protected}
    settings=remaining_settings(old['shared_settings'],old['tasks'],m['plan_id'])
    prepared=service.prepare(m['study_id'],m['learning_plan_id'],settings)
    plan=prepared['plan'];checked=service._validated_execution(plan['sha256'])[1]
    require(checked['tasks']==old['tasks'][2:4] and checked['learning_reports']==old['learning_reports'],
            'Remaining tasks or frozen learning changed.')
    require({k:v for k,v in checked['frozen'].items() if k!='shared_settings_sha256'}==
            {k:v for k,v in old['frozen'].items() if k!='shared_settings_sha256'} and
            checked['frozen']['shared_settings_sha256']==digest(checked['shared_settings']), 'Frozen inputs changed.')
    result=deepcopy(m);result.pop('sha256')
    result.update(plan_id=plan['sha256'],status='awaiting_continuation_authorization',
        selected_tasks=m['selected_tasks'][2:4],fresh_task_ids=[m['selected_tasks'][3]['task_id']],preparation_script=pin(__file__),
        continuation={'original_indices':[2,3],'parent_manifest':pin(parent_manifest_path),
                      'parent_state':pin(runtime/'study_execution/runner/study_states'/(m['plan_id']+'.json')),
                      'practice_gate':pin(practice_gate_path),'exposed_retry_task_id':m['selected_tasks'][2]['task_id'],
                      'fresh_task_id':m['selected_tasks'][3]['task_id'],'authorization_created':False})
    require(before=={str(p):pin(p)['sha256'] for p in protected},'Protected parent results or ledger changed.')
    _write(output,_seal(result))
    return {'status':'prepared_not_authorized','manifest':str(output),'plan_id':plan['sha256'],'provider_calls':0,
            'remaining_cases':2,'case_two_status':'retry_exposed','budget_reset':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--parent-manifest',required=True);parser.add_argument('--parent-authorization',required=True)
    parser.add_argument('--practice-gate',required=True);args=parser.parse_args()
    print(json.dumps(prepare(args.parent_manifest,args.parent_authorization,args.practice_gate),indent=2))
if __name__=='__main__':main()
