# Source review and interrupted-pilot recovery

These paths do not approve scientific claims. Source imports and recovery
preparation make no provider calls. A recovery start is an explicit paid action
under the existing execution budget.

## Full narrative review material

`scripts/prepare_observation_sources.py --package <package-directory>
--source-sqlite <frozen-sqlite-file>` copies only NARR_ACCP and NARR_ACCF into a
private, unapproved overlay. The source hash must match the existing package;
the database is read-only and the original package manifest is unchanged.
The probable-cause column is not queried. Narrative fields themselves may still
contain answers, so importing them does not approve prediction inputs.

The new records are under `review_sources/` within the package. Each binds the
package manifest, aircraft identity, original source, both field hashes and an
immutable material ID. No model receives the overlay automatically.

`GET /api/real-research/<package>/tasks/<task>/review-source` opens that task's
material for explicit review. It is not a predictor-input endpoint. The UI loads
it only after the reviewer presses **Review both original narrative fields**.

`POST /api/real-research/<package>/tasks/<task>/review` still supports the old
candidate-span schema. The additional source-material schema is:

```json
{
  "source_material_id": "immutable material SHA-256",
  "source_field": "narr_accf",
  "spans": [{"start": 0, "end": 20}],
  "reviewer": "identified reviewer",
  "timing_basis": "documented observation cutoff",
  "cause_leakage_checked": true,
  "outcome_leakage_checked": true,
  "timing_checked": true
}
```

The numbers above illustrate shape only. Spans must be ordered, nonoverlapping
and exact source text. They are joined with blank lines, and the record retains
every offset and field hash. Saving requires the shared execution lock. Source,
outcome and timing checks are review declarations, not automatic truths.
`latest_review()` validates the immutable material and recreates the selected
text before it can enter a study. A missing or changed source fails closed.

### Keep curator notes private

`timing_basis` is a private review rationale, not an instruction or an input to
the predicting agents. Full-study diagnosis uses the versioned
`reviewed_observation_projection_v1` projection: exact approved observation
text plus a fixed retrospective scope statement. The projection identity is
bound to the execution. It excludes the curator's free-text discussion of
omitted causes and disputed interpretations. Legacy executions lacking this
binding remain inspectable but cannot silently resume with unsafe context.

Prognosis now has a separate, explicitly selected forecast-review projection.
It requires an event-bounded task, a source-verified early cutoff, and a private
later-outcome record. Diagnosis reviews never supply this approval. The typed
development pilot remains a separate protocol, not a blanket prognosis approval.
See [forecast review API](STUDY_PROGNOSIS_API.md).

### Records with no usable observations

When both original fields contain only an administrative notice or otherwise
provide no usable observations for the question, do not fabricate an input or
delete the task. In **Study settings and saved setups → Review tasks with no
usable observations**, inspect both fields, record the reason and reviewer,
and explicitly confirm the decision. Saving does not start a study or activate
the decision in execution settings.

`POST /api/studies/<study>/input-dispositions` accepts a task ID and this review:

```json
{
  "task_id": "task-identifier",
  "review": {
    "source_material_sha256": "exact reviewed material SHA-256",
    "status": "input_unavailable",
    "reason_code": "no_usable_observations",
    "reason": "What is missing in the supplied fields",
    "reviewer": "Reviewer identity",
    "approved": true
  }
}
```

The immutable record binds the study, task, event, source and package versions.
It cannot replace an existing approved nonempty observation. A changed source
invalidates the decision. Execution must explicitly stage the record's hash
through `input_disposition_ids`; saving alone never changes membership or
readiness. The runner records a durable, idempotent not-run receipt with no
prediction, probability or score. Reports distinguish input-unavailable tasks
from model failures, abstentions and reference-unscorable answers. Task and
event inventory counts remain unchanged.

An uncertain or conflicting account is not automatically input-unavailable.
It may still provide useful attributed observations. Likewise, missing input
in these two fields does not claim that no external investigation report exists.

## Recovery of a transport interruption at encoding

`POST /api/typed-pilots/<pilot>/attempts/<attempt>/prepare-recovery {}` validates
the latest inactive attempt, a passed control arm, its incomplete history arm,
the recorded transport failure, saved provider receipts and pinned source text.
It returns a saved recovery plan without a provider call.

`GET /api/typed-pilots/<pilot>/recoveries/<plan>` reports the plan and current
readiness. Its identity binds the original runs, registration, source policy,
installed Python code and the existing budget prefix and limits.

`POST /api/typed-pilots/<pilot>/recoveries/<plan>/start` requires exactly
`{"acknowledge_unknown": true}`. The old request may already have been billed;
its reservation and original status remain intact.

Recovery creates a new linked attempt and pair. It reuses the completed control
arm and replays the successful history prefix locally using the original
requests and outputs. It does not claim a new independent control observation.
Every replayed event is marked, and its old cost is excluded from new usage.
The engine recomputes deterministic state and rejects any prompt, model,
source, output or runtime mismatch before the next paid call.

Only the interrupted encoding and downstream writing/review steps can call the
provider: ordinarily three calls, at most five if the existing single revision
is requested. The order is fixed. Each call still passes the budget guard.
There is no automatic retry after another failure, no replacement of original
results and no release of the original unknown-call reservation.

Do not install prompt or runtime changes between preparing and running a
recovery plan. Such changes deliberately invalidate the plan. Complete or stop
the recovery before installing a separately reviewed future protocol.

## Unavailable-input reason codes

The input-disposition review API accepts `no_usable_observations` when no usable
observation text can be selected for the question, and
`source_binding_unresolved` when the available source cannot be confidently
matched to the assigned event or aircraft. The latter does not mean the source
is empty. Both require the current source hash, an explicit reviewer, a reason,
and confirmation. Existing records retain their original code. Saving either
record does not activate it, change membership, approve an observation, or run
a model. Explicitly selected records produce separate, reason-preserving
not-run receipts; reports retain the original task/event denominators.

## Optional detailed diagnosis evaluation

Explicitly selecting semantic evaluator `prompt_version` value
`paired_semantic_review_v3_rubric_bound` freezes the built-in diagnosis rubric
in `evaluation_protocol` before the execution plan is hashed. Existing v1/v2
settings and the UI's v2 default remain unchanged. This version does not support
prognosis; that requires a separately defined outcome and horizon protocol.

Each pair also binds the exact five-field task and approved observation text
in `evaluation_context` before either prediction is saved. After both predictions
are locked, the judge receives that context, the detailed rubric, the same
reference, and opaque answer IDs. It receives no history notebook, raw trace,
condition label, costs, or numerical scores. Exact supporting quotes are
validated, and the private opaque-to-condition mapping remains outside the
judge payload.

V3 requires a common `reference_assessment` with status `scorable`, `unscorable`
or `pending_review`, exact reference/observation quotations, and source-supported
core causes when scorable. Common unscorable/pending assessments cannot produce
a winner through an individual answer verdict or per-arm adjudication. The
assessment is part of the same model call as answer judging; it is not an
independent reference review or scientific ground truth. Raw responses, rubric
and context hashes are retained. Probability values and their separate metrics
are not rewritten by the text judge. Independent review and any unresolved
common-reference adjudication remain separate work; no review or provider call
is activated merely by saving this configuration.
