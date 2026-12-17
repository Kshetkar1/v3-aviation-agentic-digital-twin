"""Invented locked controls and candidate packets; no providers or real cases."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import test_model_cost_benchmark as fixture
from v3.evaluation_protocol import (POSSIBLE_CAUSES_VERSION, builtin_protocol,
                                    evaluation_context)
from v3.model_contracts import digest
from v3.model_cost_benchmark import _seal, ModelCostBenchmarkRunner
from v3.model_screen_evaluation import build_packets, export_packets, validate_review
from v3.providers import completion_request_body


class ModelScreenEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.base = fixture.ModelCostBenchmarkTests()
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.root, self.manifest, self.path = self.base.root, self.base.manifest, self.base.path
        self.store = self.base.store
        self.manifest['inputs']['task'] = {k: v for k, v in self.manifest['inputs']['task'].items()
                                          if k not in {'schema_version', 'sha256'}}
        self.reference_text = 'An obstruction caused the reported interruption.'
        old = self.base.pair
        contract = deepcopy(old['contract'])
        contract.update(task_sha256=digest(self.manifest['inputs']['task']),
                        semantic_evaluator={'provider': 'fixture', 'model_id': 'invented-judge',
                                          'prompt_version': POSSIBLE_CAUSES_VERSION},
                        evaluation_protocol=builtin_protocol(POSSIBLE_CAUSES_VERSION),
                        evaluation_context=evaluation_context(self.manifest['inputs']['task'],
                                                               self.manifest['inputs']['narrative']))
        self.pair = self.store.create(contract)
        for arm in ('without_history', 'with_history'):
            pred = deepcopy(self.store.get(old['pair_id'])['predictions'][arm]['prediction'])
            pred['provenance']['contract_sha256'] = self.pair['contract_sha256']
            pred['raw_output']['task'] = deepcopy(self.manifest['inputs']['task'])
            self.store.save_prediction(self.pair['pair_id'], arm, pred)
        self.store.lock(self.pair['pair_id'])
        reference = {'task_type': 'diagnosis', 'reviewed': True, 'scorable': True,
            'accepted_targets': [], 'contradicted_targets': [], 'answer_space_complete': False,
            'binary_labels': {}, 'categorical_target': None, 'horizon': None,
            'source_receipt': {'source_id': 'invented-private'}, 'text': self.reference_text}
        self.store.evaluate(self.pair['pair_id'], lambda _: reference, self.response)
        self.original_eval = self.store.evaluation(self.pair['pair_id'])
        names = {'control_pair': 'pair.json', 'control_lock': 'lock.json',
                 'control_without_history': 'without_history.json',
                 'control_with_history': 'with_history.json'}
        for name, filename in names.items():
            self.bind(name, self.store.root / self.pair['pair_id'] / filename)
        protocol_path = self.root / 'evaluation_protocol.json'
        protocol_path.write_text(json.dumps(contract['evaluation_protocol']))
        self.bind('evaluation_protocol', protocol_path)
        self.base.save()
        self.candidate = self.root / 'screen-candidate'
        self.runner = ModelCostBenchmarkRunner(self.candidate, budget_path=self.base.budget.path)

    def bind(self, name, path):
        self.manifest['dependencies'][name] = {'path': str(path), 'bytes': path.stat().st_size,
                                             'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

    def response(self, packet):
        return {'reference_assessment': {'status': 'scorable', 'reason': 'Invented source assessment.',
            'evidence_quotes': [{'source': 'observation', 'quote': self.manifest['inputs']['narrative']},
                                {'source': 'reference', 'quote': self.reference_text}],
            'core_causes': [{'claim': 'An obstruction caused the interruption.',
                             'reference_quotes': [self.reference_text]}]},
            'scores': {key: {'status': 'reviewed', 'category': 'correct',
                            'reason': 'Invented supported causal account.',
                            'evidence_quotes': [{'source': 'prediction', 'quote': value['text']},
                                                {'source': 'reference', 'quote': self.reference_text}]}
                       for key, value in packet['predictions'].items()}}

    def execute(self, inputs, arm, config, factory):
        observation = inputs['narrative']
        final = {'status': 'unavailable', 'summary': 'An obstruction may explain the interruption. Bayesian inference is unavailable.',
            'diagnosis': {'summary': 'An obstruction may explain the interruption.',
                'observations': [observation],
                'explanations': [{'candidate_id': 'h1', 'reasoning': 'The observed interruption supports this possibility.',
                                  'evidence': [observation]}],
                'limitations': ['The physical cause remains uncertain.']},
            'prognosis': {'status': 'unavailable', 'summary': 'Prognosis is unavailable without a defined future event.',
                          'limitations': ['No future outcome is modeled.']}}
        bayesian = {'status': 'unavailable', 'model_id': None, 'posterior': {},
                    'reason': 'No reviewed numerical model applies.'}
        context = {'current_narrative': observation, 'task': inputs['task'],
                   'candidate_statements': [{'id': 'h1', 'statement': 'An obstruction is possible.',
                                              'evidence': [observation]}],
                   'bayesian_result': bayesian, 'outcomes_contract': {'prognosis': {'status': 'unavailable'}}}
        task = {'instructions': 'Invented writer instructions.', 'context': context, 'output_schema': {}}
        parent = self
        class Provider:
            configuration = deepcopy(config)
            budget = parent.base.budget
            def complete(self, actor, stage, payload):
                return {'request': completion_request_body(self.configuration, actor, payload),
                        'data': deepcopy(final), 'response': {'model': self.configuration['models'][actor]['model_id'],
                                                               'scripted': False, 'usage': {}}}
        provider = factory(Provider())
        provider.complete('astra', 'decode', task)
        raw = {'status': 'completed', 'condition': arm, 'narrative': observation,
               'task': inputs['task'], 'shared_refs': inputs['shared_references'],
               'historical_reports': [], 'bayesian': bayesian,
               'final_explanation': deepcopy(final),
               'final_review': {'status': 'accepted', 'accepted_draft': deepcopy(final)},
               'after': {'text': final['summary'] + '\n\nDiagnosis: ' + final['diagnosis']['summary'] +
                                  '\n\nBayesian inference is unavailable. ' + bayesian['reason']}}
        if arm == 'with_history':
            raw['historical_learning'] = inputs['historical_knowledge']
        return raw

    def complete(self, arm=None):
        for selected in ([arm] if arm else ['without_history', 'with_history']):
            self.runner.run_arm(self.path, selected, self.execute)
            result = json.loads((self.candidate / selected / 'result.json').read_text())
            p = self.candidate / selected / 'acceptance.json'
            acceptance = json.loads(p.read_text())
            self.assertEqual(acceptance['result_sha256'], result['sha256'])

    def reseal(self, path, mutate):
        data = json.loads(path.read_text()); data.pop('sha256'); mutate(data)
        path.write_text(json.dumps(_seal(data)))

    def reaccept(self, arm='with_history'):
        result = json.loads((self.candidate / arm / 'result.json').read_text())
        self.reseal(self.candidate / arm / 'acceptance.json',
                    lambda d: d.update(result_sha256=result['sha256']))

    def test_two_matched_packets_are_blinded_and_originals_unchanged(self):
        self.complete(); budget = self.base.budget.path.read_bytes()
        result = build_packets(self.path, self.candidate)
        self.assertEqual(len(result['packets']), 2)
        self.assertEqual({v['condition'] for v in result['private_mappings'].values()},
                         {'without_history', 'with_history'})
        self.assertFalse(result['production_admission']); self.assertFalse(result['new_history_effect_result'])
        for packet in result['packets'].values():
            text = json.dumps(packet)
            for forbidden in ['without_history', 'with_history', 'fictional-original',
                              'fictional-candidate', 'original_grades', 'cost', 'raw_output']:
                self.assertNotIn(forbidden, text)
            self.assertEqual(validate_review(packet, self.response(packet)), self.response(packet))
        self.assertEqual(self.original_eval, self.store.evaluation(self.pair['pair_id']))
        self.assertEqual(budget, self.base.budget.path.read_bytes())

    def test_both_candidates_required_before_reference_read(self):
        self.complete('without_history')
        with patch('v3.paired_evaluation.PairedEvaluationStore.evaluation', side_effect=AssertionError('Reference opened')):
            with self.assertRaises(ValueError): build_packets(self.path, self.candidate)

    def test_failed_or_missing_acceptance_is_not_gradable(self):
        self.complete()
        (self.candidate / 'with_history' / 'failure.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'failed candidate'):
            build_packets(self.path, self.candidate)

    def test_unlocked_or_changed_original_controls_are_rejected(self):
        self.complete()
        Path(self.manifest['dependencies']['control_lock']['path']).unlink()
        with self.assertRaises(ValueError): build_packets(self.path, self.candidate)

    def test_resealed_changed_visible_text_rejected_even_if_reaccepted(self):
        self.complete()
        self.reseal(self.candidate / 'with_history' / 'result.json',
                    lambda d: d['raw_result']['after'].update(text='A changed unsupported answer.'))
        self.reaccept()
        with self.assertRaisesRegex(ValueError, 'visible candidate answer'):
            build_packets(self.path, self.candidate)

    def test_changed_accepted_result_identity_rejected(self):
        self.complete()
        self.reseal(self.candidate / 'with_history' / 'result.json',
                    lambda d: d['raw_result'].update(extra='changed'))
        with self.assertRaisesRegex(ValueError, 'accepted result identity'):
            build_packets(self.path, self.candidate)

    def test_wrong_served_model_rejected(self):
        self.complete()
        self.reseal(self.candidate / 'with_history' / 'calls' / '0001.json',
                    lambda d: d['packet']['response'].update(model='different-model'))
        with self.assertRaisesRegex(ValueError, 'different model/request'):
            build_packets(self.path, self.candidate)

    def test_invented_quote_rejected_even_with_matching_resealed_answer(self):
        self.complete()
        def alter_call(d):
            d['packet']['data']['diagnosis']['observations'] = ['An invented absent quote.']
        self.reseal(self.candidate / 'with_history' / 'calls' / '0001.json', alter_call)
        def alter_result(d):
            final = d['raw_result']['final_explanation']
            final['diagnosis']['observations'] = ['An invented absent quote.']
            d['raw_result']['final_review']['accepted_draft'] = deepcopy(final)
        self.reseal(self.candidate / 'with_history' / 'result.json', alter_result); self.reaccept()
        with self.assertRaisesRegex(ValueError, 'source-bound writer'):
            build_packets(self.path, self.candidate)

    def test_missing_call_cannot_be_hidden_by_acceptance(self):
        self.complete()
        (self.candidate / 'with_history' / 'calls' / '0001.json').unlink()
        with self.assertRaisesRegex(ValueError, 'call records'):
            build_packets(self.path, self.candidate)

    def test_saved_decoder_normalization_matches_engine_rendering(self):
        self.complete()
        self.reseal(self.candidate / 'with_history' / 'calls' / '0001.json',
                    lambda d: d['packet']['data'].update(summary='An obstruction may explain the interruption.'))
        self.assertEqual(len(build_packets(self.path, self.candidate)['packets']), 2)

    def test_resealed_history_change_is_rejected(self):
        self.complete()
        self.reseal(self.candidate / 'with_history' / 'result.json',
                    lambda d: d['raw_result']['historical_learning'].update(knowledge_version='0' * 64))
        self.reaccept()
        with self.assertRaisesRegex(ValueError, 'Candidate history differs'):
            build_packets(self.path, self.candidate)

    def test_dependency_change_during_reference_read_is_rejected(self):
        self.complete()
        original = self.store.evaluation
        def changed(store, pair_id):
            result = original(pair_id)
            Path(self.manifest['dependencies']['screening']['path']).write_text('{"changed":true}')
            return result
        with patch('v3.paired_evaluation.PairedEvaluationStore.evaluation', changed):
            with self.assertRaisesRegex(ValueError, 'changed or is unavailable'):
                build_packets(self.path, self.candidate)

    def test_resealed_new_protocol_is_rejected(self):
        self.complete()
        p = Path(self.manifest['dependencies']['evaluation_protocol']['path'])
        value = json.loads(p.read_text()); value['category_rules']['correct'] = 'Always accept.'
        p.write_text(json.dumps(value)); self.bind('evaluation_protocol', p); self.base.save()
        # The candidate directory is also pinned to the original manifest bytes.
        with self.assertRaisesRegex(ValueError, 'different manifest'):
            build_packets(self.path, self.candidate)

    def test_export_separates_private_mapping_and_refuses_overwrite(self):
        self.complete(); output = self.root / 'review-export'
        result = export_packets(self.path, self.candidate, output)
        self.assertEqual(result['screens'], 2)
        self.assertEqual(len(list((output / 'public').glob('*.json'))), 2)
        self.assertTrue((output / 'private' / 'mapping.json').is_file())
        with self.assertRaisesRegex(ValueError, 'new output directory'):
            export_packets(self.path, self.candidate, output)

    def test_review_tampering_does_not_apply_new_grades(self):
        self.complete(); packet = next(iter(build_packets(self.path, self.candidate)['packets'].values()))
        response = self.response(packet); response['scores']['answer_1']['evidence_quotes'][0]['quote'] = 'Absent quotation.'
        with self.assertRaises(ValueError): validate_review(packet, response)
        packet['predictions']['answer_1']['text'] = 'Changed after preparation.'
        with self.assertRaisesRegex(ValueError, 'packet was altered'):
            validate_review(packet, self.response(packet))
        self.assertEqual(self.original_eval, self.store.evaluation(self.pair['pair_id']))


if __name__ == '__main__':
    unittest.main()
