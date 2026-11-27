"""Bounded provider adapters. Credentials stay in memory; no automatic retries."""

import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[1]
KEYCHAIN_SERVICE = "org.aviation-agentic-digital-twin.control-plane.v1"
V3_KEYCHAIN_SERVICE = "org.aviation-agentic-digital-twin.v3.connections.v1"
PROVIDERS = ("openai", "anthropic", "jev")
ENV_KEYS = {
    "openai": ("V3_OPENAI_API_KEY", "OPENAI_API_KEY"),
    "anthropic": ("V3_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
    "jev": ("V3_JEV_API_KEY", "JEV_API_KEY", "TYPESAFE_API_KEY"),
}


class ProviderError(RuntimeError):
    """Safe provider failure; raw upstream errors and credentials are excluded."""

    def __init__(self, message, request=None, response=None):
        super().__init__(message)
        self.request = request
        self.response = response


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
    return str(reference) if reference.is_file() else sys.executable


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
    raise ProviderError("The " + provider + " credential is unavailable. No provider request was sent.")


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
    options, cursor = {}, None
    for page in range(3):
        query = {} if provider == "openai" else {"limit": 100}
        if cursor:
            query["after_id"] = cursor
        url = base + ("?" + urlencode(query) if query else "")
        try:
            with urlopen(Request(url, headers=headers, method="GET"), timeout=8) as response:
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
            status = error.code
            error.close()
            raise ProviderError("The model inventory request returned HTTP " + str(status) + ".") from None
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


class LiveProviders:
    """Each method sends a single request with a finite timeout and output bound."""

    def __init__(self):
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
        encoded = json.dumps(body, allow_nan=False).encode("utf-8")
        if len(encoded) > 400_000:
            raise ProviderError("The complete request exceeds the local capacity. Inputs were not truncated.")
        started = time.monotonic()
        try:
            request = Request(url, data=encoded, headers=headers, method="POST")
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ProviderError("The provider response exceeded the local capacity.")
            value = json.loads(raw)
        except HTTPError as error:
            code = error.code
            error.close()
            raise ProviderError("The provider returned HTTP " + str(code) + ". The run stopped without retry.") from None
        except (URLError, TimeoutError, OSError):
            raise ProviderError("The provider connection failed or timed out. The run stopped without retry.") from None
        except (UnicodeError, ValueError):
            raise ProviderError("The provider returned an unreadable JSON response.") from None
        if type(value) is not dict:
            raise ProviderError("The provider returned an invalid response object.")
        return _mask(value, secret), round((time.monotonic() - started) * 1000)

    def complete(self, actor, stage, task):
        item = self.configuration["models"].get(actor)
        if not item or item["provider"] not in {"openai", "anthropic"}:
            raise ProviderError("This stage requires a configured generative model.")
        provider, model = item["provider"], item["model_id"]
        key = _credential(provider)
        prompt = json.dumps(task, ensure_ascii=False, allow_nan=False)
        if key in prompt:
            raise ProviderError("A credential appeared in the proposed prompt; the request was rejected.")
        headers = {"Content-Type": "application/json"}
        if provider == "openai":
            url = "https://api.openai.com/v1/responses"
            headers["Authorization"] = "Bearer " + key
            body = {"model": model, "input": prompt, "store": False, "max_output_tokens": 6000,
                    "reasoning": {"effort": "low"}}
        else:
            url = "https://api.anthropic.com/v1/messages"
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
            body = {"model": model, "max_tokens": 6000, "messages": [{"role": "user", "content": prompt}],
                    "output_config": {"effort": "low"}}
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
        return {"data": {"rankings": scores}, "request": body,
                "response": {"answers": value["answers"], "model": model, "usage": value.get("usage", {}),
                             "latency_ms": latency, "scripted": False}}
