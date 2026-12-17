"""Offline benchmark preparation uses explicit invented saved call pairs."""
from copy import deepcopy
import builtins
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.prepare_learning_cost_benchmark import (BenchmarkPreparationError, prepare_benchmark,
                                                      REPRESENTATION_VERSION, MAX_PROVIDER_WIRE_BYTES)
from v3.learning_prompt_packing import unpack
from v3.model_contracts import digest


class LearningCostBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.output = self.root/'runtime'/'benchmark'/'v1.json'
        self.cases, self.original = [], {}
        for index, label in enumerate(('short', 'long', 'context-heavy')):
            notes = [{'text': 'Existing lesson '+str(n), 'report_id': 'older-'+str(n),
                      'quote': 'Original source qualification '+('x' * (20+index*10))}
                     for n in range(index+1)]
            report = {'report_id': 'report-'+str(index), 'narratives': {'narr_accp': 'Current observation '+str(index)}}
            task = {'instructions': 'Read the entire report; keep qualifiers and return exact quotations.',
                    'context': {'role': {'id': 'general'}, 'complete_historical_reports': [report],
                                'prior_specialist_knowledge': {'notes': notes},
                                'prior_note_ids': {digest(note): deepcopy(note) for note in notes}},
                    'output_schema': {'notes': [], 'limitations': [], 'revisions': []}}
            request = {'actor': 'astra', 'stage': 'historical_learning', 'task': task,
                       'model_identity': {'actor': 'astra', 'provider': 'openai', 'model_id': 'test-model'},
                       'cache_key': 'invented-'+str(index)}
            response = {'data': {'notes': [{'text':'New lesson', 'report_id':report['report_id'],
                                            'quote':report['narratives']['narr_accp']}], 'limitations':['Fixture only']},
                        'response': {'model':'test-model-actual', 'usage': {'input_tokens':20+index, 'output_tokens':5}},
                        'request': {'model':'test-model', 'input':json.dumps(task, sort_keys=True),
                                    'store':False, 'max_output_tokens':6000}}
            req, resp = self.root/(label+'-request.json'), self.root/(label+'-response.json')
            req.write_text(json.dumps(request, ensure_ascii=False));resp.write_text(json.dumps(response))
            self.original[str(req)] = req.read_bytes();self.original[str(resp)] = resp.read_bytes()
            self.cases.append({'label': label, 'request_path': str(req), 'response_path': str(resp)})

    def test_prepares_lossless_private_manifest_and_preserves_baseline_files(self):
        original_import = builtins.__import__
        def guarded(name, *args, **kwargs):
            if name.startswith(('v3.providers', 'keyring', 'keychain')):
                self.fail('No provider or credential module should be imported')
            return original_import(name, *args, **kwargs)
        with patch('builtins.__import__', side_effect=guarded):
            result = prepare_benchmark(self.cases, self.output)
        self.assertEqual(result['provider_calls'], 0)
        self.assertFalse(result['approved_for_production'])
        self.assertFalse(result['active_plan_changed'])
        self.assertFalse(result['dataset_changed'])
        self.assertEqual(result['sha256'], digest({k:v for k,v in result.items() if k != 'sha256'}))
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        for row in result['cases']:
            self.assertEqual(unpack(row['packing']), row['original_task'])
            self.assertEqual(row['candidate_task']['instructions'], row['original_task']['instructions'])
            self.assertEqual(row['candidate_task']['context']['complete_historical_reports'],
                             row['original_task']['context']['complete_historical_reports'])
            self.assertIsNone(row['candidate_response']);self.assertIsNone(row['candidate_usage'])
            self.assertEqual(row['baseline_served_model'], 'test-model-actual')
            self.assertIn('unverified', row['baseline_quality_status'])
            wire = row['provider_wire']
            self.assertLessEqual(wire['candidate_body_bytes'], MAX_PROVIDER_WIRE_BYTES)
            self.assertEqual(wire['baseline_body_bytes'],
                             len(json.dumps(row['baseline_saved_response']['request'], allow_nan=False).encode()))
            proposed = json.loads(wire['candidate_proposed_body']['input'])
            self.assertEqual(proposed['task'], row['candidate_task'])
            self.assertEqual(proposed['candidate_representation_instruction']['version'], REPRESENTATION_VERSION)
            self.assertNotIn('candidate_representation_instruction', row['candidate_task'])
        for path, content in self.original.items():
            self.assertEqual(Path(path).read_bytes(), content)
        self.assertEqual({item['id'] for item in result['quality_checklist']['axes']},
                         {'source_exactness','qualifier_retention','useful_retention','conflicts','revisions'})
        self.assertIn('map KEY exactly', result['candidate_representation_instruction']['text'])
        self.assertIn('zero-based', result['candidate_representation_instruction']['text'])
        self.assertTrue(any('revision.previous_note_id' in assertion
                            for assertion in result['quality_checklist']['strict_success_assertions']))

    def test_provider_wire_must_match_task_model_and_fit_capacity(self):
        path = Path(self.cases[0]['response_path']); original = json.loads(path.read_text())
        for field, value, message in [('model','other-model','requested model'),
                                      ('input','{}','differs from the controller'),
                                      ('padding','x'*MAX_PROVIDER_WIRE_BYTES,'wire capacity')]:
            edited = deepcopy(original); edited['request'][field] = value
            path.write_text(json.dumps(edited))
            with self.assertRaisesRegex(BenchmarkPreparationError, message):
                prepare_benchmark(self.cases, self.output)
            self.assertFalse(self.output.exists())
        path.write_text(json.dumps(original))

    def test_anthropic_wire_preserves_other_parameters(self):
        for case in self.cases:
            path = Path(case['request_path']); request = json.loads(path.read_text())
            request['model_identity']['provider'] = 'anthropic'; path.write_text(json.dumps(request))
            path = Path(case['response_path']); response = json.loads(path.read_text())
            response['request'] = {'model':'test-model', 'messages':[{'role':'user','content':json.dumps(request['task'])}],
                                   'max_tokens':6000, 'output_config':{'effort':'low'}}
            path.write_text(json.dumps(response))
        result = prepare_benchmark(self.cases, self.output)
        for row in result['cases']:
            body = row['provider_wire']['candidate_proposed_body']
            self.assertEqual(body['output_config'], {'effort':'low'})
            self.assertEqual(json.loads(body['messages'][0]['content'])['task'], row['candidate_task'])

    def test_existing_manifest_cannot_be_replaced(self):
        prepare_benchmark(self.cases, self.output); original = self.output.read_bytes()
        with self.assertRaisesRegex(BenchmarkPreparationError, 'overwrite'):
            prepare_benchmark(self.cases, self.output)
        self.assertEqual(self.output.read_bytes(), original)

    def test_rejects_wrong_labels_duplicate_tasks_and_mismatched_baseline(self):
        altered = deepcopy(self.cases); altered[2]['label'] = 'short'
        with self.assertRaises(BenchmarkPreparationError): prepare_benchmark(altered, self.output)
        altered = deepcopy(self.cases); altered[1]['response_path'] = altered[0]['response_path']
        with self.assertRaisesRegex(BenchmarkPreparationError, 'matching saved request'):
            prepare_benchmark(altered, self.output)
        request = json.loads(Path(self.cases[1]['request_path']).read_text())
        request['task'] = json.loads(Path(self.cases[0]['request_path']).read_text())['task']
        Path(self.cases[1]['request_path']).write_text(json.dumps(request))
        with self.assertRaisesRegex(BenchmarkPreparationError, 'distinct logical'):
            prepare_benchmark(self.cases, self.output)
        self.assertFalse(self.output.exists())

    def test_model_identity_and_failed_responses_are_not_silently_mixed(self):
        path = Path(self.cases[1]['request_path']); original = path.read_text()
        request = json.loads(original); request['model_identity']['provider'] = 'another'
        path.write_text(json.dumps(request))
        with self.assertRaisesRegex(BenchmarkPreparationError, 'same saved model identity'):
            prepare_benchmark(self.cases, self.output)
        path.write_text(original)
        Path(self.cases[1]['response_path']).write_text(json.dumps({'error':'No response saved'}))
        with self.assertRaisesRegex(BenchmarkPreparationError, 'baseline needs'):
            prepare_benchmark(self.cases, self.output)
        self.assertFalse(self.output.exists())

    def test_strict_json_and_safe_destination(self):
        path = Path(self.cases[0]['request_path']); original = path.read_bytes()
        for content in ('{"task":{},"task":{}}', '{"unexpected": NaN}'):
            path.write_text(content)
            with self.assertRaisesRegex(BenchmarkPreparationError, 'finite, unambiguous'):
                prepare_benchmark(self.cases, self.output)
        path.write_bytes(original)
        with self.assertRaisesRegex(BenchmarkPreparationError, 'runtime'):
            prepare_benchmark(self.cases, self.root/'public.json')
        link = self.root/'linked-request.json';link.symlink_to(path)
        cases = deepcopy(self.cases);cases[0]['request_path'] = str(link)
        with self.assertRaisesRegex(BenchmarkPreparationError, 'symbolic links'):
            prepare_benchmark(cases, self.output)

    def test_cli_prepares_only_and_prints_no_source_text(self):
        command = [sys.executable, str(Path(__file__).resolve().parents[1]/'scripts/prepare_learning_cost_benchmark.py')]
        for item in self.cases:
            command += ['--case', item['label'], item['request_path'], item['response_path']]
        command += ['--output', str(self.output)]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        status = json.loads(completed.stdout)
        self.assertEqual(status['provider_calls'], 0)
        self.assertEqual(status['cases'], 3)
        self.assertNotIn('Current observation', completed.stdout)
        self.assertNotIn('Existing lesson', completed.stdout)


if __name__ == '__main__':
    unittest.main()
