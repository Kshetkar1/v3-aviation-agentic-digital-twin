"""Bounded background execution for explicit historical-learning requests."""
from copy import deepcopy
import threading


class StudyJobError(ValueError):
    pass


class StudyLearningJobs:
    def __init__(self, store_factory, provider_factory, capacity_lock):
        self.store_factory = store_factory
        self.provider_factory = provider_factory
        self.capacity_lock = capacity_lock
        self.lock = threading.RLock()
        self.active = {}
        self.errors = {}

    def status(self, study_id, plan_id):
        with self.lock:
            # Keep the saved snapshot and worker membership in one critical
            # section: completion must not remove the worker between them.
            result = self.store_factory().status(plan_id)
            if result['plan']['study_id'] != study_id:
                raise StudyJobError('This learning plan belongs to another study.')
            result['execution'] = {'active': plan_id in self.active,
                                   'error': self.errors.get(plan_id)}
            if plan_id in self.active and result['progress']['status'] not in ('running', 'stopping'):
                result['progress']['status'] = 'running'
            return result

    def start(self, study_id, plan_id, *, max_reports=1, resume=False, retry_unconfirmed=False, continuous=False):
        if (type(max_reports) is not int or not 1 <= max_reports <= 20
                or any(type(value) is not bool for value in (resume, retry_unconfirmed, continuous))):
            raise StudyJobError('Choose one to twenty reports and an explicit resume setting.')
        previous = self.status(study_id, plan_id)
        with self.lock:
            if plan_id in self.active or not self.capacity_lock.acquire(blocking=False):
                raise StudyJobError('Another run is active. Wait for it to finish or stop it first.')
            try:
                provider = self.provider_factory()
                identity = previous['plan']['model_identity']
                configured = provider.configuration['models'][identity['actor']]
                if any(configured.get(key) != identity[key] for key in ('provider', 'model_id')):
                    raise StudyJobError('The selected model changed. Prepare a new learning plan before running.')
                thread = threading.Thread(target=self._work,
                    args=(plan_id, provider, max_reports, resume, retry_unconfirmed, continuous), daemon=True)
                self.active[plan_id] = thread
                self.errors.pop(plan_id, None)
                thread.start()
            except Exception:
                self.active.pop(plan_id, None)
                self.capacity_lock.release()
                raise
        previous['execution'] = {'active': True, 'error': None}
        previous['progress']['status'] = 'running'
        return previous

    def _work(self, plan_id, provider, max_reports, resume, retry_unconfirmed, continuous):
        try:
            while True:
                options = {"max_reports": max_reports, "resume": resume,
                           "retry_unconfirmed": retry_unconfirmed}
                builder = getattr(provider, "request_body", None)
                if callable(builder):
                    options["request_body_builder"] = builder
                result = self.store_factory().run_next(plan_id, provider.complete, **options)
                if not continuous or result['progress']['status'] != 'completed_batch':
                    break
                # An explicit acknowledgement applies only to the resumed batch.
                # A later unknown response must stop and require a new decision.
                resume = False
                retry_unconfirmed = False
        except Exception:
            with self.lock:
                self.errors[plan_id] = ('Learning stopped without a completed batch. '
                                       'Inspect the saved progress before explicitly resuming.')
        finally:
            with self.lock:
                self.active.pop(plan_id, None)
                self.capacity_lock.release()

    def stop(self, study_id, plan_id):
        self.status(study_id, plan_id)
        self.store_factory().request_stop(plan_id)
        return self.status(study_id, plan_id)
