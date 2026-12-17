#!/usr/bin/env python3
"""Prepare a separate recovery plan offline. Never authorize or run a retry.

The only shared-setting change is explicit recovery-attempt provenance in the
existing reference-review record. Questions, grading protocol, evidence, model
configuration and history remain identical; the failed plan stays immutable.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))


def pin(path):
    path=Path(path)
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def prepare(manifest_path, authorization_path, attempt_id):
    import server
    from v3.model_contracts import digest
    from v3.model_cost_benchmark import _write, _seal
    from v3.sol_pilot_execution import read_sealed, require
    from v3.costs import validate_pricing
    require(type(attempt_id) is str and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,39}',attempt_id),
            'Use an explicit short recovery attempt identifier.')
    manifest_path,authorization_path=Path(manifest_path).resolve(),Path(authorization_path).resolve()
    manifest,authority=read_sealed(manifest_path),read_sealed(authorization_path)
    require(authority['manifest_sha256']==manifest['sha256'],'Original authority does not match the failed pilot.')
    runtime=Path(manifest['runtime_root']).resolve()
    destination=runtime/'full_study_prep'/('sol-pilot-recovery-'+attempt_id)/'manifest.json'
    require(not destination.exists(),'Recovery preparation already exists; inspect rather than replace it.')
    server.ROOT=runtime.parent
    service=server.study_service()
    old=service.runner.get_plan(manifest['plan_id'])['plan']
    old_state=service.runner.status(manifest['plan_id'])
    require(old_state['status']=='failed' and old_state['task_index']==0,
            'This preparation is only for the failed first practice pair, not fresh cases.')
    protected=[manifest_path,authorization_path,runtime/'execution_budget.json',
               runtime/'full_study_prep/sol-budget-pilot-v1/live/search-credits.sqlite',runtime.parent/'config/models.json',
               runtime/'study_execution/runner/study_plans'/(manifest['plan_id']+'.json'),
               runtime/'study_execution/runner/study_states'/(manifest['plan_id']+'.json')]
    if (runtime/'settings.json').exists():protected.append(runtime/'settings.json')
    pair_root=service.runner.pairs.root
    for pair_id in old_state.get('pair_ids',[]):
        protected.extend(path for path in (Path(pair_root)/pair_id).glob('*.json') if path.is_file())
    before={str(path):pin(path)['sha256'] for path in protected}
    pricing_path=runtime/'full_study_prep/sol-practice-current-v1/gpt-6.2-sol/pricing.json'
    pricing=validate_pricing(json.loads(pricing_path.read_text()))
    for configuration in (manifest['candidate_configuration'],manifest['original_configuration']):
        for model in configuration['models'].values():
            rows=[row for row in pricing['rates'] if row['model_id']==model['model_id'] and row['provider']==model['provider']]
            require(len(rows)==1 and {'input','output'}<=set(rows[0]['rates']),
                    'Correct scoped pricing must cover every candidate and evaluator model.')
    settings=deepcopy(old['shared_settings'])
    review=settings['semantic_reference_review']
    review['reviewer'] += ' | recovery preparation '+attempt_id
    review['scope'] += (' Recovery attempt '+attempt_id+' preserves failed plan '+manifest['plan_id']+
                        ' and its results; no change to questions, clues, scoring rules, models or frozen history. '
                        'This record does not authorize retry, renew time, or approve results.')
    original=deepcopy(settings); original['semantic_reference_review']=deepcopy(old['shared_settings']['semantic_reference_review'])
    require(original==old['shared_settings'],'Unexpected substantive recovery setting change.')
    prepared=service.prepare(manifest['study_id'],manifest['learning_plan_id'],settings)
    plan=prepared['plan']
    require(plan['sha256']!=manifest['plan_id'],'Recovery must have a new plan identity.')
    validated=service._validated_execution(plan['sha256'])
    require(validated[1]['tasks']==old['tasks']
            and {k:v for k,v in validated[1]['frozen'].items() if k != 'shared_settings_sha256'} ==
                {k:v for k,v in old['frozen'].items() if k != 'shared_settings_sha256'}
            and validated[1]['frozen']['shared_settings_sha256']==digest(validated[1]['shared_settings'])
            and validated[1]['learning_reports']==old['learning_reports'],
            'Recovery preparation changed task, history or source identities.')
    require(before=={str(path):pin(path)['sha256'] for path in protected},'Original protected state changed.')
    from decimal import Decimal
    from v3.execution_budget import ExecutionBudget
    from v3.search_budget import SearchCreditBudget
    usage=ExecutionBudget(runtime/'execution_budget.json').status()
    credits=SearchCreditBudget(runtime/'full_study_prep/sol-budget-pilot-v1/live/search-credits.sqlite').status()
    prior_cost=str(Decimal(usage['accounting']['committed_usd'])-Decimal(authority['baseline_committed_usd']))
    recovered=deepcopy(manifest); recovered.pop('sha256')
    recovered.update(plan_id=plan['sha256'],status='awaiting_retry_authorization',preparation_script=pin(__file__),
                     recovery={'failed_plan_id':manifest['plan_id'],'parent_manifest_sha256':manifest['sha256'],
                               'attempt_id':attempt_id,'original_authorization':pin(authorization_path),'parent_manifest':pin(manifest_path),
                               'completed_smoke':pin(runtime/'full_study_prep/sol-budget-pilot-v1/live/smoke-passed.json'),
                               'required_pricing':pin(pricing_path),'authority_renewed':False,
                               'original_baseline_call_count':authority['baseline_call_count'],
                               'original_baseline_committed_usd':authority['baseline_committed_usd'],
                               'max_incremental_usd':authority['max_incremental_usd'],
                               'search_credit_allowance_not_reset':True,'prior_incremental_committed_usd':prior_cost,
                               'prior_committed_search_credits':credits['committed_credits'],
                               'remaining_readiness':'Same study readiness is retained; a new explicit retry/time authorization is still required.'})
    require(before=={str(path):pin(path)['sha256'] for path in protected},'Protected records changed while reading accounting.')
    _write(destination,_seal(recovered))
    return {'status':'prepared_not_authorized','manifest':str(destination),'plan_id':plan['sha256'],
            'provider_calls':0,'baseline_call_count':authority['baseline_call_count'],
            'dollar_allowance_reset':False,'search_credit_allowance_reset':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',required=True)
    parser.add_argument('--authorization',required=True)
    parser.add_argument('--attempt-id',required=True)
    args=parser.parse_args()
    print(json.dumps(prepare(args.manifest,args.authorization,args.attempt_id),indent=2))

if __name__=='__main__':main()
