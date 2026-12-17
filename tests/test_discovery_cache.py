from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock,patch

from v3.discovery_cache import DiscoveryCache, DiscoveryCacheError, seal


class DiscoveryCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()/'runtime'/'cache'
        self.cache=DiscoveryCache(self.root,max_bytes=1000)
        self.url='https://example.org/text?b=2&a=1#part'
        self.policy='a'*64
        self.seen=[]
    def screen(self,metadata,body,condition,policy):
        self.seen.append((metadata,body,condition,policy))
        return {'decision':'allowed','content_sha256':metadata['content_sha256'],
                'condition':condition,'policy_sha256':policy}
    def store(self,body=b'quoted source',**kwargs):
        args={'content_type':'text/plain','retrieved_at':'2026-11-29T12:00:00+00:00',
              'condition':'without_history','policy_sha256':self.policy,'screen':self.screen}
        args.update(kwargs)
        return self.cache.store(self.url,body,**args)
    def lookup(self,**kwargs):
        args={'condition':'without_history','policy_sha256':self.policy,'screen':self.screen}
        args.update(kwargs)
        return self.cache.lookup(self.url,**args)
    def test_reuse_is_local_and_rescreens_exact_bytes(self):
        saved=self.store()
        with patch('urllib.request.urlopen',side_effect=AssertionError('No network')):
            result=self.lookup()
        self.assertEqual(result['body'],b'quoted source')
        self.assertEqual(result['version_id'],saved['version_id'])
        self.assertEqual(len(self.seen),2)
        self.assertEqual(self.seen[0],self.seen[1])
        self.assertEqual(result['metadata']['canonical_url'],'https://example.org/text?a=1&b=2')
    def test_miss_does_not_invoke_screen_or_network(self):
        screen=Mock(side_effect=AssertionError())
        self.assertEqual(self.lookup(screen=screen),{'status':'miss'})
        screen.assert_not_called()
    def test_new_version_preserves_old_and_new_heads(self):
        first=self.store();second=self.store(b'changed text',retrieved_at='2026-11-30T12:00:00Z',etag='version two')
        self.assertEqual(self.lookup()['body'],b'changed text')
        self.assertEqual(self.lookup(version_id=first['version_id'])['body'],b'quoted source')
        self.assertNotEqual(first['version_id'],second['version_id'])
        self.assertEqual(len(list((self.root/'versions').glob('*.json'))),2)
    def test_repeated_identical_store_is_idempotent(self):
        self.assertEqual(self.store(),self.store())
        self.assertEqual(len(list((self.root/'versions').glob('*.json'))),1)
    def test_changed_policy_must_recheck_and_can_withhold(self):
        self.store()
        def deny(meta,body,condition,policy):
            self.assertEqual(policy,'b'*64)
            return {'decision':'withheld','content_sha256':meta['content_sha256'],'condition':condition,'policy_sha256':policy}
        result=self.lookup(policy_sha256='b'*64,screen=deny)
        self.assertEqual(result['status'],'withheld');self.assertNotIn('body',result)
    def test_denied_source_is_not_stored(self):
        def deny(meta,body,condition,policy):
            return {**self.screen(meta,body,condition,policy),'decision':'blocked'}
        self.assertFalse(self.store(screen=deny)['stored'])
        self.assertFalse(self.root.exists())
    def test_assigned_history_never_released_to_without_history(self):
        self.store(kind='assigned_history',condition='with_history')
        screen=Mock(side_effect=AssertionError('must not ask callback to override scope'))
        result=self.lookup(screen=screen)
        self.assertEqual(result['status'],'withheld');screen.assert_not_called()
        self.assertEqual(self.lookup(condition='with_history')['body'],b'quoted source')
        with self.assertRaises(DiscoveryCacheError):self.store(kind='background')
    def test_incomplete_or_wrong_screen_receipt_cannot_release(self):
        self.store()
        for screen in (lambda *a:{},lambda m,b,c,p:{**self.screen(m,b,c,p),'policy_sha256':'b'*64},
                       lambda m,b,c,p:{**self.screen(m,b,c,p),'content_sha256':'0'*64}):
            with self.assertRaises(DiscoveryCacheError):self.lookup(screen=screen)
    def test_blob_tampering_fails_before_screen(self):
        saved=self.store();blob=self.root/'blobs'/(saved['content_sha256']+'.bin');blob.write_bytes(b'x'*len(b'quoted source'))
        screen=Mock(side_effect=AssertionError())
        with self.assertRaises(DiscoveryCacheError):self.lookup(screen=screen)
        screen.assert_not_called()
    def test_corrupt_or_malformed_index_is_rejected(self):
        self.store();path=next((self.root/'urls').glob('*.json'));original=path.read_bytes()
        for contents in ('{bad','{"sha256":"bad"}',json.dumps(seal({'schema_version':1,'canonical_url':'https://example.org/text?a=1&b=2','versions':[{}],'latest':'bad'}))):
            path.write_text(contents)
            with self.assertRaises(DiscoveryCacheError):self.lookup()
        path.write_bytes(original)
        self.assertEqual(self.lookup()['status'],'hit')
    def test_version_and_index_symlink_rejected(self):
        self.store();path=next((self.root/'urls').glob('*.json'));target=self.root/'outside.json';path.rename(target);path.symlink_to(target)
        with self.assertRaises(DiscoveryCacheError):self.lookup()
    def test_root_scope_and_ancestor_symlinks_rejected(self):
        with self.assertRaises(DiscoveryCacheError):DiscoveryCache(Path(self.tmp.name)/'wrong')
        outside=Path(self.tmp.name)/'out';outside.mkdir();link=Path(self.tmp.name)/'runtime';link.symlink_to(outside,target_is_directory=True)
        with self.assertRaises(DiscoveryCacheError):DiscoveryCache(link/'cache')
    def test_bad_sizes_metadata_or_urls_rejected(self):
        for kwargs in ({'retrieved_at':'not a date'},{'retrieved_at':'2026-11-29T12:00:00'},
                       {'content_type':'application/javascript'},{'etag':'bad\nvalue'}):
            with self.assertRaises(DiscoveryCacheError):self.store(**kwargs)
        with self.assertRaises(DiscoveryCacheError):self.store(b'x'*1001)
        for url in ['http://example.org','https://localhost/x','https://127.0.0.1/x','https://example.org/?api_key=secret']:
            with self.assertRaises(DiscoveryCacheError):self.cache.lookup(url,condition='without_history',policy_sha256=self.policy,screen=self.screen)
    def test_final_url_is_part_of_current_screen(self):
        self.store(final_url='https://cdn.example.org/new')
        self.lookup()
        self.assertEqual(self.seen[-1][0]['final_url'],'https://cdn.example.org/new')
    def test_backwards_head_and_arbitrary_version_not_allowed(self):
        first=self.store();self.store(b'new')
        with self.assertRaises(DiscoveryCacheError):self.store()
        with self.assertRaises(DiscoveryCacheError):self.lookup(version_id='0'*64)
        for invalid in (False,0,'',[],{}):
            with self.assertRaises(DiscoveryCacheError):self.lookup(version_id=invalid)

if __name__=='__main__':unittest.main()
