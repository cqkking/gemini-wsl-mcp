# Expose via Cloudflare Tunnel (Tailscale Alternative)

If you don't use Tailscale and don't have a public IP (e.g. WSL2, home lab, behind CGNAT), you can expose `127.0.0.1:8765` with Cloudflare Tunnel:

## Option A: Quick temporary URL (for testing)

```bash
cloudflared tunnel --url http://127.0.0.1:8765
```

Copy the generated `https://*.trycloudflare.com` URL into `.env` (`PUBLIC_BASE_URL=...`) and restart `gemini-wsl-mcp.service`.

## Option B: Persistent Named Tunnel (recommended)

```bash
cloudflared tunnel login
cloudflared tunnel create gemini-mcp
cloudflared tunnel route dns gemini-mcp mcp.yourdomain.com
```

Create `~/.cloudflared/config.yml`:

```yaml
tunnel: gemini-mcp
credentials-file: /home/<user>/.cloudflared/<TUNNEL_ID>.json

ingress:
  - hostname: mcp.yourdomain.com
    service: http://127.0.0.1:8765
  - service: http_status:404
```

Install as a systemd service:

```bash
sudo cloudflared service install
sudo systemctl enable --now cloudflared
```
