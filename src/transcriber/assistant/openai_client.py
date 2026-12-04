"""OpenAI-compatible Chat Completions client for the AI Assistant's Custom API provider.

The client speaks the widely supported ``/models`` and ``/chat/completions``
endpoints, so it works with OpenAI, OpenRouter, Groq, DeepSeek, Together,
Mistral, LM Studio, vLLM and similar gateways. It deliberately reuses the
transport, timeout and cancellation machinery of :class:`OllamaClient` and
returns the same result shape, so the local agent loop works unchanged.

Network I/O must be performed from a worker thread, never from the Qt GUI thread.
"""

from __future__ import annotations

import ipaddress
import json
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit
from urllib.request import Request

from transcriber.assistant.ollama_client import (
    OllamaCancellation,
    OllamaCancelled,
    OllamaClient,
    OllamaError,
)

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def is_loopback_endpoint(base_url: str) -> bool:
    """True when the endpoint stays on this computer (no data leaves the machine)."""
    try:
        host = (urlsplit(str(base_url or "")).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if host in _LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class OpenAICompatibleClient(OllamaClient):
    """Client for any server that implements the OpenAI Chat Completions API."""

    provider_label = "Custom API"

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        *,
        timeout: float = 30.0,
    ):
        self.api_key = str(api_key or "").strip()
        super().__init__(base_url, timeout=timeout, model_load_timeout=timeout)

    @staticmethod
    def _normalize_base_url(value: str) -> str:
        """Accept an API base such as ``https://api.example.com/v1``.

        Plain HTTP is allowed only for loopback hosts (local LM Studio, vLLM, ...),
        so an API key is never sent in clear text across a network.
        """
        base_url = str(value or "").strip().rstrip("/")
        try:
            parsed = urlsplit(base_url)
            hostname = parsed.hostname
            port = parsed.port
        except ValueError as exc:
            raise ValueError(f"The API base URL contains an invalid host or port: {exc}") from exc
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or not hostname:
            raise ValueError("The API base URL must be an absolute https:// URL with a valid host.")
        if port is not None and port < 1:
            raise ValueError("The API port must be between 1 and 65535.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError(
                "The API base URL must not contain credentials, a query, or a fragment. "
                "Enter the API key in its own field."
            )
        if parsed.scheme == "http" and not is_loopback_endpoint(base_url):
            raise ValueError(
                "Remote API endpoints must use https://. Plain http:// is allowed only "
                "for localhost."
            )
        return base_url

    def _open(self, request: Request, *, timeout=None, cancellation=None):
        # Inject the credential at the transport boundary so every request path
        # (models, chat, streaming) is authenticated identically.
        if self.api_key:
            request.add_header("Authorization", f"Bearer {self.api_key}")
        return super()._open(request, timeout=timeout, cancellation=cancellation)

    # ------------------------------------------------------------------ models

    def list_models(
        self, *, cancellation: OllamaCancellation | None = None
    ) -> list[dict[str, str]]:
        data = self._json_request("GET", "/models", cancellation=cancellation)
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise OllamaError("The API did not return a model list (missing 'data').")
        names = {
            str(item.get("id") or "").strip()
            for item in items
            if isinstance(item, dict)
        }
        names.discard("")
        return [
            {
                "name": name,
                "size": "",
                "modified_at": "",
                "family": "",
                "parameter_size": "",
                "quantization": "",
            }
            for name in sorted(names, key=str.casefold)
        ]

    def show_model(self, model: str, *, cancellation=None) -> dict:
        # OpenAI-compatible APIs have no model-metadata endpoint for thinking controls.
        return {}

    def load_model(self, model: str, *, timeout=None, cancellation=None, **_kwargs) -> dict:
        # Remote APIs load models on demand; there is nothing to warm up.
        selected = str(model or "").strip()
        if not selected:
            raise ValueError("Select a model first.")
        return {}

    # -------------------------------------------------------------------- chat

    @staticmethod
    def _to_wire_messages(messages: Iterable[dict]) -> list[dict]:
        """Convert agent history (Ollama-style) to OpenAI message objects.

        Every assistant ``tool_calls`` entry must be answered by a ``tool`` message
        with the same ``tool_call_id``; the API rejects the request otherwise. Calls
        that the agent did not execute (for example after a limit) receive an
        explicit placeholder so the next turn remains valid.
        """
        wire: list[dict] = []
        pending: deque[tuple[str, str]] = deque()

        def flush_pending() -> None:
            while pending:
                call_id, _name = pending.popleft()
                wire.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": "Not executed: no result was produced for this call.",
                })

        for item in messages:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "")
            if role not in {"system", "user", "assistant", "tool"}:
                continue
            content = str(item.get("content") or "")

            if role == "tool":
                tool_name = str(item.get("tool_name") or "")
                if not pending:
                    # An orphan tool result cannot be attached to a call. Keep the
                    # information visible as user context instead of breaking the request.
                    wire.append({"role": "user", "content": f"Tool result ({tool_name}): {content}"})
                    continue
                index = next(
                    (i for i, (_cid, name) in enumerate(pending) if name == tool_name), 0
                )
                call_id, _name = pending[index]
                del pending[index]
                wire.append({"role": "tool", "tool_call_id": call_id, "content": content})
                continue

            flush_pending()
            if role == "assistant" and item.get("tool_calls"):
                calls = []
                for call in item.get("tool_calls") or []:
                    if not isinstance(call, dict):
                        continue
                    function = call.get("function") or {}
                    name = str(function.get("name") or "")
                    arguments = function.get("arguments")
                    if not isinstance(arguments, str):
                        arguments = json.dumps(arguments or {}, ensure_ascii=False)
                    call_id = str(call.get("id") or f"call_{uuid.uuid4().hex[:24]}")
                    calls.append({
                        "id": call_id,
                        "type": "function",
                        "function": {"name": name, "arguments": arguments},
                    })
                    pending.append((call_id, name))
                if calls:
                    wire.append({
                        "role": "assistant",
                        "content": content or None,
                        "tool_calls": calls,
                    })
                    continue

            wire.append({"role": role, "content": content})

        flush_pending()
        return wire

    @staticmethod
    def _parse_arguments(raw: str) -> dict:
        text = str(raw or "").strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            # A malformed argument object is reported to the model as a failed action
            # rather than aborting the whole turn.
            return {}
        return parsed if isinstance(parsed, dict) else {"value": parsed}

    def chat(
        self,
        model: str,
        messages: Iterable[dict],
        *,
        keep_alive: str = "30m",
        on_chunk: Callable[[str], None] | None = None,
        on_thinking: Callable[[str], None] | None = None,
        tools: Iterable[dict] | None = None,
        cancellation: OllamaCancellation | None = None,
        think: bool | str | None = None,
        timeout: float = 900.0,
    ) -> dict:
        """Stream a Chat Completions turn; ``keep_alive``/``think`` are accepted for parity."""
        selected = str(model or "").strip()
        if not selected:
            raise ValueError("Select a model first.")
        wire_messages = self._to_wire_messages(messages)
        if not wire_messages:
            raise ValueError("A chat message is required.")

        body: dict = {"model": selected, "messages": wire_messages, "stream": True}
        tool_list = [item for item in (tools or []) if isinstance(item, dict)]
        if tool_list:
            body["tools"] = tool_list
            body["tool_choice"] = "auto"
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request = Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            method="POST",
            headers={"Accept": "text/event-stream", "Content-Type": "application/json"},
        )

        chunks: list[str] = []
        thinking_chunks: list[str] = []
        partial_calls: dict[int, dict[str, str]] = {}
        finish_reason = None
        usage: dict = {}
        response = None
        try:
            if cancellation:
                cancellation.raise_if_cancelled()
            response = self._open(request, timeout=timeout, cancellation=cancellation)
            if cancellation:
                cancellation.attach(response)
            for raw_line in response:
                if cancellation:
                    cancellation.raise_if_cancelled()
                line = raw_line.decode("utf-8") if isinstance(raw_line, bytes) else str(raw_line)
                line = line.strip()
                if not line.startswith("data:"):
                    continue  # blank separators and SSE comments
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    item = json.loads(data)
                except json.JSONDecodeError as exc:
                    raise OllamaError(f"{self.provider_label} sent a malformed stream event.") from exc
                if item.get("error"):
                    error = item["error"]
                    message = error.get("message") if isinstance(error, dict) else error
                    raise OllamaError(str(message or "The API returned an error."))
                if isinstance(item.get("usage"), dict):
                    usage = item["usage"]
                for choice in item.get("choices") or []:
                    if not isinstance(choice, dict):
                        continue
                    finish_reason = choice.get("finish_reason") or finish_reason
                    delta = choice.get("delta") or {}
                    reasoning = str(delta.get("reasoning_content") or delta.get("reasoning") or "")
                    if reasoning:
                        thinking_chunks.append(reasoning)
                        if on_thinking:
                            on_thinking(reasoning)
                    content = str(delta.get("content") or "")
                    if content:
                        chunks.append(content)
                        if on_chunk:
                            on_chunk(content)
                    for part in delta.get("tool_calls") or []:
                        if not isinstance(part, dict):
                            continue
                        slot = partial_calls.setdefault(
                            int(part.get("index") or 0), {"id": "", "name": "", "arguments": ""}
                        )
                        if part.get("id"):
                            slot["id"] = str(part["id"])
                        function = part.get("function") or {}
                        if function.get("name") and not slot["name"]:
                            slot["name"] = str(function["name"])
                        slot["arguments"] += str(function.get("arguments") or "")
        except OllamaCancelled:
            raise
        except OllamaError:
            if cancellation and cancellation.cancelled:
                raise OllamaCancelled("Generation stopped by the user.")
            raise
        except TimeoutError as exc:
            if cancellation and cancellation.cancelled:
                raise OllamaCancelled("Generation stopped by the user.") from exc
            raise OllamaError(
                f"{self.provider_label} stream for '{selected}' was idle for too long "
                f"(socket timeout {timeout:g}s)."
            ) from exc
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            if cancellation and cancellation.cancelled:
                raise OllamaCancelled("Generation stopped by the user.") from exc
            raise OllamaError(f"{self.provider_label} stream failed: {exc}") from exc
        finally:
            if cancellation and response is not None:
                cancellation.detach(response)
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass

        tool_calls = []
        for index in sorted(partial_calls):
            slot = partial_calls[index]
            if not slot["name"]:
                continue
            tool_calls.append({
                "id": slot["id"] or f"call_{index}",
                "type": "function",
                "function": {
                    "name": slot["name"],
                    "arguments": self._parse_arguments(slot["arguments"]),
                },
            })

        text = "".join(chunks)
        if not text and not tool_calls and not thinking_chunks and finish_reason is None:
            raise OllamaError(f"{self.provider_label} closed the stream without a response.")
        metrics = {}
        if "prompt_tokens" in usage:
            metrics["prompt_eval_count"] = usage["prompt_tokens"]
        if "completion_tokens" in usage:
            metrics["eval_count"] = usage["completion_tokens"]
        return {
            "model": selected,
            "text": text,
            "thinking": "".join(thinking_chunks),
            "tool_calls": tool_calls,
            "done": True,
            "done_reason": finish_reason,
            "metrics": metrics,
        }
