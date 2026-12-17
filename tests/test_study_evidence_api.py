"""The review UI resolves server-owned observations before an explicit import."""
from copy import deepcopy
import json
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tests import test_study_evidence as fixture_module


class StudyEvidenceAPITests(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.fixture = fixture_module.StudyEvidenceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        source = Mock()
        source.manifest = {'manifest_sha256': f.study['dataset']['manifest_sha256']}
        source.list_tasks.return_value = [{'task_id':'task-example','review_status':'approved','event_date':'2000-01-01'}]
        source.latest_review.return_value = deepcopy(f.review)
        self.source = source
        studies = Mock(); studies.get.return_value = deepcopy(f.study)
        models = Mock(); models.get_contract.return_value = deepcopy(f.model)
        for name, value in [('ROOT',f.root),('RUN_LOCK',threading.Lock()),('study_store',lambda:studies),
                            ('real_research_store',lambda _:source),('model_service',lambda:models)]:
            p = patch.object(server,name,value); p.start(); self.addCleanup(p.stop)
        self.http = server.make_server(0)
        self.thread = threading.Thread(target=self.http.serve_forever,daemon=True); self.thread.start()
        self.addCleanup(self.close)
        self.url = 'http://127.0.0.1:' + str(self.http.server_port)
        self.path = '/api/studies/' + f.study['study_id'] + '/evidence-reviews'

    def close(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join(3)

    def request(self,path,body=None,origin=None):
        headers = {} if body is None else {'Content-Type':'application/json'}
        if origin:headers['Origin'] = origin
        request = Request(self.url+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
        try:
            with urlopen(request,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as error:return error.code,json.load(error)

    def body(self):
        f = self.fixture
        return {'task_id':'task-example','model_contract_id':f.model['sha256'],
                'packet':deepcopy(f.packet),'review':deepcopy(f.approval)}

    def test_metadata_only_until_explicit_inspection_and_import(self):
        with patch('v3.providers.urlopen',side_effect=AssertionError('No provider')):
            code, listing = self.request(self.path)
            self.assertEqual(code,200)
            self.assertNotIn(self.fixture.review['observation_text'],json.dumps(listing))
            self.assertEqual(listing['summary']['ready'],0)
            query = urlencode({'task_id':'task-example','model_contract_id':self.fixture.model['sha256']})
            code, inspection = self.request(self.path+'?'+query)
            self.assertEqual(code,200)
            self.assertEqual(inspection['requirements']['observation_text'],self.fixture.review['observation_text'])
            code, saved = self.request(self.path,self.body())
            self.assertEqual(code,201,saved)
            code, listing = self.request(self.path)
            self.assertEqual(listing['summary']['ready'],1)
            self.assertEqual(listing['records'][0]['sha256'],saved['sha256'])
            self.assertNotIn('evidence_packet',listing['records'][0])

    def test_review_write_lock_origin_and_source_rules(self):
        with self.server.RUN_LOCK:
            self.assertEqual(self.request(self.path,self.body())[0],409)
        self.assertEqual(self.request(self.path,self.body(),origin='https://other.example')[0],403)
        body = self.body(); body['review']['approved'] = False
        self.assertEqual(self.request(self.path,body)[0],400)
        body = self.body(); body['observation_text'] = 'Client replacement'
        self.assertEqual(self.request(self.path,body)[0],400)
        self.source.latest_review.return_value['approved'] = False
        self.assertEqual(self.request(self.path,self.body())[0],400)

    def test_stale_records_are_visible_but_not_current(self):
        self.assertEqual(self.request(self.path,self.body())[0],201)
        self.source.latest_review.return_value['observation_text'] = 'Changed source'
        _, listing = self.request(self.path)
        self.assertEqual(listing['summary']['ready'],0)
        self.assertEqual(listing['summary']['stale'],1)
        self.assertNotIn('Changed source',json.dumps(listing))
