"""Versioned discovered-source cache. No fetching, parsing, model calls or approval.

A trusted screening adapter must check the exact bytes against the CURRENT
policy/condition. A prior allowed decision never authorizes another read.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import fcntl
import json
import os
import re
import tempfile
from urllib.parse import urlsplit

from .source_gateway import _url


class DiscoveryCacheError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise DiscoveryCacheError(message)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                             allow_nan=False).encode()).hexdigest()


def safe(path):
    path = Path(path).absolute()
    require('runtime' in path.parts, 'Discovered source storage belongs under runtime.')
    require(not any(p.is_symlink() for p in (path, *path.parents)), 'Cache paths cannot be symbolic links.')
    return path


def canonical(value):
    try:
        result = _url(value)
    except ValueError:
        raise DiscoveryCacheError('Invalid public source URL.') from None
    host = urlsplit(result).hostname
    require(host != 'localhost' and not host.endswith(('.localhost', '.local', '.internal')),
            'Local source hosts are forbidden.')
    return result


def text(value, limit=1000):
    return type(value) is str and len(value) <= limit and all(ord(c) >= 32 for c in value)


def seal(value):
    return {**value, 'sha256': digest(value)}


def verify(value):
    require(type(value) is dict and value.get('sha256') == digest({k:v for k,v in value.items() if k != 'sha256'}),
            'Cache record integrity failed.')
    return value


class DiscoveryCache:
    """Store only admitted bytes; every lookup requires fresh screening.

    screen(metadata, body, condition, policy_sha256) returns a dict containing
    decision (allowed/blocked/withheld), content_sha256, policy_sha256, condition.
    The adapter is trusted code, not an authorization supplied by a user/model.
    It must perform actual gateway checks; hash equality alone is not screening.
    """
    def __init__(self, root, *, max_bytes=16_000_000):
        require(type(max_bytes) is int and 1 <= max_bytes <= 64_000_000, 'Invalid cache byte limit.')
        self.root, self.max_bytes = safe(root), max_bytes

    @contextmanager
    def _lock(self):
        safe(self.root).mkdir(parents=True, exist_ok=True, mode=0o700)
        target = safe(self.root / 'cache.lock')
        with target.open('a+') as stream:
            os.chmod(target, 0o600)
            fcntl.flock(stream, fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(stream, fcntl.LOCK_UN)

    def _read_json(self, path):
        path = safe(path)
        require(path.is_file() and path.stat().st_size <= 1_000_000, 'Cache record missing or oversized.')
        try:
            def unique(pairs):
                value = {}
                for k,v in pairs:
                    require(k not in value, 'Duplicate cache JSON field.')
                    value[k] = v
                return value
            return verify(json.loads(path.read_text(), object_pairs_hook=unique))
        except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
            raise DiscoveryCacheError('Unreadable cache record.') from None

    def _write(self, path, data, *, replace=False):
        path = safe(path); safe(path.parent).mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.exists() and not replace:
            require(path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data, 'Immutable cache record differs.')
            return
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.cache-')
        try:
            with os.fdopen(fd, 'wb') as stream:
                os.fchmod(stream.fileno(), 0o600); stream.write(data); stream.flush(); os.fsync(stream.fileno())
            safe(path)
            if replace: os.replace(temporary, path)
            else: os.link(temporary, path)
        finally: Path(temporary).unlink(missing_ok=True)

    def _json(self, path, value, *, replace=False):
        self._write(path, json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                                    allow_nan=False).encode(), replace=replace)

    @staticmethod
    def _scope(condition, policy_sha256):
        require(condition in {'with_history', 'without_history'}, 'Unknown history condition.')
        require(type(policy_sha256) is str and re.fullmatch('[a-f0-9]{64}', policy_sha256),
                'Current policy identity is required.')

    def _screen(self, metadata, body, condition, policy_sha256, screen):
        self._scope(condition, policy_sha256)
        require(callable(screen), 'A current trusted screening adapter is required.')
        if metadata['kind'] == 'assigned_history' and condition == 'without_history':
            return {'decision':'blocked','content_sha256':metadata['content_sha256'],
                    'condition':condition,'policy_sha256':policy_sha256}
        result = screen(deepcopy({k:v for k,v in metadata.items() if k != 'sha256'}), body, condition, policy_sha256)
        require(type(result) is dict and result.get('decision') in {'allowed','blocked','withheld'}
                and result.get('content_sha256') == metadata['content_sha256']
                and result.get('condition') == condition and result.get('policy_sha256') == policy_sha256,
                'Screening decision is not bound to current bytes, policy and condition.')
        return {key:result[key] for key in ('decision','content_sha256','condition','policy_sha256')}

    def _index(self, url):
        key = sha256(url.encode()).hexdigest(); path = self.root / 'urls' / (key + '.json')
        safe(path)
        if not path.exists(): return path, None
        index = self._read_json(path)
        require(set(index) == {'schema_version','canonical_url','versions','latest','sha256'}
                and type(index['schema_version']) is int and index['schema_version'] == 1
                and index['canonical_url'] == url and type(index['versions']) is list
                and index['versions']
                and all(type(v) is str and re.fullmatch('[a-f0-9]{64}', v) for v in index['versions'])
                and len(index['versions']) == len(set(index['versions']))
                and index['latest'] == index['versions'][-1], 'Invalid cache URL index.')
        return path, index

    def store(self, url, body, *, final_url=None, content_type, kind='background', retrieved_at,
              etag=None, last_modified=None, condition, policy_sha256, screen):
        """Explicitly record a fetched version. Never initiates a refresh/fetch."""
        url, final_url = canonical(url), canonical(url if final_url is None else final_url)
        require(type(body) is bytes and 0 < len(body) <= self.max_bytes, 'Invalid source bytes.')
        require(content_type in {'application/pdf','text/plain','text/html','application/xhtml+xml'},
                'Unsupported source media type.')
        require(kind in {'background','assigned_history'}, 'Unknown source scope.')
        require(text(retrieved_at, 100), 'Retrieval timestamp is required.')
        try: stamp = datetime.fromisoformat(retrieved_at.replace('Z','+00:00'))
        except ValueError: raise DiscoveryCacheError('Invalid retrieval timestamp.') from None
        require(stamp.tzinfo is not None, 'Retrieval timestamp must include timezone.')
        require(all(v is None or text(v) for v in (etag,last_modified)), 'Invalid source validators.')
        metadata = {'schema_version':1,'canonical_url':url,'final_url':final_url,'content_type':content_type,
                    'kind':kind,'content_sha256':sha256(body).hexdigest(),'byte_length':len(body),
                    'retrieved_at':retrieved_at,'etag':etag,'last_modified':last_modified}
        decision = self._screen(metadata, body, condition, policy_sha256, screen)
        if decision['decision'] != 'allowed':
            return {'status':'withheld','stored':False,'screening':decision}
        version = seal(metadata)
        with self._lock():
            path,index = self._index(url)
            if index:
                old,_ = self._load(url,index['latest'])
                require(old['kind'] == kind, 'A URL cannot silently change source scope.')
            self._write(self.root/'blobs'/(metadata['content_sha256']+'.bin'),body)
            self._json(self.root/'versions'/(version['sha256']+'.json'),version)
            versions = list(index['versions']) if index else []
            if version['sha256'] not in versions: versions.append(version['sha256'])
            require(versions[-1] == version['sha256'], 'Cannot move the current pointer backwards.')
            self._json(path,seal({'schema_version':1,'canonical_url':url,'versions':versions,
                                 'latest':version['sha256']}),replace=True)
        return {'status':'stored','stored':True,'version_id':version['sha256'],
                'content_sha256':metadata['content_sha256'],'screening':decision}

    def _load(self,url,version_id):
        require(type(version_id) is str and re.fullmatch('[a-f0-9]{64}',version_id), 'Invalid version identity.')
        metadata = self._read_json(self.root/'versions'/(version_id+'.json'))
        expected = {'schema_version','canonical_url','final_url','content_type','kind','content_sha256',
                    'byte_length','retrieved_at','etag','last_modified','sha256'}
        require(set(metadata) == expected and metadata['sha256'] == version_id
                and metadata['canonical_url'] == url and type(metadata['schema_version']) is int
                and metadata['schema_version'] == 1 and metadata['kind'] in {'background','assigned_history'}
                and metadata['content_type'] in {'application/pdf','text/plain','text/html','application/xhtml+xml'}
                and text(metadata['retrieved_at'],100)
                and all(v is None or text(v) for v in (metadata['etag'],metadata['last_modified']))
                and canonical(metadata['final_url']) == metadata['final_url']
                and type(metadata['content_sha256']) is str and re.fullmatch('[a-f0-9]{64}',metadata['content_sha256'])
                and type(metadata['byte_length']) is int and 0 < metadata['byte_length'] <= self.max_bytes,
                'Invalid cached source metadata.')
        path = safe(self.root/'blobs'/(metadata['content_sha256']+'.bin'))
        require(path.is_file() and path.stat().st_size == metadata['byte_length'], 'Cached source bytes missing or changed.')
        body = path.read_bytes()
        require(sha256(body).hexdigest() == metadata['content_sha256'], 'Cached source content hash mismatch.')
        return metadata,body

    def lookup(self, url, *, condition, policy_sha256, screen, version_id=None):
        """Return bytes only after current screening; never fetches on a miss."""
        self._scope(condition, policy_sha256);url=canonical(url)
        with self._lock():
            _,index=self._index(url)
            if index is None: return {'status':'miss'}
            require(version_id is None or (type(version_id) is str and re.fullmatch('[a-f0-9]{64}',version_id)),
                    'Invalid requested source version.')
            selected=index['latest'] if version_id is None else version_id
            require(selected in index['versions'], 'Version is not bound to this URL.')
            metadata,body=self._load(url,selected)
        decision = self._screen(metadata,body,condition,policy_sha256,screen)
        if decision['decision'] != 'allowed':
            return {'status':'withheld','version_id':selected,'screening':decision}
        return {'status':'hit','version_id':selected,'metadata':deepcopy(metadata),'body':body,'screening':decision}
