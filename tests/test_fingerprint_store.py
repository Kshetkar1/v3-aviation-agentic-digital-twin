"""Private exact-corpus index tests use invented sentences, never real cases."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from v3.fingerprint_store import (build_fingerprint_store, FullFingerprintStore,
    FingerprintStoreError, screening_content_digest, _open)
from v3.source_gateway import _normal


class FingerprintStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.records=[{'event_id':'test-event','aircraft_key':'1','partition':'held_out',
            'fields':{'narr_accp':' '.join('word'+str(i) for i in range(240)),
                      'narr_accf':'Final invented explanation has many separate words here.',
                      'narr_cause':'A short cause'}},
            {'event_id':'learning-event','aircraft_key':'1','partition':'assigned_history',
             'fields':{'narr_accp':'Assigned training information includes this invented unique lesson.',
                       'narr_accf':'', 'narr_cause':'two words'}}]
        self.source={'source_sha256':'a'*64,'cohort_sha256':'b'*64,'screening_content_sha256':'c'*64,
                     'expected_records':{'held_out':1,'assigned_history':1}}

    def build(self, records=None, root=None):
        return build_fingerprint_store(iter(self.records if records is None else records),self.source,root or self.root)

    def test_all_tail_windows_and_short_fields_are_matched_without_plaintext(self):
        saved=self.build();store=FullFingerprintStore(self.root,saved['reference'])
        self.assertTrue(store.matches([_normal(' '.join('word'+str(i) for i in range(225,240)))],'held_out'))
        self.assertTrue(store.matches([_normal('A short cause')],'held_out'))
        self.assertFalse(store.matches([_normal('A short cause')],'assigned_history'))
        self.assertTrue(store.matches([_normal(self.records[1]['fields']['narr_accp'])],'assigned_history'))
        self.assertFalse(store.matches(['unrelated safe engineering words'],'held_out'))
        self.assertGreater(store.summary()['partitions']['held_out']['fingerprints'],100)
        fields=store.summary()['partitions']['assigned_history']['fields']
        self.assertEqual(fields['narr_accf']['empty_fields'],1)
        self.assertEqual(fields['narr_cause']['short_unmatchable_fields'],1)
        for file in store.directory.iterdir():
            raw=file.read_bytes()
            self.assertNotIn(b'Final invented explanation',raw)
            self.assertNotIn(b'Assigned training information',raw)
        connection=_open(store.database,readonly=True)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("INSERT INTO records VALUES('held_out','x','1')")
        finally:connection.close()

    def test_input_order_and_repeat_build_produce_identical_immutable_version(self):
        first=self.build()
        second=self.build(list(reversed(self.records)),self.root/'other')
        self.assertEqual(first,second)
        self.assertEqual(first,self.build())
        self.assertEqual(len(list(self.root.glob('[a-f0-9]'*64))),1)
        self.assertFalse(list(self.root.glob('.building-*')))

    def test_count_duplicate_partition_and_capacity_fail_without_publishing(self):
        for label,records in [('missing',self.records[:1]),('duplicate',[self.records[0],self.records[0],self.records[1]]),
                             ('cross_partition',[self.records[0],{**self.records[1],'event_id':'test-event'}])]:
            with self.subTest(label=label),self.assertRaises(FingerprintStoreError):self.build(records)
        with patch('v3.fingerprint_store.MAX_FIELD_BYTES',20),self.assertRaises(FingerprintStoreError):self.build()
        self.assertEqual(list(self.root.iterdir()),[])

    def test_tamper_and_symlink_changes_block_runtime_lookup(self):
        saved=self.build();store=FullFingerprintStore(self.root,saved['reference'])
        with store.database.open('ab') as stream:stream.write(b'changed')
        with self.assertRaises(FingerprintStoreError):store.matches(['A short cause'],'held_out')
        with self.assertRaises(FingerprintStoreError):FullFingerprintStore(self.root,saved['reference'])
        fresh=self.build(root=self.root/'fresh');other=FullFingerprintStore(self.root/'fresh',fresh['reference'])
        real=other.database.with_suffix('.moved');other.database.rename(real);other.database.symlink_to(real)
        with self.assertRaises(FingerprintStoreError):other.matches(['A short cause'],'held_out')
        with self.assertRaises(FingerprintStoreError):FullFingerprintStore(self.root/'fresh',fresh['reference'])

    def test_reference_and_manifest_tamper_or_arbitrary_path_rejected(self):
        saved=self.build()
        for key in ['store_id','manifest_sha256','inventory_sha256']:
            ref={**saved['reference'],key:'../other'}
            with self.subTest(key=key),self.assertRaises(FingerprintStoreError):FullFingerprintStore(self.root,ref)
        manifest=self.root/saved['reference']['store_id']/'manifest.json'
        value=json.loads(manifest.read_text());value['coverage_reviewed']=True;manifest.write_text(json.dumps(value))
        with self.assertRaises(FingerprintStoreError):FullFingerprintStore(self.root,saved['reference'])
        link=self.root/'linked';link.symlink_to(self.root/'outside',target_is_directory=True)
        with self.assertRaises(FingerprintStoreError):self.build(root=link)

    def test_content_identity_allows_review_promotion_but_not_changed_aliases(self):
        index={'schema_version':1,'coverage_status':'incomplete','held_out':[{'aliases':['example']}],
               'assigned_history':[],'ambiguous_patterns':[]}
        first=screening_content_digest(index)
        changed={**index,'coverage_status':'reviewed','fingerprint_store':{'opaque':'example'}}
        self.assertEqual(screening_content_digest(changed),first)
        changed=deepcopy(index);changed['held_out'][0]['aliases']=['different']
        self.assertNotEqual(screening_content_digest(changed),first)


if __name__=='__main__':unittest.main()
