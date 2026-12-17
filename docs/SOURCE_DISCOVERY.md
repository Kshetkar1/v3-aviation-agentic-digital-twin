# Raw source discovery boundary

`v3/source_discovery.py` is an additive, offline-tested search interface. It has
no default backend, imports no search SDK, reads no credentials, performs no
network calls by itself and changes no active policy. It does not make the
current five-source study into a broad-search study.

## Interface and responsibility

```python
search = RawSourceDiscovery(
    gateway, backend, "reviewed-backend-version",
    max_searches=3, max_results=5, recorder=save_metadata_receipt,
)
result = search.search("structures", "beam loading engineering handbook", "without_history")
checked = validate_discovery_result(
    result, gateway, "structures", "beam loading engineering handbook", "without_history",
)
```

The injected backend receives only a generic query, result limit, schema version
and request hash. It does not receive the case narrative, reference answer,
history notebook, role or study condition. It returns exactly:

```text
{request_sha256: matching hash,
 results: [{url: HTTPS URL, title: text, snippet: text,
            publication_date: optional text}]}
```

The backend must be trusted transport code for a real raw-results search API,
not an LLM callback or a tool supplied by a web page. A live backend and its
credential setup are not included. Hosted AI search is not equivalent: its
search model can see retrieved material before this local boundary runs.

`search` returns `status`, `candidates` and a sealed metadata-only `receipt`.
Each candidate carries its canonical URL, plain-text title/snippet, optional
publication date, original metadata hash and candidate ID. Completed receipts
explicitly say `content_admitted=False` and `formal_evaluation_approved=False`.
The result validator rebinds the role, query, history condition, source policy,
screening index and candidate list before retrieval. These hashes establish
record consistency, not external authenticity or scientific approval.

## Filtering

The existing gateway screens current-case patterns, held-out content,
assigned-history restrictions, ambiguity and screening readiness. This module
adds conservative blocking of NTSB/case-report references, probable-cause or
answer-key requests, recognizable case/flight/registration identifiers, and
exact dates in outbound queries. Publication years in queries and publication
dates on sources are allowed. It does not globally prohibit numbers or engine
terms such as N2.

Result metadata is screened before it is returned to any caller. Original and
markup-stripped forms are checked so a tag cannot split a protected identifier.
Blocked text is not echoed into the returned receipt. Duplicate canonical URLs
are not counted as different sources. Malformed, oversized, mismatched or
uncertain backend responses halt the instance; no implicit retry is performed.

`validate_public_source_url` rejects non-HTTPS, credential-bearing, local and
explicit case-report URLs. It does not perform DNS resolution or authorize a
network connection. Full retrieval must still check DNS, redirects, bytes,
metadata, decoded text and current source restrictions in the source gateway.
Candidate metadata is never a substitute for that full-content check. Generic
engineering literature may discuss accidents; conservative false positives
remain possible, while unknown paraphrases and mirrors remain a limitation.

## Remaining integration and cost gates

The caller must connect the raw search service, reserve its request/tool fees
before dispatch and retain its usage receipt. `max_searches` is a count bound,
not a dollar cap. No paid backend is authorized by constructing this class.

The caller must also persist metadata receipts, bind candidates to the current
request, fetch through the full source gateway, save versioned discoveries and
rescreen cached material. It must not reinterpret an unlisted candidate as an
approved source or automatically mark a development run as a formal study.
Both study conditions need the same public-research permissions and limits;
their historical notebooks remain separate. This module does not change the
existing source policy, UI, study readiness or predictor defaults.

## Verification

`python3 -m unittest discover -s tests -p 'test_source_discovery.py' -v`

The fixtures use invented queries, sources and protected identifiers. Tests
cover unlisted sources, pre-backend query blocking, HTML/encoded identifiers,
publication dates, source restrictions, current-policy binding, duplicate
URLs, count/capacity limits, retained failure metadata and blocked repeats.
