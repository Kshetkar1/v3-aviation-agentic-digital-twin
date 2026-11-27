# Saved-run cost estimates

`v3.costs.cost_summary(run, catalog=None)` reads saved usage receipts, never calls a provider and never reads credentials. It returns an exact decimal-string estimate, or `partial` / `unavailable` with reasons. `known_subtotal_usd` is only the priced portion when another component is unknown; it must not be presented as a total. The estimate is not an invoice, account balance, credit adjustment, tax calculation or guarantee that a failed request was free.

## Dated standard/global text prices

Checked **2026-11-27 UTC**, USD per million tokens. These exact served model IDs are used; no alias or fuzzy-name matching occurs.

| Provider/model | Input | Output | Cached read | Cache write |
| --- | ---: | ---: | ---: | --- |
| OpenAI `gpt-6.2-astra` | 8 | 40 | 0.4 | 30 minutes: 10; 12 hours: 20 |
| Anthropic `claude-fable-5-2` | 8 | 40 | 0.2 | 5 minutes: 10; 1 hour: 16 |
| TypeSafe `jev-1.14.0` | 0.042 | 0 | Not declared | Not declared |

Primary sources:

- [OpenAI pricing](https://developers.openai.com/api/docs/pricing/): the standard flagship table lists input, output, cached input and separate 30-minute/12-hour writes. Batch, Flex, Fast/Ultrafast, long-context and regional processing have different conditions; those are not silently converted to standard prices.
- [OpenAI usage schema](https://developers.openai.com/api/reference/resources/responses/methods/retrieve) and [official SDK usage types](https://github.com/openai/openai-python/blob/main/src/openai/types/responses/response_usage.py): `input_tokens_details` breaks down cached tokens and written tokens; `cache_write_tokens_details` gives `ttl_30m_tokens` and `ttl_12h_tokens`.
- [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing): Fable 5.2 has separate base input/output, five-minute writes, one-hour writes and cache-hit rates. The same page identifies regional inference and additional tool charges.
- [Anthropic caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching): base `input_tokens`, `cache_read_input_tokens` and `cache_creation_input_tokens` are separate categories. The creation breakdown separates `ephemeral_5m_input_tokens` and `ephemeral_1h_input_tokens`.
- [TypeSafe model documentation](https://docs.typesafe.ai/models): `jev-1.14.0` costs $0.042 per million input tokens; output is explicitly free. It says extended context does not change this token price.

The seed catalog conservatively limits supported input to 200,000 tokens per request. This is a calculator applicability bound, not a claimed context limit or a measured model capability. Inputs beyond it remain unknown until a matching rate entry is supplied. Old runs are repriced using this dated catalog; the app does not assert that it captured the price applicable at their original billing time.

## Arithmetic and uncertainty

- OpenAI base input = total input − cached reads − cache writes. Each cache-write retention group is charged separately. Reasoning tokens are already included in output tokens and are not added again.
- Anthropic base input is not reduced by cache reads/writes: these are additional, separately reported categories. The sum of creation retention groups must equal the aggregate creation count.
- Each charge is `tokens × rate / 1,000,000`, calculated with `Decimal`. No cent rounding is performed. Positive tiny costs remain positive strings, for example `0.000000042`.
- Failed stages are priced when a usage receipt exists. A network failure without usage is potentially billable and remains unknown. Replayed stages add no new provider cost.
- Unsupported tier/speed, non-global inference, additional server tools, missing usage/rates or ambiguous cache retention produce missing reasons. No missing value is replaced by a zero charge. Explicit scripted no-call runs have zero provider cost.
- A missing service-tier override is labeled as an assumption of standard billing. The original usage metadata is retained in each item. Account-specific discounts, taxes, external tools, storage and other invoice adjustments are outside this estimate.

## Storage and API contract

`load_pricing(path=None)` and `save_pricing(catalog, path=None)` use ignored `runtime/pricing.json`. A missing file means an empty catalog, not invented rates. `official_catalog()` returns the above verified seed for explicit installation. The metadata file is written atomically with permission `0600`. Editing existing rates requires `source_kind: "user_provided"`; a changed value cannot retain an official label.

```json
{"version":1,"rates":[{"provider":"openai","model_id":"gpt-6.2-astra","currency":"USD","billing_tier":"standard","source_kind":"user_provided","source":"My contractual rate sheet","checked_at":"2026-11-27","max_input_tokens":200000,"rates":{"input":"8","output":"40","cached_input":"0.4","cache_write_30m":"10","cache_write_12h":"20"}}]}
```

All prices are nonnegative plain decimal **strings**, with up to twelve fractional digits. Currency must be USD, the tier must be standard, and provider/model/tier entries must be unique. Custom model IDs are accepted without asserting that the model exists. Catalog saves replace the whole catalog, so callers must preserve untouched entries.

Summary fields: `status`, `estimated_cost_usd`, `known_subtotal_usd`, `items`, `missing_reasons`, `rates_provenance`, `currency`, `provider_calls`, `basis`, `zero_reason`. Each item keeps event ID/stage/provider/served model, event status, usage metadata, assumptions, exact components and missing reasons. The summary is derived on read; saved model responses are never rewritten.

Tests: `python3 -m unittest tests.test_costs -v` exercises independent hand calculations, both providers' distinct cache accounting, output-free Jev, very small charges, unknown rates/usage, failures, replay, immutable inputs and local persistence.
