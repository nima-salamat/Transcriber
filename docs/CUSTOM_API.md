# Custom OpenAI-compatible API

Open **AI Assistant → Settings → Custom API** and enter a server Base URL, model
ID, and API key if the service requires one. The service must implement
OpenAI-compatible Chat Completions endpoints. For remote endpoints, enable the
consent checkbox before connecting; chat messages, tool results, and workspace
context may be sent to that service. Loopback endpoints do not require consent.

Examples (use the actual address and model ID configured by the server):

- vLLM: `http://192.168.1.50:8000/v1`
- LM Studio: `http://192.168.1.50:1234/v1`
- llama.cpp: `http://192.168.1.50:8080/v1`

Transcriber validates connectivity with `GET /models`, then sends messages to
`POST /chat/completions`. The key is sent as `Authorization: Bearer <key>`. You
can opt to remember it in the OS credential vault (Windows Credential Manager,
macOS Keychain, or Linux Secret Service). Otherwise, it remains in memory for
the current session. It is never written to settings.json, chat history, or logs.

Use HTTPS across untrusted networks. Restrict private-LAN HTTP access with the
host firewall. Custom API chat uses the local agent loop and tool calling.
