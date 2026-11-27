"""Local connection settings; secrets are written only to macOS Keychain."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
SETTINGS_PATH = ROOT / "runtime/settings.json"
MODEL_OPTIONS_PATH = ROOT / "runtime/model_options.json"
SETTINGS_LOCK = threading.RLock()
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}\Z")


class SettingsError(ValueError):
    """Fixed safe message, with optional public partial-save metadata."""
    def __init__(self, message, *, saved=None, failed_provider=None):
        super().__init__(message)
        self.saved = saved or {"providers": [], "models": []}
        self.failed_provider = failed_provider


def _valid_model(value):
    return type(value) is str and MODEL_ID.fullmatch(value) and "://" not in value


def load_model_overrides():
    """Load only model identifiers. Settings files never contain credentials."""
    path = Path(SETTINGS_PATH)
    if path.is_symlink() or path.parent.is_symlink():
        raise SettingsError("Local model settings cannot use symbolic links.")
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text())
        if (type(value) is not dict or set(value) != {"models"} or type(value["models"]) is not dict
                or set(value["models"]) - {"astra", "fable"}
                or any(not _valid_model(item) for item in value["models"].values())):
            raise ValueError()
        return value["models"]
    except (OSError, ValueError, TypeError):
        raise SettingsError("Local model settings could not be read safely.") from None


def _atomic_json(path, value):
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink():
        raise SettingsError("Local model settings cannot use symbolic links.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".settings-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _save_models(models):
    _atomic_json(SETTINGS_PATH, {"models": models})


def _load_model_options():
    path = Path(MODEL_OPTIONS_PATH)
    if path.is_symlink() or path.parent.is_symlink():
        return {}, ["Saved model choices could not be read safely."]
    if not path.exists():
        return {}, []
    try:
        data = json.loads(path.read_text())
        if type(data) is not dict or set(data) != {"schema_version", "providers"} or data["schema_version"] != 1:
            raise ValueError()
        providers = data["providers"]
        if type(providers) is not dict or set(providers) - {"openai", "anthropic"}:
            raise ValueError()
        for entry in providers.values():
            if (type(entry) is not dict or set(entry) != {"options", "source", "checked_at", "warnings"}
                    or entry["source"] not in {"provider_api", "cached_after_refresh_failure", "unavailable"}
                    or type(entry["options"]) is not list or len(entry["options"]) > 1000
                    or not (entry["checked_at"] is None or type(entry["checked_at"]) is str)
                    or type(entry["warnings"]) is not list
                    or any(type(item) is not str for item in entry["warnings"])):
                raise ValueError()
            for item in entry["options"]:
                if (type(item) is not dict or set(item) != {"id", "label", "availability"}
                        or not _valid_model(item["id"]) or type(item["label"]) is not str
                        or len(item["label"]) > 200 or item["availability"] != "provider_listed"):
                    raise ValueError()
        return providers, []
    except (OSError, ValueError, TypeError):
        return {}, ["Saved model choices could not be read safely; configured choices are shown instead."]


def public_model_options():
    """Read cached public choices without retrieving credentials or networking."""
    from .providers import model_configuration
    with SETTINGS_LOCK:
        current = model_configuration()["models"]
        defaults = json.loads((ROOT / "config/models.json").read_text())["models"]
        cached, warnings = _load_model_options()
        models = {}
        for actor, configuration in current.items():
            provider = configuration["provider"]
            if actor == "jev":
                models[actor] = {"provider": provider, "options": [{"id": configuration["model_id"],
                                 "label": configuration["model_id"], "availability": "pinned"}],
                                 "source": "pinned", "checked_at": None,
                                 "warnings": ["The Jev model version remains pinned."]}
                continue
            entry = cached.get(provider, {"options": [], "source": "configured_only", "checked_at": None, "warnings": []})
            options = {item["id"]: deepcopy(item) for item in entry["options"]}
            for identifier in (configuration["model_id"], defaults[actor]["model_id"]):
                options.setdefault(identifier, {"id": identifier, "label": identifier, "availability": "configured_unverified"})
            models[actor] = {"provider": provider, "options": list(options.values()),
                             "source": entry["source"], "checked_at": entry["checked_at"],
                             "warnings": deepcopy(entry["warnings"])}
        return {"models": models, "warnings": warnings + [
            "Provider listing is not an inference test. Responses/Messages support and this app's request settings have not been tested for every choice.",
            "Configured and project-default choices remain selectable even when not listed; their availability is unverified."]}


def refresh_model_options():
    """User-triggered bounded model metadata requests; never run on page load."""
    from .providers import list_provider_models
    with SETTINGS_LOCK:
        cached, _ = _load_model_options()
        for provider in ("openai", "anthropic"):
            try:
                options = list_provider_models(provider)
                cached[provider] = {"options": options, "source": "provider_api",
                                    "checked_at": datetime.now(timezone.utc).isoformat(),
                                    "warnings": ["Listed by provider; inference compatibility has not been tested."]}
            except Exception:
                previous = cached.get(provider, {})
                cached[provider] = {"options": previous.get("options", []),
                                    "source": "cached_after_refresh_failure" if previous.get("options") else "unavailable",
                                    "checked_at": previous.get("checked_at"),
                                    "warnings": ["The " + provider + " model list could not be refreshed. Previous choices, if any, are retained."]}
        try:
            _atomic_json(MODEL_OPTIONS_PATH, {"schema_version": 1, "providers": cached})
        except Exception:
            raise SettingsError("Model choices could not be saved locally. No connection or model selection was changed.") from None
        return public_model_options()


def _write_key(provider, value):
    """Never place a secret in argv, logs, a file, or a child's diagnostics."""
    from .providers import V3_KEYCHAIN_SERVICE, _keychain_interpreter
    script = ("import json,sys\nfrom keyring.backends.macOS import Keyring\n"
              "payload=json.load(sys.stdin)\n"
              "Keyring().set_password(payload['service'],payload['account'],payload['password'])\n")
    try:
        child = subprocess.run([_keychain_interpreter(), "-c", script],
                               input=json.dumps({"service": V3_KEYCHAIN_SERVICE,
                                                 "account": provider, "password": value}).encode(),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=15, check=False)
        if child.returncode != 0:
            raise SettingsError("Keychain did not save the connection.")
    except (OSError, subprocess.TimeoutExpired):
        raise SettingsError("Keychain did not save the connection.") from None


def credential_sources():
    from .providers import ENV_KEYS, PROVIDERS, KEYCHAIN_SERVICE, V3_KEYCHAIN_SERVICE, _keychain_presence
    sources = {}
    for provider in PROVIDERS:
        environment = next((name for name in ENV_KEYS[provider] if os.environ.get(name)), None)
        if environment:
            sources[provider] = "environment:" + environment
        elif sys.platform == "darwin" and _keychain_presence(provider, V3_KEYCHAIN_SERVICE):
            sources[provider] = "v3_keychain"
        elif sys.platform == "darwin" and _keychain_presence(provider, KEYCHAIN_SERVICE):
            sources[provider] = "shared_keychain"
        else:
            sources[provider] = "missing"
    return sources


def public_settings():
    """Metadata-only read; never retrieve or return a Keychain password."""
    from .providers import model_configuration, ENV_KEYS
    with SETTINGS_LOCK:
        sources = credential_sources()
        configuration = model_configuration()
        local = load_model_overrides()
        editable = sys.platform == "darwin"
        result = {"providers": [{"id": provider, "label": label,
                                "configured": sources[provider] != "missing", "source": sources[provider],
                                "writable": editable and not any(os.environ.get(name) for name in ENV_KEYS[provider])}
                               for provider, label in (("openai", "OpenAI · Astra"), ("anthropic", "Anthropic · Fable"), ("jev", "Jev"))],
                  "models": {}, "storage": {"key_storage": "macOS Keychain", "editable": editable}}
        for actor, model in configuration["models"].items():
            env_name = model.get("environment_override")
            env_active = bool(env_name and os.environ.get(env_name, "").strip())
            source = "environment:" + env_name if env_active else "local_settings" if actor in local else "project_default"
            result["models"][actor] = {"provider": model["provider"], "model_id": model["model_id"],
                                        "source": source, "writable": editable and actor != "jev" and not env_active}
        return result


def read_key_for_user(provider):
    """Explicit user reveal/copy only; never called by status or render code."""
    from .providers import PROVIDERS, _credential
    if type(provider) is not str or provider not in PROVIDERS:
        raise SettingsError("Choose a supported connection.")
    with SETTINGS_LOCK:
        try:
            source = credential_sources()[provider]
            key = _credential(provider)
        except Exception:
            raise SettingsError("This connection could not be read from its configured source.") from None
        return {"provider": provider, "key": key, "source": source}


def save_settings(payload):
    from .providers import ENV_KEYS, model_configuration
    with SETTINGS_LOCK:
        if type(payload) is not dict or set(payload) - {"keys", "models"}:
            raise SettingsError("Only connection keys and model identifiers can be changed.")
        keys, models = payload.get("keys", {}), payload.get("models", {})
        if type(keys) is not dict or type(models) is not dict or set(keys) - set(ENV_KEYS) or set(models) - {"astra", "fable"}:
            raise SettingsError("An unknown connection or read-only model was supplied.")
        if any(type(value) is not str or len(value) > 4096 or any(not 33 <= ord(c) <= 126 for c in value) for value in keys.values()):
            raise SettingsError("Connection keys must be single nonblank tokens; leave empty to keep the existing connection.")
        if any(not _valid_model(value) for value in models.values()):
            raise SettingsError("Use a model identifier, not a URL or free-form text.")
        updates = {provider: value for provider, value in keys.items() if value}
        if (updates or models) and sys.platform != "darwin":
            raise SettingsError("Connection editing is available only in the local macOS application.")
        for provider in updates:
            if any(os.environ.get(name) for name in ENV_KEYS[provider]):
                raise SettingsError("An environment setting controls this connection; update that environment setting instead.")
        for actor in models:
            if os.environ.get("V3_" + actor.upper() + "_MODEL", "").strip():
                raise SettingsError("An environment setting controls this model; update that environment setting instead.")
        current = load_model_overrides()  # Validate local storage before any key write.
        model_configuration()  # Invalid pre-existing environment overrides must fail before writes too.
        saved = {"providers": [], "models": []}
        for provider, value in updates.items():
            try:
                _write_key(provider, value)
            except Exception:
                raise SettingsError("A connection could not be saved to Keychain. Earlier successful saves are listed; no plaintext fallback was used.",
                                    saved=deepcopy(saved), failed_provider=provider) from None
            saved["providers"].append(provider)
        if models:
            try:
                _save_models({**current, **models})
            except Exception:
                raise SettingsError("Model settings could not be saved. Earlier connection saves are listed.", saved=deepcopy(saved)) from None
            saved["models"] = list(models)
        warnings = []
        if saved["providers"] and Path(MODEL_OPTIONS_PATH).exists():
            # Inventory visibility belongs to the connection that fetched it.
            # A new key requires a fresh explicit inventory request.
            try:
                cached, _ = _load_model_options()
                for provider in saved["providers"]:
                    cached.pop(provider, None)
                _atomic_json(MODEL_OPTIONS_PATH, {"schema_version": 1, "providers": cached})
            except Exception:
                warnings.append("Connection saved, but old model choices could not be cleared. Refresh the model list before relying on it.")
        return {**public_settings(), "saved": saved, "warnings": warnings}
