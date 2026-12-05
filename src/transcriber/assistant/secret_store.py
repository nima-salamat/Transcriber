"""Store the Custom API key in the operating-system credential vault when possible.

The key is never written to ``settings.json``. When the optional ``keyring`` package
or a usable backend is unavailable, callers keep the key in memory for the current
session only and the UI tells the user so.
"""

from __future__ import annotations

_SERVICE = "Transcriber Desktop · AI Assistant"
_ACCOUNT = "custom-api-key"


def _keyring():
    try:
        import keyring  # type: ignore[import-not-found]
    except ImportError:
        return None
    return keyring


def is_persistent_storage_available() -> bool:
    """Return whether keyring selected a recommended, usable backend."""
    module = _keyring()
    if module is None:
        return False
    try:
        backend = module.get_keyring()
        backend_module = type(backend).__module__.casefold()
        priority = float(getattr(backend, "priority", 0))
    except Exception:
        return False

    # The fallback classes are both named `Keyring`. Checking only the class
    # name therefore mistakes keyring.backends.fail.Keyring for a real vault.
    if backend_module.startswith(("keyring.backends.fail", "keyring.backends.null")):
        return False
    return priority >= 1


def load_api_key() -> str:
    if not is_persistent_storage_available():
        return ""
    try:
        return str(_keyring().get_password(_SERVICE, _ACCOUNT) or "")
    except Exception:
        return ""


def save_api_key(api_key: str) -> bool:
    value = str(api_key)
    if not value or not is_persistent_storage_available():
        return False
    module = _keyring()
    if module is None:
        return False
    try:
        module.set_password(_SERVICE, _ACCOUNT, value)
        # A successful set call alone is not enough: verify the exact secret
        # can be read back before the UI confirms that it was remembered.
        return module.get_password(_SERVICE, _ACCOUNT) == value
    except Exception:
        return False


def delete_api_key() -> None:
    if not is_persistent_storage_available():
        return
    try:
        _keyring().delete_password(_SERVICE, _ACCOUNT)
    except Exception:
        pass
