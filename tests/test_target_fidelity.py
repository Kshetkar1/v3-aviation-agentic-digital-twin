"""Prompt-route regressions use an invented specimen and scripted actors only."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from tests.test_model_parameters import contract, snapshot
from v3.engine import ScriptedProviders, demo, run
from v3.final_review import TARGET_FIDELITY_INSTRUCTION
from v3.model_contracts import digest


class TargetFidelityTests(unittest.TestCase):
    def test_exact_target_and_unknown_measurements_reach_every_writer_review_path(self):
        model = contract()
        model.update(model_id='invented-specimen-fidelity', label='Invented specimen target',
                     question='Was a flaw present before the invented specimen finally separated?')
        target = next(node for node in model['nodes'] if node['id'] == model['target'])
        target.update(label='Flaw before final separation',
                      coding='Before final separation includes a flaw formed during the terminal load. It is not restricted to before that load began.')
        model['sha256'] = digest({k: v for k, v in model.items() if k != 'sha256'})
        parameters = snapshot(model)
        original = deepcopy(parameters)

        class Actors(ScriptedProviders):
            def __init__(self):
                self.requests = {}

            def complete(self, actor, stage, task):
                self.requests[stage] = deepcopy(task)
                if stage == 'encode':
                    return {'data': {'evidence': {}, 'mapping': []}, 'request': task, 'response': {}}
                packet = super().complete(actor, stage, task)
                if stage == 'decode':
                    packet['data']['diagnosis']['summary'] = 'A small flaw may have existed before the terminal load began.'
                if stage == 'final_review':
                    packet['data']['verdict'] = 'revise'
                    packet['data']['checks']['evidence_supported'] = False
                    packet['data']['issues'] = [{
                        'section': 'diagnosis',
                        'problem': 'The draft narrows the target interval and assumes an unmeasured flaw size.',
                        'correction': 'Use before final separation; size and detectability are unknown.'}]
                if stage == 'decode_revision':
                    packet['data']['diagnosis']['summary'] = 'A flaw before final separation remains possible; its size and detectability are unknown.'
                return packet

        actor = Actors()
        task = {'task_type': 'diagnosis', 'question': model['question'],
                'observation_cutoff': 'Invented bench-test observations available at this stage',
                'forecast_event': None, 'forecast_horizon': None}
        with patch('v3.providers.urlopen', side_effect=AssertionError('No network in offline test')):
            result = run(demo()['narrative'], mode='live', task=task, providers=actor,
                         model_contract=model, parameter_snapshot=parameters,
                         admitted_model={'model': deepcopy(parameters['model']), 'review': {
                             'status': 'reviewed', 'reviewer': 'Invented offline fixture',
                             'scope': 'Software check only',
                             'parameter_sources': ['parameter-snapshot:' + parameters['sha256']]}})

        for stage in ['synthesize', 'decode', 'final_review', 'decode_revision', 'final_review_recheck']:
            with self.subTest(stage=stage):
                request = actor.requests[stage]
                self.assertIn(TARGET_FIDELITY_INSTRUCTION, request['instructions'])
                self.assertIn('not as the model target or the meaning of its probability', request['instructions'])
                self.assertIn('measurements or detection limits', request['instructions'])
                context = request['context'].get('evidence_context', request['context'])
                self.assertEqual(context['model_target']['coding'], target['coding'])
                self.assertEqual(context['model_target']['label'], target['label'])
                self.assertEqual(request['context']['task']['question'], model['question'])
        self.assertIn('Flag target-time narrowing', actor.requests['final_review']['instructions'])
        self.assertEqual(result['final_review']['revision_count'], 1)
        self.assertEqual(result['final_review']['status'], 'accepted')
        self.assertIn('before final separation', result['final_explanation']['diagnosis']['summary'])
        self.assertIn('detectability are unknown', result['final_explanation']['diagnosis']['summary'])
        self.assertEqual(parameters, original)
        self.assertEqual(result['bayesian'], next(event['output'] for event in result['events'] if event['stage'] == 'bayesian'))
        self.assertEqual(result['bayesian']['evidence'], {})
        self.assertEqual(result['bayesian']['prior'], result['bayesian']['posterior'])


if __name__ == '__main__':
    unittest.main()
