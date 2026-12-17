# Exact evidence packing — offline candidate

`v3/evidence_packing.py` is an **opt-in, pure transformation**. It makes no model call, opens no file, changes no production setting, and is not connected to the engine. It does not authorize a study or a source.

## What it does

`pack_task(task)` identifies repeated, byte-exact string values inside `task.context`. Strings must occur at least twice and be at least 160 UTF-8 bytes by default (the caller may choose a threshold of 64 or more). It puts each selected string once in `context.evidence_texts`, replaces its occurrences in `context.data` with an `evidence_ref`, and retains a separate receipt with exact reference paths and text hashes.

The top-level instructions, output schema, and all other fields remain unchanged. Source identifiers, evidence kinds, candidate IDs, ordering, uncertainty and role relationships remain in the context structure. Different text is never merged, even when it looks semantically similar. This is not summarization.

The receipt is **not part of the proposed model prompt**. `unpack_task(packed_task, trusted_receipt)` reconstructs the original JSON and verifies its content identity and encoded length. The exact path list distinguishes generated references from marker-shaped dictionaries that already existed in the source. If registry overhead does not reduce prompt bytes, the original task is returned unchanged.

The transformation preserves ordinary JSON object/list content and order in memory. It does not promise that a third-party serializer preserves the original raw wire string's whitespace or object-key order.

## API

```python
from v3.evidence_packing import pack_task, unpack_task

candidate = pack_task(original_task)
assert unpack_task(candidate["task"], candidate["receipt"]) == original_task
# candidate["task"] is a proposed representation, NOT automatically approved input.
```

The receipt binds original and packed content hashes, byte counts, registry text hashes and the exact reference paths. A caller must retain it as trusted prepared state and independently bind it to the reviewed original task and source configuration. A newly resealed receipt is not proof of authorization. Hashes detect inconsistency, not a malicious rewrite of every record.

Bounds reject non-finite values, non-JSON types, cycles, more than 64 nesting levels, over 100,000 nodes, tasks above 2 MB, more than 4,096 registry strings or more than 10,000 references. Unknown, duplicate, invalid, missing or changed reference paths fail reconstruction. No input is truncated to fit.

## Measured offline result

Read-only replay of **86 generative requests** from the previously exposed Sol, Terra and mixed-model development comparisons reconstructed every original task exactly. No held-out case was opened and no new model call ran.

| Saved configuration | Requests | Packed requests | Original prompt bytes | Proposed bytes | Reduction |
| --- | ---: | ---: | ---: | ---: | ---: |
| Sol | 30 | 6 | 430,546 | 410,088 | 4.75% |
| Terra | 28 | 6 | 376,018 | 365,532 | 2.79% |
| Mixed | 28 | 6 | 437,618 | 413,609 | 5.49% |
| Total | 86 | 18 | 1,244,182 | 1,189,229 | 4.42% |

Across this sample, synthesis prompt bytes decreased 12.55%, final decoding 14.18%, and final review 13.53%. Other requests remained unchanged. The six separate Jev requests were outside this transformation.

The detailed measurement is saved privately as `runtime/full_study_prep/input-cost-audit-v1/evidence-packing-offline-measurement.json` in the main app workspace. These are **prompt byte measurements, not measured tokenizer counts, billing savings or equivalent model quality**. The metadata receipt must not accidentally be sent too, which would undo part of the reduction.

## What remains before activation

- Independent code review and integrated offline verification.
- A versioned experimental adapter that binds the representation to the precise stage, task, source policy and returned response; preserve failures and actual sent requests.
- A small separately budgeted comparison proving that the model can resolve references, produce exact source quotations, retain uncertainty and preserve causal completeness.
- Actual token and cost measurements. Do not assume that a 4.42% byte reduction is a 4.42% token or dollar reduction.

Packing within one request does not remove the need to provide context to a different independent request. No shared free model memory is created. Broad source discovery, passage retrieval, cross-request reuse and source screening remain separate work.

## Tests

`python3 -m unittest discover -s tests -p 'test_evidence_packing.py' -v`

Invented fixtures cover exact reconstruction, Unicode, unchanged instructions/schema, preserved provenance, marker collisions, deterministic output, no-benefit fallback, isolated receipts, changed registry text, corrupted references, non-finite values, cycles and nesting limits.
