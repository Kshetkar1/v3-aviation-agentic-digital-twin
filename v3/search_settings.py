"""Metadata-only status and write-only local Tavily credential settings.

There is intentionally no API for revealing a saved key or testing a provider.
"""
import sys

from . import providers, settings


class SearchSettingsError(ValueError):
    """Safe fixed-message errors; never include submitted credential values."""


def public_status():
    """Inspect Keychain item existence, never retrieve its password."""
    writable = sys.platform == "darwin"
    try:
        configured = bool(writable and providers._keychain_presence(
            "tavily", providers.V3_KEYCHAIN_SERVICE))
    except Exception:
        raise SearchSettingsError("Search connection status could not be read.") from None
    return {
        "provider": "tavily",
        "label": "Tavily search",
        "configured": configured,
        "writable": writable,
        "storage": "macOS Keychain" if writable else "unavailable",
        "source": "v3_keychain" if configured else "missing",
        "search_enabled": False,
    }


def save_search_key(body):
    """Save to Keychain only; make no request to Tavily and return no secret."""
    if type(body) is not dict or set(body) != {"api_key"}:
        raise SearchSettingsError("Supply only the replacement search API key.")
    value = body["api_key"]
    if type(value) is not str or len(value) > 4096 or any(
            not 33 <= ord(character) <= 126 for character in value):
        raise SearchSettingsError("Use one nonblank key token, or leave the field empty to keep the saved key.")
    if sys.platform != "darwin":
        raise SearchSettingsError("Search keys can be saved only in the local macOS application.")
    with settings.SETTINGS_LOCK:
        if not value:
            return {**public_status(), "saved": False}
        try:
            settings._write_key("tavily", value)
        except Exception:
            raise SearchSettingsError("The search key could not be saved to Keychain. No plaintext fallback was used.") from None
        try:
            status = public_status()
        except SearchSettingsError:
            raise SearchSettingsError("The key was saved, but status could not refresh. Refresh status before saving again.") from None
        if not status["configured"]:
            raise SearchSettingsError("Keychain did not confirm the saved search key. Refresh status before saving again.")
        return {**status, "saved": True}
