# Broad research and input cost correction

Status: offline implementation and independent component review. The bounded Tavily transport and shared spending controls exist; live search, source-policy changes, formal-study admission and paid comprehension trials remain disabled.

The current main study remains the earlier five-source configuration. These new opt-in components must not be described as a completed open-web experiment.

## Components

- `source_discovery.RawSourceDiscovery`: role/query screening before an injected raw search backend; metadata screening before any candidate is returned. Source content is not approved by discovery.
- `search_cache.CachedSearchBackend`: stores bounded raw search responses privately, reuses identical requests under a versioned backend and expiry, and preserves failure records. All returned cache hits still go through discovery screening. Network billing belongs inside the wrapped live backend, so a hit creates no search request.
- `discovery_cache.DiscoveryCache`: immutable source versions indexed by canonical URL. A current policy/condition-bound callback must screen the actual bytes before every release.
- `broad_research.BroadResearch`: compatible with the engine's injected research callback. It combines an explicit query planner, discovery, full-content gateway checks, source-cache checks and complete-paragraph selection. Query planning is an injected dependency, not an automatically constructed model. It records detailed audit receipts privately and supplies per-passage source receipts to the engine.
- `tavily_research.build_tavily_research`: explicitly composes Tavily, the query cache and screened source retrieval against the application's existing dollar ledger and a separately authorized search-credit ledger. It does not create or enable a spending grant; networking defaults off.
- `evidence_packing`: lossless per-request repeated-text registry. It preserves the original task through exact reconstruction. It is not activated in production and has not yet demonstrated equivalent model comprehension or billed-token savings.

## Limits and checks

The search can return previously unlisted public engineering URLs. NTSB/case-report URLs, known event identifiers, tail/flight identifiers and identifying calendar queries are filtered; publication-date metadata remains available. Existing protected-corpus and current-context screening remains in force. Filters cannot guarantee recognition of every unknown paraphrase or mirror.

The source gateway still checks DNS/public addresses, redirects, full content, metadata and uncertain PDF extraction. An allowed search title is never enough to allow its document. Redirect provenance is retained and rechecked. A source or policy change invalidates release under the previous rules.

A research call currently permits one or two explicit queries and at most three attempted sources by default. The discovery instance also has a shared search-count limit; callers must choose that bound across all participating roles, not reset it invisibly. Sources too large for complete contextual paragraphs or the engine's reference capacity are withheld rather than silently truncated. Selected passages retain source offsets and omission information in private receipts; their relevance and qualifier coverage still need quality review.

Both history conditions need the same general research permissions and configured budgets. Assigned-history material remains unavailable to the no-history condition. All candidates and calculation hypotheses remain separate from current observations.

## Before live use

1. Tavily is selected and its key is stored separately. Admit an explicit development configuration before enabling its raw-result transport. Hosted model web search does not allow screening its internal search results before that search model sees them.
2. Configure separately approved search-credit limits against the existing shared dollar budget. Search reservations and settlements are implemented, including failed/uncertain outcomes. No code here grants a spending allowance.
   Track search credits separately from model tokens, while enforcing the shared dollar limit. Reserve only on a real cache miss; cached searches must not load credentials, call the provider or reserve another charge. Use explicit basic search settings with automatic upgrades disabled. Preserve an uncertain call's hold and stop without automatic retry. A saved key is not evidence of available free credits or authorization to exceed the budget.
3. Save an explicit versioned research-method configuration and wire it into the controller and visible setup/trace UI. Existing source approvals do not cover broader discovery automatically.
4. Verify with invented fixtures, then a bounded exposed-case pilot that checks model comprehension, source relevance, missing qualifications, prohibited material and measured cost.
5. Freeze the chosen method before fresh comparisons. Preserve the old restricted-source results separately.

Physics tools remain deferred by the user's decision. These components make no physical-model accuracy claim.
