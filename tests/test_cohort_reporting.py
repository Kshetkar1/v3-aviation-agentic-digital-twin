"""Primary and quarantined sensitivity reporting use invented saved objects."""
from copy import deepcopy
from pathlib import Path

from tests.test_study_reports import StudyReportTests, sealed
from tests.test_study_runner import plan
from v3.study_runner import StudyRunner
from v3.study_reports import study_evidence_bundle, render_study_report, StudyReportError
from v3.real_cohort import digest


class CohortReportTests(StudyReportTests):
    def setUp(self):
        super().setUp()
        self.study.pop('config_sha256')
        self.study['package_id']='a'*32
        self.study['dataset'].update(manifest_sha256='b'*64,cohort_sha256='c'*64)
        self.study=sealed(self.study,'config_sha256')

    def execution_group(self, group):
        task_id='fixture-'+group
        selection=sealed({'cohort_disposition_id':'d'*64,'analysis_group':group,
            'package_id':self.study['package_id'],'package_manifest_sha256':'b'*64,'cohort_sha256':'c'*64,
            'task_ids':[task_id],'event_ids':['event-'+group],'task_count':1,'event_count':1},'selection_sha256')
        p=plan();p['study_id']=self.study['study_id']
        p['tasks'][0].update(task_id=task_id,case_id=task_id,event_id='event-'+group)
        p['shared_settings'].update(cohort_disposition_id='d'*64,analysis_group=group,cohort_selection=selection)
        p['frozen']['shared_settings_sha256']=digest(p['shared_settings'])
        runner=StudyRunner(Path(self.temp.name).resolve()/group)
        saved=runner.prepare(p)
        self.contract={**self.contract,'case_id':task_id,'cohort_disposition_id':'d'*64,'analysis_group':group}
        self.pair=self.store.create(self.contract)
        pair=self.view()
        state=runner.status(saved['sha256']);state['pair_ids']=[pair['pair']['pair_id']]
        state=runner._persist(state)
        binding=sealed({'plan_id':saved['sha256'],'study_id':self.study['study_id'],
            'study_config_sha256':self.study['config_sha256'],'cohort_selection':selection},'sha256')
        return {'plan':saved,'binding':binding,'state':state,'pairs':[pair],'tables':[],'admissions':[]}

    def test_primary_and_flagged_results_keep_separate_denominators(self):
        primary=self.execution_group('primary');flagged=self.execution_group('flagged_sensitivity')
        bundle=study_evidence_bundle(self.study,[],[],self.readiness,executions=[primary,flagged])
        self.assertEqual(bundle['counts']['saved_pairs'],0)
        for name in ('primary','flagged_sensitivity'):
            groups=bundle['analysis_groups'][name]['executions']
            self.assertEqual(len(groups),1)
            self.assertEqual(groups[0]['counts']['saved_pairs'],1)
        html=render_study_report(self.study,[],[],self.readiness,'p4',executions=[primary,flagged])
        self.assertIn('not confirmed leakage',html)
        self.assertIn('never pooled',html)

    def test_wrong_group_pair_or_task_cannot_be_reported_as_primary(self):
        primary=self.execution_group('primary');flagged=self.execution_group('flagged_sensitivity')
        mixed=deepcopy(primary);mixed['pairs']=flagged['pairs']
        mixed['state']['pair_ids']=flagged['state']['pair_ids']
        mixed['state']=sealed({k:v for k,v in mixed['state'].items() if k!='checkpoint_sha256'},'checkpoint_sha256')
        with self.assertRaises(StudyReportError):
            study_evidence_bundle(self.study,[],[],self.readiness,executions=[mixed])
        invalid=deepcopy(primary)
        invalid['binding']['cohort_selection']['analysis_group']='flagged_sensitivity'
        invalid['binding']=sealed({k:v for k,v in invalid['binding'].items() if k!='sha256'},'sha256')
        with self.assertRaises(StudyReportError):
            study_evidence_bundle(self.study,[],[],self.readiness,executions=[invalid])

    def test_unassigned_grouped_pair_never_enters_legacy_or_primary_totals(self):
        flagged=self.execution_group('flagged_sensitivity')
        bundle=study_evidence_bundle(self.study,[],flagged['pairs'],self.readiness)
        self.assertEqual(bundle['counts']['saved_pairs'],0)
        self.assertEqual(bundle['analysis_groups']['primary']['unassigned_pairs'],[])
        self.assertEqual(bundle['analysis_groups']['flagged_sensitivity']['unassigned_pairs'][0]['counts']['saved_pairs'],1)
