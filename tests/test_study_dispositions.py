"""Unavailable-input review uses invented source material and no model calls."""
from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests import test_observation_review as observation_fixtures
from v3.model_contracts import digest
from v3.observation_review import prepare_review_sources, approve_review_source
from v3.study_dispositions import StudyInputDispositionStore, StudyInputDispositionError


class StudyInputDispositionTests(TestCase):
    def setUp(self):
        self.fixture = observation_fixtures.ObservationSourceReviewTests(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.source = self.fixture.store
        prepare_review_sources(self.source, self.fixture.fixture.database)
        self.material = self.fixture.material()
        self.study = {"study_id":"d"*32,"package_id":self.source.manifest['package_id'],
                      "dataset":{"manifest_sha256":self.source.manifest['manifest_sha256']},
                      "question":"What explains the invented observation?","task_type":"diagnosis"}
        self.study['config_sha256'] = digest(self.study)
        self.studies = Mock(); self.studies.get.side_effect = lambda _:deepcopy(self.study)
        self.root = self.source.directory.parent/'dispositions'
        self.store = StudyInputDispositionStore(self.root,self.studies,lambda _:self.source)
        self.review = {'source_material_sha256':self.material['sha256'], 'status':'input_unavailable',
                       'reason_code':'no_usable_observations','reason':'Invented reviewer found no suitable input for this target.',
                       'reviewer':'Fixture reviewer','approved':True}

    def save(self, review=None):
        return self.store.save(self.study['study_id'],self.fixture.task,review or self.review)

    def test_saved_review_is_immutable_bound_metadata_without_activation(self):
        before = deepcopy(self.review)
        original_source = self.source._source
        def guarded(name):
            self.assertNotIn('evaluator',name)
            return original_source(name)
        with patch.object(self.source,'_source',side_effect=guarded), patch('v3.providers.urlopen',side_effect=AssertionError('No provider')):
            record = self.save()
            self.assertEqual(record,self.store.get(self.study['study_id'],record['sha256']))
            listing = self.store.list(self.study['study_id'])
        self.assertEqual(self.review,before)
        self.assertEqual(record['source_material_sha256'],self.material['sha256'])
        self.assertEqual(record['event_id'],self.material['source']['ev_id'])
        self.assertEqual(listing[0]['binding_status'],'current')
        self.assertNotIn('fields',record); self.assertNotIn('observation_text',record)
        self.assertNotIn('execution_settings',record)
        self.assertFalse(list((self.source.directory/'reviews').glob('*/*.json')))
        self.assertEqual(self.store._path(record['sha256']).stat().st_mode&0o777,0o600)
        second = self.save(); self.assertNotEqual(record['sha256'],second['sha256'])
        self.assertEqual(self.store.get(self.study['study_id'],record['sha256']),record)

    def test_explicit_review_and_only_supported_status_are_required(self):
        for changes in ({'approved':False},{'approved':1},{'status':'model_failed'},
                        {'status':'reference_unscorable'},{'reason_code':'other'}, {'reason_code':None}, {'reason_code':[]}, {'reason_code':True},
                        {'reason':''},{'reviewer':''},{'reason':'x'*4001},{'reviewer':'x'*201},
                        {'reason':'bad\x00control'},{'source_material_sha256':'wrong'}, {'extra':True}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.save({**self.review,**changes})
        self.assertFalse(list(self.root.glob('*.json')))

    def test_source_binding_reason_is_distinct_persistent_and_does_not_approve_input(self):
        legacy=self.save()
        record=self.save({**self.review,'reason_code':'source_binding_unresolved',
                          'reason':'The source aircraft identity conflicts with the assigned row.'})
        self.assertEqual(self.store.get(self.study['study_id'],record['sha256']),record)
        self.assertEqual({r['reason_code'] for r in self.store.list(self.study['study_id'])},
                         {'no_usable_observations','source_binding_unresolved'})
        self.assertEqual(self.store.get(self.study['study_id'],legacy['sha256'])['reason_code'],
                         'no_usable_observations')
        self.assertFalse(list((self.source.directory/'reviews').glob('*/*.json')))

    def test_source_and_study_identity_must_match(self):
        with self.assertRaises(ValueError):self.save({**self.review,'source_material_sha256':'f'*64})
        with self.assertRaises(ValueError):self.store.save('../study',self.fixture.task,self.review)
        with self.assertRaises(ValueError):self.store.save(self.study['study_id'],'../task',self.review)
        with self.assertRaises(ValueError):self.store.save(self.study['study_id'],'task-missing',self.review)
        original = self.study['config_sha256']; self.study['question']='Changed without rehash'
        with self.assertRaises(ValueError):self.save()
        self.study['config_sha256']=original

    def test_approved_observation_cannot_be_silently_replaced(self):
        record=self.save()
        approve_review_source(self.source,self.fixture.task,self.fixture.review(self.material))
        with self.assertRaisesRegex(ValueError,'already has an approved observation'):self.save()
        with self.assertRaises(ValueError):self.store.get(self.study['study_id'],record['sha256'])
        self.assertEqual(self.store.list(self.study['study_id'])[0]['binding_status'],'stale')

    def test_tamper_filename_swap_and_oversized_records_fail_closed(self):
        record=self.save();path=self.store._path(record['sha256']);original=path.read_bytes()
        changed=deepcopy(record);changed['reason']='Tampered';path.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):self.store.get(self.study['study_id'],record['sha256'])
        with self.assertRaises(ValueError):self.store.list(self.study['study_id'])
        path.write_bytes(original)
        self.store._path('f'*64).write_bytes(original)
        with self.assertRaises(ValueError):self.store.get(self.study['study_id'],'f'*64)
        path.write_text(' '*32001)
        with self.assertRaises(ValueError):self.store.get(self.study['study_id'],record['sha256'])

    def test_new_material_or_study_revision_invalidates_existing_record(self):
        record=self.save()
        self.study['question']='Revised question'; self.study.pop('config_sha256');self.study['config_sha256']=digest(self.study)
        with self.assertRaises(ValueError):self.store.get(self.study['study_id'],record['sha256'])
        self.assertEqual(self.store.list(self.study['study_id'])[0]['binding_status'],'stale')

    def test_source_material_tamper_and_symlink_paths_rejected(self):
        record=self.save()
        material_path=self.source.directory/'review_sources/material'/self.fixture.task/(self.material['sha256']+'.json')
        material_path.write_text('{}')
        with self.assertRaises(ValueError):self.store.get(self.study['study_id'],record['sha256'])
        target=self.root.parent/'linked';target.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):StudyInputDispositionStore(target,self.studies,lambda _:self.source)
        linked=self.store._path('e'*64);linked.symlink_to(self.store._path(record['sha256']))
        with self.assertRaises(ValueError):self.store.get(self.study['study_id'],'e'*64)

    def test_resealed_unknown_fields_invalid_status_and_wrong_study_rejected(self):
        record=self.save()
        for updates in ({'unexpected':True},{'approved':False},{'status':'reference_unscorable'},
                        {'schema_version':True},{'created_at':'not a date'}):
            changed={**record,**updates};changed.pop('sha256');changed['sha256']=digest(changed)
            self.store._path(changed['sha256']).write_text(json.dumps(changed))
            with self.subTest(updates=updates),self.assertRaises(ValueError):
                self.store.get(self.study['study_id'],changed['sha256'])
        with self.assertRaises(ValueError):self.store.get('e'*32,record['sha256'])

    def test_maximum_text_bounds_and_manifest_change(self):
        record=self.save({**self.review,'reason':'x'*4000,'reviewer':'r'*200})
        self.assertEqual(len(record['reason']),4000)
        self.source.manifest['manifest_sha256']='b'*64
        with self.assertRaises(ValueError):self.store.get(self.study['study_id'],record['sha256'])


class StudyInputDispositionAPITests(TestCase):
    def setUp(self):
        import server
        self.server=server
        self.fixture=StudyInputDispositionTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        f=self.fixture
        for name,value in [('ROOT',f.root.parent),('RUN_LOCK',threading.Lock()),
                           ('study_store',lambda:f.studies),('real_research_store',lambda _:f.source)]:
            patcher=patch.object(server,name,value);patcher.start();self.addCleanup(patcher.stop)
        self.http=server.make_server(0);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True)
        self.thread.start();self.addCleanup(self.close)
        self.url='http://127.0.0.1:'+str(self.http.server_port)
        self.path='/api/studies/'+f.study['study_id']+'/input-dispositions'

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(3)

    def request(self,path=None,body=None,origin=None):
        headers={} if body is None else {'Content-Type':'application/json'}
        if origin:headers['Origin']=origin
        req=Request(self.url+(path or self.path),data=None if body is None else json.dumps(body).encode(),headers=headers)
        try:
            with urlopen(req,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as error:return error.code,json.load(error)

    def body(self):return {'task_id':self.fixture.fixture.task,'review':deepcopy(self.fixture.review)}

    def test_metadata_and_explicit_save_never_run_or_approve_observations(self):
        with patch('v3.providers.urlopen',side_effect=AssertionError('No provider')):
            status,data=self.request();self.assertEqual(status,200)
            self.assertEqual(data['records'],[]);self.assertEqual(data['provider_calls'],0)
            self.assertNotIn('Observed vibration',json.dumps(data));self.assertNotIn('fields',json.dumps(data))
            status,saved=self.request(body=self.body());self.assertEqual(status,201,saved)
            status,data=self.request();self.assertEqual(status,200)
            self.assertEqual(data['records'][0]['sha256'],saved['sha256'])
            self.assertEqual(data['records'][0]['binding_status'],'current')
        self.assertFalse(list((self.fixture.source.directory/'reviews').glob('*/*.json')))

    def test_source_binding_reason_round_trips_and_unknown_reason_rejected(self):
        body=self.body();body['review']['reason_code']='source_binding_unresolved'
        with patch('v3.providers.urlopen',side_effect=AssertionError('No provider')):
            status,saved=self.request(body=body)
            self.assertEqual(status,201,saved)
            self.assertEqual(saved['reason_code'],'source_binding_unresolved')
            status,listing=self.request()
            self.assertEqual(listing['records'][0]['reason_code'],'source_binding_unresolved')
            body['review']['reason_code']='source_not_found'
            self.assertEqual(self.request(body=body)[0],400)

    def test_lock_origin_unknown_body_and_unconfirmed_save(self):
        with self.server.RUN_LOCK:self.assertEqual(self.request(body=self.body())[0],409)
        self.assertEqual(self.request(body=self.body(),origin='https://other.example')[0],403)
        self.assertEqual(self.request(body={**self.body(),'activate':True})[0],400)
        body=self.body();body['review']['approved']=False
        self.assertEqual(self.request(body=body)[0],400)
        with patch.object(StudyInputDispositionStore,'save',side_effect=OSError('write failure')):
            status,response=self.request(body=self.body())
            self.assertEqual(status,503);self.assertEqual(response['save_status'],'unconfirmed')

    def test_invalid_queries_and_unknown_study_are_rejected(self):
        self.assertEqual(self.request(self.path+'?arbitrary=true')[0],404)
        self.assertEqual(self.request(self.path.replace('d'*32,'../private'))[0],404)
