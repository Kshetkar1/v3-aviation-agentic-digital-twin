"""Bounded provider adapters. Credentials stay in memory; no automatic retries."""

import importlib
import hashlib
import json
import math
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlsplit


ROOT = Path(__file__).resolve().parents[1]
KEYCHAIN_SERVICE = "org.aviation-agentic-digital-twin.control-plane.v1"
V3_KEYCHAIN_SERVICE = "org.aviation-agentic-digital-twin.v3.connections.v1"
PROVIDERS = ("openai", "anthropic", "jev")
MAX_PROVIDER_REQUEST_BYTES = 400_000
ENV_KEYS = {
    "openai": ("V3_OPENAI_API_KEY", "OPENAI_API_KEY"),
    "anthropic": ("V3_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
    "jev": ("V3_JEV_API_KEY", "JEV_API_KEY", "TYPESAFE_API_KEY"),
}


class ProviderError(RuntimeError):
    """Safe provider failure; raw upstream errors and credentials are excluded."""

    def __init__(self, message, request=None, response=None, *, request_sent=None):
        super().__init__(message)
        self.request_sent = request_sent
        self.request = request
        self.response = response


def _has_trusted_certificates(context, capath=None):
    """OpenSSL CA directories load lazily; verify their hashed entries too."""
    if context.cert_store_stats().get("x509_ca", 0) > 0:
        return True
    if capath:
        directory = Path(capath)
        if directory.is_dir():
            entries = [p for p in directory.iterdir() if re.fullmatch(r"[0-9a-fA-F]{8}\.[0-9]+", p.name)]
            if len(entries) > 4096:
                return False
            for entry in entries:
                if not entry.is_file():
                    continue
                try:
                    context.load_verify_locations(cafile=str(entry))
                except (OSError, ssl.SSLError):
                    continue
            return context.cert_store_stats().get("x509_ca", 0) > 0
    return False


def _certifi_bundle():
    """Use only the installed certifi package, never download trust material."""
    module = importlib.import_module("certifi")
    bundle = module.where()
    if not isinstance(bundle, str) or not Path(bundle).is_file():
        raise ValueError("Unavailable CA bundle")
    return bundle


def _verified_ssl_context():
    """Select trust before connecting; never retry by weakening verification."""
    explicit = any(name in os.environ for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"))
    try:
        if explicit:
            cafile, capath = os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR")
            if (("SSL_CERT_FILE" in os.environ and (not cafile or not Path(cafile).is_file()))
                    or ("SSL_CERT_DIR" in os.environ and (not capath or not Path(capath).is_dir()))):
                raise ValueError("Invalid explicit trust configuration")
            context = ssl.create_default_context(cafile=cafile, capath=capath)
            usable = _has_trusted_certificates(context, capath)
        else:
            context = ssl.create_default_context()
            usable = _has_trusted_certificates(context, ssl.get_default_verify_paths().capath)
            if not usable:
                context = ssl.create_default_context(cafile=_certifi_bundle())
                usable = _has_trusted_certificates(context)
        if not usable or context.verify_mode != ssl.CERT_REQUIRED or context.check_hostname is not True:
            raise ValueError("Verified TLS trust unavailable")
        return context
    except (OSError, ssl.SSLError, ValueError, ImportError, AttributeError):
        message = ("The configured TLS certificate trust is invalid. No provider request was sent."
                   if explicit else "Verified TLS certificates are unavailable in this Python runtime. No provider request was sent.")
        raise ProviderError(message, request_sent=False) from None


def _is_certificate_failure(error):
    return isinstance(error, ssl.SSLCertVerificationError) or (
        isinstance(error, URLError) and isinstance(error.reason, ssl.SSLCertVerificationError))


_HTTP_ERROR_BYTES = 16_384
_HTTP_ERROR_CODES = frozenset({
    "rate_limit_exceeded", "insufficient_quota", "invalid_api_key", "model_not_found",
    "context_length_exceeded", "invalid_request_error", "authentication_error",
    "permission_error", "not_found_error", "request_too_large", "server_error",
    "overloaded_error", "billing_hard_limit_reached", "usage_limit_reached",
})
_HTTP_ERROR_TYPES = frozenset({
    "rate_limit_error", "rate_limit_exceeded", "insufficient_quota", "invalid_request_error",
    "authentication_error", "permission_error", "not_found_error", "request_too_large",
    "server_error", "api_error", "overloaded_error", "tokens", "requests",
})


def _http_error_metadata(error, *, model=None, secret=None):
    """Retain bounded diagnostic enums, never upstream messages or bodies.

    A returned HTTP status is not proof of usage or billing. In particular this
    metadata does not change request_sent or release a budget reservation.
    """
    result = {"error_code": "unknown", "error_type": "unknown"}
    if type(error.code) is int and 100 <= error.code <= 599:
        result["http_status"] = error.code
    if (type(model) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", model)
            and not (secret and secret in model)):
        result["model"] = model
    try:
        retry = error.headers.get("Retry-After") if error.headers is not None else None
        if (type(retry) is str and len(retry) <= 32
                and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", retry.strip())
                and not (secret and secret in retry)):
            seconds = float(retry)
            if math.isfinite(seconds) and 0 <= seconds <= 86_400:
                result["retry_after_seconds"] = seconds
        raw = error.read(_HTTP_ERROR_BYTES + 1)
        if type(raw) is bytes and len(raw) <= _HTTP_ERROR_BYTES:
            value = json.loads(raw)
            detail = value.get("error") if type(value) is dict else None
            if type(detail) is dict:
                for field, allowed in (("code", _HTTP_ERROR_CODES), ("type", _HTTP_ERROR_TYPES)):
                    token = detail.get(field)
                    if type(token) is str and token in allowed and not (secret and secret in token):
                        result["error_" + field] = token
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass
    finally:
        try:
            error.close()
        except OSError:
            pass
    return result


def model_configuration():
    from .settings import load_model_overrides
    configuration = json.loads((ROOT / "config/models.json").read_text())
    local = load_model_overrides()
    for actor, item in configuration["models"].items():
        if actor in local:
            item["model_id"] = local[actor]
        name = item.get("environment_override")
        override = os.environ.get(name, "").strip() if name else ""
        if override:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", override) or "://" in override:
                raise ValueError("A model override must be a model identifier.")
            item["model_id"] = override
    return configuration


def credential_presence():
    """Inspect metadata only, avoiding password reads during configuration GETs."""
    from .settings import credential_sources
    return {provider: source != "missing" for provider, source in credential_sources().items()}


def _keychain_presence(provider, service=KEYCHAIN_SERVICE):
    try:
        # No -w or -g: metadata only; no secret value is requested.
        check = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", service, "-a", provider],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False)
        return check.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _keychain_interpreter():
    """Reuse the reference runtime already trusted by the existing Keychain items."""
    reference = ROOT.parent / "Aviation Agentic Digital Twin" / ".venv" / "bin" / "python"
    if reference.is_file():
        return str(reference)
    # Worktrees must use the same trusted helper as the primary checkout.
    try:
        result = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=3, check=False, text=True)
        if result.returncode == 0:
            output = result.stdout
            # Real text-mode subprocesses return str, but wrappers/mocks can
            # return bytes. Decode strictly and never treat malformed output
            # as an interpreter path or print it to diagnose the fallback.
            if isinstance(output, bytes):
                output = output.decode("utf-8")
            if isinstance(output, str) and 0 < len(output) <= 4096:
                common_dir = output.strip()
                if common_dir and not any(ord(c) < 32 for c in common_dir) and Path(common_dir).is_absolute():
                    primary = Path(common_dir).resolve().parent
                    candidate = primary.parent / "Aviation Agentic Digital Twin" / ".venv" / "bin" / "python"
                    if candidate.is_file():
                        return str(candidate)
    except (OSError, UnicodeError, ValueError, subprocess.TimeoutExpired):
        pass
    return sys.executable


def _keychain_password(provider, service=KEYCHAIN_SERVICE):
    """Use the reference keyring backend inside a bounded child process.

    Its output is a private memory pipe, never a terminal or a log. A Keychain
    authorization dialog cannot leave this request waiting indefinitely.
    """
    script = ("import sys\nfrom keyring.backends.macOS import Keyring\n"
              "value = Keyring().get_password(sys.argv[1], sys.argv[2])\n"
              "if value: sys.stdout.write(value)\n")
    try:
        result = subprocess.run([_keychain_interpreter(), "-c", script, service, provider],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=10, check=False)
        if result.returncode == 0 and result.stdout:
            return result.stdout.decode("utf-8")
        return None
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        # Keychain/backend errors can contain private OS details. Do not log them.
        return None


def _credential(provider):
    for name in ENV_KEYS[provider]:
        value = os.environ.get(name)
        if value:
            return _check_secret(value)
    if sys.platform == "darwin":
        # A configured V3 override must never silently fall back to the shared
        # credential when its read fails. The older shared connection is used
        # only when this project has no override.
        service = V3_KEYCHAIN_SERVICE if _keychain_presence(provider, V3_KEYCHAIN_SERVICE) else KEYCHAIN_SERVICE
        value = _keychain_password(provider, service)
        if value:
            return _check_secret(value)
        try:
            result = subprocess.run(
                ["/usr/bin/security", "find-generic-password", "-w", "-s", service, "-a", provider],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=False)
            if result.returncode == 0:
                return _check_secret(result.stdout.decode("utf-8").rstrip("\r\n"))
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            pass
    raise ProviderError("The " + provider + " credential is unavailable. No provider request was sent.", request_sent=False)


def _check_secret(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or "\n" in value or "\r" in value:
        raise ProviderError("The provider credential could not be used.")
    return value


def list_provider_models(provider):
    """Explicit metadata refresh only; never called by model_configuration.

    /models inventories do not verify compatibility with this application's
    request parameters. Only identifier/display metadata is returned or cached.
    """
    if provider not in ("openai", "anthropic"):
        raise ProviderError("This provider does not expose a selectable model inventory here.")
    secret = _credential(provider)
    base = "https://api.openai.com/v1/models" if provider == "openai" else "https://api.anthropic.com/v1/models"
    headers = {"Authorization": "Bearer " + secret, "Accept": "application/json"}
    if provider == "anthropic":
        headers["anthropic-version"] = "2026-10-21"
    context = _verified_ssl_context()
    options, cursor = {}, None
    for page in range(3):
        query = {} if provider == "openai" else {"limit": 100}
        if cursor:
            query["after_id"] = cursor
        url = base + ("?" + urlencode(query) if query else "")
        try:
            with urlopen(Request(url, headers=headers, method="GET"), timeout=8, context=context) as response:
                raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ProviderError("The model inventory exceeded the local response limit.")
            text = raw.decode("utf-8")
            if secret in text:
                raise ProviderError("The model inventory contained unexpected private data and was discarded.")
            packet = json.loads(text)
            if type(packet) is not dict or type(packet.get("data")) is not list:
                raise ValueError()
        except HTTPError as error:
            metadata = _http_error_metadata(error, secret=secret)
            raise ProviderError("The model inventory request returned HTTP " + str(metadata.get("http_status", "unknown")) + ".", response=metadata) from None
        except (URLError, TimeoutError, OSError):
            raise ProviderError("The model inventory request failed or timed out.") from None
        except (UnicodeError, ValueError):
            raise ProviderError("The model inventory response was not valid metadata.") from None
        for item in packet["data"]:
            if type(item) is not dict:
                continue
            identifier = item.get("id")
            if (type(identifier) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", identifier)
                    or "://" in identifier or secret in identifier):
                continue
            name = identifier.lower()
            if provider == "openai":
                # This is a text-generation family filter, not a capability
                # assertion. Endpoint/options compatibility remains untested.
                if (not (name.startswith("gpt-") or re.match(r"o[1-9](?:-|$)", name))
                        or any(token in name for token in ("embedding", "audio", "tts", "realtime", "transcri", "image", "search", "moderation"))):
                    continue
            elif not name.startswith("claude-") or item.get("lifecycle") == "retired":
                continue
            label = item.get("display_name", identifier)
            if type(label) is not str or len(label) > 200 or any(ord(c) < 32 for c in label) or secret in label:
                label = identifier
            options[identifier] = {"id": identifier, "label": label, "availability": "provider_listed"}
        if provider == "openai" or packet.get("has_more") is not True:
            break
        next_cursor = packet.get("last_id")
        if (type(next_cursor) is not str or not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", next_cursor)
                or next_cursor == cursor or secret in next_cursor):
            raise ProviderError("The model inventory pagination metadata was invalid.")
        cursor = next_cursor
    else:
        raise ProviderError("The model inventory exceeded the local page limit; refresh did not replace the saved list.")
    return [options[identifier] for identifier in sorted(options)]


def _mask(value, secret):
    if isinstance(value, str):
        return value.replace(secret, "[redacted]")
    if isinstance(value, list):
        return [_mask(v, secret) for v in value]
    if isinstance(value, dict):
        return {_mask(k, secret): _mask(v, secret) for k, v in value.items()}
    return value


def _json_object(text):
    stripped = text.strip()
    if stripped.startswith("```json\n") and stripped.endswith("\n```"):
        stripped = stripped[8:-4]
    elif stripped.startswith("```\n") and stripped.endswith("\n```"):
        stripped = stripped[4:-4]
    try:
        value = json.loads(stripped, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, TypeError):
        raise ProviderError("The provider response was not complete valid JSON. The run stopped without retry.") from None
    if type(value) is not dict:
        raise ProviderError("The provider response must be a JSON object.")
    return value


def completion_request_body(configuration, actor, task):
    """Build the actual generative envelope without credentials or network I/O."""
    item = configuration["models"].get(actor)
    if not item or item["provider"] not in {"openai", "anthropic"}:
        raise ProviderError("This stage requires a configured generative model.", request_sent=False)
    prompt = json.dumps(task, ensure_ascii=False, allow_nan=False)
    if item["provider"] == "openai":
        return {"model": item["model_id"], "input": prompt, "store": False, "max_output_tokens": 6000,
                "reasoning": {"effort": "low"}}
    return {"model": item["model_id"], "max_tokens": 6000,
            "messages": [{"role": "user", "content": prompt}], "output_config": {"effort": "low"}}


def _encoded_request_body(body):
    return json.dumps(body, allow_nan=False).encode("utf-8")


def provider_request_bytes(body):
    """Exact byte count using the same serializer as _post."""
    return len(_encoded_request_body(body))


class LiveProviders:
    """Each method sends a single request with a finite timeout and output bound."""

    def __init__(self, *, require_budget=False):
        self.budget = None
        if require_budget:
            from .execution_budget import ExecutionBudget
            self.budget = ExecutionBudget(ROOT / "runtime/execution_budget.json")
        self.configuration = model_configuration()
        try:
            timeout = float(os.environ.get("V3_PROVIDER_TIMEOUT", "120"))
        except ValueError:
            raise ProviderError("V3_PROVIDER_TIMEOUT must be a finite number.") from None
        if not math.isfinite(timeout) or not 1 <= timeout <= 300:
            raise ProviderError("V3_PROVIDER_TIMEOUT must be between 1 and 300 seconds.")
        self.timeout = timeout

    def preflight(self):
        present = credential_presence()
        missing = [p for p in PROVIDERS if not present[p]]
        if missing:
            raise ProviderError("Missing provider connection: " + ", ".join(missing) + ". No live calls were made.")

    def _post(self, url, headers, body, secret):
        encoded = _encoded_request_body(body)
        if len(encoded) > MAX_PROVIDER_REQUEST_BYTES:
            raise ProviderError("The complete request exceeds the local capacity. Inputs were not truncated.")
        context = _verified_ssl_context()
        reservation = None
        if getattr(self, "budget", None) is not None:
            reservation = self.budget.reserve(body)
        started = time.monotonic()
        try:
            request = Request(url, data=encoded, headers=headers, method="POST")
            with urlopen(request, timeout=self.timeout, context=context) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ProviderError("The provider response exceeded the local capacity.")
            value = json.loads(raw)
        except HTTPError as error:
            metadata = _http_error_metadata(error, model=body.get("model"), secret=secret)
            raise ProviderError("The provider returned HTTP " + str(metadata.get("http_status", "unknown")) + ". The run stopped without retry.", response=metadata) from None
        except (URLError, TimeoutError, OSError) as error:
            if _is_certificate_failure(error):
                raise ProviderError("TLS certificate verification failed before the provider HTTP request was sent. The run stopped without retry.", request_sent=False) from None
            raise ProviderError("The provider connection failed or timed out. The run stopped without retry.") from None
        except (UnicodeError, ValueError):
            raise ProviderError("The provider returned an unreadable JSON response.") from None
        if type(value) is not dict:
            raise ProviderError("The provider returned an invalid response object.")
        value = _mask(value, secret)
        # This is local accounting metadata, never provider-controlled output.
        value.pop("_v3_budget_receipt", None)
        if type(reservation) is dict and reservation.get("reservation_id"):
            metadata = {name: value[name] for name in
                        ("model", "usage", "service_tier", "inference_geo", "speed") if name in value}
            metadata["scripted"] = False
            provider = {"api.openai.com": "openai", "api.anthropic.com": "anthropic",
                        "api.typesafe.ai": "jev"}.get(urlsplit(url).hostname)
            source = {"kind": "live_provider_response", "provider": provider}
            response_id = value.get("id")
            if isinstance(response_id, str) and 0 < len(response_id) <= 200 and all(ord(c) >= 32 for c in response_id):
                source["response_id"] = response_id
            else:
                try:
                    source["response_sha256"] = hashlib.sha256(json.dumps(
                        value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
                except (TypeError, ValueError, UnicodeError):
                    # No trustworthy response identity means the hold remains.
                    pass
            try:
                reconciliation = self.budget.settle(reservation, body, metadata, source=source)
            except Exception:
                # A local accounting failure must neither discard the returned
                # provider response nor trigger a duplicate paid request.
                reconciliation = {"status": "unconfirmed", "reason": "Usage reconciliation could not be confirmed. Inspect saved accounting before another paid call."}
            value["_v3_budget_receipt"] = {"reservation": reservation,
                                            "reconciliation": reconciliation}
        return value, round((time.monotonic() - started) * 1000)

    def request_body(self, actor, task):
        return completion_request_body(self.configuration, actor, task)

    def complete(self, actor, stage, task):
        item = self.configuration["models"].get(actor)
        if not item or item["provider"] not in {"openai", "anthropic"}:
            raise ProviderError("This stage requires a configured generative model.")
        provider, model = item["provider"], item["model_id"]
        body = self.request_body(actor, task)
        key = _credential(provider)
        prompt = json.dumps(task, ensure_ascii=False, allow_nan=False)
        if key in prompt:
            raise ProviderError("A credential appeared in the proposed prompt; the request was rejected.")
        headers = {"Content-Type": "application/json"}
        if provider == "openai":
            url = "https://api.openai.com/v1/responses"
            headers["Authorization"] = "Bearer " + key
        else:
            url = "https://api.anthropic.com/v1/messages"
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        try:
            value, latency = self._post(url, headers, body, key)
        except ProviderError as error:
            error.request = body
            raise
        value = _mask(value, key)
        key = None
        resolved = value.get("model")
        valid_model = isinstance(resolved, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", resolved)
        response = {"model": resolved if valid_model else None, "usage": value.get("usage", {}),
                    "latency_ms": latency, "scripted": False}
        if "_v3_budget_receipt" in value:
            response["budget_receipt"] = value["_v3_budget_receipt"]
        if provider == "openai":
            for field in ("service_tier", "inference_geo"):
                metadata = value.get(field)
                if isinstance(metadata, str) and len(metadata) <= 100 and all(ord(c) >= 32 for c in metadata):
                    response[field] = metadata
        if provider == "openai":
            if value.get("status") != "completed":
                raise ProviderError("OpenAI did not return a complete response. No retry was made.", body, response)
            output = value.get("output", [])
            parts = [part.get("text", "") for message in (output if isinstance(output, list) else [])
                     if isinstance(message, dict) and message.get("type") == "message"
                     for part in (message.get("content") if isinstance(message.get("content"), list) else [])
                     if isinstance(part, dict) and part.get("type") == "output_text"]
        else:
            if value.get("stop_reason") != "end_turn":
                raise ProviderError("Anthropic did not return a complete response. No retry was made.", body, response)
            content = value.get("content", [])
            parts = [part.get("text", "") for part in (content if isinstance(content, list) else [])
                     if isinstance(part, dict) and part.get("type") == "text"]
        if not all(isinstance(part, str) for part in parts) or not parts:
            raise ProviderError("The provider returned no visible response.", body, response)
        text = "\n".join(parts)
        response["text"] = text
        if not valid_model:
            raise ProviderError("The provider did not identify its served model.", body, response)
        try:
            parsed = _json_object(text)
        except ProviderError as error:
            error.request, error.response = body, response
            raise
        return {"data": parsed, "request": body, "response": response}

    def score(self, task):
        key = _credential("jev")
        model = self.configuration["models"]["jev"]["model_id"]
        if model != "jev-1.14.0":
            raise ProviderError("The Jev model must match the pinned version.")
        candidates = task["candidates"]
        questions = {c["id"]: {
            "type": "noul",
            "instructions": "Given the supplied current narrative and available context, estimate the probability that this specific proposition is true: " + c["statement"],
            "criteria": {"true": c["statement"], "false": "The stated proposition is false."}}
            for c in candidates}
        body = {"model": model, "state": task, "questions": questions}
        if key in json.dumps(body):
            raise ProviderError("A credential appeared in the proposed request; it was rejected.")
        try:
            value, latency = self._post("https://api.typesafe.ai/v1/systemone",
                                       {"Authorization": "Bearer " + key, "Content-Type": "application/json"}, body, key)
        except ProviderError as error:
            error.request = body
            raise
        key = None
        if value.get("model") != model or type(value.get("answers")) is not dict or set(value["answers"]) != set(questions):
            raise ProviderError("Jev did not return the pinned model and every requested answer.", body, value)
        scores = []
        for candidate in candidates:
            answer = value["answers"][candidate["id"]]
            score = answer.get("noul") if type(answer) is dict else None
            if (type(answer) is not dict or set(answer) != {"type", "noul"} or answer["type"] != "noul"
                    or type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1):
                raise ProviderError("Jev returned an invalid proposition probability. No substitute score was created.", body, value)
            scores.append({**candidate, "score": score})
        response = {"answers": value["answers"], "model": model, "usage": value.get("usage", {}),
                    "latency_ms": latency, "scripted": False}
        if "_v3_budget_receipt" in value:
            response["budget_receipt"] = value["_v3_budget_receipt"]
        return {"data": {"rankings": scores}, "request": body, "response": response}


    def binary_probability(self, question_record):
        """Elicit one named model parameter, never reinterpret a candidate rank.

        The caller supplies screened background and a frozen model question.
        Current-case observations are not accepted by this interface.
        """
        fields = {"question_id", "model_contract_sha256", "node_id", "when",
                  "partition_position", "question", "conditioned_on", "source_context_sha256",
                  "source_context", "state", "excluded_states", "population", "model_context",
                  "state_definitions", "purpose", "required_return"}
        if (type(question_record) is not dict or set(question_record) != fields
                or any(type(question_record.get(k)) is not str or not question_record[k].strip()
                       for k in ("question_id", "node_id", "question", "state", "population", "required_return"))
                or len(question_record["question"]) > 12000
                or question_record["purpose"] != "initial_parameter_elicitation_not_current_case_prediction"
                or type(question_record["when"]) is not dict
                or type(question_record["excluded_states"]) is not list
                or type(question_record["partition_position"]) is not int
                or question_record["partition_position"] not in (0, 1)
                or question_record["conditioned_on"] != {"parents": question_record["when"], "not_states": question_record["excluded_states"]}):
            raise ProviderError("A complete named model probability question is required.")
        for k in ("model_contract_sha256", "source_context_sha256"):
            if not re.fullmatch(r"[a-f0-9]{64}", str(question_record[k])):
                raise ProviderError("Model and screened source fingerprints are required.")
        from .model_contracts import digest
        from .parameters import parameter_context
        try:
            screened_context = parameter_context(question_record["source_context"])
            if digest(screened_context) != question_record["source_context_sha256"]:
                raise ValueError("Changed source context")
        except ValueError:
            raise ProviderError("The named parameter needs an intact screened background context.") from None
        key = _credential("jev")
        model = self.configuration["models"]["jev"]["model_id"]
        if model != "jev-1.14.0":
            raise ProviderError("The Jev model must match the pinned version.")
        qid = question_record["question_id"]
        question = question_record["question"]
        body = {"model": model, "state": question_record,
                "questions": {qid: {"type": "noul", "instructions": question,
                    "criteria": {"true": "The precisely defined proposition is true under the stated conditions.",
                                 "false": "The precisely defined proposition is false under the stated conditions."}}}}
        if key in json.dumps(body, ensure_ascii=False):
            raise ProviderError("A credential appeared in the proposed request; it was rejected.")
        try:
            value, latency = self._post("https://api.typesafe.ai/v1/systemone",
                {"Authorization": "Bearer " + key, "Content-Type": "application/json"}, body, key)
        except ProviderError as error:
            error.request = body
            raise
        answer = value.get("answers", {}).get(qid) if type(value.get("answers")) is dict else None
        probability = answer.get("noul") if type(answer) is dict else None
        if (value.get("model") != model or type(value.get("answers")) is not dict or set(value["answers"]) != {qid}
                or type(answer) is not dict or set(answer) != {"type", "noul"}
                or answer.get("type") != "noul" or type(probability) not in (float, int)
                or not math.isfinite(probability) or not 0 <= probability <= 1):
            raise ProviderError("Jev returned an invalid named probability; no substitute value was created.", body, value)
        response = {"model": model, "answers": value["answers"], "usage": value.get("usage", {}),
                    "latency_ms": latency, "scripted": False}
        if "_v3_budget_receipt" in value:
            response["budget_receipt"] = value["_v3_budget_receipt"]
        return {"probability": probability, "request": body, "response": response}
