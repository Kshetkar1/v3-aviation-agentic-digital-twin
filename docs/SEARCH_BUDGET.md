# Offline search-credit ledger

`v3.search_budget.SearchCreditBudget` is an admission component, not a live
search backend. Nothing is enabled by installation or by storing a key.

Create it with a private runtime SQLite path and an injected durable shared
project dollar guard. Configure an explicit integer credit ceiling, positive
conservative USD-per-credit rate, authorization ID and disabled state. The
ceiling cannot be reset by reconstruction or reconfiguration. Enabling is a
separate authorized action. This module does not change any live configuration.

On a **search cache miss only**, call `reserve(full_wire_request)` before
transport dispatch. Only explicit basic/general requests, automatic parameter
selection disabled, usage reporting enabled, and at most five results are
accepted. Every JSON option is bound to the request hash. Credentials must stay
in the authorization header and must never enter this body or ledger.

The shared-dollar guard implements `reserve(binding)`, `settle(binding)` and
`hold(binding)`. It must durably enforce the real common project dollar ceiling;
a read-only check or callable returning `None` is not sufficient. Reserve returns
`status=reserved`, the exact `reservation_id`, `request_sha256`, `max_usd`.
Settlement returns `status=settled`, exact reservation and request IDs, and exact
`charged_usd`. Hold returns `status=held`, the exact reservation ID, request hash and
`held_usd`. The latter is the configured unit rate times the larger of reserved
and observed credits; the shared guard must retain that exposure. Decimal USD
values are strings. `SearchDollarGuard` adapts the typed flat-charge methods in
`ExecutionBudget` to this contract. Search and model admissions share the same
dollar, call and time limits. Flat-charge journal corruption blocks admission.

Normalize an actual successful provider usage receipt to `provider=tavily`,
`operation=search`, `request_sha256`, nonempty `response_id`, and integer
`credits`. Do not synthesize usage from expected cost. Call `settle` with the
original complete wire request. This version admits one-credit requests only.
The saved configured USD rate is a conservative accounting amount, not a claim
about the provider invoice. Missing, unexpected, or ambiguous usage retains the
hold. A reported higher credit charge is retained as observed exposure.

SQLite commits a pending reservation before invoking the shared-dollar guard.
Pending/reserved/settling/held entries block subsequent admission globally,
including from another process. A crash or guard failure cannot silently free
capacity. Unknown failures require explicit reconciliation outside this module;
there is no automatic retry or hold-clear method. Cache hits never reserve or
settle credits. Only completed exact repeated settlement is idempotent.

`TavilySearchBackend` now supplies fixed basic-search transport and checked provider
receipt normalization. `build_tavily_research` composes that transport with the
existing runtime dollar ledger, an explicitly configured credit ledger, query
cache and source screening. Construction never configures a grant or enables it.
Networking defaults off. Invented-fixture integration tests exercise this path.

Remaining: install the reviewed components, explicitly admit the development
method and credit grant, then a separately authorized, bounded live test. The
existing study remains unchanged. Offline tests do not establish actual provider
billing behavior, relevance, answer quality or savings, and do not authorize calls.
