"""Invented fixtures verify versioned instructions and plumbing, not grader accuracy."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from tests import test_evaluation_protocol as fixtures
from tests import test_study_service as service_fixtures
from tests.test_study_runner import plan
from v3.evaluation_protocol import (VERSION, POSSIBLE_CAUSES_VERSION, builtin_protocol,
    bind_protocol, validate_protocol, evaluation_context, EvaluationProtocolError)
from v3.execution_settings import ExecutionSettingsStore
from v3.model_contracts import digest
from v3.paired_evaluation import ARMS, PairedEvaluationError
from v3.runtime_capabilities import semantic_matcher
from v3.study_reports import _pair, _counts, StudyReportError
from v3.study_runner import StudyRunner


class EvaluationClarificationDefinitionTests(unittest.TestCase):
    def test_old_snapshot_hash_categories_and_defaults_are_unchanged(self):
        old, new = builtin_protocol(), builtin_protocol(POSSIBLE_CAUSES_VERSION)
        self.assertEqual(VERSION, 'paired_semantic_review_v3_rubric_bound')
        self.assertEqual(old['sha256'], 'f7f56549962231e48e353ae9fa40b4ff49726d3eff3ff7dd9ec8fa1120ae77d6')
        self.assertEqual(validate_protocol(old), old)
        self.assertNotEqual(old['sha256'], new['sha256'])
        for field in ('categories', 'category_rules', 'aggregation', 'reference_suitability', 'limitations'):
            self.assertEqual(old[field], new[field])
        self.assertEqual(old['comparison_rules'], new['comparison_rules'][:len(old['comparison_rules'])])
        new['comparison_rules'].clear()
        self.assertTrue(builtin_protocol(POSSIBLE_CAUSES_VERSION)['comparison_rules'])

    def test_approved_clarifications_cover_uncertainty_priority_and_missing_links(self):
        rules = ' '.join(builtin_protocol(POSSIBLE_CAUSES_VERSION)['comparison_rules'])
        for instruction in ('without claiming a unique or certain cause',
                            'neither earn nor lose credit by themselves',
                            'An unranked list remains partly_correct',
                            'Missing essential causal links or material contradictions are not excused by hedging',
                            'retain pending_review'):
            self.assertIn(instruction, rules)
        self.assertNotIn('examples', builtin_protocol(POSSIBLE_CAUSES_VERSION))

    def test_explicit_binding_rejects_version_swaps_and_resealed_changes(self):
        setting = {'semantic_evaluator': {'provider':'fixture', 'model_id':'invented-judge',
                                          'prompt_version':POSSIBLE_CAUSES_VERSION}}
        bound = bind_protocol(setting)
        self.assertEqual(bound['evaluation_protocol'], builtin_protocol(POSSIBLE_CAUSES_VERSION))
        self.assertNotIn('evaluation_protocol', setting)
        with self.assertRaises(EvaluationProtocolError):
            bind_protocol({**setting, 'evaluation_protocol':builtin_protocol()})
        with self.assertRaises(EvaluationProtocolError):
            validate_protocol(builtin_protocol(POSSIBLE_CAUSES_VERSION), version=VERSION)
        changed = builtin_protocol(POSSIBLE_CAUSES_VERSION)
        changed['comparison_rules'].append('All answers count as correct.')
        changed['sha256'] = digest({k:v for k,v in changed.items() if k != 'sha256'})
        with self.assertRaises(EvaluationProtocolError): validate_protocol(changed)
        for invalid in ([], {}, True, None):
            with self.subTest(invalid=invalid), self.assertRaises(EvaluationProtocolError):
                builtin_protocol(invalid)
            with self.subTest(validate=invalid), self.assertRaises(EvaluationProtocolError):
                validate_protocol({'prompt_version':invalid})
            with self.subTest(bind=invalid), self.assertRaises(EvaluationProtocolError):
                bind_protocol({'semantic_evaluator':{'prompt_version':invalid}})

    def test_settings_runner_and_service_freeze_new_version_without_changing_old(self):
        settings={'mode':'offline','task_scope':'full_study','shared_references':[],
                  'source_policy_sha256':'a'*64,'shared_model_sha256':'b'*64,
                  'semantic_evaluator':{'provider':'fixture','model_id':'invented',
                                        'prompt_version':POSSIBLE_CAUSES_VERSION}}
        with tempfile.TemporaryDirectory() as folder:
            resolved = ExecutionSettingsStore(Path(folder),None,Mock())._resolve(settings)
            self.assertEqual(resolved['evaluation_protocol'], builtin_protocol(POSSIBLE_CAUSES_VERSION))
            runner=StudyRunner(Path(folder)/'runner')
            value=plan();value['shared_settings'].update(semantic_evaluator=settings['semantic_evaluator'])
            value['shared_settings']=bind_protocol(value['shared_settings'])
            value['frozen']['shared_settings_sha256']=digest(value['shared_settings'])
            prepared=runner.prepare(value)
            state=runner.status(prepared['sha256'])
            state['frozen_history']={'knowledge_sha256':'a'*64,'table_sha256':None}
            contract=runner._pair_contract(prepared['plan'],state,prepared['plan']['tasks'][0])
            self.assertEqual(contract['evaluation_protocol'], builtin_protocol(POSSIBLE_CAUSES_VERSION))
        fixture=service_fixtures.StudyServiceTests();fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        prepared=fixture.service.prepare('study','learn-id',settings)
        self.assertEqual(prepared['plan']['plan']['shared_settings']['evaluation_protocol'],
                         builtin_protocol(POSSIBLE_CAUSES_VERSION))
        self.assertEqual(fixture.learning.calls,0)
        self.assertEqual(fixture.source.reference_reads,0)


class EvaluationClarificationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.RubricBoundEvaluationTests();self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.store=self.f.store
        self.old_id=self.f.pair['pair_id']
        self.f.evaluate()
        old_dir=self.store._directory(self.old_id)
        self.old_files={p:p.read_bytes() for p in old_dir.rglob('*.json')}
        self.contract=deepcopy(self.f.contract)
        self.contract['case_id']='invented-second-event'
        self.contract['semantic_evaluator']['prompt_version']=POSSIBLE_CAUSES_VERSION
        self.contract['evaluation_protocol']=builtin_protocol(POSSIBLE_CAUSES_VERSION)
        self.task=deepcopy(fixtures.TASK)
        self.task['question']='What possible causes explain the reported engine power loss?'
        self.contract['task_sha256']=digest(self.task)
        self.contract['evaluation_context']=evaluation_context(self.task,fixtures.OBSERVATION)
        self.pair=self.store.create(self.contract)
        self.f.fixture.pair=self.pair
        self.answers={ARMS[0]:'Fuel restriction may have caused the reported engine power loss; it is not established.',
                      ARMS[1]:'Fuel restriction caused the reported engine power loss.'}
        for arm in ARMS:
            self.store.save_prediction(self.pair['pair_id'],arm,
                self.f.fixture.prediction(arm,text=self.answers[arm],raw_output={'private':'PRIVATE_NOTE'}))

    def evaluate_new(self):
        captured=[]
        owner=self
        class Provider:
            configuration={'models':{'reviewer':{'provider':'fixture','model_id':'invented-judge'}}}
            def complete(self,actor,stage,task):
                captured.append(deepcopy(task))
                return {'data':owner.f.response(task['context'])}
        matcher=semantic_matcher({'semantic_evaluator':self.contract['semantic_evaluator']},Provider(),self.f.root/'runtime')
        self.store.lock(self.pair['pair_id'])
        result=self.store.evaluate(self.pair['pair_id'],lambda _:deepcopy(self.f.reference),matcher)
        return result,captured

    def test_real_matcher_qc_and_export_preserve_frozen_v4_and_old_records(self):
        result,captured=self.evaluate_new()
        self.assertEqual(len(captured),1)
        payload=captured[0]['context']
        self.assertEqual(payload['evaluation_protocol'],builtin_protocol(POSSIBLE_CAUSES_VERSION))
        self.assertEqual(payload['evaluation_context']['task'],self.task)
        self.assertEqual(set(payload['predictions']),{'answer_1','answer_2'})
        self.assertNotIn('PRIVATE_NOTE',json.dumps(payload))
        self.assertEqual(result,self.store.evaluation(self.pair['pair_id']))
        packet=self.store.export_qc_packet(self.pair['pair_id'])
        self.assertEqual(packet['evaluation_protocol'],builtin_protocol(POSSIBLE_CAUSES_VERSION))
        review=self.store.save_qc_review(self.pair['pair_id'],packet['packet_sha256'],
            {'kind':'model','identity':'Invented offline response fixture'},self.f.response(packet))
        original=self.store.evaluation(self.pair['pair_id'])
        self.store.adjudicate_qc(self.pair['pair_id'],packet['packet_sha256'],
            {'kind':'human','identity':'Invented adjudicator'},self.f.response(packet),[review['qc_sha256']],
            'Offline fixture tests persistence only, not semantic model accuracy.')
        current=self.store.reviewed_evaluation(self.pair['pair_id'])
        self.assertEqual(original,self.store.evaluation(self.pair['pair_id']))
        view=self.store.get(self.pair['pair_id']);view.update(
            lock_receipt=self.store._locked(self.pair['pair_id'])[1],evaluation=original,
            quality_control=current['quality_control'])
        exported=_pair(view,self.contract['study_id'])
        self.assertEqual(exported['contract']['evaluation_protocol'],builtin_protocol(POSSIBLE_CAUSES_VERSION))
        self.assertEqual(_counts([exported])['quality_control']['diagnosis_qc_applicable_pairs'],1)
        self.assertEqual(self.old_files,{p:p.read_bytes() for p in self.store._directory(self.old_id).rglob('*.json')})

    def test_identity_protocol_mismatch_rejected_before_provider(self):
        wrong=deepcopy(self.contract);wrong['evaluation_protocol']=builtin_protocol()
        with self.assertRaises(PairedEvaluationError):self.store.create(wrong)
        calls=[]
        class Provider:
            configuration={'models':{'reviewer':{'provider':'fixture','model_id':'invented-judge'}}}
            def complete(self,*args):calls.append(args);raise AssertionError('No call')
        matcher=semantic_matcher({'semantic_evaluator':self.contract['semantic_evaluator']},Provider(),self.f.root/'bad')
        payload={'predictions':{'answer_1':{'text':'invented'}},'task_type':'diagnosis','horizon':None,
                 'evaluation_context':self.contract['evaluation_context'],'evaluation_protocol':builtin_protocol()}
        with self.assertRaises(PairedEvaluationError):matcher(payload)
        self.assertEqual(calls,[])

    def test_mixed_new_and_old_scores_cannot_be_pooled(self):
        self.evaluate_new()
        with self.assertRaisesRegex(PairedEvaluationError,'separately'):
            self.store.summarize([self.old_id,self.pair['pair_id']])
        projected=[]
        for identity in (self.old_id,self.pair['pair_id']):
            view=self.store.get(identity);view.update(lock_receipt=self.store._locked(identity)[1],
                                                    evaluation=self.store.evaluation(identity))
            projected.append(_pair(view,self.contract['study_id']))
        with self.assertRaisesRegex(StudyReportError,'separately'):_counts(projected)
        for identity in (self.old_id,self.pair['pair_id']):
            self.assertEqual(self.store.summarize([identity])['paired_events'],1)

    def test_new_diagnosis_protocol_does_not_admit_forecast_context(self):
        wrong=deepcopy(self.contract);wrong['task_type']='prognosis';wrong['horizon']={'kind':'event','description':'Later'}
        with self.assertRaises(ValueError):self.store.create(wrong)


if __name__=='__main__':
    unittest.main()
