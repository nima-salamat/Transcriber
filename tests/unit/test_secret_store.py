"""Tests for secure storage of the Custom API credential."""

from __future__ import annotations

import sys
from types import SimpleNamespace

from transcriber.assistant import secret_store


def _install_keyring(monkeypatch, backend, *, read_back=True):
    stored = {}

    def set_password(service, account, value):
        stored[(service, account)] = value

    def get_password(service, account):
        return stored.get((service, account)) if read_back else None

    fake_module = SimpleNamespace(
        get_keyring=lambda: backend,
        set_password=set_password,
        get_password=get_password,
    )
    monkeypatch.setitem(sys.modules, "keyring", fake_module)
    return stored


def test_fail_backend_is_not_reported_as_persistent(monkeypatch):
    # The fallback backend is also named `Keyring`; its module and priority
    # identify it as the non-persistent implementation.
    fail_backend_type = type(
        "Keyring",
        (),
        {"priority": 0, "__module__": "keyring.backends.fail"},
    )
    _install_keyring(monkeypatch, fail_backend_type())

    assert not secret_store.is_persistent_storage_available()


def test_backend_without_recommended_priority_is_not_available(monkeypatch):
    _install_keyring(monkeypatch, SimpleNamespace())

    assert not secret_store.is_persistent_storage_available()


def test_recommended_backend_is_available_and_key_is_verified(monkeypatch):
    backend = SimpleNamespace(priority=5)
    stored = _install_keyring(monkeypatch, backend)

    assert secret_store.is_persistent_storage_available()
    assert secret_store.save_api_key("example-secret")
    assert stored[("Transcriber Desktop · AI Assistant", "custom-api-key")] == "example-secret"


def test_save_fails_when_backend_does_not_return_the_saved_key(monkeypatch):
    backend = SimpleNamespace(priority=5)
    _install_keyring(monkeypatch, backend, read_back=False)

    assert not secret_store.save_api_key("example-secret")
