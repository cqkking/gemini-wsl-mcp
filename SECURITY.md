# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| `v1.0.x` (`main`) | Yes |

## Reporting a Vulnerability

If you discover a security vulnerability in `gemini-wsl-mcp` (such as OAuth/PKCE bypass, path traversal out of `WORKSPACE_ROOT`, shell injection in Safe Mode, or host header validation issues), **please do not open a public GitHub Issue**.

Instead, report it privately via [GitHub Security Advisories](https://github.com/cqkking/gemini-wsl-mcp/security/advisories/new). Please include:
- A clear description of the issue and affected component (`server.py`, `install.sh`, deployment template, etc.)
- Steps to reproduce or a minimal proof of concept
- Any suggested mitigation

We aim to acknowledge reports within 48 hours and release a patched version as quickly as possible.

## Deployment Hardening Checklist

Because `gemini-wsl-mcp` bridges a cloud MCP client to your local WSL2/Linux environment over HTTPS, follow these minimum hardening practices:

1. **Keep Safe Mode enabled (`UNRESTRICTED_MODE=false`)** unless you explicitly need raw shell access — Safe Mode enforces `WORKSPACE_ROOT` containment, `shell=False` command allowlists, and blocks access/search on sensitive paths (`.ssh`, `.aws`, `.gnupg`, `.env*`, `*.key`, `*.pem`, `tokens.json`; template files like `.env.example` remain readable).
2. **Restrict `WORKSPACE_ROOT`** to a dedicated project directory (never `/`, `/home`, or `~/.ssh`).
3. **Lock down Tailscale SSH ACLs** so the WSL2 bridge node can only reach explicitly tagged target hosts and non-root users.
4. **Disable public ingress when idle** (e.g. `tailscale funnel off`) if you only use the bridge intermittently.
