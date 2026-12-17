"""Local explicit review/recovery actions; fake services make no provider calls."""
import json
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from tests import test_observation_review as observation_fixture
from v3.observation_review import prepare_review_sources


class Routes(unittest.TestCase):
    def setUp(self):
        import server
        self.server=server
        self.obs=observation_fixture.ObservationSourceReviewTests();self.obs.setUp();self.addCleanup(self.obs.doCleanups)
        prepare_review_sources(self.obs.store,self.obs.fixture.database)
        self.calls=[];outer=self
        class Fake:
            def prepare_recovery(self,p,a):outer.calls.append(('prepare',p,a));return {'sha256':'b'*64,'max_new_provider_calls':5}
            def get_recovery(self,p,a):outer.calls.append(('get',p,a));return {'sha256':a,'readiness':{'ready':True}}
            def recover(self,p,a,acknowledge_unknown=False):outer.calls.append(('recover',p,a,acknowledge_unknown));return {'attempt_id':'c'*32,'active':True}
        for target,value in [('server.real_research_store',lambda _:self.obs.store),('server.typed_pilot_service',lambda:Fake()),('server.RUN_LOCK',threading.Lock())]:
            p=patch(target,value);p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
        self.url='http://127.0.0.1:'+str(self.http.server_port)
    def close(self):self.http.shutdown();self.http.server_close();self.thread.join(3)
    def request(self,path,body=None,origin=None):
        h={} if body is None else {'Content-Type':'application/json'}
        if origin:h['Origin']=origin
        r=Request(self.url+path,data=None if body is None else json.dumps(body).encode(),headers=h)
        try:
            with urlopen(r,timeout=5) as x:return x.status,json.load(x)
        except HTTPError as x:return x.code,json.load(x)
    def test_source_overlay_requires_explicit_review_and_preserves_legacy(self):
        base='/api/real-research/'+'a'*32+'/tasks/'+self.obs.task
        code,source=self.request(base+'/review-source');self.assertEqual(code,200)
        self.assertEqual(self.obs.store.summary()['counts']['approved_test_tasks'],0)
        review=self.obs.review(source)
        with self.server.RUN_LOCK:self.assertEqual(self.request(base+'/review',review)[0],409)
        self.assertEqual(self.request(base+'/review',review,origin='https://other.example')[0],403)
        code,approved=self.request(base+'/review',review);self.assertEqual(code,200,approved)
        self.assertEqual(approved['observation_text'],'Observed vibration.\n\nReported noise.')
    def test_recovery_preparation_never_starts_and_start_requires_ack(self):
        base='/api/typed-pilots/'+'a'*64
        self.assertEqual(self.request(base+'/attempts/'+'c'*32+'/prepare-recovery',{})[0],200)
        self.assertEqual([c[0] for c in self.calls],['prepare'])
        path=base+'/recoveries/'+'b'*64
        self.assertEqual(self.request(path)[0],200)
        for body in ({},{'acknowledge_unknown':False},{'acknowledge_unknown':True,'override':True}):
            self.assertEqual(self.request(path+'/start',body)[0],400)
        self.assertEqual(self.request(path+'/start',{'acknowledge_unknown':True},origin='https://other.example')[0],403)
        self.assertFalse(any(c[0]=='recover' for c in self.calls))
        self.assertEqual(self.request(path+'/start',{'acknowledge_unknown':True})[0],202)
        self.assertEqual(self.calls[-1],('recover','a'*64,'b'*64,True))

if __name__=='__main__':unittest.main()
