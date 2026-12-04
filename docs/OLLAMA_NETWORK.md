# Connect Transcriber to Ollama on another computer

Transcriber can use an Ollama server running on a different computer. Both computers
must be able to reach each other over the same trusted LAN or VPN.

## 1. Configure the computer running Ollama

Ollama listens on `127.0.0.1:11434` by default, which only accepts connections
from that same computer. Set `OLLAMA_HOST` on the computer running Ollama so its
server listens on the network interfaces.

### Linux with systemd

Create or edit the Ollama service override:

```bash
sudo systemctl edit ollama.service
```

Add:

```ini
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
```

Then apply it:

```bash
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

### Windows

1. Open **Edit environment variables for your account**.
2. Create or update the variable `OLLAMA_HOST` with the value `0.0.0.0:11434`.
3. Quit Ollama completely from the system tray.
4. Start Ollama again from the Start menu.

### macOS

In Terminal, run:

```bash
launchctl setenv OLLAMA_HOST "0.0.0.0:11434"
```

Quit and reopen the Ollama application.

## 2. Allow access through the host firewall

Allow inbound TCP port `11434` only from the subnet used by your trusted LAN.
For example, on a Linux host using UFW, replace the example subnet with your own:

```bash
sudo ufw allow from 192.168.1.0/24 to any port 11434 proto tcp
```

On Windows Firewall, create an inbound TCP rule for local port `11434` and restrict
its remote IP scope to your trusted LAN where possible.

## 3. Enter the server address in Transcriber

Find the LAN IP address of the computer running Ollama. On Windows, run
`ipconfig`; on Linux or macOS, use `ip addr` or `ifconfig`.

In **AI Assistant → Settings → Ollama · Local models**, enter either the full URL:

```text
http://192.168.1.50:11434
```

or the shorter form:

```text
192.168.1.50:11434
```

Replace the example IP with the actual address of the Ollama computer. If the
default port is used, you can also omit it; Transcriber assumes port `11434`.
Press **Refresh** to list models installed on the remote Ollama server, then select
a model and connect. Models do not need to be installed on the Transcriber computer.

You can check the server from the Transcriber computer with:

```bash
curl http://192.168.1.50:11434/api/tags
```

A JSON response containing the installed model list confirms that the API is reachable.

## Security warning

Ollama's API does not provide built-in authentication. Binding it to
`0.0.0.0` makes the API reachable on all network interfaces, not just your private
LAN. Restrict access with the host firewall and use only a trusted LAN or VPN.
Do **not** configure router port forwarding or expose port `11434` directly to
the public internet. For access outside a trusted network, use a properly secured
VPN or an authenticated TLS reverse proxy.
