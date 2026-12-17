"""Saved-run summaries keep clarified diagnosis results out of older totals."""
from copy import deepcopy
import json
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.request import urlopen

import server
from v3.evaluation_protocol import POSSIBLE_CAUSES_VERSION


class DiagnosisVersionSummaryAPITests(unittest.TestCase):
    def setUp(self):
        self.contracts = {}
        self.rows = []
        self.calls = []
        self.store = Mock()
        self.store.list_pairs.side_effect = lambda _:deepcopy(self.rows)
        self.store.get.side_effect = lambda identity:{'pair':{'contract':deepcopy(self.contracts[identity])}}
        def summarize(identities):
            versions={self.contracts[i].get('semantic_evaluator',{}).get('prompt_version') for i in identities}
            if POSSIBLE_CAUSES_VERSION in versions and len(versions)>1:
                raise ValueError('Cannot mix clarified and earlier results')
            self.calls.append(list(identities))
            return {'paired_events':len(identities)}
        self.store.summarize.side_effect=summarize
        studies=Mock();studies.get.return_value={'study_id':'study'}
        for name,value in [('study_store',lambda:studies),('paired_evaluation_store',lambda:self.store)]:
            change=patch.object(server,name,value);change.start();self.addCleanup(change.stop)
        self.http=server.make_server(0)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(3)

    def add(self,identity,version,*,evaluated=True):
        self.rows.append({'pair_id':identity,'locked':True,'evaluated':evaluated})
        self.contracts[identity]={'task_type':'diagnosis','target_id':'same-question','horizon':None,
            'cohort_disposition_id':'cohort','analysis_group':'primary',
            'semantic_evaluator':{'prompt_version':version},'evaluation_protocol':{'sha256':version+'-hash'}}

    def get(self):
        with urlopen('http://127.0.0.1:'+str(self.http.server_port)+'/api/studies/study/runs',timeout=5) as response:
            self.assertEqual(response.status,200)
            return json.load(response)

    def test_v4_and_earlier_results_have_separate_labeled_totals(self):
        self.add('old','paired_semantic_review_v3_rubric_bound')
        self.add('new',POSSIBLE_CAUSES_VERSION)
        self.add('other','paired_semantic_review_v2_blinded')
        before=deepcopy(self.contracts)
        with patch('v3.providers.LiveProviders',side_effect=AssertionError('No provider')):
            result=self.get()
        groups=result['summary']['groups'];self.assertEqual(len(groups),3)
        self.assertEqual({g['evaluation_method']['prompt_version'] for g in groups},
                         {POSSIBLE_CAUSES_VERSION,'paired_semantic_review_v3_rubric_bound','paired_semantic_review_v2_blinded'})
        self.assertTrue(all(g['results']['paired_events']==1 for g in groups))
        self.assertTrue(all(g['evaluation_method']['label'] for g in groups))
        self.assertEqual(self.contracts,before)
        self.assertTrue(all(len(ids)==1 for ids in self.calls))

    def test_old_only_summary_preserves_existing_shape_and_grouping(self):
        self.add('old1','paired_semantic_review_v3_rubric_bound')
        self.add('old2','paired_semantic_review_v2_blinded')
        result=self.get()
        self.assertEqual(len(result['summary']['groups']),1)
        self.assertEqual(result['summary']['groups'][0]['results']['paired_events'],2)
        self.assertNotIn('evaluation_method',result['summary']['groups'][0])
        self.assertEqual(self.calls,[['old1','old2']])

    def test_pending_v4_does_not_change_completed_legacy_summary(self):
        self.add('old','paired_semantic_review_v3_rubric_bound')
        self.add('new',POSSIBLE_CAUSES_VERSION,evaluated=False)
        result=self.get()
        self.assertEqual(result['summary']['pending_pairs'],1)
        self.assertNotIn('evaluation_method',result['summary']['groups'][0])
        self.assertEqual(self.calls,[['old']])
