# Saved-control model-cost benchmark core

**Status: the bounded Sol/Terra development screen completed on November 29, 2026. Independent receipt and blinded answer reviews are saved. This is not production model adoption, a fresh accuracy test, or completion of the full study.**

The intended experiment compares a new model's answers with already-saved Astra answers on one **exposed development case**, under the same current clues, source permissions, instructions and frozen 100-report history. This can screen a cheaper candidate. It is not a fresh randomized comparison or evidence of general accuracy, and it does not replace the history-versus-no-history study.

## Completed bounded screen

Private records are in `runtime/full_study_prep/model-screen-sol-terra-v2/`, especially `comparison-results.json` and `final-budget-audit.json`. The failed v1 handoff remains saved: it made no call and was fixed by exactly validating and reconstructing the engine task envelope.

Both candidates ran with and without the same frozen 100-report history. Sol used 32 calls and $0.521378386 estimated usage; Terra used 30 calls and $0.305615052. The combined trial used $0.826993438 of the shared $3 allowance. All 62 calls settled, no new unresolved holds remain, and the $80 global block was restored. The old Astra prediction-only control cost $1.335510888; its separate grading call is excluded from that comparison.

Two independent blinded agent reviewers rated both Sol answers and their Astra controls `partly_correct`. Both Terra answers were `unanswered` under the same rubric while controls remained `partly_correct`: no assessable causal mechanism was supplied. This does not label uncertainty itself as an error. A separate anonymous role review found no material difference in the matched General, Operations and Airports/ATC examples for Sol.

Sol is the preferred lower-cost candidate for a further controlled pilot. Terra is not recommended for core causal diagnosis on this evidence. Routine formatting with Terra, higher reasoning effort, and a mixed per-stage production policy remain untested. Fixed scientific inputs were preserved, but literal JSON ordering and downstream outputs differ; these are saved-control observations on one exposed case, not proof of general equivalence or an isolated causal model effect. Original predictions, scores, sources, learning and production model configuration are unchanged.

## Implemented boundary

`v3/model_cost_benchmark.py` provides the manifest validator and guarded injectable runner. `v3/model_cost_adapter.py` supplies the separately reviewed live adapter, and `scripts/model_cost_screen.py` exposes explicit preparation, inspection and run commands. None starts a provider call on import or preparation. The manifest records:

- exact full original, candidate and evaluator configurations; only the candidate's Astra model identifier may differ;
- file fingerprints for the engine, source policy, screening index, frozen history, pricing, grading protocol and the original pair/lock/two prediction records;
- the case, diagnosis task, current narrative, shared references and selected historical context;
- an explicitly exposed development case and exactly 100 history reports;
- a bounded per-arm call count and the shared budget path.

The runner requires a separately supplied trusted budget path, so an input manifest cannot select a different budget file. It checks the real budget before invoking an adapter. Each adapter must use the same budget object and route every model call through the provided guarded-provider factory, including research-planning calls. The guard checks the configuration, request body and returned model, preserving the returned packet before evaluating those checks. It rechecks the manifest and source files before and after calls. A changed file or model stops the run.

Only `without_history` and `with_history` are allowed. Both use the candidate configuration; the first receives no historical context. Each candidate has a separate manifest and output directory. One output directory binds permanently to one manifest. Each arm has one attempt: a failed, interrupted or completed attempt cannot be quietly restarted by changing a label. Responses, completed raw results, available partial engine results and failure records are retained separately. A known `ProviderError` can retain bounded, already-masked response text, usage and receipt identifiers only when its request matches the exact prepared request. Arbitrary exception messages and fields are not saved. Model/transport checks do not admit a model or grade its answers.

Source documents and model outputs must remain in ignored `runtime/` storage. Output files are private, content-sealed and written without overwriting an earlier different record. The shared execution budget retains the authoritative usage and unresolved reservation history; a benchmark failure is never assumed free.

## Source-to-input consistency

Validation reopens the original `pair.json`, `lock.json`, and both prediction envelopes through `PairedEvaluationStore._locked`. They must be sibling files for the same pair, both predictions must be completed, and their exact narrative, task and shared references must match the proposed input. The original model fingerprint must match the declared original configuration. It never opens the evaluator's reference answer.

The frozen notebook must have a valid content identity and exactly 100 distinct processed report IDs, and match the original pair's history identity. The validator reruns the existing deterministic `history_context` selector from that notebook and narrative. Both the proposed history input and the old history control's stored context/selection receipt must match. The baseline control must remain without historical learning. Merely rehashing a manifest with unrelated narrative, task, references or notes therefore does not validate it.

This checks consistency with already saved source/controls; it does not confer a new scientific approval, authenticate a reviewer, or independently re-audit every earlier source-history ancestor.

## Implemented live adapter

The callback interface remains a **trusted internal integration point, not a sandbox**. The reviewed adapter supplies the following controls; arbitrary callback code must not be substituted:

1. Preparation derives exact inputs from an already completed and evaluated original pair. It verifies that pair belongs to the declared execution and frozen 100-report lineage, and reuses the original source-reviewed observations. It does not open the reference answer, select new cases or approve new sources.
2. Full learning-lineage and active source-policy admission checks run before execution and again before acceptance. Lightweight checks pin runtime settings, source-configuration files and the prepared manifests before and after provider calls, including internal research planning. This avoids rereading the full history on every stage.
3. A dedicated `LiveProviders` instance uses the candidate configuration without changing global model settings. A frozen-pricing proxy sends reservations and settlements to the existing shared ledger. Sol and Terra have explicit, independently frozen candidate rates; existing Fable and Jev rates remain unchanged.
4. `research_tools.from_runtime` receives the guarded provider and the reviewed runtime source store. Gateway policy and index identities must match the prepared admission. The local app must be stopped, and an exclusive standalone lock serializes these runs. The port check is an operational exclusion, not an atomic lock against unrelated clients; no other paid process may run concurrently.
5. The adapter invokes the unchanged, manifest-bound installed `engine.run` with the original task, narrative, shared references and selected frozen history. It records runtime/source/model/trial admission. Returned output is preserved even if the final admission check fails. Acceptance binds the sealed result hash and never implies scientific approval.
6. The implemented exporter requires both accepted candidate arms and verifies their call records, decoder output, final wording and original locked controls before opening the existing evaluated reference. It creates anonymous comparison packets and a separate private mapping. See [MODEL_SCREEN_EVALUATION.md](MODEL_SCREEN_EVALUATION.md). It does not itself invoke an evaluator, spend money or apply a grade.
7. A separately budgeted, pinned original-model evaluator and independent blinded review must still judge cost, causal completeness, uncertainty, candidate retention and source support. A successful call or cheaper price does not establish equal reasoning quality.

The usual StudyService model-identity restrictions have not been weakened. Preparation and execution do not change global configuration, source policy, the learning checkpoint, model admission or existing results. The upcoming development trial changes only the candidate prediction model, separately for Sol and Terra; it leaves the original evaluator and Fable/Jev configuration fixed.

## Budget status

The $80 project ceiling remains the default block because recorded earlier commitments exceed it. The user separately approved **one $3 incremental trial total across Sol and Terra**, not $3 per candidate or per arm. Before any run, the root orchestrator must provide a sealed approval binding both candidate manifest hashes, the original pair and shared ledger, the verified starting reservation count, the $3 limit and at most 80 new calls. It controls any temporary shared-ledger allowance and restores the $80 block afterward. The adapter never changes the budget itself.

The trial counts only new settled charges and new unresolved holds after that fixed reservation boundary. Releasing an older hold cannot increase its $3 allowance. Each new reservation must fit both the trial allowance and the global ledger limit. A failed or uncertain call stops the attempt; there is no automatic retry. Offline fixture tests use temporary invented budgets, never the user's ledger.

Preparation stores separate `<output>/gpt-6.2-sol/` and `<output>/gpt-6.1-terra/` manifests. `run` requires an explicit `--trial-record`; preparation alone cannot authorize it. The next outstanding work is installing the reviewed files, conducting this bounded trial, checking its receipts and running the blinded quality comparison. A favorable result would support further testing, not automatic production adoption or completion of the full study.

## Verification

The 40 focused core/adapter tests check source/config changes, preserved returns on failure, wrong served models, attempt reuse and label changes, history isolation, symlinks, both exhausted-call and below-spend dollar limits, frozen candidate prices and the shared incremental allowance. The packet exporter has separate offline tests. No real test narratives, answers or credentials are fixtures.

```text
python3 -m unittest discover -s tests -p 'test_model_cost*.py' -v
python3 -m unittest discover -s tests -p 'test_model_screen_evaluation.py' -v
```

The system Python environment is used for verification; the older local Anaconda environment resolves temporary paths through a symlink unless tests explicitly resolve them. Tests now use resolved private temporary paths.
