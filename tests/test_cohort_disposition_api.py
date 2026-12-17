"""Cohort disposition endpoints read only invented package metadata."""
import json
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import server
from tests.test_study_cohort import StudyCohortTests


class CohortDispositionAPITests(unittest.TestCase):
    setUp = StudyCohortTests.setUp

    def request(self, path, body=None):
        req=Request(self.base+path, data=None if body is None else json.dumps(body).encode(),
                    headers={} if body is None else {'Content-Type':'application/json'})
        try:
            with urlopen(req) as response:return response.status,json.load(response)
        except HTTPError as response:return response.code,json.load(response)

    def start(self):
        p=patch.object(server,'cohort_disposition_store',return_value=self.store)
        p.start();self.addCleanup(p.stop)
        p=patch('v3.providers.LiveProviders',side_effect=AssertionError('No provider call'))
        p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0)
        worker=threading.Thread(target=self.http.serve_forever,daemon=True);worker.start()
        self.addCleanup(lambda:(self.http.shutdown(),self.http.server_close(),worker.join(3)))
        self.base='http://127.0.0.1:'+str(self.http.server_port)

    def body(self):
        return {'package_id':self.package.name,'quarantined_event_ids':['event-8','event-9'],'review':self.review}

    def test_save_list_and_reopen_approved_disposition_without_exposing_answers(self):
        self.start()
        status,saved=self.request('/api/cohort-dispositions',self.body())
        self.assertEqual(status,201,saved)
        self.assertEqual(saved['counts']['primary_events'],1)
        self.assertEqual(saved['counts']['flagged_events'],2)
        status,listed=self.request('/api/cohort-dispositions?package_id='+self.package.name)
        self.assertEqual(status,200)
        self.assertEqual([r['sha256'] for r in listed['dispositions']],[saved['sha256']])
        status,reopened=self.request('/api/cohort-dispositions/'+saved['sha256'])
        self.assertEqual(status,200)
        self.assertEqual(reopened,saved)
        self.assertNotIn('PRIVATE_FIXTURE_CAUSE',json.dumps([saved,listed,reopened]))
        self.assertFalse(saved['observations_approved'])
        self.assertFalse(saved['models_approved'])

    def test_execution_lock_exact_flags_and_no_client_paths(self):
        self.start()
        server.RUN_LOCK.acquire()
        try:self.assertEqual(self.request('/api/cohort-dispositions',self.body())[0],409)
        finally:server.RUN_LOCK.release()
        wrong=self.body();wrong['quarantined_event_ids']=['event-8']
        self.assertEqual(self.request('/api/cohort-dispositions',wrong)[0],400)
        path=self.body();path['candidate_path']='/private/path'
        self.assertEqual(self.request('/api/cohort-dispositions',path)[0],400)
        self.assertEqual(self.request('/api/cohort-dispositions?package_id=invalid')[0],404)
        self.assertFalse(self.store.root.exists())

    def test_unconfirmed_write_is_sanitized_and_releases_lock(self):
        self.start()
        locked_when_responding=[]
        original_respond=server.Handler.respond
        def observe_response(handler,status,*args,**kwargs):
            if status==503:
                locked_when_responding.append(server.RUN_LOCK.locked())
            return original_respond(handler,status,*args,**kwargs)
        with patch.object(self.store,'create',side_effect=OSError('/private/secret/file')), \
             patch.object(server.Handler,'respond',observe_response):
            status,result=self.request('/api/cohort-dispositions',self.body())
        self.assertEqual(status,503)
        self.assertEqual(result['save_status'],'unconfirmed')
        self.assertNotIn('/private',json.dumps(result))
        self.assertEqual(locked_when_responding,[False])
        self.assertFalse(server.RUN_LOCK.locked())


if __name__=='__main__':unittest.main()
