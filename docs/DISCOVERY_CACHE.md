# Discovered-source version cache

Status: opt-in local component only. It is not wired into live retrieval, does not activate a source policy, and never fetches a URL or invokes a model. It fixes the missing reusable canonical-URL-to-content-version storage layer; it does not make model reading free.

`DiscoveryCache` stores opaque source bytes once per content hash and keeps immutable metadata versions behind a canonical URL index. Explicit `store` advances the current version; `lookup` returns an already stored version or a miss. No lookup automatically refreshes content. Source kind cannot silently change between general background and assigned history.

## Integration API

```python
cache = DiscoveryCache(runtime / "discovered_sources")
result = cache.store(
    url, body_bytes, final_url=resolved_url, content_type="application/pdf",
    kind="background", retrieved_at="2026-11-29T12:00:00+00:00",
    etag=None, last_modified=None,
    condition="without_history", policy_sha256=current_policy_hash,
    screen=trusted_screen,
)
result = cache.lookup(
    url, condition="without_history", policy_sha256=current_policy_hash,
    screen=trusted_screen,
)
```

The trusted callback has signature `screen(metadata, body, condition, policy_sha256)`. It must perform the actual CURRENT gateway screening, including source URLs, final redirect target, metadata and all document text, using the supplied bytes without initiating a network fetch. The component does not sandbox an arbitrary callback. It returns a mapping with `decision` (`allowed`, `blocked`, or `withheld`), `content_sha256`, `condition`, and `policy_sha256`. Every field must bind the supplied version and current scope. A previous allowed receipt, a model's own approval, or a callback that merely echoes these fields is not sufficient.

Only an allowed source can be stored. Every hit is screened again; the old storage decision is not reused as authorization. A withheld hit has no body in its return. Assigned historical sources are denied to the without-history condition even if the callback would allow them. Current policy changes may withhold previously cached general material too.

One possible existing-gateway adapter is an isolated gateway whose fetcher supplies these exact cached bytes locally, with network access disabled. That adapter must validate the current policy and complete normal document screening; it must not recursively call this cache. The live integration should pin and revalidate policy identities around release. This component does not independently authenticate arbitrary callbacks or prove the absence of every leaked paraphrase.

## Returned objects

Store/read decisions also return `screening`: the validated decision, content hash, condition and current policy hash. This is a binding record, not independent authentication of the trusted screening callback.

- Store success: `status=stored`, `stored=True`, `version_id`, `content_sha256`.
- Store rejection: `status=withheld`, `stored=False`; no source files are written.
- Lookup success: `status=hit`, `version_id`, `metadata`, `body` (bytes).
- Lookup miss: `status=miss`; no fetch or screening callback is initiated.
- Lookup rejection: `status=withheld`, `version_id`; no body is released.

Optional `version_id` must name an exact version recorded for that URL. The caller retains ETag/Last-Modified and retrieval time for deciding when to request an explicit refresh. These headers are provenance, not an assertion that the remote source remains current. Neither old cached material nor a new version is automatically made available to any experiment.

## Storage and limits

The root must be under a `runtime` path and contain no symbolic links. A local process lock serializes URL-index updates. Blobs are hash checked on every read; immutable metadata and URL-index identities are validated. Malformed, missing, tampered, oversized or redirected storage fails closed. URL validation is local and performs no DNS request; the actual fetcher must still enforce network-address and redirect protections. The default source limit is 16 MB and can be explicitly bounded up to 64 MB.

The pointer/index is mutable by this local component; source versions and blobs are immutable. Hashes provide consistency checks, not protection against an attacker rewriting all trusted files. The component is not a filesystem sandbox against malicious concurrent replacement of directories.

## Verification

`python3 -m unittest discover -s tests -p 'test_discovery_cache.py' -v`

The tests use invented bytes and temporary runtime directories. They cover local reuse, mandatory re-screening, changed policy, history isolation, version preservation, explicit refresh, corruption, symlinks, invalid versions and unsupported metadata. No test uses a provider key, actual network fetch, or a private report fixture.
