# Reviewed full-study forecasts

The prognosis path uses its own early-observation reviews. Existing diagnosis
reviews do not establish what was known at a forecast cutoff. Nothing below
runs a provider call, approves a numerical model, or changes the dataset split.

## Review and selection

1. Save a prognosis study with an **event** horizon. Duration drafts remain
   reopenable but cannot execute through this path.
2. Open the original two narrative fields for review using the existing
   `GET /api/real-research/{package_id}/tasks/{task_id}/review-source` route.
   This is private reviewer material, not a prediction input. It can contain
   later events; the cause column is not loaded by this route.
3. Import the reviewed early window with
   `POST /api/studies/{study_id}/prognosis-reviews`:
   `{ "task_id": "...", "payload": { ... } }`. Payload has exactly:
   - `task_id`
   - `task`: `task_type`, `question`, `observation_cutoff`, `forecast_event`,
     `forecast_horizon` (the exact event-horizon description)
   - `source_window`: `field` (`narr_accp` or `narr_accf`), `start`, `end`
   - `review`: `approved: true`, `reviewer`, `scope`, `timing_basis`,
     `timing_checked: true`, `outcome_leakage_checked: true`,
     `source_identity_checked: true`
4. Save the separate private outcome with
   `POST /api/studies/{study_id}/prognosis-outcomes`:
   `{ "review_id": "...", "payload": { ... } }`. Payload has exactly:
   - `status`: `reviewed`, `unclear`, or `unavailable`
   - `observed`: boolean only for `reviewed`, otherwise `null`
   - `source_spans`: later spans with distinct `outcome` and `follow_up` roles;
     each has `role`, `field`, `start`, `end`
   - `review`: `reviewer`, `scope`, `timing_basis`, `timing_checked: true`,
     `follow_through_checked`: boolean

   A scorable outcome requires both later, disjoint, ordered spans from the
   same source field and explicit follow-through review. Missing or unclear
   outcomes do not receive a guessed label. There is no private-outcome GET
   route. A successful save returns metadata only.
5. Select the exact early review in the UI and save execution settings with
   `prognosis_review_ids: { "task_id": "review_sha256" }`. Preparing and
   executing rechecks its study, source, task, cutoff and horizon. A newly
   saved review never silently replaces an old selected version.

`GET /api/studies/{study_id}/prognosis-reviews` returns discovery metadata.
Adding `?review_id=...` returns only the selected early release after checking
its current source. It never opens or returns private outcome text or labels.

### Bind a saved early-question commitment

Draft selection records live in `runtime/forecast_selection`. A draft is not an
approval. To prepare a review from one saved commitment, use the read-only route
`GET /api/studies/{study_id}/prognosis-candidate?task_id=...&packet_id=...`.
An optional `material_id` selects the exact saved source material. The route
rechecks the study, source, early window and commitment dependencies. It returns
an unapproved candidate containing the task, source window and hash-only
selection provenance, with `provider_calls: 0` and `outcome_text_returned: false`.
It does not return private curator/selector prose, full source text or outcomes.
An unclear or unavailable selection cannot become a review candidate.

The existing review payload may additionally contain:

```json
"selection_commitment": {
  "packet_id": "saved packet SHA256",
  "commitment_sha256": "saved commitment SHA256"
}
```

Copy only these two identities from the candidate, alongside its exact `task`,
`task_id` and `source_window`, and supply the normal explicit `review` described
above. The candidate itself is not a complete approval payload. The server
derives protocol/release identities from the trusted store; client-supplied
derived identities are rejected. A linked saved review uses schema 2 and is
revalidated on every load, including preparation and execution. Missing or
changed commitment dependencies stop the operation rather than falling back to
an unlinked review. Existing unlinked schema-1 reviews remain valid.

The current JSON import preserves this optional binding without checking the
review-confirmation box. Importing a file or editing its text clears that box;
save, apply and execution remain separate actions. The selected-review inspector
shows that it is bound to a saved early question, plus its exact question,
cutoff and horizon. That label describes verified linkage, not proof that a
human or model was outcome-blind, scientific approval of a target-family rule,
or permission to run a forecast.

## Numerical evidence and output

Use the existing evidence-binding panel with the selected forecast review.
Its evidence API requires `prognosis_review_id` alongside the task/model IDs;
only that source-bound early text may be coded. Outcome hypotheses are not
observed evidence. Keep unclear evidence visible without forcing an update.

A per-task numerical binding needs the reviewed model, both condition-specific
parameter snapshots/admissions, evidence binding and applicability review.
For binary study scoring the model additionally declares
`context.prediction_target = { "node_id": "...", "state": "...", "forecast_event": "..." }`.
The named node must be the model's binary target and the event must exactly
match the task. The mapper verifies the actual saved Bayesian calculation,
arm-specific snapshot, target states and normalized marginal. It does not
use Jev candidate rankings or choose a probability threshold.

Without a reviewed numerical binding/explicit target mapping, the numerical
score remains unavailable. The English forecast is still retained. The
existing diagnosis semantic rubric is rejected for prognosis. The distinct
opt-in `paired_prognosis_semantic_v1` protocol is available for forecast wording;
unassessed or probabilistic-only text stays pending rather than automatically
wrong or unanswered. See [forecast text scoring](FORECAST_TEXT_SCORING.md).

## Execution and privacy

Both arms use fresh contexts, the same early release and the same declared
forecast task. The history arm receives the frozen learning version. The
private outcome loader is called only after both saved predictions have a
verified matching pair lock. It rechecks source/task/horizon identities.

`reviewed_tasks_only` is an explicit development scope. `full_study` refuses to silently omit cases. Every selected task needs either a
reviewed early input or an explicit source-bound forecast-input-unavailable
decision. Diagnosis-only decisions cannot supply that decision or a forecast
cutoff.

## Reviewed unavailable forecast inputs

Use the shared **Review unavailable task inputs** panel, or
`POST /api/studies/{study_id}/input-dispositions` with `task_id` and a `review`
containing exactly `source_material_sha256`, `status: "input_unavailable"`,
`reason_code`, `reason`, `reviewer`, and `approved: true`. Inspect both original
source fields first. The forecast-specific reasons are:

- `no_usable_forecast_observations`: no usable earlier clues.
- `forecast_ordering_unresolved`: earlier clues cannot be separated reliably
  from later events.
- `forecast_horizon_unresolved`: a defensible scope cannot be defined from the
  earlier input. This is not a missing later outcome.
- `source_binding_unresolved`: the source cannot be matched confidently to the
  event or aircraft.

The server saves schema 2, binding the exact study question, event horizon,
source identity and source-material hash. It does not invent a cutoff, target
or observation. Existing diagnosis approval is unchanged and does not establish
forecast eligibility. Select the saved decision through `input_disposition_ids`;
the same task cannot also be selected in `prognosis_review_ids` or numerical
evidence bindings. Nothing is applied to an execution automatically.

A missing-input slot generates a verifiable **not run** receipt, without either
predictor, the private outcome loader or a fabricated score. Cases remain in
coverage and event counts. Numerical unavailability for a usable qualitative
forecast is a separate condition.

An entirely unavailable set can only use offline availability accounting: no
learning or prediction calls are scheduled. The UI and export distinguish
completion of that accounting from completion of the full study and show the
actual original learning progress, or unknown when unavailable. A live forecast
execution requires at least one runnable task.

Tests use invented text. Passing tests establishes these software contracts,
not real-data review completion, calibration, or a historical-learning benefit.
