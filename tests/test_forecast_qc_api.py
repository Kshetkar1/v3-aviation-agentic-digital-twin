"""Forecast QC HTTP routes release only locked, evaluated opaque packets."""
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from tests import test_prognosis_qc as fixtures

class ForecastQCAPI(unittest.TestCase):
    def setUp(self):
        import server
        self.server=server;self.f=fixtures.ForecastQCTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.store=self.f.store
        self.study_id=self.store.get(self.f.pid)['pair']['contract']['study_id']
        for name,value in [('RUN_LOCK',threading.Lock()),('paired_evaluation_store',lambda:self.store),
                           ('study_store',lambda:SimpleNamespace(get=lambda _: {'study_id':self.study_id}))]:
            p=patch.object(server,name,value);p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
        self.base='http://127.0.0.1:'+str(self.http.server_port)
        self.path='/api/studies/'+self.study_id+'/runs/'+self.f.pid

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(3)

    def request(self,path,body=None):
        req=Request(self.base+path,data=None if body is None else json.dumps(body).encode(),headers={} if body is None else {'Content-Type':'application/json'})
        try:
            with urlopen(req,timeout=5) as r:return r.status,json.load(r)
        except HTTPError as e:return e.code,json.load(e)

    def test_forecast_packet_review_and_explicit_adjudication(self):
        self.assertEqual(self.request(self.path+'/qc-packet')[0],404)
        packet=self.f.ready()
        code,listing=self.request('/api/studies/'+self.study_id+'/qc-pairs')
        self.assertEqual(code,200)
        row=next(r for r in listing['runs'] if r['pair_id']==self.f.pid)
        self.assertTrue(row['qc_supported'])
        self.assertEqual(row['qc_protocol'],'paired_prognosis_semantic_v1')
        self.assertNotIn(self.f.f.ref['text'],json.dumps(listing))
        code,loaded=self.request(self.path+'/qc-packet')
        self.assertEqual(code,200);self.assertEqual(loaded,packet)
        self.assertEqual(loaded['kind'],'blinded_prognosis_qc_packet')
        for label in ('with_history','without_history'):self.assertNotIn(label,json.dumps(loaded))
        body={'packet_sha256':packet['packet_sha256'],'reviewer':self.f.reviewer,'response':self.f.response(packet)}
        code,saved=self.request(self.path+'/qc-reviews',body)
        self.assertEqual(code,201,saved);self.assertEqual(saved['schema_version'],2)
        self.assertIsNone(self.store.reviewed_evaluation(self.f.pid)['qc_adjudication_sha256'])
        code,adjudicated=self.request(self.path+'/qc-adjudications',{**body,'review_ids':[saved['qc_sha256']],'reason':'Reviewed forecast wording and unchanged probability.'})
        self.assertEqual(code,201,adjudicated)
        self.assertEqual(self.store.evaluation(self.f.pid),self.f.original)
        self.assertEqual(self.store.reviewed_evaluation(self.f.pid)['qc_adjudication_sha256'],adjudicated['qc_sha256'])

    def test_wrong_study_and_active_work_cannot_save(self):
        packet=self.f.ready();body={'packet_sha256':packet['packet_sha256'],'reviewer':self.f.reviewer,'response':self.f.response(packet)}
        with self.server.RUN_LOCK:self.assertEqual(self.request(self.path+'/qc-reviews',body)[0],409)
        self.assertEqual(self.request(self.path.replace('/'+self.study_id+'/','/wrong/')+'/qc-reviews',body)[0],400)
