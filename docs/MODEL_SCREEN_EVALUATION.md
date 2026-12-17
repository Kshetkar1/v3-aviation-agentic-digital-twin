# Blinded model-screen evaluation

`v3/model_screen_evaluation.py` prepares a **saved-control development screen**.
It compares the new candidate against the saved original within each history
condition. It does not reinterpret the two history conditions as two models,
replace earlier grades, admit a model, or claim a fresh randomized trial.

## Required records and read order

The caller supplies the existing model-cost manifest, candidate result root,
and a new private export directory. Before opening even the original evaluator
reference, `build_packets` requires:

- the manifest's original locked pair and exact source/configuration/history
  dependencies to pass the shared benchmark validator;
- both candidate arms to have a completed attempt and transport acceptance;
- each acceptance to bind `result_sha256` to the sealed result record;
- contiguous saved call packets, with requested and served model identities
  matching the candidate configuration;
- a real, non-scripted decoder packet, matching current observations and task;
- the final writer's source/candidate quote checks to pass;
- the saved accepted explanation and visible answer to match that decoder
  response and deterministic unavailable-numerics rendering.

Failed, partial, missing, altered or unaccepted candidate arms do not produce
packets. The exporter then reads the original evaluated reference under its
verified lock, requires the exact frozen V4 diagnosis rubric, and creates one
opaque pair for each history condition. It rechecks the manifest and candidate
records before returning the bundle. It never invokes a provider or retrieves
a new held-out answer.

## Public and private output

`export_packets(manifest_path, benchmark_root, output_root)` creates:

- `public/packet-01.json` and `public/packet-02.json`: opaque answers, the common
  reference, and frozen question/rubric. They omit model names, prices,
  condition labels, prior grades, raw runs and provenance paths.
- `private/mapping.json`: model/condition mapping and accepted result/control
  identities. Do not give this to the blinded reviewer.
- `bundle.json`: complete audit bundle, also private.

Only a completed export is usable. The function refuses an existing output
directory rather than overwrite an earlier review package. A failed filesystem
write may leave an incomplete directory; retain it and use a different output
directory after investigating the failure.

The packets contain `task_type`, `horizon`, `evaluation_context`,
`evaluation_protocol`, `reference` and `predictions`, so a separately pinned
original-model semantic evaluator can consume the existing schema. That future
caller still needs explicit budget and receipt handling. This module creates
no evaluator and grants no permission to spend.

`validate_review(packet, response)` reuses the existing V4 quote, reference
suitability and whole-pair judgment validation. It validates the supplied
exported packet's integrity and response; it does **not** save/apply grades.
A calling service must bind a returned review to the authoritative completed
bundle, retain the raw response and identify the reviewer before accepting it.
Do not treat an arbitrary self-sealed packet as approved source material.

## Interpretation and limitations

- Run two independently blinded reviews per matched condition; retain
  disagreements and existing grades separately.
- Compare causal completeness, source support, missing facts, uncertainty and
  unsupported assertions. Probability quality remains separate and is not
  available in this qualitative screen.
- Metadata blinding cannot prevent answer wording from revealing its origin.
- Content hashes detect inconsistent records, not a malicious rewrite of every
  source and receipt. They are not authentication or independent ground truth.
- The original case is already exposed. A favorable result can justify a later
  confirmation test; it cannot establish general accuracy or the best model.

## Verification

The offline tests use invented locked controls, a temporary budget, fake
non-network candidate packets and the real validation functions. They cover
missing/failed arms, changed controls, altered model/answer/quote records,
missing calls, stale protocol/manifest, output separation and immutable grades.

Run `python3 -m unittest discover -s tests -p 'test_model_screen_evaluation.py' -v`.
The module is worktree-only until reviewed and installed; no paid test has run.
