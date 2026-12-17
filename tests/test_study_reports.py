"""Saved-report projection tests use invented local fixtures only."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.real_cohort import digest
from v3.paired_evaluation import PairedEvaluationStore, ARMS
from v3.study_reports import render_study_report, study_evidence_bundle, StudyReportError


def sealed(value,key):return {**value,key:digest(value)}


class StudyReportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=PairedEvaluationStore(Path(self.temp.name).resolve())
        self.study=sealed({'study_id':'fixture-study','title':'<script>bad()</script>','task_type':'diagnosis',
            'question':'What caused the invented clue?','forecast_horizon':None,'dataset':{'counts':{'training_events':7,'test_events':3},
            'split':{'method':'invented fixture'},'source_index':'PRIVATE_INDEX_SENTINEL'},
            'policies':{'shared_test_observations':True}},'config_sha256')
        self.readiness={'study_id':'fixture-study','final_test_ready':False,'gates':[{'id':'models','ready':False,'reason':'Review required.'}]}
        self.contract={'study_id':'fixture-study','case_id':'fixture-case','task_type':'diagnosis','target_id':'fault','horizon':None,
            'observations_sha256':'a'*64,'shared_settings_sha256':'b'*64,'source_policy_sha256':'c'*64,
            'shared_model_sha256':'d'*64,'history_knowledge_sha256':'e'*64,'baseline_table_sha256':None,'history_table_sha256':None}
        self.pair=self.store.create(self.contract)
        self.reference={'task_type':'diagnosis','reviewed':True,'scorable':True,'accepted_targets':['fault'],
            'contradicted_targets':[],'answer_space_complete':False,'binary_labels':{},'categorical_target':None,
            'horizon':None,'source_receipt':{'source':'invented-only'},'text':'PRIVATE_REFERENCE_SENTINEL'}

    def view(self,lock=True):
        for arm in ARMS:
            self.store.save_prediction(self.pair['pair_id'],arm,{'status':'failed' if arm==ARMS[0] else 'completed',
                'leading':None,'candidates':[],'probabilities':{},'probability_kind':'none','text':'<img src=x onerror=alert(1)>',
                'raw_output':{'status':'failed' if arm==ARMS[0] else 'completed','source_index':'PRIVATE_INDEX_SENTINEL',
                              'bayesian':{'status':'unavailable','reason':'No reviewed model'},
                              'after':{'text':'Tentative explanation only'},'request':{'secret':'DO_NOT_EXPORT'}},
                'provenance':{'contract_sha256':self.pair['contract_sha256'],
                **{key:self.contract[key] for key in ('observations_sha256','shared_settings_sha256','source_policy_sha256','shared_model_sha256')},
                'knowledge_sha256':None if arm==ARMS[0] else self.contract['history_knowledge_sha256'],
                'table_sha256':None,'fresh_context_id':arm}})
        result=self.store.get(self.pair['pair_id'])
        if lock:
            result['lock_receipt']=self.store.lock(self.pair['pair_id'])
            result['evaluation']=self.store.evaluate(self.pair['pair_id'],lambda _:self.reference)
            result['locked']=result['evaluated']=True
        return result

    def test_empty_real_study_remains_honest_and_self_contained(self):
        html=render_study_report(self.study,[],[],self.readiness)
        self.assertIn('No saved numerical update',html)
        self.assertIn('Coursework completion is not certified',html)
        self.assertIn('&lt;script&gt;',html)
        self.assertNotIn('<script>',html)
        self.assertNotIn('PRIVATE_INDEX_SENTINEL',html)
        self.assertNotIn('src="http',html)
        self.assertNotIn('<script src=',html)
        for part in ('p1','p2','p3','p4'):self.assertIn(part.upper(),render_study_report(self.study,[],[],self.readiness,part))

    def test_reference_needs_hash_verified_lock_and_evaluation_not_boolean_flags(self):
        view=self.view()
        no_lock=deepcopy(view);no_lock.pop('lock_receipt')
        text=json.dumps(study_evidence_bundle(self.study,[],[no_lock],self.readiness))
        self.assertNotIn('PRIVATE_REFERENCE_SENTINEL',text)
        tampered=deepcopy(view);tampered['evaluation']['reference']['text']='TAMPERED_REFERENCE'
        text=json.dumps(study_evidence_bundle(self.study,[],[tampered],self.readiness))
        self.assertNotIn('TAMPERED_REFERENCE',text)
        self.assertIn('PRIVATE_REFERENCE_SENTINEL',render_study_report(self.study,[],[view],self.readiness))

    def test_failures_denominators_escaping_and_safe_projection(self):
        view=self.view()
        bundle=study_evidence_bundle(self.study,[],[view],self.readiness)
        self.assertEqual(bundle['counts']['saved_pairs'],1)
        self.assertEqual(bundle['counts']['failed_predictions']['without_history'],1)
        self.assertEqual(bundle['counts']['categories']['without_history']['unanswered'],1)
        self.assertEqual(bundle['counts']['verified_evaluations'],1)
        html=render_study_report(self.study,[],[view],self.readiness,'p4')
        self.assertIn('&lt;img',html)
        self.assertNotIn('<img ',html)
        self.assertNotIn('PRIVATE_INDEX_SENTINEL',html)
        self.assertNotIn('DO_NOT_EXPORT',html)
        self.assertEqual(bundle['evidence_sha256'],digest({k:v for k,v in bundle.items() if k!='evidence_sha256'}))

    def test_saved_notebook_changes_preserve_qualifications_without_claiming_math(self):
        plan=sealed({'study_id':self.study['study_id'],'study_config_sha256':self.study['config_sha256'],
            'plan_id':'learning-fixture','report_count':2,'method':'source-quoted-fixture'},'plan_sha256')
        version=sealed({'plan_sha256':plan['plan_sha256'],'parent_version_id':'a'*64,'processed_report_ids':['one','two'],
            'role_states':{'general':{'before':{'note_count':1},'after':{'note_count':2,'notes':[{'text':'Invented lesson','quote':'invented source quote'}]},
            'status':'notes_added','limitations':['Needs independent review']}},'probability_parameters_learned':False},'version_id')
        status={'plan':plan,'knowledge':version,'versions':[version],'progress':{'status':'completed','completed_reports':2}}
        html=render_study_report(self.study,[status],[],self.readiness,'p3')
        self.assertIn('Invented lesson',html)
        self.assertIn('Needs independent review',html)
        self.assertIn('No saved numerical update',html)
        self.assertIn('not a Bayesian calculation',html)
        self.assertIn('All saved notebook checkpoints',html)

    def test_cross_study_and_tampered_saved_records_rejected_without_loader_calls(self):
        view=self.view(False)
        altered=deepcopy(self.study);altered['question']='altered'
        with self.assertRaises(StudyReportError):study_evidence_bundle(altered,[],[],self.readiness)
        other=sealed({**{k:v for k,v in self.study.items() if k!='config_sha256'},'study_id':'other'},'config_sha256')
        with self.assertRaises(StudyReportError):study_evidence_bundle(other,[],[view],{**self.readiness,'study_id':'other'})
        with patch('v3.providers.LiveProviders',side_effect=AssertionError('No calls allowed')), \
             patch.object(Path,'open',side_effect=AssertionError('No runtime source reads allowed')):
            render_study_report(self.study,[],[],self.readiness)
        with self.assertRaises(StudyReportError):render_study_report(self.study,[],[],self.readiness,'unknown')




class StudyReportExecutionTests(unittest.TestCase):
    setUp=StudyReportTests.setUp
    view=StudyReportTests.view
    def execution(self, label='one', *, table=False):
        from types import SimpleNamespace
        from v3.model_service import ModelService
        from v3.study_runner import StudyRunner
        from tests.test_study_runner import plan
        from tests.test_model_parameters import contract, context
        from v3.parameters import build_parameter_snapshot, parameter_questions
        io=ModelService(Path(self.temp.name)/label)
        runner=StudyRunner(io.root/'runner')
        p=plan();p['study_id']=self.study['study_id']
        if table:
            c,ctx=contract(),context()
            snapshot=build_parameter_snapshot(c,ctx,{q['question_id']:{'probability':.25,'request':{},'response':{}}
                                                    for q in parameter_questions(c,ctx)})
            io.snapshots.save(snapshot)
            p['shared_settings']['history_parameter_snapshot']=snapshot
            p['shared_settings']['history_admitted_model']={'model':snapshot['model'],'review':{
                'status':'reviewed','reviewer':'Invented fixture reviewer','scope':'Algebra test only',
                'parameter_sources':['parameter-snapshot:'+snapshot['sha256']]}}
        p['shared_settings']['fixture_label']=label
        p['frozen']['shared_settings_sha256']=digest(p['shared_settings'])
        record=runner.prepare(p);identity=record['sha256']
        binding=sealed({'plan_id':identity,'study_id':self.study['study_id'],
            'study_config_sha256':self.study['config_sha256'],'learning_plan_id':'fixture-learning'},'sha256')
        io._write('bindings',identity,binding,immutable=True)
        state=runner.status(identity)
        if table:
            state['learning_receipts']=[{'report_id':'learn-1','table_sha256':snapshot['sha256'],
                'receipt':{'table_update':{'arithmetic':['invented fixture arithmetic 1 + 1 = 2']}}}]
        runner._persist(state)
        return SimpleNamespace(io=io,runner=runner,_binding=lambda i:io._read('bindings',i)),record,binding

    def test_gather_reads_saved_runner_tables_and_admissions_without_execution(self):
        from types import SimpleNamespace
        from v3.study_reports import gather_study_report_inputs
        service,record,binding=self.execution(table=True)
        learning=SimpleNamespace(list_plans=lambda _:[])
        with patch.object(service.runner,'run_step',side_effect=AssertionError('No execution')):
            inputs=gather_study_report_inputs(self.study,learning,service)
        self.assertEqual(len(inputs['executions']),1)
        bundle=study_evidence_bundle(self.study,[],[],self.readiness,executions=inputs['executions'])
        group=bundle['executions'][0]
        self.assertEqual(len(group['tables']),1)
        self.assertEqual(len(group['admissions']),1)
        self.assertEqual(group['state']['learning_receipts'][0]['receipt']['table_update']['arithmetic'],
                         ['invented fixture arithmetic 1 + 1 = 2'])
        self.assertEqual(group['counts']['saved_pairs'],0)
        html=render_study_report(self.study,[],[],self.readiness,'p3',executions=inputs['executions'])
        self.assertIn('saved table updates and admissions',html)
        self.assertIn('invented fixture arithmetic',html)

    def test_execution_versions_keep_repeated_case_counts_separate_and_original_stages(self):
        first,record1,binding1=self.execution('first')
        second,record2,binding2=self.execution('second')
        view=self.view()
        # This is the same saved pair attached to two distinct execution fixture
        # versions. It must never be summed into an apparent two-case study.
        groups=[]
        for service,record,binding in ((first,record1,binding1),(second,record2,binding2)):
            state=service.runner.status(record['sha256']);state['pair_ids']=[self.pair['pair_id']]
            state=service.runner._persist(state)
            groups.append({'plan':record,'binding':binding,'state':state,'pairs':[view],'tables':[],'admissions':[]})
        bundle=study_evidence_bundle(self.study,[],[],self.readiness,executions=groups)
        self.assertEqual(bundle['counts']['saved_pairs'],0)
        self.assertEqual([g['counts']['saved_pairs'] for g in bundle['executions']],[1,1])
        self.assertNotEqual(bundle['executions'][0]['execution_id'],bundle['executions'][1]['execution_id'])
        self.assertIn('Execution versions remain separate',bundle['aggregation_policy'])
        # Original safe engine stages survive projection, not just final answers.
        raw=view['predictions'][ARMS[1]]['prediction']['raw_output']
        raw['events']=[{'stage':'jev','output':{'estimate':.2}},{'stage':'source_research','output':{'receipts':[{'status':'blocked'}]}}]
        changed=view['predictions'][ARMS[1]]
        changed['prediction_sha256']=digest({k:v for k,v in changed.items() if k!='prediction_sha256'})
        projected=study_evidence_bundle(self.study,[],[view],self.readiness)
        self.assertEqual(projected['pairs'][0]['predictions'][ARMS[1]]['run']['events'],raw['events'])
        self.assertNotIn('evaluation',projected['pairs'][0], 'The changed prediction must invalidate its old lock')

    def test_gather_does_not_duplicate_execution_pairs_in_legacy_group(self):
        from types import SimpleNamespace
        from v3.study_reports import gather_study_report_inputs
        service,record,binding=self.execution('bound')
        self.view()
        service.runner.pairs=self.store
        state=service.runner.status(record['sha256']);state['pair_ids']=[self.pair['pair_id']]
        service.runner._persist(state)
        inputs=gather_study_report_inputs(self.study,SimpleNamespace(list_plans=lambda _:[]),service,self.store)
        self.assertEqual(inputs['pairs'],[])
        self.assertEqual(len(inputs['executions'][0]['pairs']),1)


if __name__=='__main__':unittest.main()
