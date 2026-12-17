"""Private raw-search response reuse; never source or prediction admission.

Wrap only a trusted raw transport. RawSourceDiscovery MUST screen every returned
result, including hits. This module neither fetches URLs nor invokes a model.
"""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import fcntl
import json
import math
import os
import re
import tempfile
import time
import uuid

from .discovery_cache import safe, digest, seal, verify

MAX_RESPONSE_BYTES = 100_000

class SearchCacheError(ValueError):
    pass

def require(ok, message):
    if not ok:
        raise SearchCacheError(message)

def wire(value):
    count = 0
    def visit(v, depth, active):
        nonlocal count
        count += 1
        require(depth <= 32 and count <= 20_000, 'Search JSON exceeds complexity limit.')
        if v is None or type(v) in (str, int, bool): return
        if type(v) is float:
            require(math.isfinite(v), 'Search JSON must be finite.'); return
        require(type(v) in (dict, list), 'Search JSON must use ordinary values.')
        require(id(v) not in active, 'Cyclic search JSON is invalid.')
        active.add(id(v))
        try:
            if type(v) is dict:
                require(all(type(k) is str for k in v), 'Search JSON keys must be strings.')
                values = v.values()
            else: values = v
            for item in values: visit(item, depth+1, active)
        finally: active.remove(id(v))
    visit(value, 0, set())
    try: data = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise SearchCacheError('Search JSON is not encodable.') from None
    require(len(data) <= MAX_RESPONSE_BYTES + 10_000, 'Search JSON exceeds byte limit.')
    return data

def validate_request(request):
    wire(request)
    require(type(request) is dict and set(request) == {'schema_version','query','max_results','request_sha256'},
            'Use the complete raw-search request.')
    require(type(request['schema_version']) is int and request['schema_version'] == 1 and
            type(request['query']) is str and 1 <= len(request['query'].strip()) <= 512 and
            all(ord(c) >= 32 for c in request['query']) and
            type(request['max_results']) is int and 1 <= request['max_results'] <= 10 and
            request['request_sha256'] == digest({k:v for k,v in request.items() if k != 'request_sha256'}),
            'Raw-search request binding is invalid.')

def validate_response(response, request):
    data = wire(response)
    require(len(data) <= MAX_RESPONSE_BYTES and type(response) is dict and
            set(response) == {'request_sha256','results'} and
            response['request_sha256'] == request['request_sha256'] and
            type(response['results']) is list and len(response['results']) <= request['max_results'],
            'Raw-search response binding is invalid.')
    for result in response['results']:
        require(type(result) is dict and {'url','title','snippet'} <= set(result) <=
                {'url','title','snippet','publication_date'} and
                all(type(v) is str and len(v) <= (4000 if k == 'url' else 6000) for k,v in result.items()),
                'Raw-search metadata shape is invalid.')

class CachedSearchBackend:
    """Callable transport wrapper. Cache hits do not confer content approval.

    ``last_receipt`` is separate from the unchanged raw response schema. An
    uncertain backend or storage failure permanently halts this instance.
    No exception text is retained; bounded raw responses are private audit data.
    """
    def __init__(self, backend, root, backend_id, ttl_seconds=86400, clock=time.time):
        require(callable(backend) and callable(clock), 'Explicit backend and clock are required.')
        require(type(backend_id) is str and re.fullmatch(r'[a-zA-Z0-9._-]{1,80}', backend_id),
                'A versioned backend identity is required.')
        require(type(ttl_seconds) in (int,float) and math.isfinite(ttl_seconds) and 0 < ttl_seconds <= 604800,
                'TTL must be positive and at most seven days.')
        self.backend,self.root,self.backend_id = backend,safe(root),backend_id
        self.ttl_seconds,self.clock = ttl_seconds,clock
        self._frozen = (backend,self.root,backend_id,ttl_seconds,clock)
        self._last_receipt = None
        self.halted = False

    @property
    def last_receipt(self): return deepcopy(self._last_receipt)

    @contextmanager
    def _lock(self):
        safe(self.root).mkdir(parents=True,exist_ok=True,mode=0o700)
        p=safe(self.root/'search.lock')
        with p.open('a+') as stream:
            os.chmod(p,0o600);fcntl.flock(stream,fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(stream,fcntl.LOCK_UN)

    def _write(self,path,value,replace=False):
        path=safe(path);safe(path.parent).mkdir(parents=True,exist_ok=True,mode=0o700)
        data=wire(value);fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.search-')
        try:
            with os.fdopen(fd,'wb') as out:
                os.fchmod(out.fileno(),0o600);out.write(data);out.flush();os.fsync(out.fileno())
            safe(path)
            if replace: os.replace(tmp,path)
            else: os.link(tmp,path)
        finally: Path(tmp).unlink(missing_ok=True)

    def _read(self,path):
        path=safe(path)
        require(path.is_file() and path.stat().st_size <= MAX_RESPONSE_BYTES+10_000,'Cached search is missing or oversized.')
        def unique(pairs):
            d={}
            for k,v in pairs:
                require(k not in d,'Duplicate cached JSON field.');d[k]=v
            return d
        try:
            v=json.loads(path.read_text(),object_pairs_hook=unique,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            wire(v);verify(v);return v
        except (ValueError,TypeError,UnicodeError,RecursionError,OSError):
            raise SearchCacheError('Cached search record failed validation.') from None

    def __call__(self,request):
        require(not self.halted, 'Search backend is halted; no automatic retry.')
        require((self.backend,self.root,self.backend_id,self.ttl_seconds,self.clock)==self._frozen,
                'Search-cache configuration changed.')
        validate_request(request)
        expected=deepcopy(request)
        key=digest({'backend_id':self.backend_id,'request':expected})
        path=self.root/'entries'/(key+'.json')
        event={'schema_version':1,'kind':'raw_search_cache_event','backend_id':self.backend_id,
               'request_sha256':expected['request_sha256'],'cache_key':key,
               'cache_hit':False,'backend_called':False}
        response=None
        with self._lock():
            try:
                now=self.clock()
                require(type(now) in (int,float) and math.isfinite(now) and now>=0,'Clock must return finite UTC seconds.')
                event['time']=now
                if safe(path).exists():
                    entry=self._read(path)
                    require(set(entry)=={'schema_version','kind','backend_id','request','stored_at','response','sha256'} and
                            type(entry['schema_version']) is int and entry['schema_version']==1 and
                            entry['kind']=='raw_search_cache_entry' and entry['backend_id']==self.backend_id and
                            entry['request']==expected and type(entry['stored_at']) in (int,float) and
                            math.isfinite(entry['stored_at']) and 0<=entry['stored_at']<=now,
                            'Cached search scope or timestamp differs.')
                    validate_response(entry['response'],expected)
                    if now-entry['stored_at'] < self.ttl_seconds:
                        response=entry['response'];event.update(cache_hit=True,status='hit',response_sha256=digest(response))
                        self._last_receipt=seal(event)
                        return deepcopy(response)
                event['backend_called']=True
                self.halted=True
                sent=deepcopy(expected);response=self.backend(sent)
                require(sent==expected,'Backend changed the raw-search request.')
                validate_response(response,expected)
                entry=seal({'schema_version':1,'kind':'raw_search_cache_entry','backend_id':self.backend_id,
                            'request':expected,'stored_at':now,'response':deepcopy(response)})
                audit=seal({**event,'status':'returned_valid_raw_metadata','response':deepcopy(response)})
                self._write(self.root/'attempts'/(uuid.uuid4().hex+'.json'),audit)
                self._write(path,entry,replace=True)
                event.update(status='miss',response_sha256=digest(response))
                self._last_receipt=seal(event);self.halted=False
                return deepcopy(response)
            except Exception:
                self.halted=True
                failure={**event,'status':'failed','reason':'backend_or_cache_validation_failure'}
                if response is not None:
                    try:
                        if len(wire(response))<=MAX_RESPONSE_BYTES:failure['raw_response']=deepcopy(response)
                    except (ValueError,TypeError,UnicodeError,RecursionError):pass
                self._last_receipt=seal({**event,'status':'failed','reason':'backend_or_cache_validation_failure'})
                self._write(self.root/'attempts'/(uuid.uuid4().hex+'.json'),seal(failure))
                raise SearchCacheError('Search backend or cache failed; no automatic retry.') from None
