"""Interactive, local-only Tavily key storage. Never reads the clipboard."""
import getpass
import sys
import warnings

SERVICE = "org.aviation-agentic-digital-twin.v3.connections.v1"
ACCOUNT = "tavily"


def store_key(*, backend=None, prompt=None, interactive=None):
    if interactive is None:
        interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if not interactive:
        print("Open this helper in your own Terminal. No key was requested.")
        return 1
    if backend is None:
        try:
            from keyring.backends.macOS import Keyring
            backend = Keyring()
        except Exception:
            print("The trusted macOS Keychain helper is unavailable. Nothing was saved.")
            return 1
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key = (prompt or getpass.getpass)("Paste the Tavily API key (hidden), then press Return: ").strip()
        if len(key) < 12 or any(c.isspace() or ord(c) < 32 for c in key):
            print("The key was empty or malformed. Nothing was saved.")
            return 1
        backend.set_password(SERVICE, ACCOUNT, key)
        del key
    except (EOFError, KeyboardInterrupt):
        print("Cancelled. No API request was made.")
        return 1
    except Exception:
        print("Keychain storage failed. The key and error details were not printed.")
        return 1
    print("Stored in macOS Keychain. No API request was made.")
    return 0


if __name__ == "__main__":
    raise SystemExit(store_key())
