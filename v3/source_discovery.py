"""Provider-neutral raw search boundary; no default backend or network calls.

This is metadata screening, not content admission. A caller must still retrieve
every candidate through the source gateway before exposing its body to a model.
"""
from copy import deepcopy
from html.parser import HTMLParser
import ipaddress
import json
import re
from urllib.parse import urlsplit

from .source_gateway import _digest, _normal, _url


class SourceDiscoveryError(ValueError):
    pass


ROLES = frozenset(("mechanical", "electrical", "avionics", "weather",
                   "aerodynamics", "structures", "operations", "airports_atc",
                   "maintenance", "general"))
CONDITIONS = frozenset(("without_history", "with_history"))
_CASE_MATERIAL = re.compile(
    r"\b(?:ntsb|national transportation safety board|probable cause|answer key|"
    r"(?:accident|incident|crash) (?:investigation )?(?:report|docket)|factual report)\b")
_CASE_ID = re.compile(r"\b(?:[a-z]{3}\d{2}(?:fa|la|ia)\d{2,}|20\d{6}[a-z]\d{4,})\b", re.I)
_FLIGHT_ID = re.compile(r"\bflight\s*(?:number|no\.?|#)?\s*\d+\b", re.I)
_TAIL_ID = re.compile(r"\bn\d{3,5}[a-z]{0,2}\b|\b(?:tail|registration)\s+(?:number\s+)?n\d", re.I)
_QUERY_DATE = re.compile(
    r"\b(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}\b|"
    r"\b\d{1,2}[-/]\d{1,2}[-/](?:(?:19|20)?\d{2})\b|"
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}\b",
    re.I)
_NORMAL_DATE = re.compile(r"\b(?:19|20)\d{2} \d{1,2} \d{1,2}\b|\b\d{1,2} \d{1,2} (?:19|20)\d{2}\b")


def _require(ok, message):
    if not ok:
        raise SourceDiscoveryError(message)


class _MetadataText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _forms(value):
    parser = _MetadataText()
    parser.feed(value)
    parser.close()
    # Both joins catch identifiers split by markup and words separated by tags.
    return [value, "".join(parser.parts), " ".join(parser.parts)]


def _screen_values(gateway, texts, condition, *, query=False):
    forms = [form for text in texts for form in _forms(text)]
    for text in forms:
        normalized = _normal(text)
        if (_CASE_MATERIAL.search(normalized) or _CASE_ID.search(normalized) or
                _FLIGHT_ID.search(normalized) or _TAIL_ID.search(normalized)):
            return "case_material_restricted"
        if query and (_QUERY_DATE.search(text) or _QUERY_DATE.search(normalized) or
                      _NORMAL_DATE.search(normalized)):
            return "incident_identifying_query"
    decision = gateway._screen(forms, condition)
    return decision[1] if decision else None


def validate_public_source_url(value):
    """Reject explicit case sources and local addresses without resolving DNS.

    Gateway retrieval must additionally check actual DNS addresses and every
    redirect. A syntactically public hostname is not a network authorization.
    """
    try:
        canonical = _url(value)
        host = urlsplit(canonical).hostname
        _require(host != "ntsb.gov" and not host.endswith(".ntsb.gov"),
                 "Case-report sources are not permitted.")
        _require("." in host and host != "localhost" and
                 not host.endswith((".localhost", ".local", ".internal", ".invalid")),
                 "A public source hostname is required.")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        _require(address is None or address.is_global, "A public source address is required.")
        normalized = _normal(canonical)
        _require(not _CASE_MATERIAL.search(normalized) and not _CASE_ID.search(normalized)
                 and not _FLIGHT_ID.search(normalized) and not _TAIL_ID.search(normalized),
                 "Case-report sources are not permitted.")
        return canonical
    except (TypeError, ValueError, UnicodeError):
        raise SourceDiscoveryError("Source URL did not pass discovery screening.") from None


class RawSourceDiscovery:
    """Screen a generic query, invoke one raw backend, screen its metadata.

    ``backend(request)`` returns ``{'request_sha256': ..., 'results': [...]}``.
    Each result has URL/title/snippet strings and optionally publication_date.
    The backend is trusted transport code, never an LLM and never a callback
    supplied by retrieved content. Construction makes no provider or key access.
    """
    def __init__(self, gateway, backend, backend_id, *, max_searches=3,
                 max_results=5, recorder=None):
        _require(callable(backend), "An explicit raw search backend is required.")
        _require(type(backend_id) is str and re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", backend_id),
                 "A stable backend identity is required.")
        _require(type(max_searches) is int and 1 <= max_searches <= 100 and
                 type(max_results) is int and 1 <= max_results <= 10,
                 "Explicit bounded search limits are required.")
        _require(callable(getattr(gateway, "_screen", None)), "A source-screening gateway is required.")
        _require(recorder is None or callable(recorder), "Invalid discovery recorder.")
        self.gateway, self.backend, self.backend_id = gateway, backend, backend_id
        self.max_searches, self.max_results, self.recorder = max_searches, max_results, recorder
        self.policy_hash, self.index_hash = gateway.policy_sha256, gateway.index_sha256
        self._configuration = (backend, backend_id, max_searches, max_results)
        self.calls = 0
        self.halted = False

    def _check(self):
        _require(not self.halted, "Discovery stopped after a backend or validation failure; no automatic retry.")
        _require((self.backend, self.backend_id, self.max_searches, self.max_results) == self._configuration
                 and type(self.max_searches) is int and type(self.max_results) is int,
                 "Discovery backend or limits changed.")
        _require(self.gateway.policy_sha256 == self.policy_hash and
                 self.gateway.index_sha256 == self.index_hash and
                 _digest(self.gateway.policy) == self.policy_hash and
                 _digest(self.gateway.index) == self.index_hash,
                 "Discovery source policy changed.")

    def _screen(self, texts, condition, *, query=False):
        return _screen_values(self.gateway, texts, condition, query=query)

    def _result(self, role, condition, query_hash, status, reason, candidates=(), rejected=(), response_hash=None):
        receipt = {"schema_version": 1, "kind": "raw_source_discovery_receipt",
                   "backend_id": self.backend_id, "role": role, "condition": condition,
                   "query_sha256": query_hash, "policy_sha256": self.policy_hash,
                   "screening_sha256": self.index_hash, "status": status, "reason": reason,
                   "backend_calls": self.calls, "accepted_metadata_count": len(candidates),
                   "rejected_metadata_reasons": list(rejected), "response_sha256": response_hash,
                   "content_admitted": False, "formal_evaluation_approved": False,
                   "candidate_ids": [c["candidate_id"] for c in candidates]}
        receipt["receipt_sha256"] = _digest(receipt)
        if self.recorder is not None:
            try:
                self.recorder(deepcopy(receipt))
            except Exception:
                raise SourceDiscoveryError("Discovery receipt could not be saved.") from None
        return {"status": status, "candidates": deepcopy(list(candidates)), "receipt": receipt}

    def search(self, role, query, condition):
        self._check()
        _require(type(role) is str and role in ROLES and type(condition) is str and condition in CONDITIONS,
                 "Select a known role and history condition.")
        _require(type(query) is str and 1 <= len(query.strip()) <= 512 and
                 all(ord(c) >= 32 for c in query), "Use a bounded plain-text engineering query.")
        query_hash = _digest(query)
        reason = self._screen([query], condition, query=True)
        if reason:
            return self._result(role, condition, query_hash, "blocked", reason)
        _require(self.calls < self.max_searches, "The search-call limit is exhausted.")
        request = {"schema_version": 1, "query": query, "max_results": self.max_results}
        request["request_sha256"] = _digest(request)
        request_hash = _digest(request)
        self.calls += 1
        # Any uncertain transport/result failure permanently stops this object.
        self.halted = True
        try:
            sent = deepcopy(request)
            response = self.backend(sent)
            _require(_digest(sent) == request_hash, "Search backend altered its request.")
            _require(type(response) is dict and set(response) == {"request_sha256", "results"} and
                     response["request_sha256"] == request["request_sha256"], "Search response binding differs.")
            _require(len(json.dumps(response, ensure_ascii=False, allow_nan=False).encode()) <= 100000,
                     "Search response exceeds capacity.")
            raw = response["results"]
            _require(type(raw) is list and len(raw) <= self.max_results, "Search response exceeds result limit.")
            response_hash = _digest(response)
            candidates, rejected, seen = [], [], set()
            for item in raw:
                _require(type(item) is dict and {"url", "title", "snippet"} <= set(item) <=
                         {"url", "title", "snippet", "publication_date"} and
                         all(type(v) is str and len(v) <= (4000 if k == "url" else 6000)
                             for k, v in item.items()), "Malformed search metadata.")
                reason = self._screen(list(item.values()), condition)
                try:
                    canonical = validate_public_source_url(item["url"])
                except SourceDiscoveryError:
                    reason = reason or "source_url_restricted"
                if reason:
                    rejected.append(reason)
                    continue
                if canonical in seen:
                    rejected.append("duplicate_source_url")
                    continue
                seen.add(canonical)
                clean = {k: " ".join(_forms(v)[-1].split()) for k, v in item.items() if k != "url"}
                candidate = {"url": canonical, **clean, "metadata_sha256": _digest(item)}
                candidate["candidate_id"] = "discovered-" + _digest(candidate)[:24]
                candidates.append(candidate)
            # Check again before releasing a backend response.
            self.halted = False
            self._check()
            return self._result(role, condition, query_hash, "completed",
                                "metadata_screened_not_content_admitted", candidates, rejected, response_hash)
        except Exception:
            self.halted = True
            self._result(role, condition, query_hash, "failed", "backend_or_validation_failure")
            raise SourceDiscoveryError("Search failed or returned unverifiable metadata; no automatic retry.") from None


def validate_discovery_result(result, gateway, role, query, condition):
    """Rebind saved metadata to current query/policy before candidate retrieval.

    Hashes establish internal consistency, not authentication of a provider or
    a declaration that the discovered page's content is safe or accurate.
    """
    _require(type(role) is str and role in ROLES and type(condition) is str and condition in CONDITIONS
             and type(query) is str, "Invalid discovery result context.")
    _require(type(result) is dict and set(result) == {"status", "candidates", "receipt"},
             "Invalid discovery result envelope.")
    receipt = result["receipt"]
    fields = {"schema_version", "kind", "backend_id", "role", "condition", "query_sha256",
              "policy_sha256", "screening_sha256", "status", "reason", "backend_calls",
              "accepted_metadata_count", "rejected_metadata_reasons", "response_sha256",
              "content_admitted", "formal_evaluation_approved", "candidate_ids", "receipt_sha256"}
    _require(type(receipt) is dict and set(receipt) == fields and
             receipt["receipt_sha256"] == _digest({k: v for k, v in receipt.items() if k != "receipt_sha256"}),
             "Discovery receipt integrity failed.")
    _require(type(receipt["schema_version"]) is int and receipt["schema_version"] == 1
             and receipt["kind"] == "raw_source_discovery_receipt" and
             receipt["role"] == role and receipt["condition"] == condition and
             receipt["query_sha256"] == _digest(query) and receipt["status"] == result["status"]
             and result["status"] in {"completed", "blocked"}
             and receipt["content_admitted"] is False and receipt["formal_evaluation_approved"] is False,
             "Discovery receipt does not match the requested metadata scope.")
    _require(type(receipt["backend_id"]) is str and
             re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", receipt["backend_id"]) is not None and
             type(receipt["backend_calls"]) is int and 0 <= receipt["backend_calls"] <= 100 and
             type(receipt["rejected_metadata_reasons"]) is list and
             len(receipt["rejected_metadata_reasons"]) <= 10 and
             all(type(x) is str and len(x) <= 80 for x in receipt["rejected_metadata_reasons"]),
             "Invalid discovery receipt metadata.")
    if result["status"] == "completed":
        _require(receipt["reason"] == "metadata_screened_not_content_admitted" and
                 receipt["backend_calls"] >= 1 and type(receipt["response_sha256"]) is str and
                 re.fullmatch(r"[a-f0-9]{64}", receipt["response_sha256"]) is not None,
                 "A completed search requires its raw-response identity.")
    _require(receipt["policy_sha256"] == gateway.policy_sha256 == _digest(gateway.policy)
             and receipt["screening_sha256"] == gateway.index_sha256 == _digest(gateway.index),
             "Discovery result belongs to a different screening policy.")
    candidates = result["candidates"]
    _require(type(candidates) is list and len(candidates) <= 10 and
             type(receipt["accepted_metadata_count"]) is int and
             receipt["accepted_metadata_count"] == len(candidates), "Invalid candidate count.")
    _require(result["status"] == "completed" or not candidates, "Blocked search cannot supply candidates.")
    if result["status"] == "completed":
        _require(_screen_values(gateway, [query], condition, query=True) is None,
                 "Discovery query no longer passes screening.")
    ids = []
    for candidate in candidates:
        _require(type(candidate) is dict and
                 {"candidate_id", "url", "title", "snippet", "metadata_sha256"} <= set(candidate) <=
                 {"candidate_id", "url", "title", "snippet", "publication_date", "metadata_sha256"}
                 and all(type(value) is str and len(value) <= 6000 for value in candidate.values()),
                 "Invalid discovery candidate.")
        expected = "discovered-" + _digest({k: v for k, v in candidate.items() if k != "candidate_id"})[:24]
        _require(candidate["candidate_id"] == expected and expected not in ids and
                 re.fullmatch(r"[a-f0-9]{64}", candidate["metadata_sha256"]) is not None,
                 "Discovery candidate identity changed.")
        _require(validate_public_source_url(candidate["url"]) == candidate["url"] and
                 _screen_values(gateway, list(candidate.values()), condition) is None,
                 "Discovery candidate no longer passes screening.")
        ids.append(expected)
    _require(ids == receipt["candidate_ids"], "Discovery candidates differ from their receipt.")
    return deepcopy(result)
