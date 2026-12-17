"""Versioned prognosis pilot uses invented sources and probabilities only."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from unittest.mock import patch
import uuid

from tests import test_typed_pilot as legacy
from tests.test_model_parameters import context
from v3.model_contracts import development_model_contracts,digest,task_contract
from v3.parameters import parameter_questions,build_parameter_snapshot
from v3.evidence_eligibility import gate_encoding
from v3.typed_pilot import TypedPilotError
from v3.paired_evaluation import PairedEvaluationStore,PairedEvaluationError


class PrognosisPilotTests(unittest.TestCase):
    def setUp(self):
        self.fixture=legacy.TypedPilotTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        f=self.fixture;self.service=f.service
        model=development_model_contracts()[1]
        model['population']='Invented offline landing-roll population'
        model['readiness']={k:'reviewed' for k in model['readiness']}
        model['review']={'reviewer':'Test fixture only','scope':'Invented arithmetic and source gates'}
        model['context']['forecast_event']='Rightward veer'
        model['context']['evidence_policy']={'schema_version':1,'rules':[{'node_id':'early_vibration',
            'eligible_evidence_types':['crew_report'],'component_id':'aircraft','excluded_states':[]}]}
        model['sha256']=digest({k:v for k,v in model.items() if k!='sha256'})
        f.io.save_contract(model);self.model=model
        ctx=context();ctx['policy_sha256']=digest(f.policy);ctx['sources'][0]['screening']['policy_sha256']=digest(f.policy)
        questions=parameter_questions(model,ctx)
        table=build_parameter_snapshot(model,ctx,{q['question_id']:{'probability':p,'request':{},'response':{'fixture':True}}
            for q,p in zip(questions,[.3,.6,.2])})
        f.io.snapshots.save(table)
        admitted=f.io.save_admission(table['sha256'],{'status':'reviewed','reviewer':'Fixture',
            'scope':'Invented tests only','parameter_sources':['parameter-snapshot:'+table['sha256']]})
        self.prefix='The crew reported vibration during deployment.'
        future='The aircraft veered right.';end='The aircraft then stopped.'
        full=self.prefix+' '+future+' '+end
        artifact=f.root/'runtime/forecast-source.json'
        artifact.write_text(json.dumps({'source':{'ev_id':'invented-case'},'spans':[
            {'label':'crew','field':'narr_accp','start':0,'end':len(full),'text':full}]}))
        artifact_sha=sha256(artifact.read_bytes()).hexdigest()
        task={'task_type':'prognosis','question':model['question'],'observation_cutoff':'After initial reported vibration; no later motion available.',
            'forecast_event':'Rightward veer','forecast_horizon':model['horizon']}
        self.task=task
        packet={'schema_version':1,'model_contract_sha256':model['sha256'],'case_id':'invented-case','stage_id':'forecast',
            'narrative_sha256':sha256(self.prefix.encode()).hexdigest(),'source_plan_sha256':artifact_sha,
            'spans':[{'span_id':'early','text':self.prefix,'text_sha256':sha256(self.prefix.encode()).hexdigest(),
                'evidence_type':'crew_report','component_id':'aircraft'}],
            'review':{'status':'reviewed','reviewer':'Fixture','scope':'Invented source-only review'}}
        packet=legacy.save(f.root/'runtime/forecast-packet.json',packet)
        def source_span(role,text):
            start=full.index(text)
            return {'role':role,'span_id':'crew','field':'narr_accp','start':start,'end':start+len(text),
                    'text':text,'text_sha256':sha256(text.encode()).hexdigest()}
        self.outcome=legacy.save(f.root/'runtime/private-forecast-outcome.json',{
            'schema_version':1,'kind':'reviewed_prognosis_outcome','case_id':'invented-case','stage_id':'forecast',
            'model_contract_sha256':model['sha256'],'task_sha256':task_contract(task)['sha256'],
            'observations_sha256':sha256(self.prefix.encode()).hexdigest(),'source_plan_sha256':artifact_sha,
            'horizon':{'kind':'event','description':model['horizon']},
            'target':{'node_id':'rightward_veer','state':'present','observed':True},
            'source_spans':[source_span('outcome',future),source_span('follow_up',end)],
            'review':{'status':'reviewed','reviewer':'Fixture','scope':'Invented reported outcome through stop'}})
        oldsource=json.loads((f.root/'runtime/source-stages.json').read_text())
        source=legacy.save(f.root/'runtime/forecast-stage.json',{'schema_version':2,'kind':'prognosis_source_release_v1',
            'case_source':{'event_id':'invented-case','event_date':'1996-01-01','report_id':'current-report','source_plan_sha256':artifact_sha},
            'stages':[{'stage_id':'forecast','label':'Forecast from early observation','narrative':self.prefix,
                'narrative_sha256':sha256(self.prefix.encode()).hexdigest(),'same_narrative_for_both_conditions':True,
                'purpose':task['observation_cutoff'],'expected_evidence':{'early_vibration':'present'},'task':task,
                'forecast_state':'present','source_window':{'span_id':'crew','field':'narr_accp','start':0,'end':len(self.prefix)},
                'outcome_reference':{'path':'runtime/private-forecast-outcome.json','sha256':self.outcome['sha256']}}],
            'history_treatment':oldsource['history_treatment']})
        inventory=legacy.save(f.root/'runtime/forecast-inventory.json',{'model_contract_sha256':model['sha256'],
            'pilot_plan_sha256':source['sha256'],'source_artifact_path':'runtime/forecast-source.json',
            'source_artifact_file_sha256':artifact_sha,'packets':[{'stage_id':'forecast','packet_path':'runtime/forecast-packet.json',
                'packet_sha256':packet['sha256'],'independent_binding':{k:packet[k] for k in ('case_id','stage_id','source_plan_sha256')}}]})
        legacy.save(f.root/'runtime/forecast-model.json',model)
        manifest=legacy.save(f.root/'runtime/forecast-manifest.json',{'schema_version':2,'kind':'typed_prognosis_development_pilot',
            'conditions':['without_history','with_history'],'model':{'path':'runtime/forecast-model.json','sha256':model['sha256']},
            'source_packet_manifest':{'path':'runtime/forecast-inventory.json','sha256':inventory['sha256']},
            'source_stage_plan':{'path':'runtime/forecast-stage.json','sha256':source['sha256']}})
        self.pilot_id=manifest['sha256']
        cfg=deepcopy(f.registered['config']);cfg.update(pilot_manifest_sha256=self.pilot_id,model_contract_sha256=model['sha256'],
            source_packet_manifest_sha256=inventory['sha256'],baseline_snapshot_id=table['sha256'],baseline_admission_id=admitted['sha256'])
        self.registration=legacy.save(f.root/f'runtime/typed_pilot/registered/{self.pilot_id}.json',{
            'schema_version':2,'pilot_id':self.pilot_id,'manifest':{'path':'runtime/forecast-manifest.json','sha256':self.pilot_id},
            'history':f.registered['history'],'config':cfg})
        self.wrong_horizon=False
        def engine(narrative,**kwargs):
            f.engine_calls.append(deepcopy({k:v for k,v in kwargs.items() if k not in ('providers','research','cancel_check')}))
            self.assertEqual(narrative,self.prefix)
            self.assertNotIn(future,narrative);self.assertNotIn(end,narrative)
            kwargs['providers'].complete('astra','coordinate',{'fixture':True})
            original={'evidence':{'early_vibration':'present'},'mapping':[{'node':'early_vibration','state':'present','source_quote':self.prefix}]}
            effective,receipt=gate_encoding(original,kwargs['model_contract'],narrative,kwargs['evidence_packet'],**kwargs['evidence_binding'])
            task=task_contract(kwargs['task'])
            horizon='different horizon' if self.wrong_horizon else task['forecast_horizon']
            return {'run_id':uuid.uuid4().hex,'status':'completed','events':[],'task':task,'model_contract':kwargs['model_contract'],
                'after':{'text':'An invented probabilistic forecast.'},'encoding':{**effective,'eligibility':receipt},
                'parameter_service':{'snapshot':kwargs['parameter_snapshot']},
                'bayesian':{'status':'computed','target_marginals':{'rightward_veer':{'present':.6,'absent':.4}},
                    'forecast_contract':{'origin':task['observation_cutoff'],'horizon_text':horizon,
                        'targets':[{'node_id':'rightward_veer','state':state,'event':task['forecast_event']+' — '+state}
                                   for state in model['nodes'][1]['states']]}}}
        self.service.engine_runner=engine

    def start(self):
        state=self.service.start(self.pilot_id,'forecast');self.fixture.join()
        return self.service.status(self.pilot_id,state['attempt_id'])

    def test_private_outcome_closed_during_readiness_and_execution_then_after_lock(self):
        original=self.service._reference;opened=[]
        def watch(ref):
            if ref['path']=='runtime/private-forecast-outcome.json':opened.append(ref['path'])
            return original(ref)
        with patch.object(self.service,'_reference',side_effect=watch):
            view=self.service.get(self.pilot_id)
            self.assertEqual(len(view['stages']),1);self.assertTrue(view['readiness']['ready'])
            self.assertEqual(opened,[])
            done=self.start();self.assertEqual(done['status'],'completed');self.assertEqual(done['acceptance_status'],'passed')
            self.assertEqual(opened,[])
            result=self.service.evaluate_prognosis(self.pilot_id,done['attempt_id'])
            self.assertEqual(len(opened),1)
        self.assertAlmostEqual(result['scores']['without_history']['probability_metrics']['items'][0]['brier'],.16)
        self.assertEqual(result['reference']['horizon'],{'kind':'event','description':self.task['forecast_horizon']})
        self.assertEqual(len(self.fixture.engine_calls),2)
        for call in self.fixture.engine_calls:self.assertEqual(call['task'],self.task)
        pair=PairedEvaluationStore(self.service.directory/'pairs').get(done['pair_id'])
        for prediction in pair['predictions'].values():
            self.assertIsNone(prediction['prediction']['leading'])
            self.assertEqual(prediction['prediction']['probabilities'],{'rightward_veer:present':.6})
        self.assertTrue(self.service.status(self.pilot_id,done['attempt_id'])['reference_accessed'])

    def test_outcome_read_before_lock_is_rejected_without_opening_reference(self):
        with patch.object(self.service,'_prognosis_reference',side_effect=AssertionError('No outcome read')):
            with self.assertRaises((ValueError,OSError)):
                self.service.evaluate_prognosis(self.pilot_id,'f'*32)

    def test_missing_pair_lock_prevents_private_outcome_read(self):
        done=self.start()
        (self.service.directory/'pairs'/done['pair_id']/'lock.json').unlink()
        with patch.object(self.service,'_prognosis_reference',side_effect=AssertionError('No outcome read')):
            with self.assertRaisesRegex(TypedPilotError,'locked'):
                self.service.evaluate_prognosis(self.pilot_id,done['attempt_id'])

    def test_changed_registration_cannot_evaluate_old_run(self):
        done=self.start();path=self.fixture.root/f'runtime/typed_pilot/registered/{self.pilot_id}.json'
        changed=deepcopy(self.registration);changed['config']['budget_path']='runtime/another-budget.json'
        legacy.save(path,changed)
        with patch.object(self.service,'_prognosis_reference',side_effect=AssertionError('No outcome read')):
            with self.assertRaises(TypedPilotError):self.service.evaluate_prognosis(self.pilot_id,done['attempt_id'])

    def test_unreviewed_parameters_block_before_provider_creation(self):
        path=self.fixture.root/f'runtime/typed_pilot/registered/{self.pilot_id}.json'
        changed=deepcopy(self.registration);changed['config']['baseline_snapshot_id']=None
        legacy.save(path,changed)
        with self.assertRaises(TypedPilotError):self.service.start(self.pilot_id,'forecast')
        self.assertEqual(self.fixture.factory_calls,[])

    def test_later_source_must_match_target_horizon_and_be_after_cutoff(self):
        done=self.start();path=self.fixture.root/'runtime/private-forecast-outcome.json'
        for key in ('horizon','text','early'):
            changed=deepcopy(self.outcome)
            if key=='horizon':changed['horizon']['description']='Next flight'
            if key=='text':changed['source_spans'][0]['text']='Fabricated outcome'
            if key=='early':changed['source_spans'][0].update(start=0,end=3,text=self.prefix[:3])
            legacy.save(path,changed)
            with self.subTest(key=key),self.assertRaises(PairedEvaluationError):
                self.service.evaluate_prognosis(self.pilot_id,done['attempt_id'],retry_failed=True)
            # The registered hash stays frozen; each altered record is rejected.
        path.write_text(json.dumps(self.outcome))
        result=self.service.evaluate_prognosis(self.pilot_id,done['attempt_id'],retry_failed=True)
        self.assertTrue(result['reference']['reviewed'])

    def test_wrong_computed_horizon_fails_acceptance_without_rewriting_prediction(self):
        self.wrong_horizon=True;done=self.start()
        self.assertEqual(done['acceptance_status'],'failed')
        self.assertEqual(done['status'],'failed')
        self.assertTrue(self.fixture.saved)
        self.assertEqual(self.fixture.saved[0]['bayesian']['forecast_contract']['horizon_text'],'different horizon')

    def test_v2_rejects_off_task_event_or_outcome_in_expected_input(self):
        original=self.service._reference
        for mutation in ('event','horizon','outcome_evidence','legacy_truth_field'):
            def changed(ref):
                value=original(ref)
                if ref['path']=='runtime/forecast-stage.json':
                    value=deepcopy(value);stage=value['stages'][0]
                    if mutation=='event':stage['task']['forecast_event']='Runway departure'
                    elif mutation=='horizon':stage['task']['forecast_horizon']='Next flight'
                    elif mutation=='outcome_evidence':stage['expected_evidence']['rightward_veer']='present'
                    else:stage['physical_crack_truth']='unknown_to_predictor'
                return value
            with self.subTest(mutation=mutation),patch.object(self.service,'_reference',side_effect=changed):
                with self.assertRaises(ValueError):self.service.get(self.pilot_id)
        self.assertEqual(self.fixture.factory_calls,[])

    def test_wrong_same_length_source_window_blocks_before_provider(self):
        original=self.service._reference
        def changed(ref):
            value=original(ref)
            if ref['path']=='runtime/forecast-stage.json':
                value=deepcopy(value);window=value['stages'][0]['source_window']
                window['start']+=1;window['end']+=1
            return value
        with patch.object(self.service,'_reference',side_effect=changed):
            with self.assertRaisesRegex(TypedPilotError,'exact source window'):
                self.service.start(self.pilot_id,'forecast')
        self.assertEqual(self.fixture.factory_calls,[])

    def test_unreviewed_early_packet_cannot_start(self):
        original=self.service._reference
        def changed(ref):
            value=original(ref)
            if ref['path']=='runtime/forecast-packet.json':
                value=deepcopy(value);value['review']['status']='unreviewed'
                value['sha256']=digest({k:v for k,v in value.items() if k!='sha256'})
            return value
        with patch.object(self.service,'_reference',side_effect=changed):
            with self.assertRaises(ValueError):self.service.start(self.pilot_id,'forecast')
        self.assertEqual(self.fixture.factory_calls,[])

    def test_outcome_without_follow_through_is_unscored_and_preserves_predictions(self):
        done=self.start();store=PairedEvaluationStore(self.service.directory/'pairs')
        before=store.get(done['pair_id'])['predictions']
        original=self.service._reference
        def changed(ref):
            value=original(ref)
            if ref['path']=='runtime/private-forecast-outcome.json':
                value=deepcopy(value);value['source_spans']=value['source_spans'][:1]
            return value
        with patch.object(self.service,'_reference',side_effect=changed):
            with self.assertRaises(PairedEvaluationError):self.service.evaluate_prognosis(self.pilot_id,done['attempt_id'])
        after=self.service.status(self.pilot_id,done['attempt_id'])
        self.assertEqual(after['outcome_evaluation']['status'],'failed')
        self.assertFalse(after['outcome_evaluation_available'])
        self.assertEqual(store.get(done['pair_id'])['predictions'],before)
        self.assertFalse(store.get(done['pair_id'])['evaluated'])
