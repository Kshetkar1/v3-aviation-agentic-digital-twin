"""Invented, offline fixtures for opt-in, rubric-bound diagnosis judging."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from tests import test_paired_evaluation as fixtures
from tests.test_study_runner import plan
from v3.evaluation_protocol import (VERSION, builtin_protocol, bind_protocol,
    evaluation_context, validate_protocol, validate_context, EvaluationProtocolError)
from v3.model_contracts import digest
from v3.paired_evaluation import ARMS, PairedEvaluationError
from v3.runtime_capabilities import semantic_matcher
from v3.study_runner import StudyRunner


TASK = {'task_type':'diagnosis','question':'What caused the reported engine power loss?',
        'observation_cutoff':'Released retrospective observation only',
        'forecast_event':None,'forecast_horizon':None}
OBSERVATION = 'The engine lost power during climb.'
REFERENCE = 'A fuel restriction interrupted fuel supply and caused engine power loss.'
ANSWER = 'Fuel restriction caused the reported engine power loss.'


class ProtocolDefinitionTests(unittest.TestCase):
    def test_builtin_is_immutable_and_opt_in_only(self):
        a=builtin_protocol();a['category_rules']['correct']='changed'
        self.assertNotEqual(a,builtin_protocol())
        with self.assertRaises(EvaluationProtocolError):validate_protocol(a)
        a=builtin_protocol();a['schema_version']=True
        with self.assertRaises(EvaluationProtocolError):validate_protocol(a)
        old={'semantic_evaluator':{'prompt_version':'paired_semantic_review_v2_blinded'}}
        self.assertEqual(bind_protocol(old),old)
        with self.assertRaises(EvaluationProtocolError):bind_protocol({**old,'evaluation_protocol':builtin_protocol()})
        new={'semantic_evaluator':{'prompt_version':VERSION}}
        self.assertEqual(bind_protocol(new)['evaluation_protocol'],builtin_protocol())
        self.assertNotIn('evaluation_protocol',new)

    def test_context_binds_exact_question_cutoff_and_observations(self):
        context=evaluation_context(TASK,OBSERVATION)
        contract={'task_type':'diagnosis','horizon':None,'task_sha256':digest(TASK),
                  'observations_sha256':digest(OBSERVATION)}
        self.assertEqual(validate_context(context,contract),context)
        for field in ('question','observation_cutoff'):
            changed=deepcopy(TASK);changed[field]='Different scope'
            with self.assertRaises(EvaluationProtocolError):validate_context(evaluation_context(changed,OBSERVATION),contract)
        changed={**context,'reviewer_notes':'Not a model input'}
        with self.assertRaises(EvaluationProtocolError):validate_context(changed,contract)
        future={**TASK,'task_type':'prognosis','forecast_event':'Loss of control','forecast_horizon':'next flight'}
        with self.assertRaises(EvaluationProtocolError):evaluation_context(future,OBSERVATION)

    def test_execution_settings_resolver_freezes_opt_in_without_approval(self):
        from v3.execution_settings import ExecutionSettingsStore
        settings={'mode':'offline','task_scope':'full_study','shared_references':[],
                  'source_policy_sha256':'a'*64,'shared_model_sha256':'b'*64,
                  'semantic_evaluator':{'provider':'fixture','model_id':'invented','prompt_version':VERSION}}
        with tempfile.TemporaryDirectory() as folder:
            result=ExecutionSettingsStore(Path(folder),None,Mock())._resolve(settings)
        self.assertEqual(result['evaluation_protocol'],builtin_protocol())
        self.assertNotIn('semantic_reference_review',result)
        self.assertNotIn('evaluation_protocol',settings)

    def test_runner_freezes_protocol_before_predictions_and_rejects_missing_version(self):
        with tempfile.TemporaryDirectory() as folder:
            runner=StudyRunner(Path(folder));value=plan()
            identity={'provider':'fixture','model_id':'invented-judge','prompt_version':VERSION}
            value['shared_settings']['semantic_evaluator']=identity
            value['frozen']['shared_settings_sha256']=digest(value['shared_settings'])
            with self.assertRaises(EvaluationProtocolError):runner.prepare(value)
            value['shared_settings']=bind_protocol(value['shared_settings'])
            value['frozen']['shared_settings_sha256']=digest(value['shared_settings'])
            record=runner.prepare(value)
            state=runner.status(record['sha256']);state['frozen_history']={'knowledge_sha256':'a'*64,'table_sha256':None}
            contract=runner._pair_contract(record['plan'],state,record['plan']['tasks'][0])
            self.assertEqual(contract['evaluation_protocol'],builtin_protocol())
            self.assertEqual(contract['evaluation_context']['task'],value['tasks'][0]['task'])
            self.assertEqual(contract['evaluation_context']['observation_text'],value['tasks'][0]['narrative'])


class RubricBoundEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.PairedEvaluationTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.store,self.root=self.fixture.store,self.fixture.root
        self.contract={**self.fixture.contract,'observations_sha256':digest(OBSERVATION),'task_sha256':digest(TASK),
            'semantic_evaluator':{'provider':'fixture','model_id':'invented-judge','prompt_version':VERSION},
            'evaluation_protocol':builtin_protocol(),'evaluation_context':evaluation_context(TASK,OBSERVATION)}
        self.pair=self.fixture.pair=self.store.create(self.contract)
        self.reference={**self.fixture.reference,'text':REFERENCE,
                        'source_receipt':{'path':'PRIVATE_REFERENCE_PATH'}}
        for arm in ARMS:
            self.store.save_prediction(self.pair['pair_id'],arm,self.fixture.prediction(arm,text=ANSWER,
                raw_output={'condition':arm,'notes':'PRIVATE_NOTE'}))

    def response(self,payload,status='scorable'):
        return {'reference_assessment':{'status':status,'reason':'Exact invented task and reference comparison.',
            'evidence_quotes':[{'source':'reference','quote':REFERENCE},{'source':'observation','quote':OBSERVATION}],
            'core_causes':[{'claim':'Fuel restriction caused the power loss.','reference_quotes':[REFERENCE]}] if status=='scorable' else []},
            'scores':{key:{'status':'reviewed','category':'correct','reason':'The leading cause agrees.',
                 'evidence_quotes':[{'source':'prediction','quote':answer['text']},{'source':'reference','quote':REFERENCE}]}
                      for key,answer in payload['predictions'].items()}}

    def evaluate(self,callback=None):
        self.store.lock(self.pair['pair_id'])
        return self.store.evaluate(self.pair['pair_id'],lambda _:deepcopy(self.reference),callback or self.response)

    def test_payload_has_frozen_rubric_and_safe_context_after_lock_only(self):
        def judge(payload):
            self.assertTrue((self.root/self.pair['pair_id']/'lock.json').exists())
            self.assertEqual(payload['evaluation_protocol'],builtin_protocol())
            self.assertEqual(payload['evaluation_context'],evaluation_context(TASK,OBSERVATION))
            self.assertEqual(set(payload['predictions']),{'answer_1','answer_2'})
            self.assertTrue(all(set(p)=={'text','leading','candidates'} for p in payload['predictions'].values()))
            for forbidden in (*ARMS,'PRIVATE_NOTE','PRIVATE_REFERENCE_PATH','raw_output','provenance'):
                self.assertNotIn(forbidden,json.dumps(payload))
            return self.response(payload)
        before={arm:self.store.get(self.pair['pair_id'])['predictions'][arm] for arm in ARMS}
        result=self.evaluate(judge)
        self.assertEqual(result['semantic_review']['protocol_sha256'],builtin_protocol()['sha256'])
        self.assertEqual(result['semantic_review']['evaluation_context_sha256'],evaluation_context(TASK,OBSERVATION)['sha256'])
        self.assertEqual(result,self.store.evaluation(self.pair['pair_id']))
        self.assertEqual(result['scores']['without_history']['probability_metrics']['kind'],'binary')
        self.assertEqual({arm:self.store.get(self.pair['pair_id'])['predictions'][arm] for arm in ARMS},before)

    def test_no_reference_or_judge_before_lock(self):
        reference,judge=Mock(),Mock()
        with self.assertRaises(PairedEvaluationError):self.store.evaluate(self.pair['pair_id'],reference,judge)
        reference.assert_not_called();judge.assert_not_called()

    def test_common_unsuitable_or_pending_cannot_yield_either_arm_a_win(self):
        self.store.lock(self.pair['pair_id'])
        for status in ('unscorable','pending_review'):
            if (self.root/self.pair['pair_id']/'evaluation.json').exists():
                # A separate pair is used, never overwrite a saved evaluation.
                self.contract={**self.contract,'case_id':'case-'+status}
                self.pair=self.fixture.pair=self.store.create(self.contract)
                for arm in ARMS:self.store.save_prediction(self.pair['pair_id'],arm,self.fixture.prediction(arm,text=ANSWER))
                self.store.lock(self.pair['pair_id'])
            result=self.store.evaluate(self.pair['pair_id'],lambda _:deepcopy(self.reference),lambda p:self.response(p,status))
            for arm in ARMS:
                self.assertEqual(result['scores'][arm]['category'],status)
                self.assertEqual(result['scores'][arm]['execution_status'],'completed')
            self.assertEqual(result,self.store.evaluation(self.pair['pair_id']))
            self.assertEqual(self.store.summarize([self.pair['pair_id']])['categories']['without_history'][status],1)

    def test_missing_or_invented_common_evidence_fails_with_raw_response_retained(self):
        self.store.lock(self.pair['pair_id'])
        for mutation in ('missing','invented','no_core','no_observation','unknown_status'):
            def bad(payload):
                result=self.response(payload)
                if mutation=='missing':result.pop('reference_assessment')
                elif mutation=='invented':result['reference_assessment']['evidence_quotes'][0]['quote']='Invented unobserved cause'
                elif mutation=='no_core':result['reference_assessment']['core_causes']=[]
                elif mutation=='no_observation':result['reference_assessment']['evidence_quotes'].pop()
                else:result['reference_assessment']['status']='correct'
                return result
            with self.subTest(mutation=mutation),self.assertRaises(PairedEvaluationError):
                self.store.evaluate(self.pair['pair_id'],lambda _:deepcopy(self.reference),bad,retry_failed=True)
        self.assertEqual(len(list((self.root/self.pair['pair_id']/'semantic_reviews').glob('*-response.json'))),5)
        self.assertFalse(self.store.get(self.pair['pair_id'])['evaluated'])

    def test_protocol_and_task_are_required_before_prediction(self):
        for name in ('evaluation_protocol','evaluation_context'):
            bad=deepcopy(self.contract);bad.pop(name)
            with self.assertRaises(ValueError):self.store.create(bad)
        bad=deepcopy(self.contract);bad['evaluation_protocol']['category_rules']['correct']='Everything is correct'
        with self.assertRaises(ValueError):self.store.create(bad)
        bad=deepcopy(self.contract);bad['task_sha256']='0'*64
        with self.assertRaises(ValueError):self.store.create(bad)

    def test_saved_protocol_context_or_common_assessment_cannot_be_swapped(self):
        self.evaluate()
        directory=self.root/self.pair['pair_id']/'semantic_reviews'
        request=next(directory.glob('*-request.json'));original=request.read_bytes()
        changed=json.loads(original);changed['payload']['evaluation_context']['task']['question']='Different question'
        request.write_text(json.dumps(changed))
        with self.assertRaises(PairedEvaluationError):self.store.evaluation(self.pair['pair_id'])
        request.write_bytes(original)
        path=self.root/self.pair['pair_id']/'evaluation.json';original=path.read_bytes()
        changed=json.loads(original);changed['semantic_review']['reference_assessment']['status']='unscorable'
        changed['evaluation_sha256']=digest({k:v for k,v in changed.items() if k!='evaluation_sha256'})
        path.write_text(json.dumps(changed))
        with self.assertRaises(PairedEvaluationError):self.store.evaluation(self.pair['pair_id'])
        path.write_bytes(original)

    def test_per_arm_adjudication_cannot_create_win_from_common_unscorable_reference(self):
        self.evaluate(lambda p:self.response(p,'unscorable'))
        with self.assertRaisesRegex(PairedEvaluationError,'common reference'):
            self.store.adjudicate(self.pair['pair_id'],ARMS[0],'correct','A single-arm edit','Reviewer')
        saved=self.store.adjudicate(self.pair['pair_id'],ARMS[0],'pending_review','Needs shared target review','Reviewer')
        self.assertEqual(saved['category'],'pending_review')
        self.assertEqual(self.store.reviewed_evaluation(self.pair['pair_id'])['effective_scores'][ARMS[0]]['category'],'pending_review')

    def test_runtime_adapter_has_common_assessment_and_exact_opaque_response_schema(self):
        calls=[]
        class Provider:
            configuration={'models':{'reviewer':{'provider':'fixture','model_id':'invented-judge'}}}
            def complete(self,actor,stage,task):
                calls.append(task)
                return {'data':{'scores':{}}}
        def judge(payload):
            with tempfile.TemporaryDirectory() as folder:
                semantic_matcher({'semantic_evaluator':self.contract['semantic_evaluator']},Provider(),Path(folder))(payload)
            schema=calls[0]['output_schema']
            self.assertEqual(set(schema),{'scores','reference_assessment'})
            self.assertEqual(set(schema['scores']),set(payload['predictions']))
            self.assertEqual(calls[0]['context'],payload)
            return self.response(payload)
        self.evaluate(judge)
