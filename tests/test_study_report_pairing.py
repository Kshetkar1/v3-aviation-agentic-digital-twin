"""Descriptive paired counts and event clusters from invented saved outputs."""
from copy import deepcopy
import json
from unittest import TestCase

from tests import test_study_reports as fixtures
from v3.study_reports import _paired_outcomes, _event_cluster_summary, _saved_pairs, study_evidence_bundle, render_study_report, StudyReportError
from v3.real_cohort import digest


def pair(identity,baseline,history,*,verified=True,missing=None,task=None):
    predictions={'without_history':{'status':'completed'},'with_history':{'status':'completed'}}
    if missing:predictions.pop(missing)
    return {'pair_id':identity,'contract':{'case_id':task or identity},'predictions':predictions,
            'evaluation_verified':verified,'evaluation':{'scores':{
                'without_history':{'category':baseline},'with_history':{'category':history}}}}


class DescriptivePairTests(TestCase):
    def test_strict_paired_categories_never_award_partial_credit(self):
        rows=[pair('both','correct','correct'),pair('history','incorrect','correct'),
              pair('baseline','correct','unanswered'),pair('neither','partly_correct','partly_correct')]
        result=_paired_outcomes(rows)
        self.assertEqual(result['counts'],{'both_correct':1,'history_only_correct':1,'baseline_only_correct':1,
            'neither_correct':1,'unresolved':0,'unscorable':0,'missing':0})
        self.assertEqual(result['saved_pair_denominator'],4)
        self.assertEqual(result['partly_correct_by_arm'],{'without_history':1,'with_history':1})
        self.assertEqual(rows[-1]['evaluation']['scores']['with_history']['category'],'partly_correct')
        self.assertNotIn('0.5',json.dumps(result))

    def test_missing_then_pending_then_unscorable_precedence_is_explicit(self):
        rows=[pair('missing','correct','unscorable',missing='without_history'),
              pair('unverified','correct','unscorable',verified=False),
              pair('unscorable','pending_review','unscorable'),pair('pending','pending_review','correct')]
        original=deepcopy(rows);result=_paired_outcomes(rows)
        self.assertEqual([r['outcome'] for r in result['pairs']],['missing','unresolved','unscorable','unresolved'])
        self.assertEqual(result['counts']['both_correct'],0);self.assertEqual(rows,original)

    def test_two_aircraft_keep_two_tasks_in_one_event_without_event_score(self):
        tasks=[{'task_id':'aircraft-a','event_id':'collision'},{'task_id':'aircraft-b','event_id':'collision'},
               {'task_id':'another-task','event_id':'another-event'}]
        rows=[pair('first','correct','incorrect',task='aircraft-a'),pair('second','incorrect','correct',task='aircraft-b')]
        result=_event_cluster_summary(tasks,rows)
        self.assertEqual(result['planned_task_denominator'],3)
        self.assertEqual(result['planned_event_denominator'],2)
        self.assertEqual(result['events_with_multiple_tasks'],1)
        self.assertEqual(result['missing_planned_tasks'],1)
        collision=next(e for e in result['events'] if e['event_id']=='collision')
        self.assertEqual(collision['planned_task_count'],2);self.assertEqual(collision['saved_pair_count'],2)
        self.assertEqual(collision['task_pair_outcomes']['counts']['history_only_correct'],1)
        self.assertNotIn('event_accuracy',json.dumps(result));self.assertNotIn('p_value',json.dumps(result))

    def test_duplicate_task_pairs_and_unmapped_results_are_visible(self):
        tasks=[{'task_id':'a','event_id':'event'}]
        result=_event_cluster_summary(tasks,[pair('one','correct','correct',task='a'),
            pair('two','incorrect','correct',task='a'),pair('outside','correct','incorrect',task='unknown')])
        self.assertEqual(result['tasks_with_multiple_pairs'],['a'])
        self.assertEqual(result['unmapped_pair_ids'],['outside'])
        self.assertEqual(result['events'][0]['saved_pair_count'],2)

    def test_explicit_case_mapping_is_used_only_when_unambiguous(self):
        tasks=[{'task_id':'task-a','case_id':'case-a','event_id':'event'}]
        result=_event_cluster_summary(tasks,[pair('saved','correct','correct',task='case-a')])
        self.assertEqual(result['events'][0]['task_pairs'],{'task-a':['saved']})
        tasks.append({'task_id':'task-b','case_id':'case-a','event_id':'event'})
        self.assertEqual(_event_cluster_summary(tasks,[pair('saved','correct','correct',task='case-a')])['unmapped_pair_ids'],['saved'])


class ExecutionPairReportTests(TestCase):
    def test_duplicate_pair_ids_cannot_inflate_any_denominator(self):
        f=fixtures.StudyReportExecutionTests();f.setUp();self.addCleanup(f.doCleanups)
        view=f.view()
        with self.assertRaisesRegex(StudyReportError,'Unassigned results'):
            study_evidence_bundle(f.study,[],[view,deepcopy(view)],f.readiness)
        service,record,binding=f.execution('duplicates')
        for duplicate_in in ('pairs','checkpoint'):
            state=service.runner.status(record['sha256'])
            state['pair_ids']=[f.pair['pair_id']]*(2 if duplicate_in=='checkpoint' else 1)
            state=service.runner._persist(state)
            group={'plan':record,'binding':binding,'state':state,
                'pairs':[view,deepcopy(view)] if duplicate_in=='pairs' else [view],'tables':[],'admissions':[]}
            with self.subTest(duplicate_in=duplicate_in),self.assertRaisesRegex(StudyReportError,'unique saved pair IDs'):
                study_evidence_bundle(f.study,[],[],f.readiness,executions=[group])

    def test_execution_versions_keep_their_own_paired_denominators(self):
        f=fixtures.StudyReportExecutionTests();f.setUp();self.addCleanup(f.doCleanups)
        view=f.view();groups=[]
        for label in ('earlier','later'):
            service,record,binding=f.execution(label)
            state=service.runner.status(record['sha256']);state['pair_ids']=[f.pair['pair_id']]
            state=service.runner._persist(state)
            groups.append({'plan':record,'binding':binding,'state':state,'pairs':[view],'tables':[],'admissions':[]})
        bundle=study_evidence_bundle(f.study,[],[],f.readiness,executions=groups)
        self.assertEqual([g['counts']['descriptive_paired_outcomes']['saved_pair_denominator'] for g in bundle['executions']],[1,1])
        self.assertNotEqual(bundle['executions'][0]['execution_id'],bundle['executions'][1]['execution_id'])
        self.assertNotIn('descriptive_paired_outcomes',bundle['counts'])
        html=render_study_report(f.study,[],[],f.readiness,'p4',executions=groups)
        self.assertIn('Same-event aircraft tasks',html)


class AdjudicatedPairReportTests(TestCase):
    def setUp(self):
        self.fixture=fixtures.StudyReportTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.fixture.view()

    def bundle(self,view):
        return study_evidence_bundle(self.fixture.study,[],[view],self.fixture.readiness)

    def test_verified_adjudication_changes_comparison_preserving_original(self):
        record=self.fixture.store.adjudicate(self.fixture.pair['pair_id'],'with_history','correct','Reviewed exact answer meaning.','Offline reviewer')
        view=_saved_pairs(self.fixture.store,[self.fixture.pair['pair_id']])[0]
        bundle=self.bundle(view);evaluation=bundle['pairs'][0]['evaluation']
        # This fixture creates a new completed prose answer without a mapped
        # leading target; its original score is pending, not a missing answer.
        self.assertEqual(evaluation['scores']['with_history']['category'],'pending_review')
        self.assertEqual(evaluation['effective_scores']['with_history']['category'],'correct')
        self.assertEqual(evaluation['adjudications'][0]['adjudication_sha256'],record['adjudication_sha256'])
        self.assertEqual(evaluation['score_basis'],'verified_adjudications_applied')
        self.assertEqual(bundle['counts']['categories']['with_history']['correct'],1)
        self.assertEqual(bundle['counts']['failed_predictions']['without_history'],1)
        outcome=_paired_outcomes(bundle['pairs'])
        self.assertEqual(outcome['counts']['history_only_correct'],1)

    def test_bad_or_cross_evaluation_receipt_is_rejected(self):
        self.fixture.store.adjudicate(self.fixture.pair['pair_id'],'with_history','correct','Reviewed.','Offline reviewer')
        original=_saved_pairs(self.fixture.store,[self.fixture.pair['pair_id']])[0]
        for kind in ('tampered','cross_pair','cross_evaluation'):
            view=deepcopy(original);record=view['adjudications'][0]
            if kind=='tampered':record['category']='incorrect'
            if kind=='cross_pair':record['pair_id']='f'*32
            if kind=='cross_evaluation':record['evaluation_sha256']='e'*64
            if kind!='tampered':record['adjudication_sha256']=digest({k:v for k,v in record.items() if k!='adjudication_sha256'})
            with self.subTest(kind=kind),self.assertRaises(StudyReportError):self.bundle(view)

    def test_supplied_effective_scores_are_not_trusted(self):
        view=_saved_pairs(self.fixture.store,[self.fixture.pair['pair_id']])[0]
        view['effective_scores']={'with_history':{'category':'correct'}}
        result=self.bundle(view)['pairs'][0]['evaluation']
        self.assertEqual(result['effective_scores']['with_history']['category'],'pending_review')
        self.assertEqual(result['score_basis'],'original_evaluation')

    def test_latest_verified_receipt_applies_without_editing_prior_receipts(self):
        first=self.fixture.store.adjudicate(self.fixture.pair['pair_id'],'with_history','correct','Earlier review.','Offline reviewer')
        self.fixture.store.adjudicate(self.fixture.pair['pair_id'],'with_history','incorrect','Corrected review.','Offline reviewer')
        result=self.bundle(_saved_pairs(self.fixture.store,[self.fixture.pair['pair_id']])[0])['pairs'][0]['evaluation']
        self.assertEqual(result['effective_scores']['with_history']['category'],'incorrect')
        self.assertIn(first,result['adjudications'])
        self.assertEqual(result['scores']['with_history']['category'],'pending_review')
