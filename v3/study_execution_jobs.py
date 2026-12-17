"""One local background worker for the complete resumable study service."""
import threading
from copy import deepcopy
from .execution_budget import ExecutionBudget, BudgetError
from .providers import LiveProviders
from .study_service import StudyServiceError

class StudyExecutionJobs:
    def __init__(self, service_factory, capacity_lock, budget_path, readiness, parameter_source_guard=None):
        self.factory,self.capacity,self.budget_path,self.readiness=service_factory,capacity_lock,budget_path,readiness
        self.parameter_source_guard=parameter_source_guard
        self.lock=threading.RLock();self.active={};self.errors={}
    def status(self,study_id,plan_id):
        # Snapshot persisted work and worker membership before completion can
        # remove the worker and make a stale operation look interrupted.
        with self.lock:
            service=self.factory();result=service.status(plan_id)
            if result['binding']['study_id']!=study_id:raise StudyServiceError('This execution belongs to another study.')
            state=deepcopy(result.pop('state'));result['progress']=state
            plan=service.runner.get_plan(plan_id)['plan']
            result['progress'].update(total_reports=len(plan['learning_reports']),completed_reports=state['learning_index'],
                                      total_cases=len(plan['tasks']),completed_cases=state['task_index'],
                                      completed_pairs=sum(pair.get('evaluated') is True for pair in result['pairs']),
                                      not_run_input_unavailable=len(state.get('input_dispositions',[])))
            if result['raw_runs']:result['current_case_run']=result['raw_runs'][-1]['result']
            active=plan_id in self.active
            result['execution']={'active':active,'error':self.errors.get(plan_id)}
        operation=state.get('in_flight')
        pending=operation is not None
        # A result can publish just before its runner checkpoint. Project it as
        # saved work, not an unknown paid call; the runner reconciles it on resume.
        if operation and operation.get('phase') in ('predict','evaluate'):
            saved=next((p for p in result.get('pairs',[]) if
                        p.get('pair',{}).get('pair_id')==operation.get('pair_id')),None)
            if saved:
                pending=not (operation['phase']=='predict' and operation.get('arm') in saved.get('predictions',{})
                             or operation['phase']=='evaluate' and saved.get('evaluated') is True)
        elif operation and operation.get('phase')=='learning':
            knowledge=result.get('learning',{}).get('knowledge') or {}
            pending=knowledge.get('report_receipt',{}).get('report_id')!=operation.get('report_id')
        learning_count=result.get('learning',{}).get('progress',{}).get('unconfirmed_calls',0)
        learning_count=learning_count if type(learning_count)is int and learning_count>=0 else 0
        unresolved=not active and (pending or learning_count>0)
        # `unconfirmed_calls` is the existing UI acknowledgement trigger. An
        # unfinished whole-case operation need not reveal its exact call count.
        state.update(unconfirmed_calls=max(learning_count,1) if unresolved else 0,
                     unconfirmed_call_count_exact=bool(unresolved and not pending and learning_count>0),
                     unconfirmed_operation_count=int(bool(not active and pending)),
                     confirmation_status='in_progress' if active and operation else
                         'needs_confirmation' if unresolved else 'saved_result_pending_checkpoint' if operation else 'clear',
                     unconfirmed_calls_basis='Unfinished operation; exact provider-call count is unknown.'
                         if not active and pending else 'Unanswered learning request receipts.' if unresolved else None,
                     unconfirmed_operation=deepcopy(operation) if not active and pending else None)
        return result
    def start(self,study_id,plan_id,*,resume=False,retry_unconfirmed=False,continuous=True):
        if any(type(v)is not bool for v in (resume,retry_unconfirmed,continuous)):
            raise StudyServiceError('Explicit boolean execution controls are required.')
        previous=self.status(study_id,plan_id)
        plan=self.factory().runner.get_plan(plan_id)['plan']
        if plan.get('mode')!='live':
            raise StudyServiceError('Offline plans cannot start live study jobs. This plan is for offline checks. A live study requires a separately configured live plan.')
        gates=self.readiness(study_id)
        local_only=False
        if not gates['final_test_ready']:
            if not self.factory().local_step_available(plan_id):
                raise StudyServiceError('Study readiness gates remain unresolved: '+', '.join(g['id'] for g in gates['gates'] if not g['ready']))
            local_only=True
        if not local_only:ExecutionBudget(self.budget_path).status()
        with self.lock:
            if plan_id in self.active or not self.capacity.acquire(blocking=False):raise StudyServiceError('Another run is active.')
            try:
                if resume:self.factory().resume(plan_id)
                thread=threading.Thread(target=self._work,args=(study_id,plan_id,retry_unconfirmed,continuous,local_only),daemon=True)
                self.active[plan_id]=thread;self.errors.pop(plan_id,None);thread.start()
            except Exception:
                self.active.pop(plan_id,None);self.capacity.release();raise
        previous['execution']={'active':True,'error':None};return previous
    def _reconcile_budget(self, service, plan_id):
        measured=ExecutionBudget(self.budget_path).status()
        state=service.runner.status(plan_id)
        committed=measured.get('accounting',{}).get('committed_usd',measured['reserved_usd'])
        state['budget_audit'].append({'reconciled_to_provider_reservations':measured['reserved_usd'],
                                     'reconciled_to_effective_commitment':committed,
                                     'meaning':'Complete usage-derived estimates plus unresolved call reservations; not an actual invoice.'})
        state['reserved_budget']=float(committed)
        service.runner._persist(state)
        return state
    def _work(self,study_id,plan_id,retry,continuous,local_only=False):
        try:
            provider=research=None
            while True:
                service=self.factory()
                local=service.run_local_step(plan_id)
                if local is not None:
                    if not continuous or local['state']['status']!='ready':break
                    continue
                if local_only:
                    raise StudyServiceError('Remaining work requires a live study readiness check; local bookkeeping cannot start it.')
                budget=ExecutionBudget(self.budget_path).status()
                committed=budget.get('accounting',{}).get('committed_usd',budget['reserved_usd'])
                available=float(budget['max_usd'])-float(committed)
                if available<=0:raise BudgetError('The authorized execution budget is exhausted.')
                service.validate_parameter_sources(plan_id, self.parameter_source_guard)
                if provider is None:
                    provider=LiveProviders(require_budget=True)
                    from .research_tools import from_runtime
                    research=from_runtime(self.budget_path.parent,provider)
                def ready(plan,phase,state):
                    value=self.readiness(study_id)
                    return {'ready':value['final_test_ready'],'reasons':[g['reason'] for g in value['gates'] if not g['ready']]}
                self._reconcile_budget(service,plan_id)
                from .runtime_capabilities import semantic_matcher, table_updater
                settings=service.runner.get_plan(plan_id)['plan']['shared_settings']
                extras={'semantic_matcher':semantic_matcher(settings,provider,self.budget_path.parent),
                        'table_updater':table_updater(settings,self.budget_path.parent),
                        'parameter_source_guard':self.parameter_source_guard}
                try:
                    packet=service.run_step(plan_id,provider,budget={'currency':'USD','limit':float(budget['max_usd']),
                        'spent':float(committed),'next_operation_maximum':available,'authorized':True},
                        readiness=ready,research=research,retry_unconfirmed=retry,**extras)
                finally:
                    state=self._reconcile_budget(service,plan_id)
                retry=False
                if not continuous or state['status']!='ready':break
        except Exception:
            with self.lock:self.errors[plan_id]='Execution stopped. Inspect saved progress and resolve the reported gate before resuming.'
        finally:
            with self.lock:self.active.pop(plan_id,None)
            self.capacity.release()
    def control(self,study_id,plan_id,action):
        self.status(study_id,plan_id)
        if action not in ('pause','stop'):raise StudyServiceError('Unknown execution action.')
        getattr(self.factory(),'request_'+action)(plan_id)
        return self.status(study_id,plan_id)
