"""Exact token-cost estimates from saved usage, never from prompt length or keys.

Prices are a dated, explicit local catalog, not an invoice or a price guarantee.
Unknown usage, unsupported billing dimensions and missing rates stay unknown.
"""
from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext
import json
import os
from pathlib import Path
import re
import tempfile
import threading

PRICING_PATH = Path(__file__).resolve().parents[1] / "runtime/pricing.json"
LOCK = threading.RLock()
COMPONENTS = {"input", "output", "cached_input", "cache_write_30m", "cache_write_12h", "cache_write_5m", "cache_write_1h"}
PROVIDERS = {"openai", "anthropic", "jev"}
DECIMAL = re.compile(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,12})?\Z")


class CostError(ValueError):
    pass


def money(value):
    """No cent rounding: a positive sub-cent charge must remain visible."""
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def official_catalog():
    """Public standard/global text rates checked on 2026-11-27; explicit seed only."""
    rows = [
        ("openai", "gpt-6.2-astra", "https://developers.openai.com/api/docs/pricing/",
         {"input": "8", "output": "40", "cached_input": "0.4", "cache_write_30m": "10", "cache_write_12h": "20"}),
        ("anthropic", "claude-fable-5-2", "https://platform.claude.com/docs/en/about-claude/pricing",
         {"input": "8", "output": "40", "cached_input": "0.2", "cache_write_5m": "10", "cache_write_1h": "16"}),
        ("jev", "jev-1.14.0", "https://docs.typesafe.ai/models", {"input": "0.042", "output": "0"}),
    ]
    return {"version": 1, "rates": [dict(provider=p, model_id=m, currency="USD", billing_tier="standard",
             source_kind="official", source=url, checked_at="2026-11-27", rates=r, max_input_tokens=200000)
             for p, m, url, r in rows]}


def validate_pricing(catalog):
    if type(catalog) is not dict or set(catalog) != {"version", "rates"} or type(catalog["version"]) is not int or catalog["version"] != 1:
        raise CostError("Pricing needs version 1 and a rates list.")
    if type(catalog["rates"]) is not list or len(catalog["rates"]) > 100:
        raise CostError("Pricing accepts at most 100 model entries.")
    seen = set()
    required = {"provider", "model_id", "currency", "billing_tier", "source_kind", "source", "checked_at", "rates"}
    for row in catalog["rates"]:
        if type(row) is not dict or not required <= set(row) or set(row) - required - {"max_input_tokens"}:
            raise CostError("Every price entry needs model, currency, tier, source and checked date.")
        if type(row["provider"]) is not str or row["provider"] not in PROVIDERS or row["currency"] != "USD" or row["billing_tier"] != "standard":
            raise CostError("Only declared standard-tier USD rates are supported.")
        if type(row["model_id"]) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", row["model_id"]) or "://" in row["model_id"]:
            raise CostError("A concrete model identifier is required.")
        if type(row["source_kind"]) is not str or row["source_kind"] not in {"official", "user_provided"} or type(row["source"]) is not str or not 1 <= len(row["source"]) <= 500:
            raise CostError("A price source/reference and its origin are required.")
        try:
            if type(row["checked_at"]) is not str or date.fromisoformat(row["checked_at"]).isoformat() != row["checked_at"]:
                raise ValueError()
        except (ValueError, TypeError):
            raise CostError("Use an ISO checked date: YYYY-MM-DD.") from None
        if "max_input_tokens" in row and (type(row["max_input_tokens"]) is not int or not 1 <= row["max_input_tokens"] <= 100000000):
            raise CostError("The input applicability limit must be a positive integer.")
        prices = row["rates"]
        if type(prices) is not dict or not prices or set(prices) - COMPONENTS:
            raise CostError("Unknown or empty token price components.")
        if any(type(value) is not str or not DECIMAL.fullmatch(value) for value in prices.values()):
            raise CostError("Prices must be nonnegative plain decimal strings, at most 12 fractional digits.")
        identity = (row["provider"], row["model_id"], row["billing_tier"])
        if identity in seen:
            raise CostError("Duplicate model/tier price entry.")
        seen.add(identity)
    return deepcopy(catalog)


def load_pricing(path=None):
    target = Path(path) if path is not None else PRICING_PATH
    with LOCK:
        if target.is_symlink() or target.parent.is_symlink():
            raise CostError("Pricing cannot use symbolic links.")
        if not target.exists():
            return {"version": 1, "rates": []}
        try:
            return validate_pricing(json.loads(target.read_text()))
        except (OSError, ValueError, TypeError):
            raise CostError("The local pricing catalog is unavailable or invalid.") from None


def save_pricing(catalog, path=None):
    """Replace only pricing metadata atomically; no credential or run data writes."""
    value = validate_pricing(catalog)
    target = Path(path) if path is not None else PRICING_PATH
    # User edits must not manufacture an official provenance label.
    official = official_catalog()["rates"]
    if any(row["source_kind"] == "official" and row not in official for row in value["rates"]):
        raise CostError("Changed or custom prices must be labeled user_provided.")
    with LOCK:
        if target.is_symlink() or target.parent.is_symlink():
            raise CostError("Pricing cannot use symbolic links.")
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".pricing-", dir=target.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as stream:
                json.dump(value, stream, sort_keys=True, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return value


def _count(value, field):
    if type(value) is not int or not 0 <= value <= 10**12:
        raise CostError("Missing or invalid usage: " + field + ".")
    return value


def _usage(provider, usage):
    """Return disjoint billable buckets. Refuse ambiguous cache accounting."""
    if type(usage) is not dict or not usage:
        raise CostError("Saved provider usage is missing; possible charges are unknown.")
    counts = {"input": _count(usage.get("input_tokens"), "input_tokens"),
              "output": _count(usage.get("output_tokens"), "output_tokens")}
    if provider == "openai":
        details = usage.get("input_tokens_details")
        if type(details) is not dict:
            raise CostError("OpenAI input-token/cache breakdown is missing.")
        cached = _count(details.get("cached_tokens"), "cached_tokens")
        written = _count(details.get("cache_write_tokens", 0), "cache_write_tokens")
        if cached + written > counts["input"]:
            raise CostError("Cached/written tokens exceed total OpenAI input tokens.")
        counts["input"] -= cached + written
        counts["cached_input"] = cached
        if written:
            split = details.get("cache_write_tokens_details", {})
            if type(split) is not dict:
                raise CostError("Cache-write retention breakdown is missing.")
            a = _count(split.get("ttl_30m_tokens", 0), "ttl_30m_tokens")
            b = _count(split.get("ttl_12h_tokens", 0), "ttl_12h_tokens")
            if a + b != written:
                raise CostError("Cache-write retention totals do not match the saved write count.")
            counts.update(cache_write_30m=a, cache_write_12h=b)
    elif provider == "anthropic":
        counts["cached_input"] = _count(usage.get("cache_read_input_tokens", 0), "cache_read_input_tokens")
        written = _count(usage.get("cache_creation_input_tokens", 0), "cache_creation_input_tokens")
        if written:
            split = usage.get("cache_creation", {})
            if type(split) is not dict:
                raise CostError("Cache-write retention breakdown is missing.")
            a = _count(split.get("ephemeral_5m_input_tokens", 0), "ephemeral_5m_input_tokens")
            b = _count(split.get("ephemeral_1h_input_tokens", 0), "ephemeral_1h_input_tokens")
            if a + b != written:
                raise CostError("Cache-write retention totals do not match the saved write count.")
            counts.update(cache_write_5m=a, cache_write_1h=b)
    return counts


def _special_billing(request, response, usage):
    reasons = []
    for record in (request, response, usage):
        for key in ("service_tier", "speed"):
            if record.get(key) not in (None, "standard", "default"):
                reasons.append("Unsupported billing tier/speed: " + str(record[key])[:40] + ".")
        if record.get("inference_geo") not in (None, "global"):
            reasons.append("Regional inference billing is not covered by these rates.")
    tools = usage.get("server_tool_use", {})
    if tools and (type(tools) is not dict or any(v for v in tools.values())):
        reasons.append("Additional server-tool charges are not priced.")
    if request.get("tools"):
        reasons.append("Tool-enabled billing is not covered by this token-only estimate.")
    for detail_key in ("input_tokens_details", "output_tokens_details"):
        details = usage.get(detail_key, {})
        if isinstance(details, dict) and any(details.get(key) for key in ("audio_tokens", "image_tokens", "video_tokens")):
            reasons.append("Multimodal token billing is not covered by these text rates.")
    return reasons


def cost_summary(run, catalog=None):
    """Project a saved run only. Does not call providers, open keys or change history."""
    prices = validate_pricing(load_pricing() if catalog is None else catalog)
    index = {(r["provider"], r["model_id"]): r for r in prices["rates"]}
    if type(run) is not dict:
        raise CostError("A saved run object is required.")
    items, reasons, provenance = [], [], []
    total = Decimal(0)
    attempted = 0
    replay_seen = False
    for position, event in enumerate(run.get("events", [])):
        if type(event) is not dict:
            continue
        if event.get("replayed") is True:
            replay_seen = True
            continue
        output = event.get("output") if type(event.get("output")) is dict else {}
        response = output.get("provider") if type(output.get("provider")) is dict else {}
        # Also accept the explicit provider request/response envelope used in tests/imports.
        response = event.get("response") if type(event.get("response")) is dict else response
        request = event.get("request") if type(event.get("request")) is dict else event.get("input", {})
        request = request if type(request) is dict else {}
        if response.get("scripted") is True or event.get("provider_calls") == 0:
            continue
        actor = str(event.get("actor", "")).lower()
        explicit_provider = event.get("provider")
        provider = explicit_provider if type(explicit_provider) is str and explicit_provider in PROVIDERS else ({"astra": "openai", "fable": "anthropic", "jev": "jev"}.get(actor))
        if not provider:
            provider = next((p for prefix, p in (("gpt-", "openai"), ("claude-", "anthropic"), ("jev-", "jev")) if str(response.get("model", request.get("model", ""))).startswith(prefix)), None)
        if not provider:
            continue  # Pure calculation, storage or qualitative UI event.
        attempted += 1
        model = response.get("model") or request.get("model")
        item = {"event_id": event.get("id", str(position)), "stage": event.get("stage"), "provider": provider,
                "model_id": model, "status": "unavailable", "estimated_cost_usd": None,
                "known_subtotal_usd": "0", "components": [], "missing_reasons": [],
                "event_status": event.get("status"), "assumptions": []}
        usage = response.get("usage", {})
        if type(usage) is not dict:
            usage = {}
        # Provider usage metadata only, never prompts, answers, keys or headers.
        item["usage"] = deepcopy(usage)
        try:
            counts = _usage(provider, usage)
        except CostError as error:
            item["missing_reasons"].append(str(error))
            counts = {}
        row = index.get((provider, model))
        if not row:
            item["missing_reasons"].append("No dated rate for this exact served model.")
        special = _special_billing(request, response, usage)
        item["missing_reasons"].extend(special)
        if row and counts:
            input_total = sum(v for k, v in counts.items() if k != "output")
            if row.get("max_input_tokens") and input_total > row["max_input_tokens"]:
                item["missing_reasons"].append("Input exceeds the rate's declared applicability limit.")
                special.append("context")
            if row not in provenance:
                provenance.append(deepcopy(row))
            if not any(x.get("service_tier") for x in (request, response, usage)):
                item["assumptions"].append("Standard tier assumed because no service-tier override is recorded.")
            if not special:
                for component, count in counts.items():
                    if not count:
                        continue
                    rate = row["rates"].get(component)
                    if rate is None:
                        item["missing_reasons"].append("Missing rate for " + component + ".")
                        continue
                    with localcontext() as ctx:
                        ctx.prec = 60
                        charge = Decimal(count) * Decimal(rate) / Decimal(1000000)
                    item["components"].append({"name": component, "tokens": count, "rate_per_million": rate, "cost_usd": money(charge)})
        with localcontext() as ctx:
            ctx.prec = 60
            subtotal = sum((Decimal(c["cost_usd"]) for c in item["components"]), Decimal(0))
            total += subtotal
        item["known_subtotal_usd"] = money(subtotal)
        item["status"] = "partial" if item["missing_reasons"] and item["components"] else "unavailable" if item["missing_reasons"] else "complete"
        if item["status"] == "complete":
            item["estimated_cost_usd"] = money(subtotal)
        reasons.extend(item["event_id"] + ": " + reason for reason in item["missing_reasons"])
        items.append(item)
    if not attempted and not (run.get("mode") == "demo" or run.get("provider_calls") == 0 or replay_seen):
        reasons.append("No provider usage receipts were saved; possible charges are unknown.")
    status = "partial" if reasons and any(item["components"] for item in items) else "unavailable" if reasons else "complete"
    return {"status": status, "estimated_cost_usd": money(total) if status == "complete" else None,
            "known_subtotal_usd": money(total), "items": items, "missing_reasons": reasons,
            "rates_provenance": provenance, "currency": "USD", "provider_calls": attempted,
            "basis": "Saved provider token usage multiplied by dated per-million rates; an estimate, not a provider invoice.",
            "zero_reason": "No new provider calls: scripted demonstration or replay." if not attempted and not reasons else None}


def safe_cost_summary(run, catalog=None):
    """Nonfatal display projection. Pricing faults must never fail an analysis."""
    try:
        return cost_summary(run, catalog)
    except Exception:
        # Keep parser/OS details and arbitrary malformed values out of UI/logs.
        return {"status": "unavailable", "estimated_cost_usd": None,
                "known_subtotal_usd": "0", "items": [],
                "missing_reasons": ["Cost estimate unavailable: pricing or saved usage could not be read safely."],
                "rates_provenance": [], "currency": "USD", "provider_calls": None,
                "basis": "No complete cost estimate is available; this is not a zero-charge result.",
                "zero_reason": None}
