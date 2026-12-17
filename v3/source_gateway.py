"""Frozen, fail-closed retrieval boundary for controlled research sources.

This is an application boundary, not proof that an LLM or every external source
has never seen a held-out answer. Coverage is a separately reviewed declaration.
Only permitted content leaves the gateway; withheld material is never cached.
"""
from __future__ import annotations

from copy import deepcopy
import base64
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import ipaddress
import json
import math
from io import BytesIO
import os
from pathlib import Path
import re
import socket
import ssl
import tempfile
import time
import unicodedata
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
import uuid
import zlib


class SourceGatewayError(ValueError):
    pass


class _PDFRejected(SourceGatewayError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _pdf_text(body, limit, timeout):
    """Extract a bounded text-only PDF without running actions or fetching assets.

    Decode streams ourselves so compressed input cannot ask pypdf to allocate
    arbitrary output. Unsupported image/form/embedded/action content stays
    withheld rather than claiming complete screening without OCR.
    """
    try:
        from pypdf import PdfReader
        from pypdf.generic import (ArrayObject, ByteStringObject, DecodedStreamObject,
                                   DictionaryObject, IndirectObject, NameObject, StreamObject, TextStringObject)
    except ImportError:
        raise _PDFRejected("pdf_parser_unavailable") from None
    try:
        if not body.startswith(b"%PDF-") or b"%%EOF" not in body[-1024:]:
            raise _PDFRejected("pdf_unreadable")
        plain_names = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), body)
        if re.search(rb"/(?:ObjStm|XRef)\b", plain_names):
            # These streams can be decoded by the parser before our bounded
            # object walk; require an ordinary xref/text PDF instead.
            raise _PDFRejected("pdf_unsupported_content")
        reader = PdfReader(BytesIO(body), strict=True)
        if reader.is_encrypted:
            raise _PDFRejected("pdf_encrypted")
        deadline = time.monotonic() + min(timeout, 10)
        capacity = min(2_000_000, max(10000, limit * 4))
        visited, strings, decoded_size, string_size = set(), [], 0, 0
        stack = [reader.trailer]
        while stack:
            if time.monotonic() > deadline or len(visited) > 10000:
                raise _PDFRejected("pdf_capacity_limit")
            value = stack.pop()
            if isinstance(value, IndirectObject):
                key = (value.idnum, value.generation)
                if key in visited: continue
                visited.add(key); stack.append(value.get_object()); continue
            if isinstance(value, (TextStringObject, ByteStringObject, NameObject)):
                text = str(value) if not isinstance(value, ByteStringObject) else bytes(value).decode(
                    "utf-16" if bytes(value).startswith((b"\xfe\xff", b"\xff\xfe")) else "latin1")
                string_size += len(text.encode("utf-8"))
                if string_size > capacity: raise _PDFRejected("pdf_capacity_limit")
                strings.append(text)
            elif isinstance(value, DictionaryObject):
                if (set(value) & {"/JavaScript", "/JS", "/OpenAction", "/AA", "/EmbeddedFiles", "/XFA", "/AcroForm", "/OCProperties"}
                        or str(value.get("/Type")) == "/EmbeddedFile"
                        or str(value.get("/Subtype")) == "/Image"
                        or str(value.get("/S")) in {"/JavaScript", "/Launch", "/GoToR", "/SubmitForm", "/ImportData"}):
                    raise _PDFRejected("pdf_unsupported_content")
                if isinstance(value, StreamObject):
                    encoded = value._data
                    if type(encoded) is not bytes: raise _PDFRejected("pdf_unreadable")
                    filters = value.get("/Filter")
                    if isinstance(filters, ArrayObject) and len(filters) == 1: filters = filters[0]
                    if filters is None:
                        decoded = encoded
                    elif str(filters) == "/FlateDecode" and value.get("/DecodeParms") is None:
                        decoder = zlib.decompressobj()
                        decoded = decoder.decompress(encoded, capacity - decoded_size + 1)
                        if decoder.unconsumed_tail or not decoder.eof:
                            raise _PDFRejected("pdf_capacity_limit")
                    else:
                        raise _PDFRejected("pdf_unsupported_content")
                    decoded_size += len(decoded)
                    if decoded_size > capacity: raise _PDFRejected("pdf_capacity_limit")
                    strings.append(decoded.decode("latin1"))
                    # pypdf text extraction now reads this bounded decoded cache.
                    cached = DecodedStreamObject(); cached.set_data(decoded)
                    value.decoded_self = cached
                stack.extend(value.keys()); stack.extend(value.values())
            elif isinstance(value, ArrayObject):
                stack.extend(value)
        if not 1 <= len(reader.pages) <= 50:
            raise _PDFRejected("pdf_capacity_limit")
        pages, size = [], 0
        for page in reader.pages:
            if time.monotonic() > deadline: raise _PDFRejected("pdf_capacity_limit")
            text = page.extract_text() or ""
            size += len(text.encode("utf-8"))
            if size > min(capacity, 250000): raise _PDFRejected("pdf_capacity_limit")
            pages.append(text)
        return "\n".join(pages), strings
    except _PDFRejected:
        raise
    except Exception:
        raise _PDFRejected("pdf_unreadable") from None


def _require(test, message):
    if not test:
        raise SourceGatewayError(message)


def _canonical(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise SourceGatewayError("The source policy must contain finite JSON values.") from None


def _digest(value):
    return sha256(_canonical(value).encode()).hexdigest()


def _text(value, maximum):
    return type(value) is str and len(value) <= maximum


def _normal(value):
    value = unescape(value)
    for _ in range(3):
        updated = unquote(value)
        if updated == value:
            break
        value = updated
    value = unicodedata.normalize("NFKC", value).casefold()
    # Invisible format characters must not split identifiers before matching.
    # Keep the original text intact for any allowed result; only screening uses
    # this normalization (also catches bidi/zero-width obfuscation).
    value = "".join(char for char in value if unicodedata.category(char) != "Cf")
    return " ".join(re.findall(r"[^\W_]+", value, flags=re.UNICODE))


def _fingerprint_chunks(normalized, max_bytes=1_000_000):
    """Bound full-corpus queries while preserving every up-to-eight-word window.

    The corpus indexes eight-word windows and whole fields of three to seven
    words. Literal/identifier checks still inspect the original complete text.
    Unusually large individual windows fail closed rather than being truncated.
    """
    words, size = [], 0
    for word in normalized.split():
        extra = len(word.encode()) + 1
        if words and size + extra > max_bytes:
            if len(words) < 8:
                raise SourceGatewayError("Fingerprint word window exceeds query capacity.")
            yield " ".join(words)
            words = words[-7:]
            size = sum(len(item.encode()) + 1 for item in words)
        if size + extra > max_bytes:
            raise SourceGatewayError("Fingerprint word window exceeds query capacity.")
        words.append(word)
        size += extra
    if words:
        yield " ".join(words)


def _url(value):
    _require(_text(value, 4000) and value and not any(ord(c) < 32 for c in value), "Invalid source URL.")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise SourceGatewayError("Invalid source URL.") from None
    _require(parsed.scheme.lower() == "https" and parsed.hostname and not parsed.username
             and not parsed.password and port in (None, 443), "Sources require HTTPS without credentials or custom ports.")
    host = parsed.hostname.encode("idna").decode().lower()
    _require(not host.endswith(".") and "\\" not in value, "Invalid source host.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    _require(address is None or address.is_global, "Local source addresses are forbidden.")
    path = parsed.path or "/"
    query_items = parse_qsl(parsed.query, keep_blank_values=True)
    _require(not any(key.casefold() in {"api_key", "apikey", "access_token", "authorization", "token", "secret", "password"}
                     for key, _ in query_items), "Credential-bearing source URLs are forbidden.")
    query = urlencode(sorted(query_items))
    return urlunsplit(("https", host, path, query, ""))


def _safe(path):
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)), "Source storage cannot use symbolic links.")
    return path


def _write(path, record):
    path = _safe(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    raw = _canonical(record).encode()
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".source-", dir=path.parent)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template") and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class FrozenSourceGateway:
    """All predictor retrieval must route here; raw denied inputs stay private.

    ``fetcher(url, max_bytes, timeout)`` is injected for offline tests. The
    default network transport is disabled until explicitly enabled by caller.
    """
    def __init__(self, policy, screening_index, *, root=None, fetcher=None, allow_network=False, corpus_root=None):
        _require(type(policy) is dict and {"schema_version", "sources", "max_bytes", "timeout_seconds"} <= set(policy)
                 and not set(policy) - {"schema_version", "sources", "max_bytes", "timeout_seconds", "mode", "discovery_hosts", "pdf_profile", "context_exclusions"}
                 and policy["schema_version"] == 1, "Invalid frozen source policy.")
        pdf_profile = policy.get("pdf_profile", "legacy_text")
        _require(type(pdf_profile) is str and pdf_profile in {"legacy_text", "isolated_native_v1"},
                 "Invalid PDF extraction profile.")
        max_body = 10 * 1024 * 1024 if pdf_profile == "isolated_native_v1" else 500000
        _require(type(policy["max_bytes"]) is int and 1 <= policy["max_bytes"] <= max_body
                 and type(policy["timeout_seconds"]) in (int, float) and 0 < policy["timeout_seconds"] <= 120,
                 "Invalid source retrieval limits.")
        _require(type(policy["sources"]) is list and len(policy["sources"]) <= 10000, "Invalid approved source inventory.")
        self.policy = deepcopy(policy)
        self.policy.setdefault("mode", "frozen")
        self.policy.setdefault("discovery_hosts", [])
        _require(self.policy["mode"] in ("frozen", "development") and type(self.policy["discovery_hosts"]) is list
                 and all(type(host) is str and re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*\.[a-z]{2,}", host)
                         for host in self.policy["discovery_hosts"]), "Invalid source discovery policy.")
        self.sources = {}
        for item in self.policy["sources"]:
            required_source = {"source_id", "url", "kind", "content_sha256"}
            _require(type(item) is dict and required_source <= set(item)
                     and not set(item) - required_source - {"pages"}
                     and _text(item["source_id"], 120) and item["source_id"]
                     and item["kind"] in ("background", "assigned_history")
                     and type(item["content_sha256"]) is str
                     and re.fullmatch(r"[a-f0-9]{64}", item["content_sha256"]), "Invalid approved source record.")
            if "pages" in item:
                pages = item["pages"]
                _require(pdf_profile == "isolated_native_v1" and item["kind"] == "background"
                         and type(pages) is list and 1 <= len(pages) <= 150
                         and all(type(p) is int and 1 <= p <= 150 for p in pages)
                         and pages == sorted(set(pages)), "Invalid approved source page selection.")
            canonical = _url(item["url"])
            _require(canonical not in self.sources, "An approved source URL is repeated.")
            self.sources[canonical] = deepcopy(item)
        self.restricted_hashes = {item["content_sha256"] for item in self.sources.values() if item["kind"] == "assigned_history"}
        self.index = deepcopy(screening_index)
        required_index = {"schema_version", "coverage_status", "held_out", "assigned_history", "ambiguous_patterns"}
        _require(type(self.index) is dict and required_index <= set(self.index)
                 and not set(self.index) - required_index - {"fingerprint_store"}
                 and self.index["schema_version"] == 1 and self.index["coverage_status"] in ("reviewed", "incomplete"),
                 "Invalid private screening index.")
        self.patterns = {"held_out": [], "assigned_history": [], "ambiguous": [], "context": []}
        self.fingerprints = {"held_out": {}, "assigned_history": {}, "context": {}}
        if "context_exclusions" in self.policy:
            entry = self.policy["context_exclusions"]
            _require(type(entry) is dict and set(entry) == {
                "identifiers", "aliases", "urls", "text_fragments", "text_fingerprints"},
                "Invalid protected current-context record.")
            for key in ("identifiers", "aliases", "urls", "text_fragments"):
                _require(type(entry[key]) is list and len(entry[key]) <= 100
                         and all(_text(v, 4000) and len(_normal(v)) >= 3 for v in entry[key]),
                         "Invalid current-context pattern.")
                self.patterns["context"].extend(_normal(v) for v in entry[key])
            _require(type(entry["text_fingerprints"]) is list and len(entry["text_fingerprints"]) <= 10000,
                     "Invalid current-context fingerprints.")
            for fp in entry["text_fingerprints"]:
                _require(type(fp) is dict and set(fp) == {"sha256", "tokens"}
                         and type(fp["tokens"]) is int and 3 <= fp["tokens"] <= 64
                         and type(fp["sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}", fp["sha256"]),
                         "Invalid current-context fingerprint.")
                self.fingerprints["context"].setdefault(fp["tokens"], set()).add(fp["sha256"])
            _require(len(self.fingerprints["context"]) <= 16, "Too many current-context fingerprint widths.")
        for category in ("held_out", "assigned_history"):
            _require(type(self.index[category]) is list and len(self.index[category]) <= 10000, "Invalid private source screening entries.")
            for item in self.index[category]:
                _require(type(item) is dict and set(item) == {"identifiers", "aliases", "urls", "text_fragments", "text_fingerprints"},
                         "Invalid private source screening entry.")
                for key in ("identifiers", "aliases", "urls", "text_fragments"):
                    _require(type(item[key]) is list and len(item[key]) <= 100
                             and all(_text(v, 4000) and len(_normal(v)) >= 3 for v in item[key]),
                             "Invalid private screening pattern.")
                    self.patterns[category].extend(_normal(v) for v in item[key])
                _require(type(item["text_fingerprints"]) is list and len(item["text_fingerprints"]) <= 100,
                         "Invalid private text fingerprints.")
                for fp in item["text_fingerprints"]:
                    _require(type(fp) is dict and set(fp) == {"sha256", "tokens"}
                             and type(fp["tokens"]) is int and 3 <= fp["tokens"] <= 64
                             and type(fp["sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}", fp["sha256"]),
                             "Invalid private text fingerprint.")
                    self.fingerprints[category].setdefault(fp["tokens"], set()).add(fp["sha256"])
            _require(len(self.fingerprints[category]) <= 16, "Too many private fingerprint lengths.")
        _require(type(self.index["ambiguous_patterns"]) is list and len(self.index["ambiguous_patterns"]) <= 1000
                 and all(_text(v, 4000) and len(_normal(v)) >= 3 for v in self.index["ambiguous_patterns"]),
                 "Invalid ambiguous screening patterns.")
        self.patterns["ambiguous"] = [_normal(v) for v in self.index["ambiguous_patterns"]]
        self.full_fingerprints = None
        if "fingerprint_store" in self.index:
            _require(corpus_root is not None, "The private fingerprint corpus root is required.")
            from .fingerprint_store import FullFingerprintStore
            self.full_fingerprints = FullFingerprintStore(corpus_root, self.index["fingerprint_store"])
            metadata = self.full_fingerprints.summary()
            _require(metadata.get("source_manifest", {}).get("screening_content_sha256") == _digest(
                {k: v for k, v in self.index.items() if k not in ("fingerprint_store", "coverage_status")}),
                "The private fingerprint store belongs to a different screening index.")
        self.policy_sha256 = _digest(self.policy)
        self.index_sha256 = _digest(self.index)
        self.root = _safe(root if root is not None else Path(__file__).resolve().parents[1] / "runtime/source_gateway")
        self.fetcher = fetcher
        self.allow_network = allow_network is True

    def summary(self):
        return {"policy_sha256": self.policy_sha256, "screening_sha256": self.index_sha256,
                "approved_source_count": len(self.sources), "coverage_status": self.index["coverage_status"],
                "network_enabled": self.allow_network,
                "mode": self.policy["mode"],
                "pdf_profile": self.policy.get("pdf_profile", "legacy_text"),
                "additional_context_protection": "context_exclusions" in self.policy,
                "fingerprint_coverage": ({**self.full_fingerprints.summary(),
                    "mode": "full_corpus_exact_windows", "full_field_coverage": True}
                    if self.full_fingerprints is not None else {
                        "mode": "sampled_exact_windows", "full_field_coverage": False,
                        "limitation": "Bounded legacy fingerprints; full-field coverage is not established."}),
                "limitation": "A reviewed screening index is a declaration, not proof of complete answer-leakage coverage."}

    def safe_sources(self, condition):
        """Metadata for a planning prompt must cross the same source boundary."""
        _require(condition in ("without_history", "with_history"), "Unknown history condition.")
        return [deepcopy(source) for canonical, source in self.sources.items()
                if self._screen([canonical, source["source_id"]], condition) is None
                and (condition == "with_history" or
                     (source["kind"] != "assigned_history" and source["content_sha256"] not in self.restricted_hashes))]

    def _matches(self, texts, category):
        normalized = [_normal(text) for text in texts]
        if category in ("held_out", "assigned_history") and self.full_fingerprints is not None:
            for text in normalized:
                for chunk in _fingerprint_chunks(text):
                    if self.full_fingerprints.matches([chunk], category):
                        return True
        for text in normalized:
            padded = " " + text + " "
            if any(" " + needle + " " in padded for needle in self.patterns[category]):
                return True
            for length, hashes in self.fingerprints.get(category, {}).items():
                words = text.split()
                if any(sha256(" ".join(words[i:i + length]).encode()).hexdigest() in hashes
                       for i in range(len(words) - length + 1)):
                    return True
        return False

    def _screen(self, texts, condition):
        try:
            if self._matches(texts, "context"):
                return "blocked", "current_context_restricted"
            if self._matches(texts, "held_out"):
                return "blocked", "held_out_material"
            if condition == "without_history" and self._matches(texts, "assigned_history"):
                return "blocked", "assigned_history_restricted"
            if self._matches(texts, "ambiguous"):
                return "withheld", "ambiguous_material"
        except (OSError, ValueError):
            # A changed/unreadable private store cannot disable screening.
            return "withheld", "private_fingerprint_store_unverifiable"
        if self.index["coverage_status"] != "reviewed":
            return "withheld", "screening_coverage_incomplete"
        return None

    def _result(self, decision, reason, condition, input_sha256, *, source=None, body_sha256=None, content=None, cache_hit=False, pdf_extraction=None):
        receipt = {"receipt_id": uuid.uuid4().hex, "created_at": datetime.now(timezone.utc).isoformat(),
                   "decision": decision, "reason": reason, "condition": condition,
                   "policy_sha256": self.policy_sha256, "screening_sha256": self.index_sha256,
                   "input_sha256": input_sha256, "content_sha256": body_sha256,
                   "source_ref_sha256": _digest(source["source_id"]) if source else None,
                   "cache_hit": cache_hit, "raw_blocked_material_released": False}
        if pdf_extraction is not None:
            receipt["pdf_extraction"] = deepcopy(pdf_extraction)
        receipt["receipt_sha256"] = _digest(receipt)
        _write(self.root / "receipts" / (receipt["receipt_id"] + ".json"), receipt)
        result = {"decision": decision, "receipt": receipt}
        if decision == "allowed":
            result["content"] = content
        return result

    def _network_fetch(self, url, max_bytes, timeout):
        _require(self.allow_network, "Network retrieval has not been enabled.")
        from .providers import _verified_ssl_context
        context = _verified_ssl_context()
        _require(context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True,
                 "Verified TLS certificate and hostname checks are required.")
        host = urlsplit(url).hostname
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        _require(addresses and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses),
                 "Non-public source resolution is forbidden.")
        opener = build_opener(_NoRedirect(), HTTPSHandler(context=context))
        try:
            response = opener.open(Request(url, headers={"User-Agent": "AviationResearchSourceGateway/1.0", "Accept": "text/plain, text/html, application/pdf"}), timeout=timeout)
        except HTTPError as error:
            if error.code in (301, 302, 303, 307, 308):
                location = error.headers.get("Location", "")
                error.close()
                return {"redirect": location}
            error.close()
            raise SourceGatewayError("The approved source could not be retrieved.") from None
        with response:
            return {"url": response.url, "content_type": response.headers.get_content_type(),
                    "body": response.read(max_bytes + 1)}

    def _approved_source(self, canonical):
        source = self.sources.get(canonical)
        if source is not None:
            return source
        host = urlsplit(canonical).hostname
        if self.policy["mode"] == "development" and any(host == h or host.endswith("." + h) for h in self.policy["discovery_hosts"]):
            return {"source_id": "discovered-" + _digest(canonical)[:20], "url": canonical,
                    "kind": "background", "content_sha256": None}
        return None

    def retrieve(self, url, condition, *, query="", title="", snippet=""):
        """Screen before fetch, before cache release, and before predictor release."""
        _require(condition in ("without_history", "with_history"), "Unknown history condition.")
        _require(all(_text(value, 10000) for value in (query, title, snippet)), "Source query metadata exceeds capacity.")
        input_sha256 = _digest({"url": url, "query": query, "title": title, "snippet": snippet})
        try:
            canonical = _url(url)
        except (ValueError, UnicodeError):
            return self._result("blocked", "invalid_source_url", condition, input_sha256)
        decision = self._screen([url, query, title, snippet], condition)
        if decision:
            return self._result(*decision, condition, input_sha256)
        source = self._approved_source(canonical)
        if source is None:
            return self._result("withheld", "source_not_in_frozen_policy", condition, input_sha256)
        decision = self._screen([source["source_id"]], condition)
        if decision:
            return self._result(*decision, condition, input_sha256, source=source)
        if condition != "with_history" and (source["kind"] == "assigned_history" or source["content_sha256"] in self.restricted_hashes):
            return self._result("blocked", "assigned_history_restricted", condition, input_sha256, source=source)
        cache_path = self.root / "cache" / ((source["content_sha256"] or "unadmitted") + ".json")
        cache_hit = False
        try:
            if source["content_sha256"] is not None and cache_path.exists():
                _safe(cache_path)
                _require(cache_path.stat().st_size <= 4 * self.policy["max_bytes"] + 10000, "Cached source exceeds capacity.")
                cached = json.loads(cache_path.read_text())
                body = (base64.b64decode(cached["body"], validate=True) if cached.get("body_encoding") == "base64"
                        else cached["body"].encode("utf-8"))
                media = cached["content_type"]
                _require(cached["content_sha256"] == sha256(body).hexdigest(), "Cached source hash mismatch.")
                cache_hit = True
            else:
                current = canonical
                packet = None
                for _ in range(6):
                    if self._approved_source(current) is None or self._screen([current], condition):
                        return self._result("blocked", "redirect_not_permitted", condition, input_sha256, source=source)
                    target = self._approved_source(current)
                    decision = self._screen([target["source_id"]], condition)
                    if decision:
                        return self._result(*decision, condition, input_sha256, source=source)
                    if condition != "with_history" and (target["kind"] == "assigned_history" or target["content_sha256"] in self.restricted_hashes):
                        return self._result("blocked", "assigned_history_restricted", condition, input_sha256, source=source)
                    packet = (self.fetcher or self._network_fetch)(current, self.policy["max_bytes"], self.policy["timeout_seconds"])
                    _require(type(packet) is dict, "Invalid source transport result.")
                    if "redirect" not in packet:
                        _require(_url(packet.get("url", current)) == current, "Unscreened source redirect.")
                        break
                    current = _url(urljoin(current, packet["redirect"]))
                else:
                    raise SourceGatewayError("Source redirect limit exceeded.")
                body = packet["body"]
                if type(body) is str:
                    body = body.encode("utf-8")
                _require(type(body) is bytes, "Invalid source body.")
                media = packet["content_type"].split(";", 1)[0].strip().lower()
            if len(body) > self.policy["max_bytes"]:
                return self._result("withheld", "source_size_limit", condition, input_sha256, source=source)
            body_sha = sha256(body).hexdigest()
            if source["content_sha256"] is not None and body_sha != source["content_sha256"]:
                return self._result("withheld", "source_version_changed", condition, input_sha256, source=source, body_sha256=body_sha, cache_hit=cache_hit)
            if media not in ("text/plain", "text/html", "application/pdf"):
                return self._result("withheld", "unsupported_source_format", condition, input_sha256, source=source, body_sha256=body_sha, cache_hit=cache_hit)
            text = body.decode("latin1") if media == "application/pdf" else body.decode("utf-8", errors="strict")
            parser = _VisibleText()
            pdf_strings = []
            pdf_extraction = None
            if media == "text/html":
                parser.feed(text)
                visible = "\n".join(parser.parts)
            elif media == "application/pdf":
                if self.policy.get("pdf_profile", "legacy_text") == "isolated_native_v1":
                    try:
                        from .source_pdf import PDFExtractionError, extract_pdf
                    except ImportError:
                        return self._result("withheld", "pdf_isolated_reader_unavailable", condition,
                                            input_sha256, source=source, body_sha256=body_sha, cache_hit=cache_hit)
                    try:
                        options = {"timeout_seconds": self.policy["timeout_seconds"],
                                   "max_bytes": self.policy["max_bytes"]}
                        if "pages" in source:
                            options["pages"] = source["pages"]
                        extracted = extract_pdf(body, **options)
                    except PDFExtractionError as error:
                        return self._result("withheld", error.reason, condition, input_sha256, source=source,
                                            body_sha256=body_sha, cache_hit=cache_hit)
                    _require(type(extracted) is dict, "Invalid isolated PDF extraction result.")
                    coverage = extracted.get("coverage")
                    extraction_receipt = extracted.get("receipt")
                    _require(type(coverage) is dict and type(extracted.get("visible_text")) is str
                             and type(extracted.get("screening_text")) is str
                             and type(extraction_receipt) is dict,
                             "Invalid isolated PDF extraction result.")
                    identity_keys = ("document_sha256", "worker_source_sha256", "worker_sha256", "worker_identity")
                    _require(all(type(extraction_receipt.get(key)) is str
                                 and re.fullmatch(r"[a-f0-9]{64}", extraction_receipt[key])
                                 for key in identity_keys)
                             and extraction_receipt["document_sha256"] == body_sha,
                             "PDF extraction provenance does not match its source.")
                    _require(len(extracted["visible_text"].encode()) <= 2_000_000
                             and len(extracted["screening_text"].encode()) <= 4_000_000,
                             "Isolated PDF extraction exceeds text capacity.")
                    safe_counts = {k: coverage[k] for k in (
                        "pages_expected", "pages_processed", "low_confidence_regions",
                        "resolved_low_confidence_regions", "unresolved_low_confidence_regions", "empty_ocr_page_count")
                        if type(coverage.get(k)) is int and 0 <= coverage[k] <= 1_000_000}
                    pdf_extraction = {"profile": "isolated_native_v1", **safe_counts,
                                      **{key: extraction_receipt[key] for key in identity_keys},
                                      "extraction_complete": coverage.get("extraction_complete") is True,
                                      "release_eligible": coverage.get("release_eligible") is True,
                                      "metadata_scanned": coverage.get("metadata_scanned") is True,
                                      "semantic_completeness_proven": False,
                                      "screening_text_sha256": sha256(extracted["screening_text"].encode()).hexdigest()}
                    elapsed = extraction_receipt.get("wall_seconds")
                    if type(elapsed) in (int, float) and math.isfinite(elapsed) and 0 <= elapsed <= 600:
                        pdf_extraction["wall_seconds"] = elapsed
                    peak_rss = extraction_receipt.get("peak_worker_rss_bytes")
                    if type(peak_rss) is int and 0 <= peak_rss <= 2 ** 50:
                        pdf_extraction["peak_worker_rss_bytes"] = peak_rss
                    pages = coverage.get("pages_expected")
                    document_pages = coverage.get("document_pages")
                    page_numbers = coverage.get("page_numbers")
                    expected_scope = "selected_pages" if "pages" in source else "whole_document"
                    valid_selection = (type(document_pages) is int and 1 <= document_pages <= 150
                                       and type(page_numbers) is list
                                       and all(type(p) is int and 1 <= p <= document_pages for p in page_numbers)
                                       and page_numbers == (source["pages"] if "pages" in source
                                                            else list(range(1, document_pages + 1)))
                                       and len(page_numbers) == pages
                                       and coverage.get("scope") == expected_scope
                                       and extraction_receipt.get("scope") == expected_scope
                                       and type(extraction_receipt.get("page_numbers")) is list
                                       and all(type(p) is int for p in extraction_receipt["page_numbers"])
                                       and extraction_receipt.get("page_numbers") == page_numbers
                                       and type(extraction_receipt.get("document_pages")) is int
                                       and extraction_receipt["document_pages"] == document_pages
                                       and extraction_receipt.get("whole_document_preflight") is True)
                    if valid_selection:
                        pdf_extraction.update(document_pages=document_pages, page_numbers=list(page_numbers),
                                              scope=expected_scope, unselected_pages_omitted=document_pages-len(page_numbers))
                    if (coverage.get("extraction_complete") is not True
                            or coverage.get("release_eligible") is not True
                            or coverage.get("metadata_scanned") is not True
                            or type(pages) is not int or not 1 <= pages <= 150
                            or type(coverage.get("pages_processed")) is not int
                            or coverage["pages_processed"] != pages
                            or type(coverage.get("unresolved_low_confidence_regions")) is not int
                            or coverage["unresolved_low_confidence_regions"] != 0
                            or type(coverage.get("empty_ocr_page_count")) is not int
                            or coverage["empty_ocr_page_count"] != 0 or not valid_selection):
                        pdf_extraction["release_eligible"] = False
                        return self._result("withheld", "pdf_extraction_incomplete_or_uncertain", condition,
                                            input_sha256, source=source, body_sha256=body_sha,
                                            cache_hit=cache_hit, pdf_extraction=pdf_extraction)
                    visible, pdf_strings = extracted["visible_text"], [extracted["screening_text"]]
                else:
                    try:
                        visible, pdf_strings = _pdf_text(body, self.policy["max_bytes"], self.policy["timeout_seconds"])
                    except _PDFRejected as error:
                        return self._result("withheld", error.reason, condition, input_sha256, source=source,
                                            body_sha256=body_sha, cache_hit=cache_hit)
            else:
                visible = text
            # Adjacent inline tags can split an identifier in raw markup and
            # in newline-joined display text. Screen the concatenated text too.
            joined = "".join(parser.parts) if media == "text/html" else visible
            # The isolated reader supplies decoded text and metadata. Its raw
            # compressed PDF bytes are never released and, for page-scoped
            # sources, also contain deliberately unselected page content.
            if media == "application/pdf" and self.policy.get("pdf_profile") == "isolated_native_v1":
                screening_texts = [url, query, title, snippet, visible, *pdf_strings]
            else:
                screening_texts = [url, query, title, snippet, text, visible, joined, *pdf_strings]
            decision = self._screen(screening_texts, condition)
            if decision:
                return self._result(*decision, condition, input_sha256, source=source, body_sha256=body_sha, cache_hit=cache_hit,
                                    pdf_extraction=pdf_extraction)
            _require(visible.strip(), "The approved source has no visible text.")
            if condition == "without_history" and body_sha in self.restricted_hashes:
                return self._result("blocked", "assigned_history_restricted", condition, input_sha256, source=source, body_sha256=body_sha)
            if source["content_sha256"] is None:
                source = {**source, "content_sha256": body_sha}
                _write(self.root / "admissions" / (uuid.uuid4().hex + ".json"),
                       {"source": source, "policy_sha256": self.policy_sha256,
                        "screening_sha256": self.index_sha256, "formal_evaluation_eligible": False})
                cache_path = self.root / "cache" / (body_sha + ".json")
            if not cache_hit:
                try:
                    _write(cache_path, {"content_sha256": body_sha, "content_type": media,
                                        "body_encoding": "base64" if media == "application/pdf" else "utf8",
                                        "body": base64.b64encode(body).decode("ascii") if media == "application/pdf" else text})
                except FileExistsError:
                    pass
            return self._result("allowed", "frozen_source_passed_screening", condition, input_sha256,
                                source=source, body_sha256=body_sha, cache_hit=cache_hit,
                                pdf_extraction=pdf_extraction,
                                content={"source_id": source["source_id"], "url": canonical, "text": visible,
                                         "content_sha256": body_sha,
                                         "formal_evaluation_eligible": self.policy["mode"] == "frozen"})
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            return self._result("withheld", "source_unavailable_or_unverifiable", condition, input_sha256, source=source, cache_hit=cache_hit)
