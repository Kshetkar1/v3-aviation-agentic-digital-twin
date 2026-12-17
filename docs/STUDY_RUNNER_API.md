# Whole-study replay controller

`v3.study_runner.StudyRunner(root, paired_store=None)` is an injected-capability
controller. It reads no source report or reference by itself and calls no provider
by itself. The server owns source loaders, model readiness, budgets and workers.

## Immutable preparation

`prepare(plan)` returns `{schema_version, plan, sha256}`. `sha256` is the plan ID.
It opens no answers and makes no external calls. Required plan fields:

- `study_id`: nonempty identity, at most 160 characters.
- `mode`: `live` or explicit `offline` for controlled fixtures.
- `learning_reports`: ordered `{report_id,event_id,source_sha256}` metadata. The
  reviewed source adapter provides the intended chronological order; the runner
  does not infer historical availability from an accident date.
- `tasks`: `{task_id,case_id,event_id,target_id,task,narrative,observations_sha256,reviewed}`.
  `task` is the exact five-field task contract. `reviewed` must be true, and the
  observation digest is `v3.model_contracts.digest(narrative)`. No answer field is
  accepted. Test events cannot also be learning events.
- `shared_settings`: the common settings object, used for both conditions.
- `frozen`: `dataset_sha256`, `shared_settings_sha256`, `source_policy_sha256`,
  `shared_model_sha256`, `baseline_table_sha256`,
  `initial_history_knowledge_sha256`, `initial_history_table_sha256`.
  Table identities may be null for qualitative runs; other identities are hashes.

`get_plan(id)` and `status(id)` are read-only. Saved checkpoints are hashed and
are never silently reset when their integrity check fails.

## One step per call

```python
runner.run_step(
    plan_id,
    learning_step=learning_callback,
    predictor=prediction_callback,
    reference_loader=reference_callback,
    readiness=readiness_callback,
    budget=explicit_budget,
    retry_unconfirmed=False,
)
```

The controller finishes each learning report before moving to the next. Once all
learning receipts are saved, it freezes the last knowledge/table versions for
the paired test. Each later call saves one condition's prediction or locks and
evaluates the completed pair. Both conditions have fresh contexts and identical
current observations/settings; the history version gets only its additional
knowledge/table identity. No previous test output is passed to either condition.

Callbacks:

- `learning_step(report_metadata, context)` returns exactly
  `{knowledge_sha256, table_sha256, receipt}`. The receipt must contain the matching
  `report_id`. Context contains previous versions and a stable idempotency key.
  Complete report loading, source verification, and actual learning are the
  adapter's responsibilities.
- `predictor(task_record, arm, context)` returns the terminal prediction body
  accepted by `PairedEvaluationStore.save_prediction`. The controller attaches
  exact provenance, including a fresh context ID. If the callback supplies
  provenance, it must match. Numerical unavailability is not replaced with demo
  probabilities.
- `reference_loader(paired_contract)` is invoked only by the paired store after
  both immutable predictions have been saved and locked.
- `readiness(plan, phase, checkpoint)` returns exactly `{ready: bool, reasons: list}`.
  It must check the real source/model/evaluation gates. There is no assumed-ready
  default.

For `live`, each step also requires an explicit budget:

```json
{"currency":"USD","limit":10,"spent":0,"next_operation_maximum":1,"authorized":true}
```

These are illustrative field values, not application defaults. The caller must
justify the operation upper bound. The runner conservatively reserves that
amount before calling the operation; it records reservations separately from
actual charges. It will not claim reservations are billing totals. A missing
budget, failed readiness check, or exhausted cap blocks the next call.

## Recovery and controls

`request_pause(id)` and `request_stop(id)` stop the next external operation. If
one is already executing, its returned work is saved first. `resume(id)` explicitly
allows work to continue. Failed terminal predictions remain saved and pause the
study until resume. Exceptions retain the pending operation and do not retry.
An unknown provider outcome requires `retry_unconfirmed=True` in addition to
the deliberate resume action. A known saved prediction/evaluation is reconciled
before deciding whether any external call is necessary, so a crash after saving
an arm does not rerun it. Completed studies return their saved state without calls.

Per-plan file locks prevent simultaneous step execution. Unknown outcomes and
all failures remain in the checkpoint; reference access never precedes the pair
lock. The parent server should stop its run loop on `blocked`, `failed`, `paused`,
`stopped`, or `completed`, and pass real progress records to the UI.
