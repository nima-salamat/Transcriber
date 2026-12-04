"""Canonical identifiers for AI Assistant chat providers.

``opencode`` uses the Agent Client Protocol process. ``ollama`` and ``custom`` use a
direct chat client that runs the local permission-aware tool loop; ``custom`` talks to
any OpenAI-compatible HTTP API.
"""

from __future__ import annotations

OPENCODE = "opencode"
OLLAMA = "ollama"
CUSTOM = "custom"

ALL_PROVIDERS = frozenset({OPENCODE, OLLAMA, CUSTOM})
DIRECT_LLM_PROVIDERS = frozenset({OLLAMA, CUSTOM})

PROVIDER_LABELS = {
    OPENCODE: "OpenCode",
    OLLAMA: "Ollama",
    CUSTOM: "Custom API",
}


def is_direct_llm(provider: str | None) -> bool:
    """True for providers handled by the in-process chat client and Agent loop."""
    return str(provider or "") in DIRECT_LLM_PROVIDERS


def provider_label(provider: str | None) -> str:
    return PROVIDER_LABELS.get(str(provider or ""), PROVIDER_LABELS[OPENCODE])
