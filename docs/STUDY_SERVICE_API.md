# Saved-study orchestration

`StudyService(root, studies=None, learning=None, research_store=None,
engine_runner=None)` in `v3.study_service` binds the existing `StudyStore`,
`StudyLearningStore`, `RealResearchStore`, engine and `StudyRunner`. Dependencies
can be injected for offline verification. The default engine remains the
existing two-coordinator architecture.

## Preparation and inspection

- `catalog(study_id)` reads approved observation reviews and metadata. It does
  not read evaluator answers. Empty reviewed inventories are explicitly blocked.
- `prepare(study_id, learning_plan_id, execution_settings)` returns
  `{plan,binding,status}`. Use `plan.sha256` as the execution-plan ID.
- `status(plan_id)` returns runner state, actual learning progress, paired
  prediction metadata, raw engine results and their step events. It does not
  include evaluator reference contents. Cancelled raw attempts remain available.
- `request_pause`, `request_stop`, and `resume` take the execution-plan ID.

Execution settings require:

```json
{
  "mode": "live",
  "task_scope": "full_study",
  "shared_references": [],
  "source_policy_sha256": "64 hex characters",
  "shared_model_sha256": "64 hex characters"
}
```

`reviewed_tasks_only` is the other scope. It is explicitly a partial run, not a
completed full study. Full-study preparation rejects remaining unreviewed tasks.
Optional settings are `model_contract`, `baseline_parameter_snapshot`,
`history_parameter_snapshot`, `baseline_admitted_model`, `history_admitted_model`.
Supplying a draft does not admit its numerical model.

Additional optional settings are `semantic_evaluator` (`provider`, `model_id`,
`prompt_version` is `paired_semantic_review_v1`, `paired_semantic_review_v2_blinded`,
or opt-in `paired_semantic_review_v3_rubric_bound`) and `semantic_reference_review`
(`approved=true`, `reviewer`, `scope`). Both are frozen in shared settings. The
explicit text-reference approval authorizes source-verified diagnosis narrative
comparison; it does not create reviewed probability labels. Without that approval,
an injected semantic callback cannot silently make an unreviewed reference eligible.

The exact question/task type comes from saved study setup. Retrospective diagnosis
uses the deterministic predictor-safe cutoff description; private review timing
notes, reviewer identities and curator commentary are not model inputs. Existing timed study horizons are preserved as
text, not invented event times. A numerical contract with another question or
horizon is rejected. Missing structured target mappings are not fabricated.

Preparation preserves an already completed learning prefix. Remaining reports
follow the frozen learning plan. Both the completed and remaining learning
events are checked for overlap with test tasks. Revisions of the active task's
observation review require a new execution plan.

## Running

```python
service.run_step(
    plan_id, provider,
    budget=explicit_budget,
    readiness=readiness_callback,
    research=None,
    prediction_mapper=None,
    reference_mapper=None,
    reference_loader=None,
    semantic_matcher=None,
    table_updater=None,
    admission_factory=None,
    retry_unconfirmed=False,
)
```

Budget and readiness use the `StudyRunner` contract. A live provider must match
the frozen learning model identity. The server owns the background loop, global
resource limits, user authorization and real monetary cap. No provider is
constructed silently by this facade.

Learning invokes `run_next(max_reports=1)`, then checks that the expected report
created the saved version. Prediction uses `engine.run` in a fresh context for
each condition. Only the history condition receives saved specialist knowledge.
Whole selected notes, all selected-source caveats and an inclusion/omission
receipt are retained; the full cumulative notebook is unchanged. No probability
parameters are inferred from these notes. Explicit supplied table versions are
handled separately.

Each prediction keeps the complete raw engine result and events. An optional
`prediction_mapper(task, raw_result)` must return exactly `leading`, `candidates`,
`probabilities`, `probability_kind`. Without reviewed mapping, these structured
fields remain empty even when the raw English answer is available. This avoids
silently turning statement scores into diagnosis labels or probabilities.

The default diagnosis reference callback accesses the isolated evaluator only
after the paired store verifies both saved predictions and their lock. Its
target mapping remains unreviewed, so it is reported as pending. An optional
`reference_mapper(contract, source_reference)` supplies an explicitly reviewed
diagnosis mapping. Prognosis never treats the cause field as its future-outcome
reference. The prognosis branch uses its separately saved outcome review
through the internal post-lock loader; a custom reference loader cannot bypass
that binding. Missing or unclear outcomes remain unscorable. Select each early
review through `prognosis_review_ids`; see [forecast API](STUDY_PROGNOSIS_API.md).
Prognosis numerical mapping uses only explicit per-task Bayesian target bindings,
and the diagnosis semantic rubric cannot score forecast text.

With a frozen semantic evaluator and approved text-reference scope,
`semantic_matcher(payload)` runs only after both predictions are locked. It must
return the paired store's exact quoted-evidence judgment schema. Source hashes
and cause presence are checked before releasing diagnosis reference text.
Semantic judgments do not change saved probabilities or establish calibration.

## Learning table updates and preapproved policy

An optional `table_updater(report_metadata, saved_learning_version,
previous_parameter_snapshot)` returns a new snapshot from the existing count
update implementation. It requires an explicit initial history snapshot. The
service validates the actual parent, model/source identity, prior concentrations,
event ledger changes and current report identity. Accepted updates are saved and
attached to the learning checkpoint, including its source hash. No callback means
no table update. Retries reuse saved update receipts.

By default a changed table awaits explicit parameter admission. To authorize
automatic derivatives of a reviewed model, supply a frozen `table_update_policy`
with `approved=true`, `reviewer`, `scope`, `model_contract_sha256`,
`initial_snapshot_sha256`, `population_sha256`, `source_policy_sha256`,
`formula="beta_dirichlet_event_counts"`, `coding_method`, and exact
`prior_strengths`. `freeze_update_policy` seals it with `sha256`. The initial
history table must have its own matching admission.

The built-in policy validator creates a **new** admission referencing the current
table, its parent, the initial table and the approved policy. It does not copy an
old admission onto changed parameters. It does not require a new manual approval
for every report. A changed model, population, source policy, coding method or
strength blocks automatic admission. `admission_factory(snapshot, prior_admission,
policy)` may impose additional checks; its output must pass the same exact-hash
checks. Every resulting receipt is labeled automated policy conformance, not a
new human review or empirical calibration.

Cancelled case attempts preserve partial results but do not become completed
paired predictions. Resume restarts that incomplete case; completed cases and
learning checkpoints are reused. The server should display that distinction
and preserve the earlier attempt's recorded cost. Unknown outcomes require
explicit reconciliation/retry acknowledgement as specified by `StudyRunner`.


## Blinded diagnosis and forecast quality control

These routes perform local reads/writes only. They never call a provider or
change the original prediction/evaluation. They apply to the frozen v3 diagnosis
protocol and the separate `paired_prognosis_semantic_v1` forecast protocol;
legacy scores are not silently reinterpreted.

- `GET /api/studies/{study}/qc-pairs`: metadata-only pair list with `qc_supported`
  and `qc_protocol`. No references, condition labels, original scores or score
  summaries are returned.
- `GET /api/studies/{study}/runs/{pair}/qc-packet`: after a verified prediction
  lock and saved evaluation, returns the exact protocol/context/reference and
  both opaque answers. It excludes the arm mapping and first-pass verdicts.
  Download this packet for independent review before viewing other judgments.
- `GET /api/studies/{study}/runs/{pair}/qc-reviews`: returns only
  `{pair_id, packet_sha256, quality_control}`. Receipt integrity and exact
  packet binding are rechecked. It does not return condition-labelled results.
- `POST /api/studies/{study}/runs/{pair}/qc-reviews`: saves a candidate independent
  review. Required JSON is `{packet_sha256, reviewer, response}`. The reviewer
  has exactly `{kind: "human" | "model", identity: "..."}`. This declaration is
  not authentication or proof that a reviewer was independent.
- `POST /api/studies/{study}/runs/{pair}/qc-adjudications`: requires the same fields
  plus `review_ids` (saved independent receipt hashes) and `reason`. This explicit
  whole-pair decision can revise common reference suitability and both effective
  categories. It preserves the original automated evaluation and all earlier
  receipts. Per-arm legacy adjudication cannot bypass common suitability or
  supersede a whole-pair QC decision.

`response` contains exactly `reference_assessment` and `scores`. The assessment
uses the frozen v3 schema (`status`, `reason`, exact reference/observation
`evidence_quotes`, and supported `core_causes`). `scores` uses exactly the packet's
opaque IDs. Each judgment has `status`, `category`, `reason`, and exact
prediction/reference `evidence_quotes`. Missing IDs, invented quotes, stale
packet hashes, contradictory common statuses and substantive credit for failed
outputs are rejected. Saving an independent review alone never changes scores.

Forecast packets have kind `blinded_prognosis_qc_packet` and use the forecast
protocol's `core_events` and per-answer `claim_kind`. Exact early, outcome and
follow-through quotations are validated. Forecast receipts use schema 2 and
retain both `submitted_response` and normalized `response`; reopening verifies
the normalization. Diagnosis receipts remain schema 1. A new independent review
may challenge the original automatic classification, but only a whole-pair
adjudication with a cited supporting review, exact answer evidence and a reason
can apply that correction. A probability-only reviewed classification remains
pending for categorical correctness; probabilities themselves never change.

Reports keep original automated and reviewed effective results separate.
Per execution/group, `quality_control` reports `evaluated_pairs`,
`independent_review_pairs`, `whole_pair_adjudicated_pairs`, `pending_qc_pairs`
and unresolved judgments. Input-unavailable tasks have no pair and are outside
this QC denominator; their assigned-task counts remain visible elsewhere.
Pending QC marks research review incomplete without changing the runner's
mechanical completion status. Legacy protocols are explicitly not subject to
retroactively imposed v3 QC. A `qc_sha256` receipt is a content identity, not
proof of scientific correctness or reviewer independence.

For v3, `semantic_reference_review` can authorize a **post-lock assessment
procedure**, with an explicit `scope` saying individual references have not yet
been found suitable. It is not a blanket assertion that every source is scorable.
The v3 common reference assessment determines suitability for each locked task;
independent QC remains separate. Do not use this procedural interpretation to
silently change legacy evaluator semantics.

## Versioned development prognosis evaluation

`POST /api/typed-pilots/{pilot}/attempts/{attempt}/evaluate-prognosis` accepts
exactly `{}`. The registered v2 prognosis pilot must have completed, passed and
locked both forecasts. The server holds the shared operation lock while the
local evaluator checks the separately reviewed later outcome. No model call,
client outcome label, implicit retry or threshold is accepted. The result saves
binary probability metrics for the exact outcome state and horizon; it does not
invent a categorical forecast decision or establish independent study accuracy.
The exact early source window is verified before execution. The separate
outcome record stays closed during preparation/start/status and opens only
inside the verified post-lock evaluator. Original v1 diagnosis pilot behavior
is preserved.
