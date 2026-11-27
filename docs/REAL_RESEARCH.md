# Real-source research preparation

The real dataset path is separate from the invented electrical-bench experiment. Nothing in this module applies bench probability tables to an aircraft narrative.

## Frozen cohort

The November 23 base NTSB archives are selected at aircraft/event level: FAR Part 121, accident classification, event year 1982–2026, at least one nonempty factual/final narrative, and a nonempty probable-cause narrative on the same event/aircraft key. The frozen result has 1,137 events and 1,183 eligible aircraft records. All eligible aircraft from the same event stay together.

The deterministic partition has 796 historical-learning events (830 aircraft records) and 341 shared-test events (353 aircraft records). The viewed walkthrough event is forced into historical learning. The same test partition is used by both conditions. This does not establish that every case was absent from previous human or model exposure. November weekly revisions remain separate.

## Real report memory

`scripts/prepare_real_research.py` verifies the frozen source hashes and prepares a private package beneath `runtime/real_research/`:

- `training/`: all three complete source narrative fields from each selected historical aircraft report, unchanged, with field hashes and provenance.
- `knowledge.json`: source-backed report inventory, deterministic keyword recipients for the nine roles plus general, and a lexical retrieval index.
- `candidates/`: source-exact opening factual sentence proposals for test cases. A missing factual narrative produces no candidate; the final narrative is not silently substituted.
- `evaluator/references.json`: test probable causes, kept out of predictor requests.
- `manifest.json`: counts, input/output hashes and explicit unresolved readiness conditions.

This is a persistent source-backed knowledge update. It is not training foundation-model weights, and preparation does not claim that live specialists have read all historical reports. At query time the history condition retrieves a bounded number of complete matching reports from the historical-learning partition; no-history receives none. General has access to the full historical library. Keyword recipients and lexical matches are implementation choices, not evidence of correct causal understanding.

“Complete” here means all available source narrative fields preserved without truncation. The Access narrative fields do not include every docket exhibit or report attachment. Historical reports may also mention another event; semantic cross-case references have not been exhaustively audited.

## Review before prediction

`RealResearchStore.review_task(task_id)` exposes only a proposed factual prefix. It does not open final-summary or cause text. A prefix can still contain an outcome or later finding, so every task remains unapproved until a reviewer explicitly confirms cause leakage, outcome leakage, and timing, and selects an exact span from that source prefix.

`approve_task(task_id, review)` records that declaration and source identity. The software verifies the exact span and stores an immutable review record; it cannot prove the reviewer's semantic judgment. Cases without a suitable prefix require separately reviewed source preparation. They are not replaced with invented evidence.

## Paired execution and final comparison

`run_pair(task_id, runner, shared_references, history_limit=3, execution_settings=None)` requires an approved task and an explicitly supplied execution callback. The callback receives a request dictionary with `condition`, `mode`, `narrative`, `historical_reports`, `shared_references`, `execution_settings`, and `knowledge_sha256`.

Both arms receive the identical approved observation, shared references and settings. Only the history condition receives retrieved historical reports. Its retrieval receipt records all report IDs, hashes and the selection method. The callback must honor the settings and common references; this module does not instantiate or charge providers automatically. Both results are saved before a prediction lock is written. Failed arms are preserved and produce no completed comparison lock.

`evaluate_pair(run_id, scorer)` first verifies that both predictions are complete and unchanged. Only then does it open the test reference store and invoke a separately supplied scorer. Evaluation access and failed scoring attempts are recorded. Scoring is never fabricated or treated as valid merely because the pipeline ran.

`pilot_plan(task_ids, ...)` accepts at most ten reviewed tasks. Costs are computed only from explicitly supplied whole-arm token estimates and pricing; omitted rates produce an unavailable estimate. It starts no calls. A live pilot must record actual usage and failures before projecting cost to the full cohort.

## Numerical readiness

The source database includes retrospective `Findings` with finding codes, descriptions and cause/factor flags, and `Events_Sequence` with occurrence codes, descriptions and occurrence ordering. These can be useful eventual labels. Their schema alone does not establish when a narrative clue was available, a quantitative observation likelihood, or a causal transition model.

No empirically justified aircraft Bayesian model has been derived here. Diagnosis/prognosis probabilities remain unavailable unless a separately reviewed observation/transition model is admitted. Defining reviewed targets, observation timing, scoring and calibration is still required before calling this a held-out numerical validation study. There is no silent fallback to invented probabilities.

## Ownership and privacy

The raw official-source archives are read without modification. Private reports, review records, references and results live only under ignored runtime storage with owner-only files. This file layout does not by itself isolate processes running as the same user. An independent evaluation environment must enforce predictor/evaluator access boundaries before an unseen-study claim.

Focused checks: `python3 -m unittest tests.test_real_cohort tests.test_real_research -v`. The fixtures in those tests are invented software test records and are not presented as the real research dataset.

## Saved preparation checkpoint

The actual source package is `runtime/real_research/6b726213a9b94631a1b92fe980401103/`. It contains 830 intact historical narrative records from 796 training events and 353 aircraft review tasks from 341 shared-test events. There are 251 proposed factual prefixes; 102 tasks have no factual prefix and require other reviewed evidence. None of the test tasks is approved or has been run.

Source ZIP and staged MDB hashes were checked before extraction. The prepared training/test identities have no overlap. All 1,185 non-evaluator source files passed the recorded hash check; verification did not open the test cause store. The 13 focused cohort/preparation tests passed. Preparation used zero provider calls and no invented numerical parameters.

The second UI walkthrough is separately saved in `runtime/real_walkthrough/dfw06fa056-preflight-observation.json`. Its exact factual observation comes from an event already in the training partition; the cause and final narrative are not displayed. It is not a held-out result.
