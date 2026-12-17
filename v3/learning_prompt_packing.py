"""Opt-in lossless prior-note references for a separate development benchmark.

This module does no I/O and is not connected to production learning. The packed
map values are indexes into the unchanged notes array, not edited lesson text.
Its envelope/receipt identify the representation. Source review, model behavior,
cost savings and study admission remain separate checks.
"""
from copy import deepcopy
import hashlib
import json
import math
import re

VERSION = "prior_note_reference_map_v1"
MAX_TASK_BYTES = 250000


class LearningPromptPackingError(ValueError):
    pass


def _require(ok, message):
    if not ok:
        raise LearningPromptPackingError(message)


def _json_tree(value, active=None):
    """Only finite, ordinary JSON; reject aliases such as bool-as-index later."""
    active = set() if active is None else active
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        _require(math.isfinite(value), "Packing requires finite JSON data.")
        return
    _require(type(value) in (dict, list), "Packing requires ordinary JSON objects and arrays.")
    identity = id(value)
    _require(identity not in active, "Packing does not accept cyclic JSON data.")
    active.add(identity)
    try:
        if type(value) is dict:
            _require(all(type(key) is str for key in value), "JSON object keys must be strings.")
            for item in value.values():
                _json_tree(item, active)
        else:
            for item in value:
                _json_tree(item, active)
    finally:
        active.remove(identity)


def _wire(value, *, canonical=False):
    try:
        _json_tree(value)
        return json.dumps(value, ensure_ascii=False, allow_nan=False,
                          sort_keys=canonical,
                          **({"separators": (",", ":")} if canonical else {})).encode("utf-8")
    except (RecursionError, UnicodeError, OverflowError):
        raise LearningPromptPackingError("Packing requires bounded, encodable JSON data.") from None


def _digest(value):
    return hashlib.sha256(_wire(value, canonical=True)).hexdigest()


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _parts(task):
    _require(type(task) is dict, "The learning task must be an object.")
    data = _wire(task)
    _require(len(data) <= MAX_TASK_BYTES, "The learning task exceeds the packing size limit.")
    context = task.get("context")
    _require(type(context) is dict, "The task needs a context object.")
    previous = context.get("prior_specialist_knowledge")
    _require(type(previous) is dict and type(previous.get("notes")) is list,
             "The task needs its original prior-notes array.")
    notes = previous["notes"]
    mapping = context.get("prior_note_ids")
    _require(type(mapping) is dict and all(_hash(key) for key in mapping),
             "Prior note references must use exact note hashes.")
    _require(all(type(note) is dict for note in notes), "Each prior note must be an object.")
    first = {}
    for index, note in enumerate(notes):
        first.setdefault(_digest(note), index)
    _require(set(mapping) == set(first), "Prior note references must cover exactly the original notes.")
    return context, notes, mapping, first, data


def _receipt(original, packed, notes, refs):
    value = {"schema_version": 1, "packing_version": VERSION,
             "original_task_sha256": _digest(original),
             "original_wire_sha256": hashlib.sha256(_wire(original)).hexdigest(),
             "packed_task_sha256": _digest(packed),
             "packed_wire_sha256": hashlib.sha256(_wire(packed)).hexdigest(),
             "note_table_sha256": _digest(notes), "reference_map_sha256": _digest(refs),
             "note_count": len(notes), "reference_count": len(refs),
             "original_json_bytes": len(_wire(original)), "packed_json_bytes": len(_wire(packed))}
    return {**value, "receipt_sha256": _digest(value)}


def pack(task):
    """Return a versioned envelope; leave task and all evidence untouched.

    Exact map-value wire representations must match their original note objects;
    otherwise representing them by reference would change serialized content.
    Duplicate identical notes stay in the array and use their first index.
    """
    _, notes, mapping, first, _ = _parts(task)
    for key, value in mapping.items():
        _require(type(value) is dict and _digest(value) == key
                 and _wire(value) == _wire(notes[first[key]]),
                 "A note hash must identify its exact original note representation.")
    original = deepcopy(task)
    packed = deepcopy(task)
    refs = {key: first[key] for key in mapping}
    packed["context"]["prior_note_ids"] = refs
    return {"schema_version": 1, "packing_version": VERSION, "packed_task": packed,
            "receipt": _receipt(original, packed, notes, refs)}


def _reconstruct(envelope):
    _require(type(envelope) is dict and set(envelope) ==
             {"schema_version", "packing_version", "packed_task", "receipt"},
             "Unexpected packed learning envelope fields.")
    _require(type(envelope["schema_version"]) is int and envelope["schema_version"] == 1
             and envelope["packing_version"] == VERSION, "Unknown learning packing version.")
    _, notes, mapping, first, _ = _parts(envelope["packed_task"])
    for key, index in mapping.items():
        _require(type(index) is int and 0 <= index < len(notes) and index == first[key]
                 and _digest(notes[index]) == key,
                 "A packed note reference has an invalid index or note identity.")
    original = deepcopy(envelope["packed_task"])
    original["context"]["prior_note_ids"] = {key: deepcopy(notes[index]) for key, index in mapping.items()}
    return original


def validate(envelope, *, original_task=None):
    """Verify full reconstruction and receipt; optionally bind an external source.

    Hashes establish integrity against the supplied original, not authentication
    or evidence quality. A wholly different internally valid envelope requires
    original_task (or its trusted receipt identity) to detect substitution.
    """
    original = _reconstruct(envelope)
    expected = pack(original)
    _require(_wire(envelope, canonical=True) == _wire(expected, canonical=True),
             "Packed task or reconstruction receipt changed.")
    if original_task is not None:
        _parts(original_task)
        _require(_wire(original_task) == _wire(original),
                 "The packed envelope differs from the supplied original task.")
    return deepcopy(envelope)


def unpack(envelope):
    """Return an independent copy of the exact validated original task."""
    validate(envelope)
    return _reconstruct(envelope)
