"""Separate software readiness from explicit scientific and paid-run gates."""
from pathlib import Path
import json
from decimal import Decimal, InvalidOperation
import math
import time
from .real_cohort import digest

GATES = {
    'membership': 'Chronological membership and exposure disposition must be frozen.',
    'sources': 'Shared source policy and held-out screening index must be reviewed.',
    'models': 'Task definitions, model applicability and evidence coding must be reviewed.',
    'learning': 'Learning method, table-update rule and settings must be fixed.',
    'evaluation': 'Target labels, scoring rubric and observation packages must be frozen.',
    'budget': 'Paid execution requires an explicit spend cap and operating limits.'}


def readiness(study, root):
    path = Path(root) / (study['study_id'] + '.json')
    record = {}
    if path.is_file() and not path.is_symlink():
        try:
            candidate = json.loads(path.read_text())
            integrity_ok = (type(candidate) is dict and candidate.get('record_sha256') is not None and
                candidate.get('record_sha256') == digest({k:v for k,v in candidate.items() if k!='record_sha256'}))
            if integrity_ok and candidate.get('config_sha256') == study['config_sha256']:
                record = candidate
        except (ValueError,OSError):
            pass
    checks = record.get('gates', {})
    gates=[]
    for key, reason in GATES.items():
        item=checks.get(key,{})
        verified=(type(item) is dict and item.get('ready') is True
                  and type(item.get('evidence')) is str and bool(item['evidence'].strip()))
        explanation = item.get('evidence') if type(item) is dict else None
        gates.append({'id':key,'ready':verified,
                      'reason':explanation if type(explanation) is str and explanation.strip() else reason})
    budget_path = Path(root).parent / 'execution_budget.json'
    try:
        from .execution_budget import ExecutionBudget
        budget = ExecutionBudget(budget_path).status()
        maximum = Decimal(budget['max_usd'])
        reserved = Decimal(budget.get('accounting',{}).get('committed_usd',budget['reserved_usd']))
        remaining = maximum - reserved
        started = budget['started_at']
        time_available = (started is None or (type(started) in (int, float) and math.isfinite(started)
                          and started >= 0 and time.time() - started <= budget['max_seconds']))
        if (not maximum.is_finite() or not reserved.is_finite() or not remaining.is_finite()
                or maximum <= 0 or reserved < 0 or remaining <= 0
                or budget['reserved_calls'] >= budget['max_calls'] or not time_available):
            gates[-1] = {'id':'budget','ready':False,'reason':'The configured execution allowance has no remaining capacity.'}
        elif gates[-1]['ready']:
            gates[-1]['reason'] += ' Configured total USD allowance: ' + budget['max_usd']
    except (OSError,ValueError,KeyError,TypeError,InvalidOperation):
        gates[-1] = {'id':'budget','ready':False,'reason':'A valid execution allowance and an explicit study budget review are required.'}
    result={'study_id':study['study_id'],'gates':gates,
            'final_test_ready':all(x['ready'] for x in gates),
            'learning_available':study['dataset']['counts'].get('learning_reports',0)>0,
            'source_policy_status':'reviewed' if gates[1]['ready'] else 'unreviewed',
            'limitations':['Study setup and available learning do not certify final-test readiness.',
                           'A failed or missing review stays a visible gate; it is never inferred from UI activity.']}
    result['readiness_sha256']=digest(result)
    return result
