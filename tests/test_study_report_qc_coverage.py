"""Descriptive QC counts preserve actual evaluation and review states."""
from copy import deepcopy
import unittest
from tests import test_evaluation_protocol as fixtures
from v3.paired_evaluation import ARMS
from v3.study_reports import _pair, _counts, render_study_report
from v3.model_contracts import digest


class QCCoverageReportTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.RubricBoundEvaluationTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.store=self.f.store

    def projection(self,pair_id):
        view=self.store.get(pair_id);view['lock_receipt']=self.store._locked(pair_id)[1]
        view['evaluation']=self.store.evaluation(pair_id)
        view['quality_control']=self.store.reviewed_evaluation(pair_id)['quality_control']
        return view,_pair(view,'fixture-study')

    def test_original_and_adjudicated_pairs_have_distinct_qc_counts(self):
        self.f.evaluate();first=self.f.pair['pair_id']
        contract=deepcopy(self.f.contract);contract['case_id']='second-invented-case'
        self.f.pair=self.f.fixture.pair=self.store.create(contract);second=self.f.pair['pair_id']
        for arm in ARMS:self.store.save_prediction(second,arm,self.f.fixture.prediction(arm,text=fixtures.ANSWER))
        self.f.evaluate()
        packet=self.store.export_qc_packet(second)
        response=self.f.response(packet)
        review=self.store.save_qc_review(second,packet['packet_sha256'],{'kind':'human','identity':'Independent reviewer'},response)
        views=[];pairs=[]
        for pid in (first,second):
            view,projection=self.projection(pid);views.append(view);pairs.append(projection)
        before=_counts(pairs)
        self.assertEqual(before['quality_control']['independent_review_pairs'],1)
        self.assertEqual(before['quality_control']['whole_pair_adjudicated_pairs'],0)
        self.assertEqual(before['quality_control']['pending_qc_pairs'],2)
        self.store.adjudicate_qc(second,packet['packet_sha256'],{'kind':'human','identity':'Adjudicator'},response,[review['qc_sha256']],'Exact source and both answers reviewed.')
        views=[];pairs=[]
        for pid in (first,second):
            view,projection=self.projection(pid);views.append(view);pairs.append(projection)
        after=_counts(pairs);coverage=after['quality_control']
        self.assertEqual({k:coverage[k] for k in ('evaluated_pairs','independent_review_pairs','whole_pair_adjudicated_pairs','pending_qc_pairs')},
            {'evaluated_pairs':2,'independent_review_pairs':1,'whole_pair_adjudicated_pairs':1,'pending_qc_pairs':1})
        self.assertEqual(coverage['research_review_status'],'pending_independent_qc')
        self.assertEqual(before['categories'],after['categories'],'Review agreement does not change scoring formulas.')
        unresolved=deepcopy(pairs[1])
        for score in unresolved['evaluation']['effective_scores'].values():score['category']='pending_review'
        pending=_counts([unresolved])['quality_control']
        self.assertEqual(pending['pending_qc_pairs'],0)
        self.assertEqual(pending['unresolved_review_pairs'],1)
        self.assertEqual(pending['research_review_status'],'pending_research_judgment')
        study={'study_id':'fixture-study','title':'Invented study','task_type':'diagnosis','question':fixtures.TASK['question']}
        study['config_sha256']=digest(study)
        html=render_study_report(study,[],views,{'study_id':'fixture-study'},part='p4')
        self.assertIn('Original automated scores are separate from reviewed effective scores',html)
        self.assertIn('pending_qc_pairs',html)
        self.assertEqual(_counts([])['quality_control']['evaluated_pairs'],0,'No pair exists for unavailable inputs.')

    def test_legacy_scores_are_not_retroactively_marked_pending_v3_qc(self):
        self.f.evaluate();view,projection=self.projection(self.f.pair['pair_id'])
        legacy=deepcopy(projection);legacy['contract'].pop('semantic_evaluator')
        coverage=_counts([legacy])['quality_control']
        self.assertEqual(coverage['evaluated_pairs'],1)
        self.assertEqual(coverage['legacy_qc_not_applicable_pairs'],1)
        self.assertEqual(coverage['pending_qc_pairs'],0)
