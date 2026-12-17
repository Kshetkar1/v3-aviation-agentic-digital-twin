"""Private immutable full-corpus exact-window screening, with no plaintext storage.

This is not semantic leakage detection. Empty and fewer-than-three-token fields
remain explicitly unmatchable by this method. Building never changes policy or
review status, and runtime lookup opens SQLite in immutable read-only mode.
"""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import shutil
import sqlite3
import tempfile

from .parameters import _safe_runtime_path
from .real_cohort import digest

KIND = 'sqlite-full-corpus-v1'
NORMALIZATION = 'html_unescape_percent3_nfkc_casefold_drop_cf_unicode_words_v1'
FIELDS = ('narr_accp', 'narr_accf', 'narr_cause')
PARTITIONS = ('held_out', 'assigned_history')
MAX_RECORDS = 100000
MAX_FIELD_BYTES = 1000000
MAX_SOURCE_BYTES = 256 * 1024 * 1024
MAX_WINDOWS = 12000000
MAX_DATABASE_BYTES = 2 * 1024 * 1024 * 1024
_SCHEMA = '''
CREATE TABLE records(partition TEXT NOT NULL,event_id TEXT NOT NULL,aircraft_key TEXT NOT NULL,
 PRIMARY KEY(event_id,aircraft_key)) WITHOUT ROWID;
CREATE TABLE fields(partition TEXT NOT NULL,event_id TEXT NOT NULL,aircraft_key TEXT NOT NULL,
 field TEXT NOT NULL,field_sha256 TEXT NOT NULL,word_count INTEGER NOT NULL,
 window_count INTEGER NOT NULL,unique_windows INTEGER NOT NULL,
 PRIMARY KEY(partition,event_id,aircraft_key,field)) WITHOUT ROWID;
CREATE TABLE fingerprints(partition TEXT NOT NULL,width INTEGER NOT NULL,fingerprint BLOB NOT NULL,
 PRIMARY KEY(partition,width,fingerprint)) WITHOUT ROWID;
'''


class FingerprintStoreError(ValueError):
    pass


def _require(value, message):
    if not value: raise FingerprintStoreError(message)


def _hash(value):
    return type(value) is str and re.fullmatch(r'[a-f0-9]{64}', value) is not None


def screening_content_digest(index):
    """Bind all screening content while leaving explicit review status mutable."""
    _require(type(index) is dict,'Screening content must be an object.')
    return digest({key:value for key,value in index.items() if key not in {'coverage_status','fingerprint_store'}})


def _safe(path):
    try:return _safe_runtime_path(path)
    except ValueError:raise FingerprintStoreError('Fingerprint storage cannot use symbolic links.') from None


def _file_hash(path):
    result=sha256()
    with _safe(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1048576), b''):result.update(block)
    return result.hexdigest()


def _canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)


def _open(path, readonly=False):
    path=_safe(path)
    if readonly:
        connection=sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)
        connection.execute('PRAGMA query_only=ON')
    else:
        connection=sqlite3.connect(path)
        os.chmod(path,0o600)
        connection.execute('PRAGMA page_size=4096')
        connection.execute('PRAGMA journal_mode=OFF')
        connection.execute('PRAGMA synchronous=OFF')
        connection.executescript(_SCHEMA)
    return connection


def _stat(path):
    item=_safe(path).stat()
    return (item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)


def build_fingerprint_store(records, source_manifest, root):
    """Stream supplied source records into a new immutable hash-only store.

    Each record: event_id, aircraft_key, partition, fields={three named strings}.
    Caller supplies the reviewed corpus source identity, never an arbitrary path
    inside a model-generated request. The returned reference remains unreviewed.
    """
    required={'source_sha256','cohort_sha256','screening_content_sha256','expected_records'}
    _require(type(source_manifest) is dict and set(source_manifest)==required,
             'Supply exact source, cohort and screening-content identities with expected counts.')
    _require(all(_hash(source_manifest[k]) for k in required-{'expected_records'}), 'Invalid source fingerprint.')
    expected=source_manifest['expected_records']
    _require(type(expected) is dict and set(expected)==set(PARTITIONS) and
             all(type(v) is int and v>=0 for v in expected.values()) and 0<sum(expected.values())<=MAX_RECORDS,
             'Invalid expected source record counts.')
    root=_safe(root);root.mkdir(parents=True,exist_ok=True,mode=0o700)
    temporary=Path(tempfile.mkdtemp(prefix='.building-',dir=root))
    source_bytes=0;windows=0;count=Counter();event_partition={};stage=None;final=None
    try:
        stage=_open(temporary/'staging.sqlite')
        from .source_gateway import _normal
        for record in records:
            _require(type(record) is dict and set(record)=={'event_id','aircraft_key','partition','fields'},
                     'Invalid fingerprint source record.')
            event,key,partition=record['event_id'],record['aircraft_key'],record['partition']
            _require(all(type(v) is str and re.fullmatch(r'[A-Za-z0-9._-]{1,100}',v) for v in (event,key))
                     and partition in PARTITIONS, 'Invalid source identity or partition.')
            _require(event not in event_partition or event_partition[event]==partition,
                     'An event cannot belong to both screening partitions.')
            event_partition[event]=partition
            count[partition]+=1
            _require(count[partition]<=expected[partition], 'Source record count exceeds its declared partition.')
            try:stage.execute('INSERT INTO records VALUES(?,?,?)',(partition,event,key))
            except sqlite3.IntegrityError:raise FingerprintStoreError('Duplicate source aircraft record.') from None
            fields=record['fields']
            _require(type(fields) is dict and set(fields)==set(FIELDS), 'Supply all three source fields explicitly.')
            for field in FIELDS:
                text=fields[field]
                _require(type(text) is str, 'Source fields must be text.')
                encoded=text.encode('utf-8');source_bytes+=len(encoded)
                _require(len(encoded)<=MAX_FIELD_BYTES and source_bytes<=MAX_SOURCE_BYTES,'Source text exceeds bounded build capacity.')
                words=_normal(text).split();n=len(words);width=min(8,n)
                window_count=n-width+1 if n>=3 else 0;windows+=window_count
                _require(windows<=MAX_WINDOWS, 'Source window count exceeds bounded build capacity.')
                hashes={sha256(' '.join(words[i:i+width]).encode()).digest() for i in range(window_count)}
                stage.execute('INSERT INTO fields VALUES(?,?,?,?,?,?,?,?)',
                    (partition,event,key,field,sha256(encoded).hexdigest(),n,window_count,len(hashes)))
                stage.executemany('INSERT OR IGNORE INTO fingerprints VALUES(?,?,?)',((partition,width,h) for h in hashes))
        _require(dict(count)=={k:v for k,v in expected.items() if v}, 'Source inventory does not match its declared partition counts.')
        stage.commit()
        # Fixed sorted insertion yields the same bytes/manifest regardless of
        # input iterator order. No source text ever entered the staging DB.
        final=_open(temporary/'fingerprints.sqlite')
        for table,columns,order in [('records',3,'event_id,aircraft_key'),
                                    ('fields',8,'partition,event_id,aircraft_key,field'),
                                    ('fingerprints',3,'partition,width,fingerprint')]:
            final.executemany('INSERT INTO '+table+' VALUES('+','.join('?'*columns)+')',
                              stage.execute('SELECT * FROM '+table+' ORDER BY '+order))
        final.commit()
        inventory=sha256()
        for row in final.execute('SELECT * FROM fields ORDER BY partition,event_id,aircraft_key,field'):
            inventory.update((_canonical(list(row))+'\n').encode())
        summary={}
        for partition in PARTITIONS:
            details={}
            for field in FIELDS:
                row=final.execute('SELECT count(*),sum(word_count),sum(window_count),sum(unique_windows),'
                    'sum(word_count=0),sum(word_count>0 AND word_count<3) FROM fields WHERE partition=? AND field=?',
                    (partition,field)).fetchone()
                details[field]=dict(zip(('records','normalized_words','windows','unique_windows_per_record',
                                        'empty_fields','short_unmatchable_fields'),(v or 0 for v in row)))
            widths={str(w):n for w,n in final.execute('SELECT width,count(*) FROM fingerprints WHERE partition=? GROUP BY width',(partition,))}
            summary[partition]={'records':expected[partition],
                'events':sum(value==partition for value in event_partition.values()),
                'fingerprints':sum(widths.values()),'fingerprints_by_width':widths,'fields':details}
        final.close();final=None;stage.close();stage=None
        (temporary/'staging.sqlite').unlink()
        database=temporary/'fingerprints.sqlite'
        _require(database.stat().st_size<=MAX_DATABASE_BYTES,'Fingerprint database exceeds storage capacity.')
        content={'schema_version':1,'kind':KIND,'normalization':NORMALIZATION,
            'field_hash_method':'sha256_utf8','inventory_hash_method':'sha256_canonical_sorted_field_rows_newline',
            'source_manifest':deepcopy(source_manifest),'inventory_sha256':inventory.hexdigest(),
            'database_file':'fingerprints.sqlite','database_bytes':database.stat().st_size,'database_sha256':_file_hash(database),
            'partitions':summary,'source_bytes_processed':source_bytes,'coverage_reviewed':False,
            'limitation':'All supplied normalized 8-token windows, and 3..7-token short fields, indexed. Empty/shorter fields, paraphrases, translations and unseen text are not proven covered.'}
        identity=digest(content);manifest={**content,'manifest_sha256':identity}
        manifest_path=temporary/'manifest.json';manifest_path.write_text(_canonical(manifest));os.chmod(manifest_path,0o600)
        for path in (manifest_path,database):
            with path.open('rb') as stream:os.fsync(stream.fileno())
        reference={'kind':KIND,'store_id':identity,'manifest_sha256':identity,'inventory_sha256':inventory.hexdigest()}
        destination=_safe(root/identity)
        if destination.exists():
            existing=FullFingerprintStore(root,reference)
            _require(existing.manifest==manifest,'Existing fingerprint store differs.')
        else:
            try:os.rename(temporary,destination)
            except FileExistsError:
                existing=FullFingerprintStore(root,reference)
                _require(existing.manifest==manifest,'Existing fingerprint store differs.')
        return {'reference':reference,'summary':FullFingerprintStore(root,reference).summary()}
    except FingerprintStoreError:
        raise
    except Exception:
        raise FingerprintStoreError('Fingerprint build failed; no active source configuration was changed.') from None
    finally:
        if final is not None:final.close()
        if stage is not None:stage.close()
        if temporary.exists():shutil.rmtree(temporary)


class FullFingerprintStore:
    def __init__(self, root, reference):
        _require(type(reference) is dict and set(reference)=={'kind','store_id','manifest_sha256','inventory_sha256'}
                 and reference['kind']==KIND and all(_hash(reference[k]) for k in ('store_id','manifest_sha256','inventory_sha256')),
                 'Invalid fingerprint-store reference.')
        self.root=_safe(root);self.reference=deepcopy(reference);self.directory=_safe(self.root/reference['store_id'])
        self.manifest_path=_safe(self.directory/'manifest.json')
        _require(self.manifest_path.stat().st_size<=2_000_000,'Fingerprint manifest exceeds capacity.')
        try:self.manifest=json.loads(self.manifest_path.read_text())
        except (OSError,ValueError):raise FingerprintStoreError('Fingerprint manifest is unreadable.') from None
        manifest=self.manifest
        _require(manifest.get('manifest_sha256')==reference['store_id']==reference['manifest_sha256']
                 and digest({k:v for k,v in manifest.items() if k!='manifest_sha256'})==reference['manifest_sha256']
                 and manifest.get('inventory_sha256')==reference['inventory_sha256']
                 and manifest.get('kind')==KIND and manifest.get('normalization')==NORMALIZATION
                 and manifest.get('database_file')=='fingerprints.sqlite','Fingerprint manifest identity mismatch.')
        self.database=_safe(self.directory/'fingerprints.sqlite')
        _require(0<self.database.stat().st_size==manifest['database_bytes']<=MAX_DATABASE_BYTES
                 and _file_hash(self.database)==manifest['database_sha256'],'Fingerprint database identity mismatch.')
        self.signature=(_stat(self.manifest_path),_stat(self.database))

    def summary(self):
        self._unchanged()
        result={key:deepcopy(self.manifest[key]) for key in ('kind','normalization','source_manifest','inventory_sha256',
            'database_bytes','database_sha256','partitions','coverage_reviewed','limitation')}
        result['screening_content_sha256']=self.manifest['source_manifest']['screening_content_sha256']
        return result

    def _unchanged(self):
        _require(self.signature==(_stat(self.manifest_path),_stat(self.database)),
                 'Fingerprint store changed after verification.')

    def matches(self, normalized_texts, category):
        _require(category in PARTITIONS and type(normalized_texts) in (list,tuple) and len(normalized_texts)<=100
                 and all(type(text) is str for text in normalized_texts)
                 and sum(len(text.encode()) for text in normalized_texts)<=2_000_000,'Invalid or oversized fingerprint query.')
        self._unchanged()
        widths=[int(w) for w in self.manifest['partitions'][category]['fingerprints_by_width']]
        try:connection=_open(self.database,readonly=True)
        except sqlite3.Error:raise FingerprintStoreError('Fingerprint query failed; source must remain withheld.') from None
        try:
            for text in normalized_texts:
                words=text.split()
                for width in widths:
                    batch=[]
                    for i in range(len(words)-width+1):
                        batch.append(sha256(' '.join(words[i:i+width]).encode()).digest())
                        if len(batch)==128:
                            if self._found(connection,category,width,batch):
                                self._unchanged();return True
                            batch=[]
                    if batch and self._found(connection,category,width,batch):
                        self._unchanged();return True
            self._unchanged()
            return False
        except sqlite3.Error:raise FingerprintStoreError('Fingerprint query failed; source must remain withheld.') from None
        finally:connection.close()

    @staticmethod
    def _found(connection,category,width,hashes):
        return connection.execute('SELECT 1 FROM fingerprints WHERE partition=? AND width=? AND fingerprint IN ('+
            ','.join('?'*len(hashes))+') LIMIT 1',(category,width,*hashes)).fetchone() is not None
