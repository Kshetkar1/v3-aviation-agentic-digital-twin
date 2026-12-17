"""HTTP lineage choices are explicit and do not duplicate source learning."""
from copy import deepcopy
import json
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from tests import test_learning_reuse as fixtures

class LearningReuseAPITests(unittest.TestCase):
    def setUp(self):
        import server
        self.server=server;self.f=fixtures.LearningReuseTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.learned=self.f.learn()
        for name,value in [('ROOT',self.f.root),('RUN_LOCK',threading.Lock()),
                           ('study_store',lambda:self.f.studies),('study_learning_store',lambda:self.f.store),
                           ('learning_reuse_store',lambda:self.f.reuse)]:
            p=patch.object(server,name,value);p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
        self.url='http://127.0.0.1:'+str(self.http.server_port)
        self.path='/api/studies/'+self.f.target['study_id']+'/learning-lineages'

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(3)

    def request(self,path,body=None,origin=None):
        headers={} if body is None else {'Content-Type':'application/json'}
        if origin:headers['Origin']=origin
        req=Request(self.url+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
        try:
            with urlopen(req,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as e:return e.code,json.load(e)

    def body(self):
        return {'source_plan_id':self.f.source_plan['plan_id'],'mode':'frozen_snapshot',
                'starting_version_id':self.learned['knowledge']['version_id']}

    def test_candidate_link_and_get_preserve_original_receipts_and_calls(self):
        hashes=self.f.hashes();calls=len(self.f.calls)
        code,listing=self.request(self.path)
        self.assertEqual(code,200,listing);self.assertEqual(len(listing['candidates']),1)
        self.assertNotIn('role_states',json.dumps(listing))
        code,saved=self.request(self.path,self.body());self.assertEqual(code,201,saved)
        code,reopened=self.request(self.path+'?lineage_id='+saved['sha256'])
        self.assertEqual(code,200,reopened);self.assertEqual(reopened['binding'],saved)
        self.assertEqual(self.f.hashes(),hashes);self.assertEqual(len(self.f.calls),calls)
        self.assertFalse(saved['copies_learning'])

    def test_lock_origin_and_invalid_binding_do_not_create_links(self):
        with self.server.RUN_LOCK:self.assertEqual(self.request(self.path,self.body())[0],409)
        self.assertEqual(self.request(self.path,self.body(),origin='https://not-local.example')[0],403)
        bad=self.body();bad['starting_version_id']='0'*64
        self.assertEqual(self.request(self.path,bad)[0],400)
        self.assertEqual(self.f.reuse.list_records(self.f.target['study_id']),[])

    def test_absent_settings_differ_from_unreadable_saved_settings(self):
        path='/api/studies/'+self.f.target['study_id']+'/execution-settings'
        code,result=self.request(path)
        self.assertEqual(code,404,result);self.assertEqual(result['settings_status'],'absent')
        file=self.f.root/'runtime/study_execution_settings'/(self.f.target['study_id']+'.json')
        file.parent.mkdir(parents=True,exist_ok=True);file.write_text('{bad json')
        code,result=self.request(path)
        self.assertEqual(code,409,result);self.assertEqual(result['settings_status'],'invalid')
