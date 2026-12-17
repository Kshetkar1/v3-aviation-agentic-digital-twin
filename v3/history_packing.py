"""Whole-note packing against the actual serialized specialist request body."""
from copy import deepcopy
from .model_contracts import digest
from .providers import provider_request_bytes, MAX_PROVIDER_REQUEST_BYTES


class HistoryPackingError(ValueError):
    def __init__(self, message, receipt):
        super().__init__(message)
        self.packing_receipt = receipt


def pack_history_task(task, request_body):
    """Keep all qualifiers with any retained note; never edit current evidence.

    request_body is the same pure envelope builder used by the provider.
    The original notebook/retrieval context is never mutated.
    """
    base = deepcopy(task)
    history = base["context"].pop("historical_knowledge", None)
    base["context"].pop("historical_note_ids", None)
    if history is None:
        return base, None
    notes = history["state"]["after"]["notes"]
    ids = [digest(note) for note in notes]
    base_size = provider_request_bytes(request_body(base))
    receipt = {"schema_version": 1, "method": "whole_note_actual_wire_v1",
               "knowledge_version": history["knowledge_version"], "role": history["role"],
               "included_note_ids": [], "omitted_note_ids": ids,
               "base_wire_bytes": base_size, "wire_bytes": base_size,
               "limit_bytes": MAX_PROVIDER_REQUEST_BYTES,
               "qualifiers_policy": "All existing role limitations accompany every nonempty selection.",
               "full_notebook_preserved": True}
    if base_size > MAX_PROVIDER_REQUEST_BYTES:
        raise HistoryPackingError("The complete current observations and references exceed request capacity even without historical notes. No inputs were truncated.", receipt)
    selected = []
    packed = base
    for note in notes:
        trial = deepcopy(base)
        included = selected + [deepcopy(note)]
        copied = deepcopy(history)
        copied["state"]["after"] = {"notes": included, "note_count": len(included),
                                      "report_ids": sorted({n["report_id"] for n in included})}
        copied["state"]["status"] = "notes_added"
        trial["context"]["historical_knowledge"] = copied
        trial["context"]["historical_note_ids"] = [digest(n) for n in included]
        size = provider_request_bytes(request_body(trial))
        if size <= MAX_PROVIDER_REQUEST_BYTES:
            selected = included
            packed = trial
            receipt["wire_bytes"] = size
    receipt["included_note_ids"] = [digest(note) for note in selected]
    receipt["omitted_note_ids"] = [identity for identity in ids if identity not in receipt["included_note_ids"]]
    receipt["task_sha256"] = digest(packed)
    receipt["request_body_sha256"] = digest(request_body(packed))
    receipt["receipt_sha256"] = digest(receipt)
    return packed, receipt
