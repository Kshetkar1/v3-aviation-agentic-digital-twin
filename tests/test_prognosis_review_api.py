"""Forecast review APIs preserve private outcomes and explicit version selection."""
from copy import deepcopy
import json
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests import test_prognosis_review as fixtures
seal = fixtures.seal


class PrognosisReviewAPITests(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.f = fixtures.PrognosisReviewTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        f = self.f
        f.study = seal({**{k:v for k,v in f.study.items() if k != 'config_sha256'},
                        'study_id':'1'*32, 'package_id':'fixture-package'}, 'config_sha256')
        self.sources = Mock()
        self.sources.manifest = {'manifest_sha256': f.study['dataset']['manifest_sha256']}
        self.sources.list_tasks.return_value = [{'task_id': f.source['task_id'], 'event_date':'2000-01-01'}]
        studies = Mock(); studies.get.side_effect = lambda _: deepcopy(f.study)
        for name, value in [('ROOT',f.root), ('RUN_LOCK',threading.Lock()),
                            ('study_store',lambda:studies), ('real_research_store',lambda _:self.sources),
                            ('prognosis_review_store',lambda:f.store)]:
            p=patch.object(server,name,value);p.start();self.addCleanup(p.stop)
        p=patch('v3.prognosis_review.review_source', return_value=f.source)
        p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)
        self.url='http://127.0.0.1:'+str(self.http.server_port)
        self.path='/api/studies/'+f.study['study_id']+'/prognosis-reviews'

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(3)

    def request(self,path,body=None,origin=None):
        headers={} if body is None else {'Content-Type':'application/json'}
        if origin:headers['Origin']=origin
        request=Request(self.url+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
        try:
            with urlopen(request,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as e:return e.code,json.load(e)

    def test_explicit_review_import_and_private_outcome_never_opened_in_get(self):
        f=self.f
        code, empty=self.request(self.path)
        self.assertEqual(code,200,empty);self.assertEqual(empty['records'],[])
        self.assertNotIn(f.early,json.dumps(empty))
        code,saved=self.request(self.path,{'task_id':f.source['task_id'],'payload':f.payload})
        self.assertEqual(code,201,saved);identity=saved['review_sha256']
        code, outcome=self.request(self.path.replace('/prognosis-reviews','/prognosis-outcomes'),
                                  {'review_id':identity,'payload':f.outcome})
        self.assertEqual(code,201,outcome);self.assertTrue(outcome['saved'])
        self.assertNotIn('observed',outcome)
        original=f.store._read
        def no_outcome(kind,record_id):
            self.assertNotEqual(kind,'outcomes')
            return original(kind,record_id)
        with patch.object(f.store,'_read',side_effect=no_outcome):
            code, listing=self.request(self.path)
            self.assertEqual(code,200,listing)
            code, selected=self.request(self.path+'?review_id='+identity)
            self.assertEqual(code,200,selected)
        self.assertEqual(selected['record']['observation_text'],f.early)
        for text in (f.later,f.followup,'PRIVATE_SCOPE','PRIVATE_TIMING','PRIVATE_OUTCOME'):
            self.assertNotIn(text,json.dumps([listing,selected,outcome]))

    def test_multiple_forecast_versions_do_not_duplicate_task_counts(self):
        f=self.f
        f.store.save_review(f.study,f.source,f.payload)
        second=deepcopy(f.payload);second['task']['observation_cutoff']='Another reviewed cutoff wording'
        f.store.save_review(f.study,f.source,second)
        path=self.path.replace('/prognosis-reviews','/evidence-reviews')
        code, listing=self.request(path)
        self.assertEqual(code,200,listing)
        self.assertEqual(listing['summary']['approved_tasks'],1)
        self.assertEqual(len(listing['tasks']),1)
        self.assertEqual(len(listing['forecast_reviews']),2)
        self.assertNotIn(f.early,json.dumps(listing))

    def test_lock_origin_selection_and_client_source_are_enforced(self):
        body={'task_id':self.f.source['task_id'],'payload':self.f.payload}
        with self.server.RUN_LOCK:self.assertEqual(self.request(self.path,body)[0],409)
        self.assertEqual(self.request(self.path,body,origin='https://not-local.example')[0],403)
        self.assertEqual(self.request(self.path,{**body,'source':self.f.source})[0],400)
        self.assertEqual(self.request(self.path+'?task_id='+self.f.source['task_id'])[0],404)
        bad=deepcopy(body);bad['payload']['task_id']='different-aircraft'
        self.assertEqual(self.request(self.path,bad)[0],400)

    def test_diagnosis_approval_cannot_be_used_for_prognosis(self):
        self.f.study['task_type']='diagnosis'
        self.assertEqual(self.request(self.path)[0],404)
        self.assertEqual(self.request(self.path,{'task_id':self.f.source['task_id'],'payload':self.f.payload})[0],400)
