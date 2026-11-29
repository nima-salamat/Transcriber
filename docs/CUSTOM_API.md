# Custom OpenAI-compatible API

Open **AI Assistant → Settings → Custom API** and enter a server Base URL, exact
model ID and optional Bearer token. The service must implement OpenAI-compatible
Chat Completions endpoints.

Examples (use the actual address and model ID configured by the server):

- vLLM: `http://192.168.1.50:8000/v1`
- LM Studio: `http://192.168.1.50:1234/v1`
- llama.cpp: `http://192.168.1.50:8080/v1`

Transcriber validates connectivity with `GET /models`, then sends messages to
`POST /chat/completions`. The token is sent as
`Authorization: Bearer <token>` and stored in the OS credential store when
available (Windows Credential Manager, macOS Keychain, or Linux Secret Service).
It is not written to settings.json, chat history or logs.

Use HTTPS across untrusted networks. Restrict private-LAN HTTP access with the
host firewall. Custom API chat does not expose Ollama Agent tool calling.
