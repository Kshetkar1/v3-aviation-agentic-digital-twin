# Model and probability parameter contracts

These APIs implement the approved software interfaces. The real cylinder diagnosis
and same-case landing-roll prognosis remain **development definitions**, not
scientifically admitted probability models. No default priors, table values or
prior strengths are supplied. Offline numerical fixtures establish arithmetic,
not aviation accuracy. Nothing here starts a provider or changes GitHub by itself.

## Exact task and model definition

`v3.model_contracts.task_contract(value)` accepts exactly:

```json
{
  "task_type": "diagnosis",
  "question": "Exact requested question",
  "observation_cutoff": "Which facts are available at this prediction point",
  "forecast_event": null,
  "forecast_horizon": null
}
```

All non-null text must be nonempty and at most 10,000 characters. Prognosis needs
explicit nonempty `forecast_event` and `forecast_horizon` strings; an event-defined
horizon is allowed. Diagnosis requires both to be null. The validator returns a
copy with `schema_version` and a content hash. It does not decide whether a
physically meaningful prediction is possible.

`development_model_contracts()` returns the unchanged cylinder question with five
binary parameter questions, and the provisional vibration/later-rightward-veer
question with three. `validate_model_contract()` also accepts caller-supplied
definitions with the same schema. Nodes are in parent-first order and have two
or three states. Population, coding and applicability are separate review gates.
`model_readiness()` does not confer parameter calibration or scientific admission.

`encode_reviewed_observations(contract, records, narrative)` requires exact source
quotes, unique evidence/source identities, observation-node states and explicit
review. It rejects hypotheses and future targets. Null states remain unobserved.

## Separate Jev parameter service

`parameter_questions(contract, context)` creates named binary questions. Context:

```json
{
  "condition": "without_history",
  "policy_sha256": "64 lowercase hex characters",
  "sources": [{
    "source_id": "background-1",
    "event_id": null,
    "kind": "shared_background",
    "text": "Permitted background",
    "sha256": "v3.model_contracts.digest(text)",
    "screening": {"status": "allowed", "policy_sha256": "same policy hash"}
  }]
}
```

`assigned_learning` is the other source kind; it needs an event identity and is
forbidden in `without_history`. Current observations and evaluator answers are
not accepted source kinds. A source checker must establish the truth of screening
receipts; schema validation alone cannot prove that mislabeled text is safe.

`elicit_parameters(contract, context, provider, on_receipt=callback)` explicitly
calls `provider.binary_probability(question_record)`. It never calls `score`.
Each question includes `question_id`, `model_contract_sha256`, `node_id`, `when`,
`partition_position`, `state`, `excluded_states`, `question`, `population`,
`model_context`, `state_definitions`, `conditioned_on`, `source_context_sha256`,
`source_context`, `purpose`, and `required_return`.

The adapter returns exactly `{probability, request, response}`. Requests/responses
must be finite JSON without credential fields. The adapter owns actual provider
authorization, spending limits and transport. The caller persists the callback
receipt before continuing. There are no automatic retries; errors retain completed
estimates and flag unknown execution for caller reconciliation. Cancellation also
retains completed estimates. No explanation is attributed to Jev.

`build_parameter_snapshot(contract, context, estimates)` also accepts already
recorded packets keyed by question ID. A ternary row uses `[q1, (1-q1)q2,
(1-q1)(1-q2)]`, where q2 explicitly conditions on not being in the first state.
When q1 is 1, q2 is not requested or accepted. Separate candidate rankings are
never normalized or reused. `validate_parameter_snapshot()` reproduces the named
mapping, source hashes, complete rows and arithmetic.

`ParameterStore(runtime_path).save(snapshot)` stores an immutable content-addressed
JSON file; `load(hash)` verifies it. Save is atomic create-if-absent, not overwrite.
If a save fails after publication, reconcile by hash before retrying; do not claim
that it was definitely unsaved.

## Across-case probability learning

`update_parameter_snapshot(snapshot, records, prior_strengths=..., coding_review=...)`
requires reviewed model definitions and explicit positive strength for **every**
row. Review fields are `reviewer`, `population_sha256`, `method`,
`prior_strength_basis`, `sensitivity_review`; all are nonempty strings. Use
`population_identity(contract)` for the matching population/context hash.

Each record has `event_id`, `report_id`, `partition`, `population_sha256`,
`reviewed`, `independent_event`, and `assignments`. Only the learning partition
with reviewed independent event labels is eligible. Missing assignments are null.

The initial concentration is `strength * initial_probability`. Later stages add
counts to the saved concentration, not to a reset-strength previous mean. Counts
are once per independent event **per applicable table row**. Duplicate reports
are collapsed; contradictory labels are rejected. Later complete labels can fill
a previously missing row without counting an already-used row again. Initial
elicitation events, test events and wrong populations cannot contribute. Proper
Beta/Dirichlet updates require positive initial concentrations; boundary values
are blocked pending review, not silently smoothed. Zero-new-count rows keep their
probabilities unchanged. All sources, counts, rejections and exact arithmetic are
retained with the parent version. These receipts remain experimental.
The resulting table contains posterior means. Using those means for inference
does not integrate the full uncertainty over table parameters; conditional-row
prior assumptions and that approximation require explicit scientific review.

## Existing engine integration

`run(..., task=None, model_contract=None, parameter_snapshot=None, research=None)`
is backward-compatible. Explicit tasks propagate to both coordinators, every
specialist, synthesis, decoding and review. A model requires its exact question
and, for prognosis, exact horizon. The requested answer is separately exposed.

A saved parameter snapshot is displayed separately from ranking and does not
auto-enable inference. For numerical use, a matching declared admission package
is required, definitions must be reviewed, and its `parameter_sources` must name
`parameter-snapshot:<hash>`. Parameter validity is distinct from calibration.

The optional `research(role, task_context)` callback returns `{references,
receipts}`. References use the existing `{id,title,url,text}` shape. Each needs an
allowed receipt `{source_id,status,reason,policy_sha256}`. Blocked and withheld
receipts contain only safe identifiers/reasons, not forbidden excerpts. References
are specialist background, never current observations. No callback means no
source lookup and no invented source-use receipt.

Both routing decisions, General, every ranked candidate, exact inference and
final review remain in the existing architecture. Bayesian graph highlights
still use a complete joint scenario, not independently selected marginal maxima.

## Persistent service for server integration

`ModelService(root)` in `v3.model_service` supplies:

- `catalog()` and `get_contract(model_id_or_hash)` for built-in drafts and saved definitions.
- `save_contract(contract)` validates and saves a custom immutable definition; it returns the contract.
- `prepare(contract_id, context)` persists a question-only request and returns it. `sha256` is its ID.
- `get_preparation(id)` and `status(id)` inspect saved questions and operation receipts.
- `elicit(id, provider, retry_unconfirmed=False, on_receipt=None)` is the only provider operation.
- `get_snapshot(id)` reopens a saved parameter snapshot with no model call.
- `apply_update(snapshot_id, records, prior_strengths=..., coding_review=...)` saves the new version.
- `admission_package(snapshot_id, review)` requires reviewed definitions and an explicit review identifying
  `parameter-snapshot:<snapshot_id>`; it returns the package accepted by the existing engine.

Drafts can be prepared for inspection but cannot elicit parameters. An operation
records each call before sending it and saves validated returns after receiving
them. Resume reuses completed packets. An unknown in-flight result requires a
separate `retry_unconfirmed=True` acknowledgement; normal resume cannot silently
duplicate that call. Completed operations return their snapshot without calling
the provider again. Process-wide file locks prevent concurrent execution of the
same preparation. The server retains responsibility for user authorization,
global run limits, cancellation and a budget gate.

An admitted explicit prognosis produces `bayesian.forecast_contract` with
`horizon_text`, `origin`, and state-specific targets. A consuming outcomes renderer
must support this event-defined horizon rather than inventing a number of seconds.

### Shared initial table for a controlled comparison

An explicit `shared_initial_parameters: true` run option permits the history arm
to reuse the original without-history snapshot only when it is an initial,
unupdated table with shared-background sources and no counted or source events.
The exact model contract and admitted snapshot must still match. Ordinary runs
continue to reject a snapshot from the other condition; learned tables cannot
use this exception, and reverse transfer into the no-history arm is forbidden.

The original provider request, response, condition and snapshot remain unchanged.
The run records `shared_initial_parameter_use`, including the applied condition,
original condition, table identity and reason. This controls variation from two
independent elicitations; it does not assert that history improves performance.
The HTTP route rechecks the active source policy under the execution lock before
starting the engine.

### Recorded observations and numerical evidence

The user-approved conservative inspection policy keeps an unclear qualifying
examination visible while excluding it from numerical conditioning. Missing or
ineligible examination evidence remains unentered. These are distinct records;
neither is a negative finding. Other eligible clear observations can still update
the result. This is a declared research policy, not a claim that missing or
unclear information is universally uninformative.

Models opt in through `context.evidence_policy` (schema version 1). Each
observation node declares its eligible evidence types, current component identity,
and explicitly excluded states. `v3.evidence_eligibility` validates these rules
when a model contract is saved.

The internal engine requires both `evidence_packet` and `evidence_binding` for
such models. The binding identifies the selected case, stage and source-plan
hash independently of the packet. Trusted source loaders must obtain this
binding from their selected run, not copy it from an untrusted submission.
The packet binds the model, current narrative and reviewed source spans by hash.
Every proposed quote must be unambiguous and come from an eligible span of the
correct component before it can enter a calculation. An invalid mapping stops
before posterior inference; it is not silently repaired.

For an explicit policy exclusion, `encoding.eligibility` preserves the original
state, quote, source/span identifiers and exclusion reason. `encoding.evidence`
contains only the effective numerical inputs. The decoder also receives the
receipt so its explanation can distinguish recorded facts from evidence used by
the calculation. Earlier saved runs are not recoded or recalculated.

These packet arguments are internal only: the public `/api/run` route does not
accept a caller's `reviewed` flag or a raw evidence packet as authority. Content
hashes protect integrity; they cannot establish scientific validity or reviewer
authority. Draft v5 packets and probability inputs remain unavailable for live
execution until their respective reviews are complete. The former table is not
automatically transferable to the refined examination definition.
