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
    """True only when a real (non-fail) keyring backend can persist secrets."""
    module = _keyring()
    if module is None:
        return False
    try:
        backend = module.get_keyring()
    except Exception:
        return False
    name = type(backend).__name__.casefold()
    return "fail" not in name and "null" not in name


def load_api_key() -> str:
    if not is_persistent_storage_available():
        return ""
    try:
        return str(_keyring().get_password(_SERVICE, _ACCOUNT) or "")
    except Exception:
        return ""


def save_api_key(api_key: str) -> bool:
    if not is_persistent_storage_available():
        return False
    try:
        _keyring().set_password(_SERVICE, _ACCOUNT, str(api_key))
    except Exception:
        return False
    return True


def delete_api_key() -> None:
    if not is_persistent_storage_available():
        return
    try:
        _keyring().delete_password(_SERVICE, _ACCOUNT)
    except Exception:
        pass
