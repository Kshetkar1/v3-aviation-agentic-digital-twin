"""Opt-in, reversible exact-string deduplication within one request context.

No provider calls, summarization, file access or production integration. Receipts
must be retained as trusted caller state; hashes are consistency, not authority.
"""
from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
import re

FORMAT = 'context_evidence_registry_v1'
MAX_BYTES = 2_000_000
MAX_DEPTH = 64
MAX_NODES = 100_000
MAX_REFERENCES = 10_000

class EvidencePackingError(ValueError):
    pass

def _require(ok, message):
    if not ok:
        raise EvidencePackingError(message)

def _validate(value):
    count = 0
    def visit(item, depth, active):
        nonlocal count
        count += 1
        _require(count <= MAX_NODES and depth <= MAX_DEPTH, 'JSON exceeds packing complexity limits.')
        if item is None or type(item) in (str, bool, int):
            return
        if type(item) is float:
            _require(math.isfinite(item), 'JSON numbers must be finite.')
            return
        _require(type(item) in (dict, list), 'Only ordinary JSON values are supported.')
        identity = id(item)
        _require(identity not in active, 'Cyclic JSON cannot be packed.')
        active.add(identity)
        try:
            if type(item) is dict:
                _require(all(type(k) is str for k in item), 'Object keys must be strings.')
                children = item.values()
            else:
                children = item
            for child in children:
                visit(child, depth + 1, active)
        finally:
            active.remove(identity)
    visit(value, 0, set())

def _wire(value, canonical=False):
    _validate(value)
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=canonical).encode('utf-8')
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
        raise EvidencePackingError('JSON is not encodable.') from None
    _require(len(raw) <= MAX_BYTES, 'Request exceeds packing byte limit.')
    return raw

def _hash(value):
    return hashlib.sha256(_wire(value, True)).hexdigest()

def _strings(value):
    if type(value) is str:
        yield value
    elif type(value) is list:
        for child in value:
            yield from _strings(child)
    elif type(value) is dict:
        for child in value.values():
            yield from _strings(child)

def pack_task(task, *, min_length=160):
    """Return separate task and integrity receipt; keep original if larger.

    Only repeated exact context string values are candidates. Instructions,
    output schema, all non-context fields, provenance and object/list structure
    remain unchanged. Marker-looking original values are safe because only
    receipt-listed paths are dereferenced.
    """
    original_wire = _wire(task)
    _require(type(task) is dict and type(task.get('context')) is dict, 'A task with an object context is required.')
    _require(type(min_length) is int and min_length >= 64, 'Use a minimum string length of at least 64.')
    counts = Counter(_strings(task['context']))
    selected = [text for text, count in counts.items() if count >= 2 and len(text.encode('utf-8')) >= min_length]
    _require(len(selected) <= 4096, 'Too many distinct evidence strings.')
    registry = {'e' + str(i + 1): text for i, text in enumerate(selected)}
    identifiers = {text: key for key, text in registry.items()}
    references = []
    def replace(value, path):
        if type(value) is str and value in identifiers:
            key = identifiers[value]
            references.append({'path': path, 'id': key})
            return {'evidence_ref': key}
        if type(value) is dict:
            return {key: replace(child, path + [key]) for key, child in value.items()}
        if type(value) is list:
            return [replace(child, path + [i]) for i, child in enumerate(value)]
        return deepcopy(value)
    packed = deepcopy(task)
    data = replace(task['context'], [])
    _require(len(references) <= MAX_REFERENCES, 'Too many evidence references.')
    packed['context'] = {'representation': FORMAT, 'evidence_texts': registry, 'data': data}
    packed_wire = _wire(packed)
    applied = bool(registry) and len(packed_wire) < len(original_wire)
    if not applied:
        packed, packed_wire, registry, references = deepcopy(task), original_wire, {}, []
    receipt = {'schema_version': 1, 'format': FORMAT, 'applied': applied,
               'min_length': min_length, 'original_sha256': _hash(task),
               'packed_sha256': _hash(packed), 'original_bytes': len(original_wire),
               'packed_bytes': len(packed_wire), 'string_sha256': {k: _hash(v) for k, v in registry.items()},
               'references': references}
    receipt['receipt_sha256'] = _hash(receipt)
    _require(unpack_task(packed, receipt) == task, 'Exact reconstruction failed.')
    return {'task': packed, 'receipt': receipt}

def unpack_task(packed, receipt):
    """Restore original JSON from an unchanged packed task and trusted receipt."""
    packed_wire = _wire(packed)
    _wire(receipt)
    keys = {'schema_version', 'format', 'applied', 'min_length', 'original_sha256', 'packed_sha256',
            'original_bytes', 'packed_bytes', 'string_sha256', 'references', 'receipt_sha256'}
    _require(type(receipt) is dict and set(receipt) == keys, 'Invalid packing receipt.')
    raw = {k: v for k, v in receipt.items() if k != 'receipt_sha256'}
    _require(type(receipt['schema_version']) is int and receipt['schema_version'] == 1 and
             receipt['format'] == FORMAT and type(receipt['applied']) is bool and
             type(receipt['min_length']) is int and receipt['min_length'] >= 64 and
             all(type(receipt[k]) is int and 0 <= receipt[k] <= MAX_BYTES for k in ('original_bytes', 'packed_bytes')) and
             all(type(receipt[k]) is str and re.fullmatch(r'[a-f0-9]{64}', receipt[k]) for k in
                 ('original_sha256', 'packed_sha256', 'receipt_sha256')) and
             _hash(raw) == receipt['receipt_sha256'], 'Packing receipt changed.')
    _require(_hash(packed) == receipt['packed_sha256'] and len(packed_wire) == receipt['packed_bytes'], 'Packed request changed.')
    _require(type(packed) is dict and type(packed.get('context')) is dict, 'Invalid packed task.')
    restored = deepcopy(packed)
    refs, hashes = receipt['references'], receipt['string_sha256']
    _require(type(refs) is list and type(hashes) is dict and len(refs) <= MAX_REFERENCES, 'Invalid reference inventory.')
    if receipt['applied']:
        context = packed['context']
        _require(set(context) == {'representation', 'evidence_texts', 'data'} and context['representation'] == FORMAT,
                 'Invalid registry context.')
        registry = context['evidence_texts']
        _require(type(registry) is dict and type(context['data']) is dict and set(registry) == set(hashes) and bool(registry), 'Registry inventory changed.')
        _require(all(type(text) is str and len(text.encode('utf-8')) >= receipt['min_length'] and _hash(text) == hashes[key]
                     for key, text in registry.items()), 'Evidence text changed.')
        restored['context'] = deepcopy(context['data'])
        used, paths = Counter(), set()
        for ref in refs:
            _require(type(ref) is dict and set(ref) == {'path', 'id'}, 'Invalid evidence reference.')
            path, key = ref['path'], ref['id']
            _require(type(path) is list and 1 <= len(path) <= MAX_DEPTH and
                     all(type(p) in (str, int) for p in path) and type(key) is str and key in registry,
                     'Invalid reference path or identifier.')
            signature = json.dumps(path)
            _require(signature not in paths, 'Duplicate reference path.')
            paths.add(signature)
            target = restored['context']
            for component in path[:-1]:
                if type(target) is dict:
                    _require(type(component) is str and component in target, 'Unknown object path.')
                else:
                    _require(type(target) is list and type(component) is int and 0 <= component < len(target), 'Unknown array path.')
                target = target[component]
            last = path[-1]
            if type(target) is dict:
                _require(type(last) is str and last in target, 'Unknown object reference.')
            else:
                _require(type(target) is list and type(last) is int and 0 <= last < len(target), 'Unknown array reference.')
            _require(target[last] == {'evidence_ref': key}, 'Evidence marker changed.')
            target[last] = registry[key]; used[key] += 1
        _require(set(used) == set(registry) and all(n >= 2 for n in used.values()), 'Unused or incomplete registry references.')
    else:
        _require(not refs and not hashes, 'Inactive receipt contains references.')
    _require(_hash(restored) == receipt['original_sha256'] and len(_wire(restored)) == receipt['original_bytes'], 'Restored request does not match original.')
    return restored
