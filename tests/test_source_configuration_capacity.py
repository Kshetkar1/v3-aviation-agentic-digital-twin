"""Large source-index imports remain bounded; fixtures never activate real policy."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import server
from v3.model_contracts import digest
from v3.study_admin import (ADMIN_RECORD_BYTES, SOURCE_CONFIGURATION_BYTES,
    StudyAdmin, StudyAdminError, _read, _write, load_source_configuration)


class SourceRequestCapacityTests(unittest.TestCase):
    def setUp(self):
        self.admin=Mock()
        self.admin.activate_sources.return_value={'fixture_only':True,'provider_calls':0}
        self.patches=[patch.object(server,'study_admin',return_value=self.admin),
                      patch.object(server,'RUN_LOCK',threading.Lock())]
        for p in self.patches:p.start();self.addCleanup(p.stop)
        self.http=server.make_server(0)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(timeout=3)

    def post(self,path,body=None,declared_length=None):
        connection=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=3)
        headers={'Content-Type':'application/json'}
        if declared_length is not None:headers['Content-Length']=str(declared_length)
        try:
            connection.request('POST',path,body=body,headers=headers)
            response=connection.getresponse();data=json.loads(response.read())
            return response.status,data
        finally:
            connection.close()

    def test_only_configuration_route_accepts_body_larger_than_two_mb(self):
        body=json.dumps({'fixture_padding':'x'*(server.MAX_BODY+1)})
        self.assertEqual(self.post('/api/research-access/configuration',body)[0],201)
        self.admin.activate_sources.assert_called_once()
        self.assertEqual(self.post('/api/settings',declared_length=len(body))[0],413)
        self.assertEqual(self.post('/api/research-access/retrieve',declared_length=len(body))[0],413)
        self.assertEqual(self.admin.activate_sources.call_count,1)

    def test_oversized_configuration_is_rejected_before_body_read(self):
        status,response=self.post('/api/research-access/configuration',declared_length=server.MAX_SOURCE_CONFIGURATION_BODY+1)
        self.assertEqual(status,413)
        self.assertIn('64 MiB',response['error'])
        self.admin.activate_sources.assert_not_called()


class SourceStorageCapacityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.body={'policy':{'sources':[],'fixture_padding':'x'*(ADMIN_RECORD_BYTES+1)},
            'screening':{'coverage_status':'reviewed'},'assigned_event_bindings':{},
            'review':{'approved':True,'reviewer':'Offline fixture','scope':'Size transport only; not actual screening'}}

    def test_source_configuration_above_eight_mb_roundtrips_hash_unchanged(self):
        gateway=Mock();gateway.policy=self.body['policy'];gateway.summary.return_value={'coverage_status':'reviewed'}
        admin=StudyAdmin(self.root,Mock(),Mock(),Mock())
        # Mock schema admission only to isolate size behavior with one padding
        # string, avoiding hundreds of thousands of synthetic fingerprint rows.
        with patch('v3.study_admin.FrozenSourceGateway',return_value=gateway):
            result=admin.activate_sources(self.body)
            loaded=load_source_configuration(self.root)
        self.assertEqual(loaded['policy'],self.body['policy'])
        self.assertEqual(loaded['screening'],self.body['screening'])
        self.assertEqual(loaded['record_sha256'],digest({k:v for k,v in loaded.items() if k!='record_sha256'}))
        self.assertEqual(result['configuration_sha256'],loaded['record_sha256'])
        path=self.root/'research_access/configurations'/(loaded['record_sha256']+'.json')
        self.assertGreater(path.stat().st_size,ADMIN_RECORD_BYTES)
        self.assertLess(path.stat().st_size,SOURCE_CONFIGURATION_BYTES)
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        with self.assertRaises(StudyAdminError):_read(path)
        with self.assertRaises(StudyAdminError):_write(self.root/'ordinary-admin.json',self.body)

    def test_legacy_source_index_has_the_same_explicit_larger_read_bound(self):
        directory=self.root/'research_access';directory.mkdir()
        _write(directory/'policy.json',self.body['policy'],max_bytes=SOURCE_CONFIGURATION_BYTES)
        _write(directory/'screening.json',self.body['screening'],max_bytes=SOURCE_CONFIGURATION_BYTES)
        with patch('v3.study_admin.FrozenSourceGateway'):
            value=load_source_configuration(self.root)
        self.assertTrue(value['legacy_schema_verified'])
        self.assertEqual(value['policy'],self.body['policy'])


if __name__=='__main__':unittest.main()
