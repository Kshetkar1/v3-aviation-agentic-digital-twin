# Read-only usage tracker

`usage_report(budget_path, runs=(), group_by='model', filters=None)` returns a
JSON-safe projection of the verified shared execution ledger. It does not call a
provider, read credentials, change budgets, or return prompts, answers, headers,
source text, filesystem paths or raw usage metadata.

The ledger is the sole authority for call counts and cost. Saved run objects
provide optional attribution only when their provider `budget_receipt.reservation`
exactly matches a ledger receipt. A reused response, duplicate export or selected
set containing overlapping runs is counted once. Missing or conflicting labels
remain unavailable. Reading all saved run exports is a responsibility of the
server integration; this module does not crawl user files.

Response keys: `schema_version`, `status`, `group_by`, `totals`, `overall_totals`,
`groups`, `calls`, `available_filters`, `budget_remaining_usd`, `billing_verified`
and `limitations`. Group dimensions are model, provider, stage, role and run_id.
Filters map those keys to lists of exact identifiers; run IDs match by union and
different dimensions combine by intersection. A multiply-attributed call goes in
`multiple_runs` when grouping by run, rather than counting it several times.

Calls include a stable opaque `call_id`, labels, `run_ids`, status, disjoint token
buckets, input/output/total counts, known estimates and unresolved holds. Token
buckets come from the existing validated provider accounting helper: uncached
input, cache reads, each cache-write retention bucket, and output. Input totals
sum those disjoint input buckets. Unsettled receipts contribute unknown-token
calls, not fabricated zero-usage claims. Tavily credits are separate from tokens.
Its configured charge is a conservative accounting estimate, not proof of its
cash invoice or whether free credits applied.

Only settled receipts contribute to `estimated_cost_usd`; unresolved reservations
contribute separately to `unresolved_hold_usd`. Neither means provider-billed
spending. This tracker identifies expensive models, stages and token buckets;
it cannot establish which particular passages were read repeatedly from usage
receipts alone.

`load_usage_runs(runtime)` supplies bounded attribution envelopes from only the
known `runs/*.json`, `cases/*/stages/*.json`, and
`study_learning/*/attempts/*/*-response.json` layouts. Learning packets use the
matching request's structured stage and specialist role ID. The selector labels
these `learning:<attempt_id>`; they are learning attempts, not held-out tests.
The loader returns `runs` plus `scan` counts and a `limited` flag. A partial scan
must be shown as partial attribution coverage. It never recursively searches
answer keys or source corpora, and older calls without exact reservation receipts
remain unlinked. The envelopes are internal inputs to `usage_report`, not a raw
API payload.
