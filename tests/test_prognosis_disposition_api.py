"""Forecast input-disposition HTTP tests use only isolated invented sources."""
from copy import deepcopy
import json
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server
from tests import test_prognosis_input_dispositions as fixtures
from v3.model_contracts import digest
from v3.observation_review import approve_review_source


class PrognosisDispositionAPITests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.PrognosisInputDispositionTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.store,self.source=self.f.store,self.f.source
        self.study_id=self.f.f.study['study_id'];self.task_id=self.f.f.fixture.task
        self.path='/api/studies/'+self.study_id+'/input-dispositions'
        for name,value in (('study_store',lambda:self.f.f.studies),
                           ('real_research_store',lambda _:self.source),
                           ('study_input_disposition_store',lambda:self.store)):
            p=patch.object(server,name,value);p.start();self.addCleanup(p.stop)
        p=patch('v3.providers.LiveProviders',side_effect=AssertionError('No provider construction during source review'))
        p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0)
        self.worker=threading.Thread(target=self.http.serve_forever,daemon=True);self.worker.start()
        self.base='http://127.0.0.1:'+str(self.http.server_port)
        self.addCleanup(self.close)

    def close(self):
        self.http.shutdown();self.http.server_close();self.worker.join(3)

    def request(self,body=None,path=None):
        req=Request(self.base+(path or self.path),data=None if body is None else json.dumps(body).encode(),
                    headers={} if body is None else {'Content-Type':'application/json'})
        try:
            with urlopen(req,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as response:return response.code,json.load(response)

    def body(self):return {'task_id':self.task_id,'review':deepcopy(self.f.review)}

    def assert_metadata_only(self,value):
        raw=json.dumps(value)
        for text in self.f.f.material['fields'].values():
            if text.strip():self.assertNotIn(text,raw)
        for key in ('fields','narr_accp','narr_accf','narr_cause','observation_text','forecast_event','observation_cutoff','task_contract'):
            self.assertNotIn('"'+key+'"',raw)

    def test_existing_diagnosis_approval_is_not_forecast_approval(self):
        approve_review_source(self.source,self.task_id,self.f.f.fixture.review(self.f.f.material))
        original=self.source.latest_review(self.task_id)
        direct=server.study_input_disposition_view(self.study_id)
        status,view=self.request()
        self.assertEqual(status,200);self.assertEqual(direct,view)
        row=next(t for t in view['tasks'] if t['task_id']==self.task_id)
        self.assertEqual(row['diagnosis_review_status'],'approved')
        self.assertEqual(row['review_status'],'unreviewed_forecast')
        self.assertEqual(view['records'],[]);self.assertEqual(view['provider_calls'],0)
        self.assert_metadata_only(view)
        status,record=self.request(self.body());self.assertEqual(status,201,record)
        self.assertEqual(record['schema_version'],2)
        self.assertEqual(self.source.latest_review(self.task_id),original)
        self.assert_metadata_only(record)

    def test_schema2_post_and_get_bind_intent_and_source_without_inventing_target(self):
        before=deepcopy(self.f.f.material)
        status,record=self.request(self.body());self.assertEqual(status,201,record)
        self.assertEqual(record['kind'],'reviewed_prognosis_input_disposition')
        self.assertEqual(record['task_type'],'prognosis')
        self.assertEqual(record['study_id'],self.study_id)
        self.assertEqual(record['study_config_sha256'],self.f.f.study['config_sha256'])
        self.assertEqual(record['question'],self.f.f.study['question'])
        self.assertEqual(record['forecast_horizon'],self.f.f.study['forecast_horizon'])
        self.assertEqual(record['source_identity'],before['source'])
        self.assertEqual(record['source_material_sha256'],before['sha256'])
        self.assertEqual(record['sha256'],digest({k:v for k,v in record.items() if k!='sha256'}))
        self.assertEqual(self.store.get(self.study_id,record['sha256']),record)
        status,view=self.request();self.assertEqual(status,200)
        self.assertEqual(view['records'],[{**record,'binding_status':'current'}])
        self.assert_metadata_only(view)
        self.assertFalse(list((self.source.directory/'reviews').glob('*/*.json')))

    def test_post_requires_explicit_review_current_source_and_no_added_target(self):
        variants=[]
        for change in ({'approved':False},{'approved':1},{'source_material_sha256':'f'*64},
                       {'reason_code':'no_usable_observations'},{'reason_code':'outcome_unavailable'},
                       {'reason':''},{'reviewer':''},{'forecast_event':'Made-up event'},
                       {'observation_cutoff':'Made-up cutoff'},{'task_contract':{}},
                       {'forecast_horizon':{'kind':'event','description':'Caller replacement'}}):
            body=self.body();body['review'].update(change);variants.append(body)
        body=self.body();body['extra_source_path']='/private/should-not-be-read';variants.append(body)
        body=self.body();body['task_id']='task-not-in-package';variants.append(body)
        for body in variants:
            with self.subTest(body=body):
                status,result=self.request(body);self.assertEqual(status,400,result)
        self.assertFalse(list(self.store.directory.glob('*.json')))
        self.assertEqual(self.request()[1]['records'],[])

    def test_revised_study_intent_marks_old_record_stale_not_current(self):
        status,record=self.request(self.body());self.assertEqual(status,201)
        self.f.f.study['forecast_horizon']['description']='A separately revised endpoint'
        self.f.f.study['config_sha256']=digest({k:v for k,v in self.f.f.study.items() if k!='config_sha256'})
        with self.assertRaises(ValueError):self.store.get(self.study_id,record['sha256'])
        status,view=self.request();self.assertEqual(status,200)
        self.assertEqual(view['records'][0]['binding_status'],'stale')
        self.assertEqual(view['records'][0]['forecast_horizon'],record['forecast_horizon'])
        self.assert_metadata_only(view)

    def test_execution_lock_and_invalid_query_make_no_record(self):
        server.RUN_LOCK.acquire()
        try:status,result=self.request(self.body())
        finally:server.RUN_LOCK.release()
        self.assertEqual(status,409,result)
        self.assertEqual(self.request(path=self.path+'?source=/private')[0],404)
        self.assertEqual(self.request(path='/api/studies/invalid/input-dispositions')[0],404)
        self.assertFalse(list(self.store.directory.glob('*.json')))
