import json
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import server

class SearchSettingsAPI(unittest.TestCase):
    def setUp(self):
        self.http=server.make_server(0);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close);self.base='http://127.0.0.1:'+str(self.http.server_port)
    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(3)
    def request(self,body=None,origin=None):
        headers={'Content-Type':'application/json'}
        if origin:headers['Origin']=origin
        req=Request(self.base+'/api/settings/search',data=json.dumps(body).encode() if body is not None else None,headers=headers)
        try:
            with urlopen(req) as r:return r.status,json.load(r)
        except HTTPError as e:return e.code,json.load(e)
    def test_metadata_get_only(self):
        metadata={'provider':'tavily','configured':False,'writable':True,'storage':'macOS Keychain','search_enabled':False}
        with patch('v3.search_settings.public_status',return_value=metadata) as read:
            code,result=self.request()
        self.assertEqual((code,result),(200,metadata));read.assert_called_once()
    def test_post_lock_and_no_secret_return(self):
        secret='tvly-invented-api-test-key'
        def save(body):
            self.assertTrue(server.RUN_LOCK.locked());self.assertEqual(body,{'api_key':secret});return {'configured':True,'search_enabled':False}
        with patch('v3.search_settings.save_search_key',side_effect=save):
            code,result=self.request({'api_key':secret})
        self.assertEqual(code,200);self.assertNotIn(secret,json.dumps(result))
    def test_backend_exception_and_foreign_origin_are_not_disclosed(self):
        secret='tvly-invented-api-test-key'
        with patch('v3.search_settings.save_search_key',side_effect=RuntimeError(secret)) as save:
            code,result=self.request({'api_key':secret});self.assertEqual(code,400);self.assertNotIn(secret,json.dumps(result))
            code,_=self.request({'api_key':secret},'https://outside.example');self.assertEqual(code,403);self.assertEqual(save.call_count,1)
