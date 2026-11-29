"""HTTP client for OpenAI-compatible chat completion endpoints."""
from __future__ import annotations
import http.client
import json
import ssl
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

class CustomAPIError(RuntimeError):
    """Custom API connection, authentication or protocol error."""

class _ManagedResponse:
    def __init__(self, connection, response):
        self._connection, self._response = connection, response
    @property
    def sock(self):
        return self._connection.sock
    def read(self, *args, **kwargs):
        return self._response.read(*args, **kwargs)
    def __iter__(self):
        return iter(self._response)
    def close(self):
        try:
            self._response.close()
        finally:
            self._connection.close()

class CustomOpenAIClient:
    """Minimal OpenAI Chat Completions client with optional Bearer token."""
    def __init__(self, base_url: str, api_token: str = "", *, timeout: float = 120.0):
        self.base_url = self.normalize_base_url(base_url)
        self.api_token = str(api_token or "").strip()
        self.timeout = max(1.0, float(timeout))

    @staticmethod
    def normalize_base_url(value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            raise ValueError("Enter the Custom API base URL.")
        if "://" not in raw:
            raw = "http://" + raw
        parsed = urlsplit(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Custom API URL must be an absolute http:// or https:// URL.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Custom API URL must not contain credentials, query or fragment.")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError(f"Custom API URL has an invalid port: {exc}") from exc
        path = parsed.path.rstrip("/")
        for suffix in ("/chat/completions", "/completions"):
            if path.endswith(suffix):
                path = path[:-len(suffix)].rstrip("/")
                break
        if not path:
            path = "/v1"
        if port is None:
            port = 443 if parsed.scheme == "https" else 80
        netloc = parsed.netloc if parsed.port is not None else f"{parsed.netloc}:{port}"
        return f"{parsed.scheme}://{netloc}{path}"

    def _endpoint(self, suffix):
        parsed = urlsplit(self.base_url)
        return parsed.scheme, parsed.port, (parsed.path.rstrip("/") if parsed.path else "") + suffix

    def _open(self, method, suffix, payload=None, *, cancellation=None):
        scheme, port, path = self._endpoint(suffix)
        parsed = urlsplit(self.base_url)
        connection = managed = None
        succeeded = False
        try:
            if scheme == "https":
                connection = http.client.HTTPSConnection(parsed.hostname, port, timeout=self.timeout,
                    context=ssl.create_default_context())
            else:
                connection = http.client.HTTPConnection(parsed.hostname, port, timeout=self.timeout)
            headers = {"Accept":"application/json"}
            if payload is not None:
                headers["Content-Type"] = "application/json"
            if self.api_token:
                headers["Authorization"] = f"Bearer {self.api_token}"
            body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if cancellation is not None:
                cancellation.raise_if_cancelled()
                cancellation.attach(connection)
            connection.request(method, path or "/", body=body, headers=headers)
            if cancellation is not None:
                cancellation.raise_if_cancelled()
            response = connection.getresponse()
            managed = _ManagedResponse(connection, response)
            if cancellation is not None:
                cancellation.detach(connection)
                cancellation.attach(managed)
                cancellation.raise_if_cancelled()
            if response.status >= 400:
                detail = managed.read().decode("utf-8", errors="replace").strip()
                raise CustomAPIError(f"Custom API returned HTTP {response.status}: {detail[:1200]}")
            succeeded = True
            return managed
        except CustomAPIError:
            raise
        except Exception as exc:
            if cancellation is not None and cancellation.cancelled:
                from transcriber.assistant.ollama_client import OllamaCancelled
                raise OllamaCancelled("Custom API request cancelled.") from exc
            if isinstance(exc,(OSError,TimeoutError,http.client.HTTPException,ssl.SSLError)):
                raise CustomAPIError(
                    f"Cannot reach Custom API at {self.base_url} ({type(exc).__name__}: {exc}). "
                    "Check IP, port, API path, server and firewall."
                ) from exc
            raise
        finally:
            if not succeeded and connection is not None:
                if cancellation is not None:
                    cancellation.detach(managed)
                    cancellation.detach(connection)
                try:
                    managed.close() if managed is not None else connection.close()
                except OSError:
                    pass

    def list_models(self, *, cancellation=None) -> list[str]:
        response = None
        try:
            response = self._open("GET","/models",cancellation=cancellation)
            raw = response.read()
        finally:
            if cancellation is not None and response is not None:
                cancellation.detach(response)
            if response is not None:
                response.close()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError,json.JSONDecodeError) as exc:
            raise CustomAPIError("Custom API returned invalid JSON from /models.") from exc
        if isinstance(data,dict) and data.get("error"):
            error=data["error"]
            raise CustomAPIError(str(error.get("message") if isinstance(error,dict) else error))
        rows=data.get("data",data.get("models",[])) if isinstance(data,dict) else []
        names=[str(row.get("id") or row.get("name") or "").strip()
               for row in rows if isinstance(row,dict)]
        return sorted({n for n in names if n},key=str.casefold)

    @staticmethod
    def _text(value):
        if isinstance(value,str):
            return value
        if isinstance(value,list):
            return "".join(str(x.get("text") or "") for x in value
                           if isinstance(x,dict) and x.get("type") in {"text","output_text"})
        return ""

    def chat(self, model: str, messages: Iterable[dict], *,
             on_chunk: Callable[[str],None] | None=None, cancellation=None) -> str:
        selected=str(model or "").strip()
        if not selected:
            raise ValueError("Enter a model ID in Custom API settings.")
        normalized=[]
        for item in messages:
            if isinstance(item,dict) and item.get("role") in {"system","user","assistant"} and item.get("content") is not None:
                normalized.append({"role":item["role"],"content":item["content"]})
        if not normalized:
            raise ValueError("A chat message is required.")
        response=None
        chunks=[]
        try:
            response=self._open("POST","/chat/completions",
                {"model":selected,"messages":normalized,"stream":True},cancellation=cancellation)
            for raw_line in response:
                if cancellation is not None:
                    cancellation.raise_if_cancelled()
                line=(raw_line.decode("utf-8",errors="replace") if isinstance(raw_line,bytes) else str(raw_line)).strip()
                if not line:
                    continue
                data_line=line[5:].strip() if line.startswith("data:") else line if line.startswith("{") else ""
                if not data_line:
                    continue
                if data_line=="[DONE]":
                    break
                try:
                    item=json.loads(data_line)
                except json.JSONDecodeError:
                    continue
                if item.get("error"):
                    error=item["error"]
                    raise CustomAPIError(str(error.get("message") if isinstance(error,dict) else error))
                choices=item.get("choices") or []
                if not choices or not isinstance(choices[0],dict):
                    continue
                choice=choices[0]
                delta=choice.get("delta") or choice.get("message") or {}
                content=self._text(delta.get("content"))
                if content:
                    chunks.append(content)
                    if on_chunk:
                        on_chunk(content)
                if choice.get("finish_reason")=="error":
                    raise CustomAPIError("Custom API ended the response with an error.")
        except CustomAPIError:
            raise
        except Exception as exc:
            if cancellation is not None and cancellation.cancelled:
                from transcriber.assistant.ollama_client import OllamaCancelled
                raise OllamaCancelled("Custom API generation cancelled.") from exc
            if isinstance(exc,(OSError,TimeoutError,http.client.HTTPException,UnicodeDecodeError)):
                raise CustomAPIError(f"Custom API stream failed: {exc}") from exc
            raise
        finally:
            if cancellation is not None and response is not None:
                cancellation.detach(response)
            if response is not None:
                response.close()
        return "".join(chunks)
