# Custom OpenAI-compatible API

Open **AI Assistant → Settings → Custom API** and enter a server Base URL, model
ID, and API key if the service requires one. The service must implement
OpenAI-compatible Chat Completions endpoints. For remote endpoints, enable the
consent checkbox before connecting; chat messages, tool results, and workspace
context may be sent to that service. Loopback endpoints do not require consent.

Remote endpoints must use HTTPS. Plain HTTP is accepted only for loopback
addresses on the same computer, such as `http://127.0.0.1:1234/v1`.

Examples (replace the hostname, port and model ID with the values configured by
your TLS-enabled server):

- vLLM: `https://api.example.com:8000/v1`
- LM Studio: `https://lm-studio.example.com:1234/v1`
- llama.cpp: `https://llama.example.com:8080/v1`

Transcriber reads `GET /models` to populate the model picker when that endpoint
is available. If the server responds with HTTP 404 or 405, enter the exact model
ID manually; authentication and network failures are still reported as errors.
Messages are sent as streaming requests to `POST /chat/completions`. The key is
sent as `Authorization: Bearer <key>`. You
can opt to remember it in the OS credential vault (Windows Credential Manager,
macOS Keychain, or Linux Secret Service). Otherwise, it remains in memory for
the current session. It is never written to settings.json, chat history, or logs.

When Agent mode is enabled, Custom API uses the local permission-aware Agent
loop and sends OpenAI-compatible tool definitions. The endpoint must support
streaming Chat Completions and tool calling for those features; disable Agent
mode when using a text-only compatible endpoint. Local tool permissions and
approval prompts still apply.
