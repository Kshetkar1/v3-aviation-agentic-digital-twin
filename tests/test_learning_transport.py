"""Transport admission uses invented plans, checkpoints and local fake responses."""
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
import unittest

from tests import test_learning_cost_benchmark_run as benchmark_fixtures
from v3.model_contracts import digest
from v3.learning_transport import LearningTransportStore, LearningTransportError, build


def seal(value,key='sha256'):
    return {**value,key:digest(value)}


class LearningFixture:
    def __init__(self, manifest):
        self.plan_id='a'*32
        reports=[{'report_id':'older-'+str(n),'source':{'id':'old'},'field_sha256':{},'report_sha256':digest({'old':n})} for n in range(3)]
        reports.extend({'report_id':r['report_id'],'source':{'id':r['report_id']},'field_sha256':{},'report_sha256':r['report_sha256']}
                       for row in manifest['cases'] for r in row['source_reports'])
        reports.append({'report_id':'future','source':{'id':'future'},'field_sha256':{},'report_sha256':digest({'future':True})})
        self.plan=seal({'plan_id':self.plan_id,'model_identity':manifest['model_identity'],'roles':[{'id':'general'}],
                       'dataset':{'identity':'invented'},'reports':reports}, 'plan_sha256')
        self.versions={}; self.uncertain=[]
        self.version_reads=[]
        for _ in range(len(reports)-1):self.advance()

    def advance(self):
        before=getattr(self,'latest',None); n=1 if before is None else len(self.versions[before]['processed_report_ids'])+1
        entry=self.plan['reports'][n-1]
        version=seal({'plan_id':self.plan_id,'plan_sha256':self.plan['plan_sha256'],
                      'model_identity':self.plan['model_identity'],'status':'completed',
                      'processed_report_ids':[r['report_id'] for r in self.plan['reports'][:n]],
                      'parent_version_id':before,'report_receipt':deepcopy(entry)},'version_id')
        self.latest=version['version_id'];self.versions[self.latest]=version
        self.state={'status':'completed_batch','resume_required':False,'unconfirmed_calls':0,
                    'latest_version_id':self.latest,'completed_reports':n}

    def _plan(self,identity):
        assert identity==self.plan_id
        return deepcopy(self.plan)

    def _state(self,plan): return deepcopy(self.state)
    def _knowledge(self,plan,identity):
        self.version_reads.append(identity)
        return deepcopy(self.versions.get(identity))
    def _unconfirmed(self,plan): return self.uncertain
    def _lock(self,identity): return nullcontext()


class LearningTransportTests(unittest.TestCase):
    def setUp(self):
        self.f=benchmark_fixtures.CandidateBenchmarkRunTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.root=self.f.f.root/'runtime'/'transport'
        self.store=LearningTransportStore(self.root)
        self.learning=LearningFixture(self.f.manifest)
        self.bundles=[]
        for row in self.f.manifest['cases']:
            status=self.f.runner.run_candidate(self.f.f.output,row['label'],self.f.caller)
            candidate=json.loads(Path(status['response_path']).read_text())['packet']['data']
            context=row['original_task']['context']
            package=seal({'source_reports':context['complete_historical_reports'],
                          'existing_notes':context['prior_specialist_knowledge'],
                          'responses':{'A':row['baseline_saved_response']['data'],'B':candidate},
                          'review_axes':['source_exactness','unsupported_claims','qualifier_retention','conflicts','valid_revisions'],
                          'evaluation_scope':{'specialist_role':context['role'],
                              'original_instructions':row['original_task']['instructions'],
                              'original_output_schema':row['original_task']['output_schema'],
                              'scope_note':'Invented role-scoped review'}})
            review=seal({'schema_version':1,'package_sha256':package['sha256'],'review_type':'independent_blind_quality',
                         'axes':{key:{'A':'pass','B':'pass'} for key in package['review_axes']},
                         'within_role_completeness':'No material omission identified.',
                         'material_difference':'Neither response materially worse on this example.',
                         'limitations':['Invented fixture only'],'approved_for_production':False})
            pp=self.f.f.root/(row['label']+'-package.json');rp=self.f.f.root/(row['label']+'-review.json')
            pp.write_text(json.dumps(package));rp.write_text(json.dumps(review))
            self.bundles.append({'label':row['label'],'package_path':str(pp),'review_path':str(rp)})

    def create(self,**overrides):
        options={'expected_start_version_id':self.learning.latest,'benchmark_path':self.f.f.output,
                 'benchmark_runner_root':self.f.runner.root,'quality_evidence':self.bundles,
                 'review':{'reviewer':'independent-fixture','decision':'approve_experimental_transport',
                           'reason':'Three role-scoped examples passed; experimental transport only.'}}
        options.update(overrides)
        return self.store.create(self.learning,self.learning.plan_id,**options)

    def test_admission_is_immutable_and_does_not_activate_or_change_plan(self):
        original=deepcopy(self.learning.plan); admission=self.create()
        self.assertIsNone(self.store.resolve(self.learning,self.learning.plan_id))
        self.assertEqual(self.learning.plan,original)
        self.assertTrue(admission['experimental_only'])
        self.assertFalse(admission['full_study_accuracy_established'])
        self.assertEqual(self.store.get(self.learning,admission['sha256']),admission)
        self.assertEqual(self.store.list_records(self.learning,self.learning.plan_id)['selected_admission_sha256'],None)
        self.assertEqual((self.root/'admissions'/(admission['sha256']+'.json')).stat().st_mode&0o777,0o600)

    def test_clean_exact_checkpoint_and_explicit_approval_required(self):
        baseline=deepcopy(self.learning.state)
        for key,value in [('status','failed'),('status','running'),('resume_required',True),('unconfirmed_calls',1)]:
            self.learning.state={**baseline,key:value}
            with self.assertRaises(LearningTransportError):self.create()
        self.learning.state=baseline;self.learning.uncertain=['pending']
        with self.assertRaises(LearningTransportError):self.create()
        self.learning.uncertain=[]
        with self.assertRaises(LearningTransportError):self.create(expected_start_version_id='f'*64)
        with self.assertRaises(LearningTransportError):self.create(review={'reviewer':'x','decision':'automatic','reason':'x'})
        self.assertFalse(self.root.exists())

    def test_quality_review_binds_actual_response_sources_and_current_package(self):
        path=Path(self.bundles[0]['review_path']);original=json.loads(path.read_text())
        for altered in [dict(original,package_sha256='e'*64),
                        dict(original,axes={**original['axes'],'source_exactness':{'A':'pass','B':'fail'}})]:
            altered.pop('sha256');path.write_text(json.dumps(seal(altered)))
            with self.assertRaises(LearningTransportError):self.create()
        path.write_text(json.dumps(original))
        pp=Path(self.bundles[0]['package_path']);package=json.loads(pp.read_text())
        package['responses']['B']['notes'][0]['text']='Unreviewed replacement'
        package.pop('sha256');pp.write_text(json.dumps(seal(package)))
        with self.assertRaises(LearningTransportError):self.create()

    def test_exact_operational_completeness_wording_is_supported_not_prefix_guessed(self):
        path=Path(self.bundles[2]['review_path']);review=json.loads(path.read_text());review.pop('sha256')
        review['within_role_completeness']='No material omission identified for these operational lessons.'
        path.write_text(json.dumps(seal(review)))
        self.create()
        review['within_role_completeness']='No material omission identified, except several missing qualifications.'
        path.write_text(json.dumps(seal(review)))
        with self.assertRaises(LearningTransportError):self.create()

    def test_selection_is_explicit_history_and_advancing_prefix_is_valid(self):
        admission=self.create();anchor=self.learning.latest
        selected=self.store.select(self.learning,self.learning.plan_id,admission['sha256'],expected_start_version_id=anchor)
        self.assertEqual(self.store.resolve(self.learning,self.learning.plan_id),admission)
        self.learning.advance()
        self.assertEqual(self.store.resolve(self.learning,self.learning.plan_id),admission)
        self.assertTrue((self.root/'selections'/(selected['sha256']+'.json')).is_file())
        with self.assertRaises(LearningTransportError):
            self.store.select(self.learning,self.learning.plan_id,admission['sha256'],expected_start_version_id=self.learning.latest)

    def test_resolve_only_reopens_descendants_to_pinned_anchor(self):
        admission=self.create();anchor=self.learning.latest
        self.store.select(self.learning,self.learning.plan_id,admission['sha256'],expected_start_version_id=anchor)
        self.learning.version_reads=[]
        self.store.resolve(self.learning,self.learning.plan_id)
        self.assertEqual(self.learning.version_reads,[anchor])
        self.learning.advance();latest=self.learning.latest
        self.learning.version_reads=[]
        self.store.resolve(self.learning,self.learning.plan_id)
        self.assertEqual(self.learning.version_reads,[latest,anchor])
        changed=self.learning.versions[latest]
        changed['parent_version_id']=self.learning.versions[anchor]['parent_version_id']
        with self.assertRaisesRegex(LearningTransportError,'skips or repeats'):
            self.store.resolve(self.learning,self.learning.plan_id)

    def test_changed_evidence_or_plan_cannot_reopen_selected_admission(self):
        admission=self.create();self.store.select(self.learning,self.learning.plan_id,admission['sha256'],expected_start_version_id=self.learning.latest)
        path=Path(self.bundles[0]['review_path']);original=path.read_text()
        changed=json.loads(original);changed['limitations'].append('Changed');changed.pop('sha256')
        path.write_text(json.dumps(seal(changed)))
        with self.assertRaises(LearningTransportError):self.store.resolve(self.learning,self.learning.plan_id)
        path.write_text(original)
        self.learning.plan['roles'].append({'id':'other'})
        with self.assertRaises(LearningTransportError):self.store.resolve(self.learning,self.learning.plan_id)

    def test_pure_builder_preserves_ids_and_exact_source_with_reviewed_wire(self):
        admission=self.create();task=self.f.manifest['cases'][0]['original_task'];before=deepcopy(task)
        def builder(value):return {'model':admission['model_identity']['model_id'],'input':json.dumps(value),'store':False,'max_output_tokens':6000}
        result=build(task,admission,builder)
        self.assertEqual(task,before);self.assertEqual(result['original_task'],task)
        self.assertEqual(result['receipt']['original_task_sha256'],digest(task))
        self.assertEqual(result['receipt']['admission_sha256'],admission['sha256'])
        self.assertEqual(result['receipt']['receipt_sha256'],digest({k:v for k,v in result['receipt'].items() if k!='receipt_sha256'}))
        self.assertEqual(set(result['wire_task']['task']['context']['prior_note_ids']),set(task['context']['prior_note_ids']))
        self.assertEqual(result['wire_task']['task']['context']['complete_historical_reports'],task['context']['complete_historical_reports'])

    def test_mutating_wrong_model_or_missing_builder_fails(self):
        admission=self.create();task=self.f.manifest['cases'][0]['original_task']
        def mutate(value):value['changed']=True;return {'model':'test-model','input':json.dumps(value)}
        def wrong(value):return {'model':'different','input':json.dumps(value)}
        for builder in (None,mutate,wrong):
            with self.assertRaises(ValueError):build(task,admission,builder)

    def test_inference_options_are_pinned_to_benchmark_not_just_model_id(self):
        admission=self.create();task=self.f.manifest['cases'][0]['original_task']
        for change in ({'max_output_tokens':8000},{'reasoning':{'effort':'high'}},{'service_tier':'priority'}):
            def changed(value):
                return {'model':'test-model','input':json.dumps(value),'store':False,
                        'max_output_tokens':6000,**change}
            with self.assertRaisesRegex(LearningTransportError,'Provider options'):
                build(task,admission,changed)

    def test_benchmark_must_be_already_completed_exact_plan_sources(self):
        self.learning.plan['reports'][3]['report_sha256']='d'*64
        with self.assertRaisesRegex(LearningTransportError,'already-completed'):
            self.create()
        self.learning.plan['reports'][3]['report_sha256']=self.f.manifest['cases'][0]['source_reports'][0]['report_sha256']
        earlier=next(v for v in self.learning.versions.values() if len(v['processed_report_ids'])==3)
        self.learning.latest=earlier['version_id']
        self.learning.state.update(latest_version_id=self.learning.latest,completed_reports=3)
        with self.assertRaisesRegex(LearningTransportError,'already-completed'):
            self.create()

    def test_storage_rejects_symlink_and_tampering(self):
        admission=self.create();path=self.root/'admissions'/(admission['sha256']+'.json')
        path.write_text(path.read_text().replace('experimental_only": true','experimental_only": false'))
        with self.assertRaises(LearningTransportError):self.store.get(self.learning,admission['sha256'])
        link=self.f.f.root/'linked';link.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(LearningTransportError):LearningTransportStore(link)


if __name__=='__main__':unittest.main()
