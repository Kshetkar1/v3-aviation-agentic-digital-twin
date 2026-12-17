from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock

from v3.discovery_cache import digest, seal
from v3.search_cache import CachedSearchBackend, SearchCacheError
from v3.source_discovery import RawSourceDiscovery
from v3.source_gateway import FrozenSourceGateway

class SearchCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()/'runtime'/'search'
        self.now=1000.0;self.calls=[]
        self.items=[{'url':'https://example.org/engineering','title':'Engineering','snippet':'General material properties'}]
    def request(self,query='beam loading',n=3):
        v={'schema_version':1,'query':query,'max_results':n};v['request_sha256']=digest(v);return v
    def backend(self,request):
        self.calls.append(deepcopy(request));return {'request_sha256':request['request_sha256'],'results':deepcopy(self.items)}
    def cache(self,**kwargs):
        values={'backend':self.backend,'root':self.root,'backend_id':'fixture-v1','ttl_seconds':100,'clock':lambda:self.now};values.update(kwargs)
        return CachedSearchBackend(**values)
    def test_identical_query_reuses_one_backend_call_without_changing_response(self):
        c=self.cache();q=self.request();a=c(q);self.assertFalse(c.last_receipt['cache_hit'])
        a['results'][0]['snippet']='caller modification';b=c(q)
        self.assertEqual(b['results'][0]['snippet'],'General material properties')
        self.assertEqual(len(self.calls),1);self.assertTrue(c.last_receipt['cache_hit'])
        self.assertEqual(set(b),{'request_sha256','results'})
    def test_query_result_limit_version_and_ttl_invalidate_reuse(self):
        c=self.cache();c(self.request());c(self.request('wing loading'));c(self.request(n=2))
        self.cache(backend_id='fixture-v2')(self.request());self.now=1100;c(self.request())
        self.assertEqual(len(self.calls),5)
        self.assertEqual(len(list((self.root/'attempts').glob('*.json'))),5)
    def test_cache_survives_new_wrapper_instance(self):
        self.cache()(self.request());c=self.cache();c(self.request())
        self.assertEqual(len(self.calls),1);self.assertTrue(c.last_receipt['cache_hit'])
    def test_corrupt_cache_fails_closed_without_backend_call(self):
        c=self.cache();c(self.request());p=next((self.root/'entries').glob('*'));p.write_text('{bad')
        with self.assertRaises(SearchCacheError):c(self.request())
        self.assertEqual(len(self.calls),1)
        with self.assertRaises(SearchCacheError):c(self.request())
    def test_changed_or_wrongly_bound_entry_rejected_even_if_resealed(self):
        for field,value in [('backend_id','other-v1'),('request',self.request('other')),('stored_at',2000.0)]:
            c=self.cache();q=self.request();c(q);p=next((self.root/'entries').glob('*'))
            original=p.read_text();v=json.loads(original);v[field]=value;v.pop('sha256');p.write_text(json.dumps(seal(v)))
            with self.assertRaises(SearchCacheError):c(q)
            p.write_text(original)
    def test_invalid_requests_make_no_backend_call(self):
        for q in [self.request(),self.request(),self.request()]:
            q['max_results']=False
            with self.assertRaises(SearchCacheError):self.cache()(q)
        self.assertFalse(self.calls)
    def test_backend_failure_no_retry_no_exception_secret_retained(self):
        backend=Mock(side_effect=RuntimeError('credential SECRET must not escape'))
        c=self.cache(backend=backend)
        for _ in range(2):
            with self.assertRaises(SearchCacheError):c(self.request())
        self.assertEqual(backend.call_count,1)
        saved=''.join(p.read_text() for p in (self.root/'attempts').glob('*'))
        self.assertNotIn('SECRET',saved);self.assertIn('backend_or_cache_validation_failure',saved)
    def test_invalid_return_is_saved_privately_and_not_cached(self):
        backend=Mock(return_value={'unexpected':'raw failure result'})
        c=self.cache(backend=backend)
        with self.assertRaises(SearchCacheError):c(self.request())
        self.assertFalse((self.root/'entries').exists())
        audit=json.loads(next((self.root/'attempts').glob('*')).read_text())
        self.assertEqual(audit['raw_response'],{'unexpected':'raw failure result'})
    def test_backend_request_mutation_rejected(self):
        def bad(q):
            q['query']='changed';return self.backend(q)
        with self.assertRaises(SearchCacheError):self.cache(backend=bad)(self.request())
    def test_symlink_root_and_cache_entry_rejected(self):
        outside=Path(self.tmp.name)/'outside';outside.mkdir();self.root.parent.mkdir();self.root.symlink_to(outside,target_is_directory=True)
        with self.assertRaises(ValueError):self.cache()
        self.root.unlink();c=self.cache();c(self.request());p=next((self.root/'entries').glob('*'))
        target=outside/'entry';p.rename(target);p.symlink_to(target)
        with self.assertRaises(ValueError):c(self.request())
    def test_nonfinite_and_cyclic_returns_fail_without_caching(self):
        cycle={};cycle['cycle']=cycle
        for response in [float('nan'),cycle]:
            with self.assertRaises(SearchCacheError):self.cache(backend=lambda q:response)(self.request())
        self.assertFalse((self.root/'entries').exists())
    def test_raw_protected_results_are_screened_again_for_each_condition(self):
        policy={'schema_version':1,'sources':[],'max_bytes':10000,'timeout_seconds':10}
        entry={'identifiers':['TRAININGCASE17'],'aliases':[],'urls':[],'text_fragments':[],'text_fingerprints':[]}
        index={'schema_version':1,'coverage_status':'reviewed','held_out':[], 'assigned_history':[entry],'ambiguous_patterns':[]}
        gateway=FrozenSourceGateway(policy,index,root=self.root/'gateway')
        self.items=[{'url':'https://example.org/background','title':'Engineering','snippet':'TRAININGCASE17'}]
        c=self.cache();search=RawSourceDiscovery(gateway,c,'fixture-v1')
        # Discovery itself prohibits case material where configured; cached raw
        # text is not a permission to release it on a later condition.
        search.search('general','beam loading','with_history')
        result=search.search('general','beam loading','without_history')
        self.assertFalse(result['candidates']);self.assertEqual(len(self.calls),1)
        self.assertTrue(c.last_receipt['cache_hit'])

if __name__=='__main__':unittest.main()
