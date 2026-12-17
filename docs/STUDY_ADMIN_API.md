# Explicit setup and review administration

These endpoints record supplied reviews and configuration. They do not generate
scientific judgments, admit unreviewed aircraft models, or start a study. All
mutations use the existing local-request protection and shared execution lock.
Records have content hashes and immutable history; activation uses atomic pointers.

## Source policy and private screening index

`POST /api/research-access/configuration` accepts exactly:

```json
{
  "policy": {"schema_version":1,"sources":[],"max_bytes":10000,"timeout_seconds":10},
  "screening": {"schema_version":1,"coverage_status":"reviewed","held_out":[],"assigned_history":[],"ambiguous_patterns":[]},
  "assigned_event_bindings": {},
  "review": {"approved":true,"reviewer":"supplied reviewer","scope":"supplied review scope"}
}
```

The values above illustrate shape only; an empty screening index is **not** a
recommended real-study configuration. Supply the existing gateway schemas and
genuine screening material. Every `assigned_history` source needs an explicit
`source_id -> event_id` binding. There is no heuristic event matching.

`GET /api/research-access/configuration` returns safe hashes, counts and the review
declaration, never the private index. `load_source_configuration(runtime_root)`
loads the active immutable record for internal adapters. Existing legacy files
need valid schemas and an explicit reviewed coverage declaration; absent event
bindings do not become inferred mappings.

The index may additionally contain a `fingerprint_store` reference with exactly
`kind: "sqlite-full-corpus-v1"`, `store_id`, `manifest_sha256`, and
`inventory_sha256`. The three identities are SHA-256 values. The opaque store ID
resolves only under `runtime/source_screening/full_corpus`; API requests cannot
select another directory or upload arbitrary database paths. Store construction
is separate from source activation and never creates a review declaration.

The immutable manifest binds the source/cohort identities, field inventory,
database hash, normalization version and `screening_content_sha256`. That last
identity hashes the screening index **excluding** `coverage_status` and
`fingerprint_store`, so an explicit later coverage review can be saved without
rebuilding identical fingerprints. The complete activated configuration hash
still binds that review status and its supplied review. Different screening
identifiers, aliases, patterns or sampled fingerprints require a matching store
binding. Missing, mismatched, changed or symlinked stores fail closed.

Configuration status and runtime identities expose `fingerprint_coverage`:
`mode` is `sampled_exact_windows` for the legacy index or
`full_corpus_exact_windows` for a validated store. `full_field_coverage` describes
the supported normalized token windows, not semantic coverage. Full-store
metadata includes partition record/event/fingerprint counts, per-field empty
and too-short counts, hashes and limitations; it never returns private source
text, individual private identifiers or stored fingerprints. The immutable
build's `coverage_reviewed: false` records that the builder did not perform a
review. The index's separate `coverage_status` is the active supplied review
declaration. Having a complete store never promotes an incomplete index.

Full coverage means all supplied normalized eight-token windows and the whole
normalized field when it contains three through seven tokens. Shorter fields,
paraphrases, translations, OCR changes and provider pretraining exposure are
not proven covered. The default PDF reader withholds image-containing or
unsupported PDFs. The opt-in reader below has a separate, explicit coverage
contract and does not change the private-match rules.
Retrieval screens full-store matches alongside legacy identifiers and patterns;
the no-history arm is additionally screened against assigned learning reports.

`GET /api/research-access/sources/<without_history|with_history>` returns screened
configured source metadata and parameter eligibility. `POST
/api/research-access/retrieve` accepts `{source_id,condition}` only. It performs
bounded gateway retrieval without calling an AI provider. Arbitrary URLs, paths
and queries are not accepted. A blocked/withheld result has no source text.

An allowed retrieval returns `parameter_source` ready for a parameter context:
source identity, authenticated event identity where applicable, kind, text,
text hash and policy reference. If a history event binding is unavailable, this
field remains null. Its presence does not override later screening.

### Optional isolated PDF reader

A new reviewed policy may set `pdf_profile: "isolated_native_v1"`. Omitting it
preserves `legacy_text` behavior and the 500,000-byte source limit. The isolated
profile permits a finite source limit up to 10 MiB, retains the policy timeout
limit of 120 seconds, and requires the supported local macOS extraction worker.
Unavailable workers fail closed; there is no automatic fallback to a less
complete parser. Selecting this profile neither approves nor activates a policy.

The local worker processes native text, rendered-page OCR, metadata, static
form values and link strings. It never follows document links or executes PDF
actions. Encrypted, executable, malformed, over-limit and incompletely processed
documents remain withheld. All resulting screening text still goes through the
same full-corpus and identifier checks, including the history-condition boundary.

`receipt.pdf_extraction` contains bounded public counts, coverage flags,
document/worker identities and available timing information. It does not contain
private matched passages. Release requires consistent expected/processed page
counts, metadata screening, and no unresolved OCR or empty-page problems.
Low-confidence OCR remains unresolved in this first profile; matching words
elsewhere on a page are not sufficient to clear an uncertain image region.
Completed extraction does not prove perfect transcription,
semantic understanding, or the absence of all possible answer leakage.

Cached PDFs are re-extracted and re-screened under the selected policy. Large
normalized input is matched in bounded overlapping chunks that retain every
eight-token fingerprint window; no text is silently truncated. Changing the
profile changes the policy identity and cannot silently reinterpret saved runs.

A background source may additionally pin a sorted, unique `pages` list of
physical PDF page numbers (for example `[33,34,35]`). This requires the isolated
profile and is not permitted for assigned learning reports, which remain
complete reports. Whole-file checks for executable content still run. Only the
requested pages and their relevant metadata are returned for screening and
release; unselected page content is not silently made available. The receipt
binds the full original document hash, exact page selection, reader version and
page-level coverage. An allowed page extract is not approval of the whole PDF.

An optional private `policy.context_exclusions` record can add identifiers,
aliases, URLs, fragments and fingerprints that must be blocked in both history
conditions. It has the same five field names as a screening entry, with a
10,000-fingerprint cap. This is additive protection for a current development
case that may otherwise occur in the historical collection. It does not remove
or weaken held-out or assigned-history checks. The policy identity binds the
record; only its presence and safe decision reason appear in status/receipts.

Paid parameter elicitation independently reloads the active gateway policy,
checks its identity, screens the complete prepared question payload, and matches
each source against verified cached text. Client-written `status:allowed`
metadata is insufficient. No source fetch occurs during that paid-call check.

## Readiness declarations

`POST /api/studies/<id>/readiness-record` accepts `{config_sha256,gates,review}`.
`config_sha256` must match the current saved study. `gates` explicitly contains
`membership`, `sources`, `models`, `learning`, `evaluation`, and `budget`, each
with `{ready:boolean,evidence:string}`. A true gate requires a nonempty evidence
reference. `review` has `approved`, `reviewer`, and `scope` as above.

`GET` on the same route returns the saved declaration. The existing
`GET /api/studies/<id>/readiness` computes readiness and validates the stored
record hash; corrupt or unsealed declarations do not open the gates. The actual
execution budget still requires its separate explicit configuration.

These are human-supplied review declarations. A hash proves record integrity,
not that a scientific review is correct or that calibration has been measured.

## Primary and flagged sensitivity cohorts

`POST /api/cohort-dispositions` accepts exactly `package_id`,
`quarantined_event_ids`, and `review: {approved:true,reviewer,scope}`. The server
loads the existing package's frozen membership, tasks and cohort metadata; no
client path or replacement membership is accepted. The supplied events must
match all pending test-exposure flags. This saves a new immutable overlay under
`runtime/study_cohorts`; original reports, membership and learning partitions
stay unchanged. Quarantine is conservative separation, not proof that every
flag is a confirmed leak. It approves neither observations nor models.

`GET /api/cohort-dispositions?package_id=<id>` lists saved records under
`dispositions`; `GET /api/cohort-dispositions/<sha256>` reopens one. Each record
includes its `sha256`, review and package/candidate identities. `groups.primary`
and `groups.flagged_sensitivity` each have `event_ids`, `task_ids`, `event_count`
and `task_count`. `counts` preserves `original_test_events`,
`original_test_tasks`, `primary_events`, `primary_tasks`, `flagged_events` and
`flagged_tasks`. Reads validate against current source metadata without opening
narratives or answers. Saving requires the shared execution lock; an uncertain
storage result returns `save_status: "unconfirmed"`, so refresh before retrying.

Execution settings explicitly select `cohort_disposition_id` and
`analysis_group` (`primary` or `flagged_sensitivity`). Selecting a disposition
without a group defaults to primary. The resolved exact group is frozen in the
execution settings and binding. Both fields also enter each immutable paired
contract and its hash. Grouped execution still requires the separate observation,
model, source and budget gates; selecting a group does not bypass them.

Reports preserve primary, flagged sensitivity and unclassified legacy groups
separately. They show each execution's own denominator, reject mismatched group
bindings, and never sum primary and flagged results into a clean score. Legacy
pairs without a disposition are explicitly unclassified. Paired summaries and
probability-quality summaries reject mixed disposition/group inputs.

## Reviewed event coding

`POST /api/learning-codings` accepts `learning_plan_id`, `report_id`,
`source_sha256`, `model_contract_id`, `records`, `coding_review`, and `review`.
The report and source hash must match the frozen learning plan. Model definitions
must already be reviewed. Coding records use the exact `table_updates` schema:
event/report identity, learning partition, population identity, explicit review
and independence flags, and assignments to defined states. Unknown is null.

The import never creates observations, labels or prior strength. It verifies
source/model/population binding and records the supplied review. The numerical
update still performs its independent event-deduplication and eligibility checks.
`GET /api/learning-codings/<report_id>` returns the integrity-checked current
record. `load_coding_receipt(runtime_root,report_id)` is the internal loader.

## Model workbench and saved execution settings

Model mutations are `POST /api/models/contracts {contract}` (server assigns the
canonical hash), `/api/models/preparations {contract_id,context}`,
`/api/models/preparations/<id>/elicit {retry_unconfirmed}`, and
`/api/models/snapshots/<id>/updates {records,prior_strengths,coding_review}`.
Admission is `/api/models/snapshots/<id>/admission {review}` and produces a saved
declaration referencing that snapshot. Elicitation is explicit, budget-guarded
and source-screened; incomplete definitions cannot trigger it. The status route
is `GET /api/models/preparations/<id>/status`.

`POST /api/studies/<id>/execution-settings {settings}` persists validated settings
without running anything. `GET` returns both resolved `settings` and lightweight
`stored_settings`. Aliases include `model_contract_id`, `baseline_snapshot_id`,
`history_snapshot_id`, `baseline_admission_id`, and `history_admission_id`.
`GET /api/runtime/identities` supplies actual configured model and gateway hashes;
missing gateway identities remain null with a reason, never invented defaults.


## Evaluation procedure and independent QC administration

Blinded v3 diagnosis and forecast QC are documented in `STUDY_SERVICE_API.md`. Its packet/list
reads and explicit receipt writes make no provider call. Save operations use the
shared run lock and per-pair evaluation lock; a concurrent execution must finish
first. An uncertain save returns a reconciliation warning: refresh saved opaque
receipts before another submission. Never replace a failed save with an assumed
successful review.

`semantic_reference_review` has exactly `approved`, `reviewer`, and `scope`.
For a newly selected v3 protocol, a reviewed scope may authorize source-verified
**post-lock suitability assessment**, not certify that unseen individual
references are suitable. Record the exact protocol version/hash and independent
QC procedure in that scope. Individual suitability and causal judgments remain
recorded outcomes after both predictions lock. This setup action does not admit
a numerical model, create probability labels, activate paid execution or waive
source screening. v1/v2 saved semantics remain unchanged.

Live HTTP execution preparation compares the supplied source-policy, screening
and model hashes with current runtime identities under the shared lock before
saving a plan. Use the effective gateway policy hash returned by
`GET /api/runtime/identities`; it includes policy defaults and can differ from
hashing the raw stored policy object. Offline preparation stays a no-call test.
Before provider construction and numerical execution, every unique selected
parameter snapshot (global or per-task) is source-checked against current allowed
cached sources. These receipts are labelled
`purpose="prediction_parameter_source_validation"`; they do not imply new Jev
elicitation or scientific parameter approval.
