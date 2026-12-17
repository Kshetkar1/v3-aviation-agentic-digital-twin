"""Invented settled packets only; no provider calls or actual case data."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import test_model_screen_evaluation as single
from v3.costs import official_catalog
from v3.execution_budget import ExecutionBudget
from v3.model_contracts import digest
from v3.model_cost_benchmark import _seal, _verify, _jev_body
from v3.mixed_model_evaluation import build_packets, export_packets, validate_review
from v3.stage_model_policy import (SUPPORTED_BASELINE, stage_model_profile,
                                   validate_stage_model_profile, prepare_stage_request)


class MixedEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = single.ModelScreenEvaluationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.config = {'models': deepcopy(SUPPORTED_BASELINE)}
        self.base = deepcopy(self.fixture.manifest)
        self.base['original_configuration'] = deepcopy(self.config)
        self.budget = ExecutionBudget(self.root / 'execution_budget.json')
        self.budget.configure(20, 100, 1000)
        self.base['budget_path'] = str(self.budget.path)
        self.profile = stage_model_profile(self.config, 'mixed_candidate_v1')
        self.directory = self.root / 'mixed'
        self.directory.mkdir()
        self.path = self.directory / 'mixed-manifest.json'
        self.value = _seal({'profile': self.profile, 'max_calls_per_arm': 40})
        self.path.write_text(json.dumps(self.value))
        self.validation = patch('v3.mixed_model_evaluation.validate_mixed', side_effect=self.validate)
        self.validation.start(); self.addCleanup(self.validation.stop)
        self.original_evaluation = self.fixture.original_eval

    def validate(self, path, runtime):
        # The real runner's manifest/admission checks have their own tests.
        # Here retain real dependency hashes to exercise post-reference races.
        self.assertEqual(path, self.path)
        self.assertEqual(runtime, self.root)
        value = json.loads(self.path.read_text()); _verify(value)
        validate_stage_model_profile(value['profile'])
        for dep in self.base['dependencies'].values():
            raw = Path(dep['path']).read_bytes()
            if hashlib.sha256(raw).hexdigest() != dep['sha256']:
                raise ValueError('Source dependency changed.')
        return value, {}, deepcopy(self.base)

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_seal(value)))

    def alter(self, path, mutate):
        value = json.loads(path.read_text()); value.pop('sha256')
        mutate(value); path.write_text(json.dumps(_seal(value)))

    def packet(self, actor, stage, task, data):
        request = (_jev_body(self.config, task) if actor == 'jev' else
                   prepare_stage_request(self.profile, self.config, actor, stage, task)['request'])
        response = {'model': request['model'], 'scripted': False,
                    'usage': {'input_tokens': 1, 'output_tokens': 1}}
        if actor == 'jev':
            response['answers'] = {c['id']: {'type': 'noul', 'noul': .5} for c in task['candidates']}
            data = {'rankings': [{**c, 'score': .5} for c in task['candidates']]}
        else:
            response['text'] = json.dumps(data)
        provider = self.config['models'][actor]['provider']
        if provider == 'openai': response['usage']['input_tokens_details'] = {'cached_tokens': 0}
        reservation = self.budget.reserve(request, pricing=official_catalog())
        settled = self.budget.settle(reservation, request, response, pricing=official_catalog(),
            source={'kind': 'live_provider_response', 'provider': provider,
                    'response_id': 'invented-response-' + str(reservation['reservation_index'])})
        self.assertEqual(settled['status'], 'settled')
        response['budget_receipt'] = {'reservation': reservation, 'reconciliation': settled}
        return {'request': request, 'response': response, 'data': deepcopy(data)}

    def complete(self, arm=None):
        for selected in ([arm] if arm else ['without_history', 'with_history']):
            directory = self.directory / 'runs' / selected
            attempt = _seal({'kind': 'mixed_stage_attempt', 'manifest_sha256': self.value['sha256'],
                             'condition': selected, 'production_admission': False})
            self.write(directory / 'attempt.json', {k: v for k, v in attempt.items() if k != 'sha256'})
            number = 0
            def record(actor, stage, task, data):
                nonlocal number
                number += 1
                packet = self.packet(actor, stage, task, data)
                self.write(directory / 'calls' / f'{number:04d}.json', {
                    'actor': actor, 'stage': stage, 'profile_sha256': self.profile['sha256'],
                    'status': 'returned_unverified', 'packet': packet,
                    'expected_request_sha256': digest(packet['request'])})
                return packet
            generic = {'instructions': 'Use the invented observations.', 'context': {}, 'output_schema': {}}
            record('fable', 'coordinate', generic, {})
            record('astra', 'synthesize', generic, {})
            record('jev', 'score', {'candidates': [{'id': 'h1', 'statement': 'Invented possibility.'}]}, {})
            class Recorded:
                def complete(inner, actor, stage, task):
                    raw = inner.delegate.complete(actor, stage, task)
                    return record(actor, stage, task, raw['data'])
            def factory(delegate):
                obj = Recorded(); obj.delegate = delegate; return obj
            raw = self.fixture.execute(self.base['inputs'], selected, self.config, factory)
            result = _seal({'attempt_sha256': attempt['sha256'], 'raw_result': raw})
            self.write(directory / 'result.json', {k: v for k, v in result.items() if k != 'sha256'})
            self.write(directory / 'acceptance.json', {'attempt_sha256': attempt['sha256'],
                'result_sha256': result['sha256'], 'status': 'transport_checks_passed',
                'calls': number, 'quality_status': 'not_reviewed', 'production_admission': False})

    def build(self):
        return build_packets(self.path, self.root)

    def reaccept(self, arm='with_history'):
        directory = self.directory / 'runs' / arm
        result = json.loads((directory / 'result.json').read_text())
        self.alter(directory / 'acceptance.json', lambda d: d.update(result_sha256=result['sha256']))

    def test_completed_mixed_requests_are_blinded_without_mutating_budget_or_grades(self):
        self.complete(); budget = self.budget.path.read_bytes()
        bundle = self.build()
        self.assertEqual(len(bundle['packets']), 2)
        for packet in bundle['packets'].values():
            text = json.dumps(packet)
            for forbidden in ('gpt-6.2', 'claude-fable', 'mixed_candidate_v1', 'without_history', 'with_history', 'cost'):
                self.assertNotIn(forbidden, text)
            self.assertEqual(validate_review(packet, self.fixture.response(packet)), self.fixture.response(packet))
        self.assertEqual(budget, self.budget.path.read_bytes())
        self.assertEqual(self.original_evaluation, self.fixture.store.evaluation(self.fixture.pair['pair_id']))

    def test_both_accepted_before_reference_access(self):
        self.complete('without_history')
        with patch('v3.paired_evaluation.PairedEvaluationStore.evaluation', side_effect=AssertionError('Opened reference')):
            with self.assertRaises(ValueError): self.build()

    def test_failed_arm_stops_before_reference_access(self):
        self.complete(); (self.directory / 'runs/with_history/failure.json').write_text('{}')
        with patch('v3.paired_evaluation.PairedEvaluationStore.evaluation', side_effect=AssertionError('Opened reference')):
            with self.assertRaisesRegex(ValueError, 'failed mixed'): self.build()

    def test_resealed_effort_change_is_rejected_before_reference(self):
        self.complete()
        def change(d):
            d['packet']['request']['reasoning']['effort'] = 'low'
            d['expected_request_sha256'] = digest(d['packet']['request'])
        self.alter(self.directory / 'runs/with_history/calls/0002.json', change)
        with patch('v3.paired_evaluation.PairedEvaluationStore.evaluation', side_effect=AssertionError('Opened reference')):
            with self.assertRaisesRegex(ValueError, 'stage profile'): self.build()

    def test_wrong_served_model_and_profile_are_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/calls/0002.json',
                   lambda d: d['packet']['response'].update(model='gpt-6.2-sol'))
        with self.assertRaisesRegex(ValueError, 'stage profile'): self.build()

    def test_missing_settlement_is_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/calls/0002.json',
                   lambda d: d['packet']['response'].pop('budget_receipt'))
        with self.assertRaisesRegex(ValueError, 'settled budget receipt'): self.build()

    def test_changed_usage_is_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/calls/0002.json',
                   lambda d: d['packet']['response']['usage'].update(output_tokens=99))
        with self.assertRaisesRegex(ValueError, 'usage or frozen price'): self.build()

    def test_wrong_profile_hash_is_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/calls/0002.json',
                   lambda d: d.update(profile_sha256='0' * 64))
        with self.assertRaisesRegex(ValueError, 'another stage profile'): self.build()

    def test_unaccepted_result_tampering_is_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/result.json', lambda d: d.update(extra='changed'))
        with self.assertRaisesRegex(ValueError, 'acceptance'): self.build()

    def test_invented_decoder_quote_even_when_reaccepted_is_rejected(self):
        self.complete()
        def change_call(d):
            d['packet']['data']['diagnosis']['observations'] = ['Absent invented quote.']
            d['packet']['response']['text'] = json.dumps(d['packet']['data'])
        self.alter(self.directory / 'runs/with_history/calls/0004.json', change_call)
        def change(d):
            d['raw_result']['final_explanation']['diagnosis']['observations'] = ['Absent invented quote.']
            d['raw_result']['final_review']['accepted_draft'] = deepcopy(d['raw_result']['final_explanation'])
        self.alter(self.directory / 'runs/with_history/result.json', change); self.reaccept()
        with self.assertRaisesRegex(ValueError, 'source-bound writer'): self.build()

    def test_wrong_history_even_when_reaccepted_is_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/result.json',
                   lambda d: d['raw_result'].update(historical_learning={}))
        self.reaccept()
        with self.assertRaisesRegex(ValueError, 'history differs'): self.build()

    def test_visible_answer_tampering_is_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/result.json',
                   lambda d: d['raw_result']['after'].update(text='Changed display.'))
        self.reaccept()
        with self.assertRaisesRegex(ValueError, 'Visible mixed answer'): self.build()

    def test_changed_parsed_output_without_returned_text_is_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/calls/0002.json',
                   lambda d: d['packet']['data'].update(extra='not in the response'))
        with self.assertRaisesRegex(ValueError, 'saved provider text'): self.build()

    def test_changed_jev_data_is_rejected(self):
        self.complete()
        self.alter(self.directory / 'runs/with_history/calls/0003.json',
                   lambda d: d['packet']['data']['rankings'][0].update(score=.9))
        with self.assertRaisesRegex(ValueError, 'returned answers'): self.build()

    def test_missing_call_is_rejected(self):
        self.complete()
        (self.directory / 'runs/with_history/calls/0002.json').unlink()
        with self.assertRaisesRegex(ValueError, 'incomplete or duplicated'): self.build()

    def test_unlocked_original_is_rejected(self):
        self.complete()
        Path(self.base['dependencies']['control_lock']['path']).unlink()
        with self.assertRaises((ValueError, OSError)): self.build()

    def test_source_change_during_reference_read_is_rejected(self):
        self.complete(); original = self.fixture.store.evaluation
        def changed(store, pair_id):
            result = original(pair_id)
            Path(self.base['dependencies']['screening']['path']).write_text('{}')
            return result
        with patch('v3.paired_evaluation.PairedEvaluationStore.evaluation', changed):
            with self.assertRaisesRegex(ValueError, 'dependency changed'): self.build()

    def test_export_private_mapping_and_no_overwrite(self):
        self.complete(); out = self.root / 'mixed-review'
        self.assertEqual(export_packets(self.path, self.root, out)['screens'], 2)
        self.assertTrue((out / 'private/mapping.json').exists())
        with self.assertRaisesRegex(ValueError, 'new private runtime'): export_packets(self.path, self.root, out)


if __name__ == '__main__': unittest.main()
