"""Shared initial table tests use invented data and scripted actors only."""
from copy import deepcopy
import unittest

from tests.test_model_parameters import snapshot, context, event, update_args
from v3.engine import ScriptedProviders, RunError, demo, run
from v3.table_updates import update_parameter_snapshot


class OfflineActors(ScriptedProviders):
    def __init__(self):
        self.calls = []

    def complete(self, actor, stage, value):
        self.calls.append(stage)
        if stage == 'encode':
            return {'data': {'evidence': {}, 'mapping': []}, 'request': value, 'response': {}}
        result = super().complete(actor, stage, value)
        if stage in ('decode', 'decode_revision'):
            result['data']['summary'] = 'The offline supplied model remains uncertain.'
        return result


class SharedInitialParameterTests(unittest.TestCase):
    def setup_call(self, parameters=None):
        parameters = parameters or snapshot()
        model = parameters['model_contract']
        return {'narrative': demo()['narrative'], 'mode': 'live',
                'task': {'task_type': 'diagnosis', 'question': model['question'],
                         'observation_cutoff': 'Invented offline observation stage',
                         'forecast_event': None, 'forecast_horizon': None},
                'model_contract': model, 'parameter_snapshot': parameters,
                'admitted_model': {'model': deepcopy(parameters['model']), 'review': {
                    'status': 'reviewed', 'reviewer': 'Offline algebra fixture',
                    'scope': 'Invented software check only',
                    'parameter_sources': ['parameter-snapshot:'+parameters['sha256']]}}}

    def test_same_initial_table_has_same_result_and_preserves_original_receipt(self):
        args = self.setup_call(); original = deepcopy(args['parameter_snapshot'])
        baseline = run(**args, providers=OfflineActors())
        history = run(**args, providers=OfflineActors(), condition='with_history',
                      historical_reports=['Invented past report.'], shared_initial_parameters=True)
        self.assertEqual(baseline['bayesian']['posterior'], history['bayesian']['posterior'])
        self.assertEqual(history['parameter_service']['snapshot'], original)
        self.assertEqual(history['shared_initial_parameter_use']['elicitation_condition'], 'without_history')
        self.assertEqual(history['shared_initial_parameter_use']['applied_condition'], 'with_history')
        self.assertEqual(history['shared_initial_parameter_use']['snapshot_sha256'], original['sha256'])

    def test_default_still_rejects_cross_condition_snapshot(self):
        actors = OfflineActors()
        with self.assertRaisesRegex(RunError, 'different history condition'):
            run(**self.setup_call(), providers=actors, condition='with_history',
                historical_reports=['Invented past report.'])
        self.assertEqual(actors.calls, [])

    def test_learned_table_cannot_cross_conditions(self):
        initial = snapshot()
        updated = update_parameter_snapshot(initial, [event(initial)], **update_args(initial))
        actors = OfflineActors()
        with self.assertRaisesRegex(RunError, 'unupdated shared-background'):
            run(**self.setup_call(updated), providers=actors, condition='with_history',
                historical_reports=['Invented past report.'], shared_initial_parameters=True)
        self.assertEqual(actors.calls, [])

    def test_assigned_sources_and_reverse_direction_cannot_be_shared(self):
        assigned = snapshot(source=context('invented-learning-event'))
        actors = OfflineActors()
        for parameters, condition in [(assigned,'with_history'), (snapshot(),'without_history')]:
            with self.assertRaisesRegex(RunError, 'unupdated shared-background'):
                run(**self.setup_call(parameters), providers=actors, condition=condition,
                    historical_reports=['Invented past report.'] if condition=='with_history' else [],
                    shared_initial_parameters=True)
        self.assertEqual(actors.calls, [])

    def test_opt_in_requires_exact_boolean_snapshot_and_admission(self):
        for changes in ({'shared_initial_parameters':1},
                        {'shared_initial_parameters':True,'parameter_snapshot':None},
                        {'shared_initial_parameters':True,'admitted_model':None}):
            args=self.setup_call();args.update(changes);actors=OfflineActors()
            with self.assertRaises(RunError):
                run(**args, providers=actors, condition='with_history',
                    historical_reports=['Invented past report.'])
            self.assertEqual(actors.calls, [])

    def test_mismatched_admission_is_rejected_before_any_actor(self):
        args=self.setup_call();args['admitted_model']['model']['label']='Changed fixture model'
        actors=OfflineActors()
        with self.assertRaisesRegex(RunError, 'must match'):
            run(**args, providers=actors, condition='with_history',
                historical_reports=['Invented past report.'], shared_initial_parameters=True)
        self.assertEqual(actors.calls, [])


if __name__ == '__main__':
    unittest.main()
