"""Stage-explicit provider for a separately admitted mixed-model experiment.

This provider is not a runner or model admission. The caller owns immutable
source/manifest checks, exclusive execution, experiment prices and shared cap.
"""
from copy import deepcopy
from .model_contracts import digest
from .providers import LiveProviders, ProviderError
from .stage_model_policy import (validate_stage_model_profile, prepare_stage_request,
                                 validate_prepared_request)
from .model_cost_benchmark import _budget_gate, _failed_provider_packet, _jev_body


class MixedModelError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise MixedModelError(message)


class _ExactRequestProvider(LiveProviders):
    def __init__(self, configuration, budget, binding=None):
        super().__init__(require_budget=False)
        self.configuration = deepcopy(configuration)
        self.budget = budget
        self._binding = deepcopy(binding)

    def request_body(self, actor, task):
        binding = self._binding
        require(binding is not None and actor == binding['actor']
                and digest(task) == digest(binding['task']),
                'The send differs from the prepared stage task.')
        return deepcopy(binding['request'])


def default_provider_factory(configuration, budget, binding=None):
    return _ExactRequestProvider(configuration, budget, binding)


class StagePolicyProvider:
    """Explicit-stage preview/send with one provider instance per call.

    ``guard()`` pins caller-owned source/runtime records. ``recorder(n, record)``
    must durably retain records. The factory takes (configuration, budget,
    binding=None); binding contains actor, stage, task and the exact request.
    Factory and callbacks are trusted internal integration points, not sandboxes.
    """
    def __init__(self, configuration, profile, budget, *, guard, recorder,
                 provider_factory=None, max_calls=40):
        self.profile = validate_stage_model_profile(profile)
        self.configuration = deepcopy(configuration)
        self._configuration = deepcopy(configuration)
        self._profile = deepcopy(self.profile)
        prepare_stage_request(self.profile, self.configuration, 'astra', 'coordinate', {})
        require(callable(guard) and callable(recorder), 'Runtime guard and durable recorder are required.')
        require(type(max_calls) is int and 0 < max_calls <= 80, 'Use an explicit bounded call limit.')
        self.budget, self.guard, self.recorder = budget, guard, recorder
        self.factory = provider_factory or default_provider_factory
        self.max_calls, self.calls = max_calls, 0
        self.halted = False

    def _check(self):
        self.guard()
        require(self.configuration == self._configuration and self.profile == self._profile,
                'The configured stage experiment changed.')
        validate_stage_model_profile(self.profile)

    def request_body_for_stage(self, actor, stage, task):
        self._check()
        return prepare_stage_request(self.profile, self.configuration, actor, stage, task)['request']

    def preflight(self):
        self._check()
        _budget_gate(self.budget.path)
        delegate = self.factory(deepcopy(self.configuration), self.budget, None)
        require(delegate.configuration == self.configuration and delegate.budget is self.budget,
                'The preflight delegate differs from its configuration or budget.')
        delegate.preflight()
        require(delegate.configuration == self.configuration and delegate.budget is self.budget,
                'The preflight delegate changed its configuration or budget.')
        self._check()

    def _call(self, actor, stage, task, score=False):
        require(not self.halted, 'A failed or uncertain mixed-model call requires a new reviewed attempt.')
        self._check()
        _budget_gate(self.budget.path)
        require(self.calls < self.max_calls, 'The mixed experiment call limit was reached.')
        private = deepcopy(task)
        original_hash = digest(private)
        config = deepcopy(self.configuration)
        if score:
            body = _jev_body(config, private)
            model = config['models']['jev']['model_id']
            prepared = None
        else:
            prepared = prepare_stage_request(self.profile, config, actor, stage, private)
            body = prepared['request']
            model = prepared['selection']['model_id']
            config['models'][actor]['model_id'] = model
        binding = {'actor': actor, 'stage': stage, 'task': deepcopy(private), 'request': deepcopy(body)}
        delegate = self.factory(config, self.budget, binding)
        require(delegate.configuration == config and delegate.budget is self.budget,
                'The stage delegate differs from its prepared configuration or budget.')
        self.calls += 1
        # Any exception after dispatch admission leaves this instance stopped.
        self.halted = True
        metadata = {'actor': actor, 'stage': stage, 'profile_sha256': self.profile['sha256'],
                    'expected_request_sha256': digest(body)}
        try:
            packet = delegate.score(private) if score else delegate.complete(actor, stage, private)
        except Exception as error:
            failure = {**metadata, 'status': 'call_failed', 'error_type': type(error).__name__}
            safe = _failed_provider_packet(error, body)
            if safe is not None:
                failure['packet'] = safe
            self.recorder(self.calls, failure)
            raise
        self.recorder(self.calls, {**metadata, 'status': 'returned_unverified', 'packet': deepcopy(packet)})
        self._check()
        require(digest(task) == original_hash and digest(private) == original_hash,
                'The provider changed the prepared stage task.')
        require(delegate.configuration == config and delegate.budget is self.budget,
                'The stage delegate changed its configuration or budget.')
        if prepared is not None:
            validate_prepared_request(self.profile, self.configuration, actor, stage, task, prepared)
        require(type(packet) is dict and digest(packet.get('request')) == digest(body)
                and type(packet.get('response')) is dict and packet['response'].get('model') == model,
                'Returned request or served model differs from the exact prepared stage.')
        receipt = packet['response'].get('budget_receipt')
        require(type(receipt) is dict, 'A saved usage receipt is required before another call.')
        reservation = receipt.get('reservation')
        settlement = receipt.get('reconciliation')
        require(type(reservation) is dict and type(settlement) is dict
                and settlement.get('status') == 'settled'
                and isinstance(reservation.get('reservation_id'), str)
                and bool(reservation['reservation_id'])
                and settlement.get('reservation_id') == reservation['reservation_id']
                and reservation.get('request_sha256') == digest(body)
                and reservation.get('model') == model,
                'Usage reconciliation is uncertain or does not bind this exact request.')
        self.halted = False
        return packet

    def complete(self, actor, stage, task):
        require(actor in {'astra', 'fable'}, 'Unknown generative actor.')
        return self._call(actor, stage, task)

    def score(self, task):
        return self._call('jev', 'score', task, True)
