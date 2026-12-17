"""Unavailable inputs retain task/event/group denominators, never fake scores."""
from copy import deepcopy
from pathlib import Path
import unittest
from tests import test_study_reports as fixtures
from tests.test_study_runner import plan
from tests.test_study_input_unavailable import unavailable
from v3.model_contracts import digest
from v3.study_runner import StudyRunner
from v3.study_reports import study_evidence_bundle, render_study_report, StudyReportError


def seal(value,key):return {**value,key:digest(value)}


class InputAvailabilityReportTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.StudyReportTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.study=deepcopy(self.fixture.study)
        self.study['package_id']='fixture-package'
        self.study['dataset'].update(manifest_sha256='a'*64,cohort_sha256='b'*64)
        self.study.pop('config_sha256');self.study=seal(self.study,'config_sha256')

    def execution(self,group='primary'):
        value=plan('live');value['study_id']=self.study['study_id'];value['learning_reports']=[]
        first=unavailable(value['tasks'][0],'<script>Unavailable source</script>')
        second=deepcopy(first);second.update(task_id='task-2',case_id='case-2')
        second['input_disposition']['reason_code']='source_binding_unresolved'
        value['tasks']=[first,second]
        selection=seal({'cohort_disposition_id':'c'*64,'analysis_group':group,'package_id':'fixture-package',
                        'package_manifest_sha256':'a'*64,'cohort_sha256':'b'*64,
                        'task_ids':['task-1','task-2'],'event_ids':['new-1']},'selection_sha256')
        value['shared_settings'].update(cohort_disposition_id='c'*64,analysis_group=group,cohort_selection=selection)
        value['frozen']['shared_settings_sha256']=digest(value['shared_settings'])
        runner=StudyRunner(Path(self.fixture.temp.name)/group)
        record=runner.prepare(value);identity=record['sha256']
        def forbidden(*a,**k):raise AssertionError('No source/model/evaluation callback is allowed')
        for _ in value['tasks']:
            state=runner.run_step(identity,learning_step=forbidden,predictor=forbidden,
                reference_loader=forbidden,readiness=forbidden)
        binding=seal({'plan_id':identity,'study_id':self.study['study_id'],
                      'study_config_sha256':self.study['config_sha256'],'cohort_selection':selection},'sha256')
        return {'plan':record,'binding':binding,'state':state,'pairs':[],'tables':[],'admissions':[]}

    def bundle(self,values):
        return study_evidence_bundle(self.study,[],[],self.fixture.readiness,executions=values)

    def test_same_event_two_unavailable_tasks_keep_denominators_without_failures_or_scores(self):
        execution=self.execution();original=deepcopy(execution);result=self.bundle([execution]);group=result['executions'][0]
        counts=group['counts'];self.assertEqual(counts['planned_tasks'],2);self.assertEqual(counts['planned_events'],1)
        self.assertEqual(counts['not_run_input_unavailable_tasks'],2);self.assertEqual(counts['runnable_input_tasks'],0)
        self.assertEqual(group['input_availability']['planned_counts_by_reason'],{'no_usable_observations':1,'source_binding_unresolved':1})
        self.assertEqual(group['input_availability']['not_run_counts_by_reason'],{'no_usable_observations':1,'source_binding_unresolved':1})
        self.assertEqual(counts['saved_pairs'],0);self.assertEqual(counts['pending_pairs'],0)
        self.assertEqual(counts['failed_predictions'],{'without_history':0,'with_history':0})
        self.assertEqual(sum(sum(v.values()) for v in counts['categories'].values()),0)
        clusters=group['event_clusters'];self.assertEqual(clusters['planned_task_denominator'],2)
        self.assertEqual(clusters['planned_event_denominator'],1);self.assertEqual(clusters['missing_planned_tasks'],0)
        self.assertEqual(clusters['events_with_all_inputs_unavailable'],1)
        self.assertEqual(group['counts']['descriptive_paired_outcomes']['saved_pair_denominator'],0)
        self.assertEqual(execution,original)
        html=render_study_report(self.study,[],[],self.fixture.readiness,'p4',executions=[execution])
        self.assertIn('Not run: input unavailable',html);self.assertIn('&lt;script&gt;Unavailable',html)
        self.assertNotIn('<script>',html)
        self.assertIn('Source cannot be confidently matched to this event or aircraft',html)

    def test_group_counts_are_separate_and_repeated_export_does_not_duplicate(self):
        groups=[self.execution('primary'),self.execution('flagged_sensitivity')]
        first=self.bundle(groups);again=self.bundle(groups)
        self.assertEqual(first,again)
        for name in ('primary','flagged_sensitivity'):
            self.assertEqual(len(first['analysis_groups'][name]['executions']),1)
            self.assertEqual(first['analysis_groups'][name]['executions'][0]['counts']['not_run_input_unavailable_tasks'],2)
        self.assertEqual(first['counts']['saved_pairs'],0)

    def test_missing_duplicate_or_swapped_receipt_rejected_even_with_resealed_state(self):
        original=self.execution()
        for change in ('missing','duplicate','wrong_reason','wrong_group'):
            with self.subTest(change=change):
                altered=deepcopy(original);state=altered['state']
                if change=='missing':state['input_dispositions'].pop()
                elif change=='duplicate':state['input_dispositions'].append(deepcopy(state['input_dispositions'][0]))
                elif change=='wrong_reason':state['input_dispositions'][0]['reason']='A made-up reason'
                else:state['input_dispositions'][0]['analysis_group']='flagged_sensitivity'
                state.pop('checkpoint_sha256');altered['state']=seal(state,'checkpoint_sha256')
                with self.assertRaises(StudyReportError):self.bundle([altered])
