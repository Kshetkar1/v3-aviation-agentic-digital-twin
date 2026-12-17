"""Approved group separation with invented metadata; no real report contents."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from v3.chronological_cohort import create_candidate
from v3.real_cohort import prepare,digest
from v3.real_research import prepare_package,_id
from v3.studies import StudyStore
from v3.study_learning import StudyLearningStore
from v3.study_service import StudyService,StudyServiceError
from v3.study_cohort import StudyCohortStore,StudyCohortError
from v3.execution_settings import ExecutionSettingsStore
from v3.model_service import ModelService
from v3.engine import ROLES


class StudyCohortTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
        rows=[{'ev_id':'event-'+str(i),'aircraft_key':key,'far_part':'121','event_type':'ACC','event_year':2000,
            'event_date':'2000-01-'+str(i+1).zfill(2),'source_archive':'Pre2008.zip','source_sha256':'a'*64,
            'narrative_presence':dict.fromkeys(('narr_accp','narr_accf','narr_cause'),True)}
            for i in range(10) for key in (['1','2'] if i==9 else ['1'])]
        self.candidate=create_candidate([{'event_id':r['ev_id'],'aircraft_key':r['aircraft_key'],'event_date':r['event_date'],'eligible':True} for r in rows],
            {'metadata_sha256':'a'*64,'eligibility_rule':'fixture','scope_label':'invented metadata'},
            [{'event_id':'event-'+str(i),'status':'pending','reviewer':None,'reasons':['Possible exposure, not confirmed leak']} for i in (8,9)])
        sources=[{'archive':name,'sha256':s*64,'listed_date':'fixture','bytes':1,'mdb_sha256':s*64} for name,s in [('Pre2008.zip','a'),('avall.zip','b')]]
        cohort=prepare({'schema_version':1,'sources':sources,'rows':rows},'cohort-fixture')
        all_events={e['ev_id']:e for part in cohort['partitions'].values() for e in part}
        cohort['partitions']={'historical_learning':[all_events['event-'+str(i)] for i in range(7)],
                              'shared_test':[all_events['event-'+str(i)] for i in range(7,10)]}
        cohort.pop('cohort_sha256');cohort['cohort_sha256']=digest(cohort)
        reports=[{**{k:r[k] for k in ('ev_id','aircraft_key','source_archive','source_sha256')},
            'narr_accp':'Invented current observation.','narr_accf':'Invented complete history.',
            'narr_cause':'PRIVATE_FIXTURE_CAUSE'} for r in rows]
        self.package=prepare_package(cohort,reports,self.root/'packages')
        candidate=self.package/'membership_candidate.json';candidate.write_text(json.dumps(self.candidate))
        manifest=json.loads((self.package/'manifest.json').read_text());manifest.pop('manifest_sha256')
        import hashlib
        manifest['files']['membership_candidate.json']=hashlib.sha256(candidate.read_bytes()).hexdigest()
        manifest['manifest_sha256']=digest(manifest);(self.package/'manifest.json').write_text(json.dumps(manifest))
        self.cohorts=self.root/'cohorts';(self.cohorts/'one').mkdir(parents=True)
        (self.cohorts/'one/cohort.json').write_text(json.dumps({'cohort':cohort}))
        self.store=StudyCohortStore(self.root/'dispositions',self.root/'packages',self.cohorts)
        self.review={'approved':True,'reviewer':'Fixture user approval','scope':'Keep flagged cases outside primary; not all flags are leaks.'}
        self.studies=StudyStore(self.root/'studies',self.root/'packages')
        self.study=self.studies.create({'title':'Fixture study','package_id':self.package.name,'task_type':'diagnosis',
                                       'question':'What is the cause?','forecast_horizon':None})
        self.rows=rows

    def create(self):return self.store.create(self.package.name,['event-8','event-9'],self.review)

    def test_immutable_overlay_preserves_all_originals_and_whole_events(self):
        before={str(p):p.read_bytes() for p in self.package.rglob('*.json')}
        record=self.create();self.assertEqual(record,self.create());self.assertEqual(record,self.store.get(record['sha256']))
        self.assertEqual(record['counts'],{'original_test_events':3,'original_test_tasks':4,'primary_events':1,'primary_tasks':1,'flagged_events':2,'flagged_tasks':3})
        self.assertEqual(record['groups']['primary']['event_ids'],['event-7'])
        self.assertEqual(record['membership']['counts']['pending_test_exposures'],0)
        self.assertEqual(record['membership']['counts']['quarantined_test_events'],2)
        self.assertEqual(record['membership']['events'][0]['group'],'learning')
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.package.rglob('*.json')})
        self.assertEqual(record['records_deleted'],0);self.assertFalse(record['observations_approved'])
        self.assertNotIn('PRIVATE_FIXTURE_CAUSE',json.dumps(record))
        self.assertEqual((self.store.root/(record['sha256']+'.json')).stat().st_mode&0o777,0o600)

    def test_exact_flags_approval_and_identity_are_required(self):
        for ids in (['event-8'],['event-7','event-8','event-9'],['event-8','event-8','event-9']):
            with self.assertRaises(StudyCohortError):self.store.create(self.package.name,ids,self.review)
        with self.assertRaises(StudyCohortError):self.store.create(self.package.name,['event-8','event-9'],{**self.review,'approved':False})
        with self.assertRaises(StudyCohortError):self.store.get('../outside')
        record=self.create();path=self.store.root/(record['sha256']+'.json')
        changed=deepcopy(record);changed['groups']['primary']['task_ids']=[];path.write_text(json.dumps(changed))
        with self.assertRaises(StudyCohortError):self.store.get(record['sha256'])

    def test_group_defaults_primary_and_rejects_forged_settings(self):
        record=self.create();models=ModelService(self.root/'models')
        settings=ExecutionSettingsStore(self.root/'settings',self.studies,models,cohorts=self.store)
        value={'mode':'offline','task_scope':'full_study','shared_references':[],
               'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64}
        saved=settings.save(self.study['study_id'],value)
        self.assertEqual(saved['settings']['analysis_group'],'primary')
        self.assertEqual(saved['stored_settings']['cohort_disposition_id'],record['sha256'])
        self.assertEqual(saved['settings']['cohort_selection']['task_count'],1)
        self.assertEqual(settings.get(self.study['study_id']),saved)
        value['cohort_selection']={**saved['settings']['cohort_selection'],'task_ids':['bad']}
        with self.assertRaises(ValueError):settings.save(self.study['study_id'],value)

    def test_service_filters_before_opening_reviews_and_binds_group(self):
        record=self.create();learning=StudyLearningStore(self.studies,self.root/'learning',self.cohorts)
        lp=learning.prepare(self.study['study_id'],ROLES,{'actor':'astra','provider':'fixture','model_id':'fixture'})
        event_by_task={_id('task',{k:r[k] for k in ('ev_id','aircraft_key','source_archive','source_sha256')}):r['ev_id']
                       for r in self.rows if r['ev_id'] in {'event-7','event-8','event-9'}}
        primary=set(record['groups']['primary']['task_ids']);opened=[]
        class Source:
            manifest=json.loads((self.package/'manifest.json').read_text())
            all_reviewed=False
            def list_tasks(s):return [{'task_id':t,'event_date':'2000-01-08','review_status':'approved' if s.all_reviewed or t in primary else 'unreviewed'} for t in event_by_task]
            def latest_review(s,t):
                opened.append(t)
                return {'approved':True,'review_sha256':'f'*64,'source':{'ev_id':event_by_task[t]},
                        'observation_text':'Invented current observation.','review':{'timing_basis':'Initial observation'}}
        source=Source();service=StudyService(self.root/'execution',self.studies,learning,source,cohorts=self.store)
        settings={'mode':'offline','task_scope':'full_study','shared_references':[],
                  'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64}
        saved=service.prepare(self.study['study_id'],lp['plan_id'],settings)
        self.assertEqual(set(opened),primary)
        self.assertEqual(len(saved['plan']['plan']['tasks']),1)
        self.assertEqual(saved['binding']['cohort_selection']['analysis_group'],'primary')
        self.assertEqual(saved['plan']['plan']['shared_settings']['cohort_disposition_id'],record['sha256'])
        with self.assertRaises(StudyServiceError):service.prepare(self.study['study_id'],lp['plan_id'],{**settings,'analysis_group':'flagged_sensitivity'})
        source.all_reviewed=True;flagged=service.prepare(self.study['study_id'],lp['plan_id'],{**settings,'analysis_group':'flagged_sensitivity'})
        self.assertEqual(len(flagged['plan']['plan']['tasks']),3)
        p=flagged['plan']['plan'];state={'frozen_history':{'knowledge_sha256':'a'*64,'table_sha256':None}}
        pair=service.runner.pairs.create(service.runner._pair_contract(p,state,p['tasks'][0]))
        self.assertEqual(pair['contract']['analysis_group'],'flagged_sensitivity')
        self.assertEqual(pair['contract']['cohort_disposition_id'],record['sha256'])
        self.assertNotEqual(saved['plan']['sha256'],flagged['plan']['sha256'])
        self.assertEqual(self.candidate['counts']['pending_test_exposures'],2)
        # Old ungrouped evidence remains readable, but starting it after the
        # approved separation must not silently restore the full test scope.
        old_plan=deepcopy(saved['plan']['plan'])
        for key in ('cohort_disposition_id','analysis_group','cohort_selection'):old_plan['shared_settings'].pop(key,None)
        old_plan['frozen']['shared_settings_sha256']=digest(old_plan['shared_settings'])
        old=service.runner.prepare(old_plan)
        old_binding={k:v for k,v in saved['binding'].items() if k not in ('sha256','cohort_selection')}
        old_binding['plan_id']=old['sha256'];old_binding['sha256']=digest(old_binding)
        service.io._write('bindings',old['sha256'],old_binding,immutable=True)
        self.assertEqual(service.status(old['sha256'])['plan_id'],old['sha256'])
        provider=Mock()
        with self.assertRaisesRegex(StudyServiceError,'predates'):
            service.run_step(old['sha256'],provider,budget=None,readiness=Mock())
        provider.complete.assert_not_called()

    def test_legacy_read_unchanged_but_new_save_binds_and_ambiguous_choice_blocks(self):
        settings=ExecutionSettingsStore(self.root/'settings',self.studies,ModelService(self.root/'models'),cohorts=self.store)
        value={'mode':'offline','task_scope':'full_study','shared_references':[],
               'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64}
        legacy=settings.save(self.study['study_id'],value)
        first=self.create()
        self.assertEqual(settings.get(self.study['study_id']),legacy,'Reading an old saved record must not rewrite its group')
        saved=settings.save(self.study['study_id'],value)
        self.assertEqual(saved['settings']['cohort_disposition_id'],first['sha256'])
        second=self.store.create(self.package.name,['event-8','event-9'],{**self.review,'scope':'Second explicit fixture review'})
        with self.assertRaisesRegex(ValueError,'Multiple approved'):
            settings.save(self.study['study_id'],value)
        self.assertEqual(settings.get(self.study['study_id']),saved)
        selected=settings.save(self.study['study_id'],{**value,'cohort_disposition_id':second['sha256']})
        self.assertEqual(selected['settings']['analysis_group'],'primary')


if __name__=='__main__':unittest.main()
