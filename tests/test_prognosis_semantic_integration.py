"""Invented offline forecast pair; no real outcomes or provider calls."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from tests import test_paired_evaluation as fixture
from v3 import prognosis_evaluation_protocol as protocol
from v3.model_contracts import digest
from v3.paired_evaluation import ARMS, PairedEvaluationError
from v3.runtime_capabilities import semantic_matcher
from v3.execution_settings import ExecutionSettingsStore

TASK={'task_type':'prognosis','question':'Will the cart veer before stopping?',
      'observation_cutoff':'Before movement','forecast_event':'Cart veers',
      'forecast_horizon':'Before the cart stops'}
OBS='The cart is vibrating.'
OUT='The cart veered right.'
FOLLOW='The cart stopped afterward.'
REF='[outcome] '+OUT+'\n[follow_up] '+FOLLOW

class ForecastSemanticIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.PairedEvaluationTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.store,self.root=self.f.store,self.f.root
        self.identity={'provider':'fixture','model_id':'invented','prompt_version':protocol.VERSION}
        self.contract={**self.f.contract,'task_type':'prognosis','horizon':{'kind':'event','description':TASK['forecast_horizon']},
            'task_sha256':digest(TASK),'observations_sha256':digest(OBS),'semantic_evaluator':self.identity,
            'evaluation_protocol':protocol.builtin_protocol(),'evaluation_context':protocol.evaluation_context(TASK,OBS)}
        self.pair=self.f.pair=self.store.create(self.contract)
        self.ref={**self.f.reference,'task_type':'prognosis','horizon':{'kind':'event','description':TASK['forecast_horizon']},'text':REF,
                  'source_receipt':{'secret':'PRIVATE_SOURCE'}}
        for arm in ARMS:
            self.store.save_prediction(self.pair['pair_id'],arm,self.f.prediction(arm,leading=None,candidates=[],
                probabilities={'fault':.45},text='There is a 45% chance the cart veers.',raw_output={'private':'PRIVATE_NOTES'}))

    def response(self,payload,status='scorable',kind='probabilistic_only'):
        return {'reference_assessment':{'status':status,'reason':'Known ordering of observed events.',
            'evidence_quotes':[{'source':'observation','quote':OBS},{'source':'reference','quote':OUT},{'source':'reference','quote':FOLLOW}],
            'core_events':[{'claim':'Cart veered before it stopped.','reference_quotes':[OUT,FOLLOW]}] if status=='scorable' else []},
            'scores':{k:{'status':'reviewed','category':'correct','claim_kind':kind,'reason':'Original assessment.',
                'evidence_quotes':[{'source':'prediction','quote':v['text']},{'source':'reference','quote':OUT}]}
                for k,v in payload['predictions'].items()}}

    def test_blinded_post_lock_forecast_judgment_keeps_probability_separate(self):
        calls=[]
        with self.assertRaises(PairedEvaluationError):
            self.store.evaluate(self.pair['pair_id'],lambda _:calls.append('reference'),lambda _:calls.append('judge'))
        self.assertEqual(calls,[])
        self.store.lock(self.pair['pair_id'])
        def judge(payload):
            self.assertEqual(payload['evaluation_context']['task'],TASK)
            self.assertEqual(payload['evaluation_protocol'],protocol.builtin_protocol())
            for private in (*ARMS,'PRIVATE_NOTES','PRIVATE_SOURCE','"probabilities":','raw_output','provenance'):
                self.assertNotIn(private,json.dumps(payload))
            return self.response(payload)
        result=self.store.evaluate(self.pair['pair_id'],lambda _:self.ref,judge)
        for arm in ARMS:
            self.assertEqual(result['scores'][arm]['category'],'pending_review')
            self.assertAlmostEqual(result['scores'][arm]['probability_metrics']['items'][0]['brier'],.3025)
        self.assertEqual(result,self.store.evaluation(self.pair['pair_id']))
        self.assertEqual(result['scores'][ARMS[0]]['claim_kind'],'probabilistic_only')
        with self.assertRaisesRegex(ValueError,'non-categorical'):
            self.store.adjudicate(self.pair['pair_id'],ARMS[0],'correct','threshold guess','reviewer')
        self.assertEqual(self.store.export_qc_packet(self.pair['pair_id'])['kind'],'blinded_prognosis_qc_packet')

    def test_abstention_cannot_be_adjudicated_to_categorical_success(self):
        self.store.lock(self.pair['pair_id'])
        result=self.store.evaluate(self.pair['pair_id'],lambda _:self.ref,lambda payload:self.response(payload,kind='abstention'))
        self.assertEqual(result['scores'][ARMS[0]]['category'],'unanswered')
        with self.assertRaisesRegex(ValueError,'non-categorical'):
            self.store.adjudicate(self.pair['pair_id'],ARMS[0],'correct','assumed event','reviewer')

    def test_resealed_score_reason_cannot_drift_from_provider_response(self):
        self.store.lock(self.pair['pair_id'])
        self.store.evaluate(self.pair['pair_id'],lambda _:self.ref,self.response)
        path=self.root/self.pair['pair_id']/'evaluation.json'
        record=json.loads(path.read_text());record['scores'][ARMS[0]]['reason']='Forged stronger claim'
        record['evaluation_sha256']=digest({k:v for k,v in record.items() if k!='evaluation_sha256'})
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError,'validated text judgment'):
            self.store.evaluation(self.pair['pair_id'])

    def test_bad_quote_fails_with_raw_receipt_preserved(self):
        self.store.lock(self.pair['pair_id'])
        def bad(payload):
            value=self.response(payload);next(iter(value['scores'].values()))['evidence_quotes'][0]['quote']='invented absent claim';return value
        with self.assertRaises(ValueError):self.store.evaluate(self.pair['pair_id'],lambda _:self.ref,bad)
        self.assertFalse((self.root/self.pair['pair_id']/'evaluation.json').exists())
        self.assertEqual(len(list((self.root/self.pair['pair_id']/'semantic_reviews').glob('*-response.json'))),1)

    def test_common_uncertainty_and_frozen_horizon_cannot_be_bypassed(self):
        changed=deepcopy(self.contract);changed['evaluation_protocol']['scope']='changed'
        with self.assertRaises(ValueError):self.store.create(changed)
        changed=deepcopy(self.contract);changed['horizon']['description']='Next hour'
        with self.assertRaises(ValueError):self.store.create(changed)
        self.store.lock(self.pair['pair_id'])
        result=self.store.evaluate(self.pair['pair_id'],lambda _:self.ref,lambda p:self.response(p,'pending_review'))
        self.assertTrue(all(s['category']=='pending_review' for s in result['scores'].values()))
        with self.assertRaises(ValueError):self.store.adjudicate(self.pair['pair_id'],ARMS[0],'correct','guess','reviewer')

    def test_runtime_adapter_uses_forecast_schema_and_persists_receipt(self):
        class Provider:
            configuration={'models':{'fable':{'provider':'fixture','model_id':'invented'}}}
            def complete(inner,actor,stage,task):
                self.assertEqual(stage,'semantic_evaluation');self.assertIn('core_events',task['output_schema']['reference_assessment'])
                self.assertNotIn('core_causes',task['output_schema']['reference_assessment'])
                self.assertTrue(all('claim_kind' in s for s in task['output_schema']['scores'].values()))
                return {'data':self.response(task['context'])}
        self.store.lock(self.pair['pair_id'])
        with tempfile.TemporaryDirectory() as folder:
            callback=semantic_matcher({'semantic_evaluator':self.identity},Provider(),folder)
            result=self.store.evaluate(self.pair['pair_id'],lambda _:self.ref,callback)
            self.assertTrue(list((Path(folder)/'semantic_receipts'/'calls').glob('*.json')))
        self.assertEqual(result['scores'][ARMS[0]]['category'],'pending_review')

    def test_settings_opt_in_rejects_diagnosis_but_needs_no_fake_review(self):
        settings={'mode':'offline','task_scope':'full_study','shared_references':[],
            'source_policy_sha256':'a'*64,'shared_model_sha256':'b'*64,'semantic_evaluator':self.identity}
        with tempfile.TemporaryDirectory() as folder:
            store=ExecutionSettingsStore(Path(folder),None,Mock())
            result=store._resolve(settings,study={'task_type':'prognosis','forecast_horizon':{'kind':'event','description':TASK['forecast_horizon']}})
            self.assertEqual(result['evaluation_protocol'],protocol.builtin_protocol())
            self.assertNotIn('semantic_reference_review',result)
            with self.assertRaises(ValueError):store._resolve(settings,study={'task_type':'diagnosis'})

class ForecastServiceSemanticTests(unittest.TestCase):
    def test_full_service_uses_saved_forecast_after_both_locked(self):
        from tests.test_study_prognosis import StudyPrognosisTests
        f=StudyPrognosisTests();f.setUp();self.addCleanup(f.doCleanups)
        f.settings['semantic_evaluator']={'provider':'fixture','model_id':'invented','prompt_version':protocol.VERSION}
        base=f.reviews.load_reference
        def reference(*args,**kwargs):
            value=base(*args,**kwargs);value['text']=REF;return value
        f.reviews.load_reference=reference
        value=f.prepare();pid=value['plan']['sha256'];calls=[]
        def judge(payload):
            calls.append(payload)
            self.assertEqual(f.reviews.reference_reads,1)
            self.assertEqual(payload['evaluation_context']['task'],f.reviews.record['task'])
            return {'reference_assessment':{'status':'scorable','reason':'Known ordered events.',
                'evidence_quotes':[{'source':'observation','quote':f.reviews.record['observation_text']},
                    {'source':'reference','quote':OUT},{'source':'reference','quote':FOLLOW}],
                'core_events':[{'claim':'Veer before stop','reference_quotes':[OUT,FOLLOW]}]},
                'scores':{k:{'status':'reviewed','category':'pending_review','reason':'Qualitative meaning unclear.',
                    'claim_kind':'unclear','evidence_quotes':[{'source':'prediction','quote':a['text']}]} for k,a in payload['predictions'].items()}}
        for _ in range(3):
            f.step(pid,semantic_matcher=judge)
            self.assertEqual(calls,[])
        result=f.step(pid,semantic_matcher=judge)
        self.assertEqual(result['state']['status'],'completed')
        self.assertEqual(len(calls),1)
        self.assertEqual(f.source.reference_reads,0)

    def test_explicit_null_evaluator_stays_disabled(self):
        from tests.test_study_prognosis import StudyPrognosisTests
        f=StudyPrognosisTests();f.setUp();self.addCleanup(f.doCleanups)
        f.settings['semantic_evaluator']=None
        value=f.prepare()
        self.assertNotIn('evaluation_protocol',value['plan']['plan']['shared_settings'])
        for _ in range(4):result=f.step(value['plan']['sha256'])
        self.assertEqual(result['state']['status'],'completed')
