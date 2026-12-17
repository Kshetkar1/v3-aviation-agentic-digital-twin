#!/usr/bin/env python3
"""Freeze an offline development comparison; no search, model calls or approval."""
from copy import deepcopy
import argparse
import hashlib
import json
from pathlib import Path
import sys

CODE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))


def pin(path):
    path=Path(path).absolute()
    if any(part.is_symlink() for part in (path,*path.parents)) or not path.is_file():raise ValueError('A required comparison artifact is missing.')
    return {'path':str(path.resolve()),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def build_design(manifest, baseline_contract, baseline_pair_id, retrieval_candidate, frozen_artifacts, baseline_usage, baseline_routing=None, source_inventory=None):
    from v3.model_contracts import digest
    from v3.prompt_profiles import causal_focus_profile
    if baseline_contract['case_id']!=manifest['selected_tasks'][0]['case_id']:
        raise ValueError('Only the already-exposed practice case may be selected.')
    if baseline_contract['observations_sha256']!=manifest['selected_tasks'][0]['observations_sha256']:
        raise ValueError('Practice observations changed.')
    if (type(baseline_routing) is not dict or set(baseline_routing) != {'without_history','with_history'} or
        any(type(rows) is not list or len(rows)!=2 or {row.get('actor') for row in rows}!={'Fable','Astra'}
            for rows in baseline_routing.values())):
        raise ValueError('Both saved coordinator decisions are required for each history condition.')
    inventory=deepcopy(source_inventory or {})
    role_packets=inventory.get('role_packets', {})
    if type(role_packets) is not dict:
        raise ValueError('Source packets must retain explicit specialist roles.')
    for role, packets in role_packets.items():
        selected=set().union(*(set(row.get('roles',[])) for rows in baseline_routing.values() for row in rows))|{'general'}
        if role not in selected or type(packets) is not dict or set(packets)!={'without_history','with_history'}:
            raise ValueError('Source packet role or condition differs from frozen routing.')
        from v3.engine import _shared_reference_context
        _shared_reference_context(packets['without_history'])
        _shared_reference_context(packets['with_history'])
        if packets['without_history']!=packets['with_history']:
            raise ValueError('Shared reference packets must be identical for both history conditions.')
    ready=bool(role_packets) and any(packets['without_history'] for packets in role_packets.values())
    candidate=deepcopy(manifest['candidate_configuration'])
    profile=causal_focus_profile()
    constants={'task':deepcopy(manifest['selected_tasks'][0]),
        'candidate_configuration':candidate,'evaluator_identity':deepcopy(manifest['evaluator_identity']),
        'frozen_learning_predictor':deepcopy(manifest['frozen_learning_predictor']),
        'source_policy_sha256':manifest['source_policy_sha256'],'screening_sha256':manifest['screening_sha256'],
        'new_web_search_allowed':False,'new_source_downloads_allowed':False,
        'frozen_source_artifacts':deepcopy(frozen_artifacts),'frozen_source_inventory':inventory,
        'frozen_coordinator_decisions':deepcopy(baseline_routing),
        'replay_boundary':'Replay both saved coordinator decisions and original per-role source packets; regenerate downstream reasoning only.'}
    return {'schema_version':1,'kind':'offline_improvement_comparison_design','status':'prepared_not_authorized' if ready else 'awaiting_source_packets',
        'baseline_pair_id':baseline_pair_id,'parent_manifest_sha256':manifest['sha256'],
        'exposure':'Already-exposed downstream development ablation; not end-to-end or new accuracy evidence.',
        'constants':constants,'arms':[
            {'id':'saved_baseline','source':'existing_locked_pair','pair_id':baseline_pair_id,
             'retrieval':'original_saved_results','prompt_profile':None,'new_calls':0},
            {'id':'retrieval_only','source':'future_development_run','retrieval':deepcopy(retrieval_candidate),
             'prompt_profile':None,'new_calls':None},
            {'id':'retrieval_and_causal_focus','source':'future_development_run','retrieval':deepcopy(retrieval_candidate),
             'prompt_profile':profile,'new_calls':None}],
        'execution_rules':[
            'Replay the exact saved Fable and Astra coordinator decisions in both new arms; do not rerun routing.',
            'Both new arms use the exact same offline-screened reference packet per specialist, including context and citations.',
            'Freeze that packet before generating new answers; do not allow profile-dependent search or source selection.',
            'Run both history conditions in each arm with isolated contexts and the same frozen historical notebook.',
            'Run Jev on every newly synthesized candidate and forward all rankings; do not replay old candidate estimates.',
            'Keep the existing V4 evaluator/rubric unchanged; blind new labels and model prices during independent review.',
            'Preserve every failed or partial run and every disagreement; do not replace weak answers.',
            'No model, global setting, budget, source policy or saved baseline is changed by this design.'],
        'quality_review':{
            'validity':['Exact supporting quotations and candidate bindings match frozen evidence.',
                        'No forbidden source, peer answer or reference is supplied to predictors.',
                        'No invented measurement, calibrated probability or causal certainty.',
                        'Missing facts and conflicting evidence remain explicit.'],
            'reasoning':['Explain the initiating event before downstream damage.',
                         'Identify an actor or system, action or omission and causal link only where supported.',
                         'Prioritize the supported causal account without inventing blame or missing facts.',
                         'Retain alternatives and distinguish hypotheses from observations.'],
            'grading':'Use the unchanged V4 meaning-based rubric: correct, partly_correct, incorrect, unanswered, unscorable or pending_review; never word overlap alone.',
            'improvement_rule':'Report an improvement only when independent review finds better supported causal coverage without a material new factual error or lost caveat. A tie is a tie; lower cost alone is not better reasoning.',
            'retrieval_utility':'If no safe, substantively relevant reference reaches the new arms, retrieval usefulness is inconclusive, even if calls finish. Source count or matching words alone do not demonstrate useful evidence.',
            'unclear_rule':'Keep disagreement or unclear support unresolved; do not force a better grade.'},
        'cost_review':{'saved_baseline_receipts':deepcopy(baseline_usage),
            'new_call_estimate_usd':None,'new_call_estimate_status':'Requires exact prepared requests and frozen prices; no estimate invented.',
            'new_search_credits':0,'authorized_new_spend_usd':'0',
            'replayed_stages_no_new_call':['coordinate','source_research_plan'],
            'report':['Per-arm model calls, input/output/cache tokens and known estimated dollar subtotal.',
                      'Separate incomplete receipts and unresolved holds; preserve existing charges.',
                      'Compare cost per complete pair and cost per usable causal answer without inventing fractional grades.']},
        'limitations':['Saved baseline is historical reuse, not a contemporaneous controlled replicate.',
                       'One exposed practice case cannot establish general accuracy or model superiority.',
                       'Routing is replayed; downstream sampling variation remains and must be reported.',
                       'Physics tools and prognosis validation are outside this comparison.',
                       'A later paid run requires its own explicit bounded authorization and exact request review.']}


def prepare(manifest_path, baseline_pair_id, retrieval_candidate_path, frozen_source_manifest_path, output):
    from v3.sol_pilot_execution import read_sealed
    from v3.paired_evaluation import PairedEvaluationStore
    from v3.usage_tracker import usage_report
    from v3.model_contracts import digest
    from v3.model_cost_benchmark import _write,_seal
    manifest_path=Path(manifest_path).resolve();manifest=read_sealed(manifest_path)
    runtime=Path(manifest['runtime_root']).resolve()
    store=PairedEvaluationStore(runtime/'study_execution/runner/pairs')
    pair=store.get(baseline_pair_id)
    if not pair['locked'] or not pair['evaluated'] or len(pair['predictions'])!=2:
        raise ValueError('Practice baseline must be complete, locked and evaluated.')
    raws=[dict(record['prediction']['raw_output'],id='baseline-'+arm) for arm,record in pair['predictions'].items()]
    usage=usage_report(runtime/'execution_budget.json',runs=raws,group_by='stage',filters={'run_id':[r['id'] for r in raws]})
    source_manifest=read_sealed(frozen_source_manifest_path)
    if source_manifest.get('baseline_pair_id')!=baseline_pair_id or type(source_manifest.get('files')) is not list:
        raise ValueError('Frozen source inventory must identify this practice pair.')
    artifacts=source_manifest['files']
    for saved in artifacts:
        if pin(saved['path']) != saved:
            raise ValueError('Frozen practice source artifact changed.')
    design=build_design(manifest,pair['pair']['contract'],baseline_pair_id,pin(retrieval_candidate_path),artifacts,
        {'totals':usage['totals'],'groups':usage['groups'],'limitations':usage['limitations'],
         'scope':'Matched baseline prediction receipts only; evaluator and unmatched search receipts are outside this subtotal.'},
        {arm:deepcopy(record['prediction']['raw_output']['routing']['decisions']) for arm,record in pair['predictions'].items()},source_manifest)
    design['dependencies']=[pin(manifest_path),pin(__file__),pin(CODE/'v3/prompt_profiles.py'),pin(frozen_source_manifest_path)]
    for name in ('pair.json','lock.json','without_history.json','with_history.json','evaluation.json'):
        design['dependencies'].append(pin(store.root/baseline_pair_id/name))
    design['frozen_artifacts_sha256']=digest(artifacts)
    value=_seal(design);_write(Path(output).resolve(),value)
    return {'status':value['status'],'manifest':str(Path(output).resolve()),'sha256':value['sha256'],
            'new_calls':0,'new_searches':0,'arms':3,'frozen_artifacts':len(artifacts)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',required=True);parser.add_argument('--baseline-pair',required=True)
    parser.add_argument('--retrieval-candidate',required=True);parser.add_argument('--frozen-sources',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args();print(json.dumps(prepare(args.manifest,args.baseline_pair,args.retrieval_candidate,args.frozen_sources,args.output),indent=2))
if __name__=='__main__':main()
