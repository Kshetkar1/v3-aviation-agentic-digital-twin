"""One explicitly approved retry of the failed third case; never enlarges its parent cap."""
from contextlib import contextmanager
from decimal import Decimal
import json
import math
from pathlib import Path
import time

from .execution_budget import _LOCK, _request_binding, _price_amount
from .model_contracts import digest
from .next_three_execution import NextThreeTrial, run_prepared_phase
from .sol_pilot_execution import BoundedTrial, check_file, read_sealed, require


class ThirdCaseTrial(NextThreeTrial):
    def check_static(self):
        m,a=self.manifest,self.auth
        require(read_sealed(self.manifest_path)==m and read_sealed(self.authorization_path)==a,
                'Recovery approval or manifest changed.')
        require(m.get('kind')=='third_case_quote_recovery' and m.get('status')=='ready_for_authorization',
                'Recovery is not ready.')
        require(a.get('kind')=='third_case_quote_recovery_authorization' and a.get('approved') is True
                and a.get('manifest_sha256')==m['sha256'], 'Explicit matching recovery approval required.')
        for key in ('parent_manifest','parent_authorization','parent_cost_audit','parent_state','previous_failure'):
            check_file(m[key])
        require(a.get('parent_authorization')==m['parent_authorization'], 'Recovery parent authority changed.')
        parent=read_sealed(m['parent_manifest']['path']);pa=read_sealed(m['parent_authorization']['path'])
        audit=json.loads(Path(m['parent_cost_audit']['path']).read_text())
        state=json.loads(Path(m['parent_state']['path']).read_text())
        require(pa.get('manifest_sha256')==parent['sha256'] and pa.get('max_incremental_usd')=='4'
                and pa.get('max_new_calls')==200 and pa.get('max_search_credits')==20,
                'Parent grant must retain its exact original bounds.')
        require(state.get('status')=='failed' and state.get('task_index')==2,
                'Only the saved failed third case can be recovered.')
        require(m.get('selection_indices')==[9] and m.get('selected_tasks')==parent['selected_tasks'][2:3],
                'Recovery must contain only the original third task.')
        for key in ('candidate_configuration','original_configuration','evaluator_identity',
                    'frozen_learning_predictor','source_policy_sha256','screening_sha256','broad_research_method'):
            require(m.get(key)==parent.get(key), 'Frozen recovery method changed: '+key)
        old_settings=dict(parent['settings']);new_settings=dict(m['settings'])
        for key in ('pilot_task_ids','semantic_reference_review'):
            old_settings.pop(key,None);new_settings.pop(key,None)
        require(old_settings==new_settings and m['settings'].get('pilot_task_ids')==[m['selected_tasks'][0]['task_id']],
                'Recovery settings changed beyond task selection and procedural review.')
        require(m.get('outcomes_opened') is False and m.get('new_learning_calls')==0,
                'New outcomes or learning are prohibited.')
        spent=Decimal(audit['new_committed_usd'])
        remaining=min(Decimal('2.83'),Decimal('4')-spent)
        require(remaining>0 and Decimal(a['max_incremental_usd'])==remaining
                and a.get('max_new_calls')==200-audit['new_entries']
                and a.get('max_search_credits')==20-audit['search_credits_used']
                and a.get('max_seconds')==3600,
                'Recovery must use only the parent remaining allowance.')
        require(a['baseline_call_count']==audit['current_call_count']
                and Decimal(a['baseline_committed_usd'])==Decimal(pa['baseline_committed_usd'])+spent
                and a.get('original_limits')==pa['original_limits']
                and a.get('acknowledged_holds')==pa['acknowledged_holds']
                and a.get('pricing')==pa['pricing']
                and a.get('search_usd_per_credit')==pa['search_usd_per_credit'],
                'Recovery accounting baseline differs from the audited parent.')
        require(type(a.get('approved_at_epoch')) in (int,float)
                and type(a.get('baseline_reservations_sha256')) is str,
                'Recovery baseline or approval time missing.')
        rev=m.get('quote_revision',{})
        require(rev.get('method_id')=='specialist_quote_limits_v1', 'Quote limit revision missing.')
        check_file(rev['code'])
        require(rev['code']==m['code']['engine.py'], 'Quote revision must pin the running engine.')
        require(m.get('relevance_revision')==parent.get('relevance_revision'), 'Relevance revision changed.')
        for pin in list(m['code'].values())+[m['new_plan'],a['pricing']]+m.get('parent_pair_pins',[]):
            check_file(pin)
        require({'third_case_recovery.py','next_three_execution.py','engine.py','sol_pilot_execution.py',
                 'model_cost_adapter.py','execution_budget.py','providers.py','study_runner.py','study_service.py',
                 'source_relevance.py','broad_research.py','search_budget.py','search_dollar_guard.py'}
                <=set(m['code']), 'Critical recovery code pins are missing.')
        require(set(parent['code'])<=set(m['code']), 'Parent dependency coverage must not shrink.')
        for name,pin in parent['code'].items():
            if name not in ('engine.py','next_three_execution.py'):
                require(m['code'][name]==pin,'Unrelated recovery dependency changed: '+name)
        self.ledger_authorization_sha=a['sha256']
        self.parent_authorization=pa

    def check(self,budget,*,next_body=None,pricing=None):
        # Parent implementation validates saved prefix, holds, elapsed time and
        # app exclusion. Apply the stricter remaining and original ceilings too.
        state=super().check(budget,next_body=next_body,pricing=pricing)
        a=self.auth;pa=self.parent_authorization
        projected=Decimal(state['accounting']['committed_usd'])
        count=state['reserved_calls']
        if next_body is not None:
            binding=_request_binding(next_body)
            rows=[row for row in pricing['rates'] if row['model_id']==binding['model']]
            require(len(rows)==1,'Unique frozen price required.')
            projected+=_price_amount(binding['input_byte_bound'],binding['output_token_bound'],rows[0]);count+=1
        require(projected-Decimal(a['baseline_committed_usd'])<=Decimal(a['max_incremental_usd'])
                and projected-Decimal(pa['baseline_committed_usd'])<=Decimal('4'),
                'Remaining recovery dollar allowance exhausted.')
        require(count-a['baseline_call_count']<=a['max_new_calls']
                and count-pa['baseline_call_count']<=200, 'Remaining recovery call allowance exhausted.')
        return state


class RecoverySearchGuard:
    def __init__(self,trial,budget):
        from .search_dollar_guard import SearchDollarGuard
        self.trial,self.budget=trial,budget
        self.delegate=SearchDollarGuard(budget,acknowledged_holds=trial.auth['acknowledged_holds'])
    def reserve(self,binding):
        self.trial.check(self.budget)
        projected=Decimal(self.budget.status()['accounting']['committed_usd'])+Decimal(binding['max_usd'])
        a=self.trial.auth;pa=self.trial.parent_authorization
        require(projected<=Decimal(a['baseline_committed_usd'])+Decimal(a['max_incremental_usd'])
                and projected<=Decimal(pa['baseline_committed_usd'])+Decimal('4'), 'Search exceeds remaining grant.')
        return self.delegate.reserve(binding)
    def settle(self,binding):return self.delegate.settle(binding)
    def hold(self,binding):return self.delegate.hold(binding)


@contextmanager
def recovery_allowance(budget,auth):
    with _LOCK,budget._process_lock():
        saved=budget._read()
        require({k:saved[k] for k in ('max_usd','max_calls','max_seconds')}==auth['original_limits'],
                'Original limits changed before recovery.')
        saved.update(max_usd=str(Decimal(auth['baseline_committed_usd'])+Decimal(auth['max_incremental_usd'])),
                     max_calls=auth['baseline_call_count']+auth['max_new_calls'],
                     max_seconds=max(saved['max_seconds'],math.ceil(time.time()-(saved['started_at'] or time.time())+3600)))
        budget._write(saved)
    try:yield
    finally:
        with _LOCK,budget._process_lock():
            saved=budget._read();saved.update(auth['original_limits']);budget._write(saved)


def run_recovery_phase(manifest_path,authorization_path,*,port=8763):
    trial=ThirdCaseTrial(manifest_path,authorization_path)
    root=Path(trial.manifest['runtime_root'])/'full_study_prep/third-case-quote-recovery-v1/live'
    return run_prepared_phase(trial,root,port=port,allowance_factory=recovery_allowance,
                              guard_factory=RecoverySearchGuard,max_search_credits=trial.auth['max_search_credits'])
