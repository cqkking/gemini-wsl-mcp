"""
Gemini WSL2 Remote MCP Bridge (Streamable HTTP + OAuth 2.0 + Tailscale SSH)
- Connects Gemini Web/Mobile App ("+ Custom" Connected App) directly to your WSL2
  development environment and Tailscale SSH hosts.
- Stateless MCP HTTP + disk-persisted OAuth tokens for zero-downtime restart recovery.
- Supports both Safe Mode (default: workspace jail + command allowlist) and
  Unrestricted Mode (UNRESTRICTED_MODE=true: full bash shell & multi-host SSH/SCP).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import uvicorn
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

HOST = os.environ.get("MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_PORT", "8765"))
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
WORKSPACE_ROOT = Path(os.environ.get("WORKSPACE_ROOT", str(Path.home()))).expanduser().resolve()
UNRESTRICTED_MODE = os.environ.get("UNRESTRICTED_MODE", "false").strip().lower() in ("1", "true", "yes", "on")

OAUTH_CLIENT_ID = os.environ.get("OAUTH_CLIENT_ID", "")
OAUTH_CLIENT_SECRET = os.environ.get("OAUTH_CLIENT_SECRET", "")
ADMIN_PIN = os.environ.get("ADMIN_PIN", "")

ALLOWED_REDIRECT_PREFIXES = (
    "https://oauth-redirect.googleusercontent.com/",
    "https://oauth-redirect-sandbox.googleusercontent.com/",
    "https://oauth-redirect-test.googleusercontent.com/",
)
EXTRA_REDIRECT_URI = os.environ.get("ALLOWED_REDIRECT_URI", "").strip()

STATE_DIR = Path(os.environ.get("MCP_STATE_DIR", str(Path.home() / ".config" / "gemini-wsl-mcp"))).expanduser().resolve()
STATE_DIR.mkdir(parents=True, exist_ok=True)
TOKEN_STORE_PATH = STATE_DIR / "tokens.json"
HOSTS_FILE_PATH = BASE_DIR / "hosts.json"

ACCESS_TOKEN_TTL = int(os.environ.get("MCP_ACCESS_TOKEN_TTL", str(86400 * 365)))  # default 365 days
REFRESH_TOKEN_TTL = int(os.environ.get("MCP_REFRESH_TOKEN_TTL", str(86400 * 730)))  # default 730 days
AUTH_CODE_TTL = 300             # 5 minutes
MAX_OUTPUT_CHARS = 24_000
CMD_TIMEOUT_SEC = 180

ALLOWED_DEV_TOOLS = {
    "cargo", "rustc", "rustfmt", "pytest", "python3",
    "npm", "pnpm", "node", "make", "just", "go",
}
ALLOWED_GIT_SUBCOMMANDS = {
    "status", "diff", "log", "branch", "show", "rev-parse",
    "add", "commit", "checkout", "switch", "stash", "restore",
}

AUTH_CODES: dict[str, dict[str, Any]] = {}


def _load_host_aliases() -> dict[str, dict[str, Any]]:
    """Load SSH host aliases from hosts.json (supports 'user@host' string or {'target': ..., 'port': 22})."""
    if not HOSTS_FILE_PATH.is_file():
        return {}
    try:
        raw = json.loads(HOSTS_FILE_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        parsed: dict[str, dict[str, Any]] = {}
        for k, v in raw.items():
            key = str(k).strip().lower()
            if not key or not v:
                continue
            if isinstance(v, dict) and v.get("target"):
                parsed[key] = {"target": str(v["target"]).strip(), "port": int(v.get("port", 22))}
            elif isinstance(v, str):
                parsed[key] = {"target": v.strip(), "port": 22}
        return parsed
    except Exception:
        return {}


def _resolve_ssh_target(host: str, user: str = "root", port: int = 22) -> tuple[str, int]:
    raw = host.strip()
    if "@" in raw:
        return raw, port
    aliases = _load_host_aliases()
    entry = aliases.get(raw.lower())
    if entry:
        target = entry["target"]
        resolved_port = port if port != 22 else entry.get("port", 22)
    else:
        target = raw
        resolved_port = port
    if "@" not in target and user:
        target = f"{user}@{target}"
    return target, resolved_port


# ---------------------------------------------------------------------------
# Persistent OAuth Token Store (survives crashes & systemd restarts)
# ---------------------------------------------------------------------------
def _load_tokens() -> dict[str, dict[str, Any]]:
    if not TOKEN_STORE_PATH.exists():
        return {"access_tokens": {}, "refresh_tokens": {}}
    try:
        data = json.loads(TOKEN_STORE_PATH.read_text(encoding="utf-8"))
        return {
            "access_tokens": data.get("access_tokens", {}),
            "refresh_tokens": data.get("refresh_tokens", {}),
        }
    except Exception:
        return {"access_tokens": {}, "refresh_tokens": {}}


def _save_tokens(data: dict[str, dict[str, Any]]) -> None:
    now = time.time()
    data["access_tokens"] = {k: v for k, v in data["access_tokens"].items() if v.get("exp", 0) > now}
    data["refresh_tokens"] = {k: v for k, v in data["refresh_tokens"].items() if v.get("exp", 0) > now}
    tmp_path = TOKEN_STORE_PATH.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(TOKEN_STORE_PATH)


def _issue_token_pair(client_id: str, scope: str) -> dict[str, Any]:
    now = time.time()
    access_token = secrets.token_urlsafe(48)
    refresh_token = secrets.token_urlsafe(48)
    store = _load_tokens()
    store["access_tokens"][access_token] = {
        "client_id": client_id,
        "scope": scope,
        "exp": now + ACCESS_TOKEN_TTL,
    }
    store["refresh_tokens"][refresh_token] = {
        "client_id": client_id,
        "scope": scope,
        "exp": now + REFRESH_TOKEN_TTL,
    }
    _save_tokens(store)
    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": ACCESS_TOKEN_TTL,
        "refresh_token": refresh_token,
        "scope": scope,
    }


def _verify_access_token(token: str) -> bool:
    if not token:
        return False
    store = _load_tokens()
    entry = store["access_tokens"].get(token)
    return bool(entry and entry.get("exp", 0) > time.time())


def _is_redirect_uri_allowed(uri: str) -> bool:
    if not uri:
        return False
    if EXTRA_REDIRECT_URI and uri == EXTRA_REDIRECT_URI:
        return True
    return any(uri.startswith(prefix) for prefix in ALLOWED_REDIRECT_PREFIXES)


def _base_url(request: Request) -> str:
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", f"127.0.0.1:{PORT}"))
    return f"{scheme}://{host}".rstrip("/")


# ---------------------------------------------------------------------------
# Path Resolution & Subprocess Helpers
# ---------------------------------------------------------------------------
def _safe_path(rel_path: str = ".") -> Path:
    p = Path(rel_path).expanduser()
    candidate = p.resolve() if p.is_absolute() else (WORKSPACE_ROOT / p).resolve()
    if not UNRESTRICTED_MODE and not candidate.is_relative_to(WORKSPACE_ROOT):
        raise ValueError(f"Path escapes WORKSPACE_ROOT ({WORKSPACE_ROOT}): {rel_path}")
    return candidate


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


def _run_subprocess(cmd: list[str], cwd: Path, timeout: int = CMD_TIMEOUT_SEC) -> str:
    env = os.environ.copy()
    extra_bins = [
        str(Path.home() / ".cargo" / "bin"),
        str(Path.home() / ".local" / "bin"),
        "/usr/local/go/bin",
    ]
    current_path = env.get("PATH", "")
    for b in extra_bins:
        if b not in current_path and Path(b).is_dir():
            current_path = f"{b}:{current_path}"
    env["PATH"] = current_path

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = f"exit_code: {proc.returncode}\n"
        if proc.stdout:
            out += f"--- STDOUT ---\n{proc.stdout}\n"
        if proc.stderr:
            out += f"--- STDERR ---\n{proc.stderr}\n"
        return _truncate(out)
    except subprocess.TimeoutExpired:
        return f"ERROR: Command timed out after {timeout}s: {' '.join(cmd)}"
    except FileNotFoundError:
        return f"ERROR: Executable not found in PATH: {cmd[0]}"


# ---------------------------------------------------------------------------
# FastMCP Server & Tool Definitions
# ---------------------------------------------------------------------------
_public_host = urlparse(PUBLIC_BASE_URL).hostname if PUBLIC_BASE_URL else ""
_allowed_hosts = ["127.0.0.1:*", "localhost:*"]
_allowed_origins = ["http://127.0.0.1:*", "http://localhost:*"]
if _public_host:
    _allowed_hosts.extend([_public_host, f"{_public_host}:*"])
    _allowed_origins.append(f"https://{_public_host}")
for _extra in os.environ.get("EXTRA_ALLOWED_HOSTS", "").split(","):
    _h = _extra.strip()
    if _h:
        _allowed_hosts.append(_h)
        _allowed_origins.append(f"https://{_h.split(':')[0]}")

mcp = FastMCP(
    name="gemini-wsl-mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allowed_hosts,
        allowed_origins=_allowed_origins,
    ),
)


@mcp.tool()
def list_dir(rel_path: str = ".") -> str:
    """List files and subdirectories inside the WSL2 workspace (or any path in unrestricted mode)."""
    target = _safe_path(rel_path)
    if not target.is_dir():
        return f"ERROR: Not a directory: {rel_path}"
    items = []
    for p in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        kind = "dir" if p.is_dir() else "file"
        size = p.stat().st_size if p.is_file() else 0
        items.append(f"[{kind}] {p.name}" + (f" ({size} B)" if kind == "file" else ""))
    return "\n".join(items[:200]) or "(empty directory)"


@mcp.tool()
def read_file(rel_path: str, start_line: int = 1, end_line: int = 200) -> str:
    """Read a slice of lines (1-indexed, inclusive) from a file."""
    target = _safe_path(rel_path)
    if not target.is_file():
        return f"ERROR: File not found: {rel_path}"
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, start_line)
    end = min(len(lines), max(start, end_line))
    numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)]
    header = f"# {rel_path} (lines {start}-{end} of {len(lines)})\n"
    return _truncate(header + "\n".join(numbered))


@mcp.tool()
def search_text(pattern: str, rel_path: str = ".") -> str:
    """Search for text or regex using ripgrep (or grep fallback)."""
    target = _safe_path(rel_path)
    if shutil.which("rg"):
        cmd = ["rg", "-n", "--max-count", "50", "--", pattern, str(target)]
    else:
        cmd = ["grep", "-rn", "-m", "50", "--", pattern, str(target)]
    return _run_subprocess(cmd, cwd=WORKSPACE_ROOT, timeout=30)


@mcp.tool()
def write_file(rel_path: str, content: str) -> str:
    """Create or overwrite a file."""
    target = _safe_path(rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"OK: Wrote {len(content)} chars to {rel_path}"


@mcp.tool()
def replace_in_file(rel_path: str, old_text: str, new_text: str) -> str:
    """Replace one exact occurrence of old_text with new_text in a file."""
    target = _safe_path(rel_path)
    if not target.is_file():
        return f"ERROR: File not found: {rel_path}"
    content = target.read_text(encoding="utf-8")
    count = content.count(old_text)
    if count == 0:
        return "ERROR: old_text not found in file."
    if count > 1:
        return f"ERROR: old_text matched {count} times; provide more surrounding context."
    target.write_text(content.replace(old_text, new_text, 1), encoding="utf-8")
    return f"OK: Replaced 1 occurrence in {rel_path}"


@mcp.tool()
def git_cmd(subcommand: str, args: list[str] | None = None, rel_cwd: str = ".") -> str:
    """Run a git subcommand (allowlisted in Safe Mode; unrestricted when UNRESTRICTED_MODE=true)."""
    sub = subcommand.strip()
    if not UNRESTRICTED_MODE and sub not in ALLOWED_GIT_SUBCOMMANDS:
        return f"ERROR: Disallowed git subcommand '{sub}' in Safe Mode. Allowed: {sorted(ALLOWED_GIT_SUBCOMMANDS)}"
    cwd = _safe_path(rel_cwd)
    return _run_subprocess(["git", sub] + (args or []), cwd=cwd, timeout=60)


@mcp.tool()
def run_dev_cmd(tool: str, args: list[str] | None = None, rel_cwd: str = ".") -> str:
    """Run a dev/build/test CLI tool (cargo, rustc, pytest, python3, npm, make, just, go)."""
    exe = tool.strip()
    if not UNRESTRICTED_MODE and exe not in ALLOWED_DEV_TOOLS:
        return f"ERROR: Disallowed tool '{exe}' in Safe Mode. Allowed: {sorted(ALLOWED_DEV_TOOLS)}"
    cwd = _safe_path(rel_cwd)
    if not cwd.is_dir():
        return f"ERROR: Working directory not found: {rel_cwd}"
    return _run_subprocess([exe] + (args or []), cwd=cwd, timeout=CMD_TIMEOUT_SEC)


@mcp.tool()
def wsl_shell(command: str, cwd: str = ".", timeout_sec: int = 180) -> str:
    """Run a bash -lc command directly inside WSL2 (requires UNRESTRICTED_MODE=true)."""
    if not UNRESTRICTED_MODE:
        return "ERROR: wsl_shell is disabled in Safe Mode. Set UNRESTRICTED_MODE=true in .env to enable."
    target_cwd = _safe_path(cwd)
    if not target_cwd.is_dir():
        target_cwd = WORKSPACE_ROOT
    return _run_subprocess(["bash", "-lc", command], cwd=target_cwd, timeout=min(max(timeout_sec, 5), 600))


@mcp.tool()
def list_hosts() -> str:
    """List configured SSH host aliases (from hosts.json) and optional Tailscale status if installed."""
    aliases = _load_host_aliases()
    lines = ["Configured SSH host aliases (hosts.json):"]
    if aliases:
        for k, v in sorted(aliases.items()):
            port_suffix = f" (port {v['port']})" if v.get("port", 22) != 22 else ""
            lines.append(f"  {k} -> {v['target']}{port_suffix}")
    else:
        lines.append("  (none configured yet — add entries to hosts.json)")
    lines.append("")
    if shutil.which("tailscale"):
        lines.append("Optional Tailscale status:")
        lines.append(_run_subprocess(["tailscale", "status"], cwd=WORKSPACE_ROOT, timeout=15))
    else:
        lines.append("Tailscale CLI not installed locally (optional; standard SSH works directly).")
    return "\n".join(lines)


@mcp.tool()
def ssh_exec(host: str, command: str, user: str = "root", port: int = 22, timeout_sec: int = 60) -> str:
    """Run a command on a remote host over SSH (standard SSH or Tailscale SSH; alias from hosts.json or user@host)."""
    if not UNRESTRICTED_MODE:
        aliases = _load_host_aliases()
        if host.strip().lower() not in aliases:
            return f"ERROR: Host '{host}' not in hosts.json (Safe Mode). Add it to hosts.json or set UNRESTRICTED_MODE=true."
    target, resolved_port = _resolve_ssh_target(host, user, port)
    cmd = [
        "ssh",
        "-p", str(resolved_port),
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=2",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "BatchMode=yes",
        target,
        command,
    ]
    return _run_subprocess(cmd, cwd=WORKSPACE_ROOT, timeout=min(max(timeout_sec, 5), 600))


@mcp.tool()
def scp_upload(local_path: str, host: str, remote_path: str, user: str = "root", port: int = 22) -> str:
    """Upload a file or directory to a remote host over SSH/SCP."""
    if not UNRESTRICTED_MODE:
        aliases = _load_host_aliases()
        if host.strip().lower() not in aliases:
            return f"ERROR: Host '{host}' not in hosts.json (Safe Mode)."
    target, resolved_port = _resolve_ssh_target(host, user, port)
    src_path = _safe_path(local_path)
    if not src_path.exists():
        return f"ERROR: Local path not found: {local_path}"
    cmd = [
        "scp", "-r",
        "-P", str(resolved_port),
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "BatchMode=yes",
        str(src_path),
        f"{target}:{remote_path}",
    ]
    return _run_subprocess(cmd, cwd=WORKSPACE_ROOT, timeout=300)


@mcp.tool()
def scp_download(host: str, remote_path: str, local_path: str, user: str = "root", port: int = 22) -> str:
    """Download a file or directory from a remote host over SSH/SCP."""
    if not UNRESTRICTED_MODE:
        aliases = _load_host_aliases()
        if host.strip().lower() not in aliases:
            return f"ERROR: Host '{host}' not in hosts.json (Safe Mode)."
    target, resolved_port = _resolve_ssh_target(host, user, port)
    dst_path = _safe_path(local_path)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "scp", "-r",
        "-P", str(resolved_port),
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "BatchMode=yes",
        f"{target}:{remote_path}",
        str(dst_path),
    ]
    return _run_subprocess(cmd, cwd=WORKSPACE_ROOT, timeout=300)


# ---------------------------------------------------------------------------
# OAuth 2.0 Discovery, Consent & Token Endpoints
# ---------------------------------------------------------------------------
async def health(request: Request) -> Response:
    return JSONResponse({
        "status": "ok",
        "mode": "unrestricted" if UNRESTRICTED_MODE else "safe",
        "workspace": str(WORKSPACE_ROOT),
        "workspace_exists": WORKSPACE_ROOT.is_dir(),
    })


async def oauth_protected_resource(request: Request) -> Response:
    base = _base_url(request)
    return JSONResponse({
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": ["mcp:tools"],
    })


async def oauth_authorization_server(request: Request) -> Response:
    base = _base_url(request)
    return JSONResponse({
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic"],
        "scopes_supported": ["mcp:tools"],
    })


async def oauth_authorize(request: Request) -> Response:
    if request.method == "GET":
        params = request.query_params
        client_id = params.get("client_id", "")
        redirect_uri = params.get("redirect_uri", "")
        state = params.get("state", "")
        scope = params.get("scope", "mcp:tools")
        code_challenge = params.get("code_challenge", "")
        code_challenge_method = params.get("code_challenge_method", "")

        if not hmac.compare_digest(client_id, OAUTH_CLIENT_ID):
            return HTMLResponse("<h3>Invalid client_id</h3>", status_code=400)
        if not _is_redirect_uri_allowed(redirect_uri):
            return HTMLResponse(f"<h3>Disallowed redirect_uri: {html.escape(redirect_uri)}</h3>", status_code=400)

        mode_label = "UNRESTRICTED" if UNRESTRICTED_MODE else "SAFE"
        page = f"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>Authorize Gemini WSL2 MCP</title>
<style>
:root{{color-scheme:light dark}}
body{{font-family:system-ui,-apple-system,sans-serif;max-width:460px;margin:48px auto;padding:24px;border:1px solid #d1d5db;border-radius:12px;background:#ffffff;color:#111827}}
code{{background:#f3f4f6;color:#111827;padding:2px 6px;border-radius:4px}}
input,button{{width:100%;padding:10px;margin-top:10px;box-sizing:border-box;border-radius:6px}}
input{{border:1px solid #9ca3af;background:#ffffff;color:#111827}}
button{{background:#1a73e8;color:#ffffff;border:none;cursor:pointer;font-weight:600}}
@media (prefers-color-scheme:dark){{
  html,body{{background:#0f172a;color:#f8fafc}}
  body{{border-color:#334155}}
  code{{background:#1e293b;color:#e2e8f0}}
  input{{background:#1e293b;color:#f8fafc;border-color:#475569}}
}}
</style>
</head>
<body>
  <h2>Authorize Gemini → WSL2 MCP</h2>
  <p>Workspace: <code>{html.escape(str(WORKSPACE_ROOT))}</code></p>
  <p>Security Mode: <strong>{mode_label}</strong></p>
  <form method="POST" action="/oauth/authorize">
    <input type="hidden" name="client_id" value="{html.escape(client_id)}" />
    <input type="hidden" name="redirect_uri" value="{html.escape(redirect_uri)}" />
    <input type="hidden" name="state" value="{html.escape(state)}" />
    <input type="hidden" name="scope" value="{html.escape(scope)}" />
    <input type="hidden" name="code_challenge" value="{html.escape(code_challenge)}" />
    <input type="hidden" name="code_challenge_method" value="{html.escape(code_challenge_method)}" />
    <label>Admin PIN:</label>
    <input type="password" name="pin" required autofocus />
    <button type="submit">Approve Access</button>
  </form>
</body>
</html>"""
        return HTMLResponse(page)

    form = await request.form()
    pin = str(form.get("pin", ""))
    client_id = str(form.get("client_id", ""))
    redirect_uri = str(form.get("redirect_uri", ""))
    state = str(form.get("state", ""))
    scope = str(form.get("scope", "mcp:tools"))
    code_challenge = str(form.get("code_challenge", ""))
    code_challenge_method = str(form.get("code_challenge_method", ""))

    if not hmac.compare_digest(pin, ADMIN_PIN):
        return HTMLResponse("<h3>Invalid Admin PIN</h3>", status_code=403)
    if not hmac.compare_digest(client_id, OAUTH_CLIENT_ID) or not _is_redirect_uri_allowed(redirect_uri):
        return HTMLResponse("<h3>Invalid client_id or redirect_uri</h3>", status_code=400)

    code = secrets.token_urlsafe(32)
    AUTH_CODES[code] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
        "exp": time.time() + AUTH_CODE_TTL,
    }
    sep = "&" if "?" in redirect_uri else "?"
    qs = urlencode({"code": code, **({"state": state} if state else {})})
    return RedirectResponse(f"{redirect_uri}{sep}{qs}", status_code=302)


async def oauth_token(request: Request) -> Response:
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        body = await request.json()
    else:
        form = await request.form()
        body = dict(form)

    client_id = str(body.get("client_id", ""))
    client_secret = str(body.get("client_secret", ""))
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(auth_header.split(" ", 1)[1]).decode("utf-8")
            basic_id, basic_secret = decoded.split(":", 1)
            client_id = client_id or basic_id
            client_secret = client_secret or basic_secret
        except Exception:
            return JSONResponse({"error": "invalid_client"}, status_code=401)

    if not (
        hmac.compare_digest(client_id, OAUTH_CLIENT_ID)
        and hmac.compare_digest(client_secret, OAUTH_CLIENT_SECRET)
    ):
        return JSONResponse({"error": "invalid_client"}, status_code=401)

    grant_type = str(body.get("grant_type", ""))

    if grant_type == "authorization_code":
        code = str(body.get("code", ""))
        redirect_uri = str(body.get("redirect_uri", ""))
        code_verifier = str(body.get("code_verifier", ""))

        record = AUTH_CODES.pop(code, None)
        if not record or record["exp"] < time.time():
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        if redirect_uri and record["redirect_uri"] != redirect_uri:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)

        if record.get("code_challenge"):
            digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
            computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
            if not hmac.compare_digest(computed, record["code_challenge"]):
                return JSONResponse({"error": "invalid_grant", "error_description": "PKCE mismatch"}, status_code=400)

        return JSONResponse(_issue_token_pair(client_id, record.get("scope", "mcp:tools")))

    if grant_type == "refresh_token":
        refresh_token = str(body.get("refresh_token", ""))
        store = _load_tokens()
        entry = store["refresh_tokens"].pop(refresh_token, None)
        if not entry or entry.get("exp", 0) < time.time():
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        _save_tokens(store)
        return JSONResponse(_issue_token_pair(client_id, entry.get("scope", "mcp:tools")))

    return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)


# ---------------------------------------------------------------------------
# Bearer Auth Middleware for /mcp
# ---------------------------------------------------------------------------
class MCPAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith("/mcp"):
            auth = request.headers.get("authorization", "")
            token = auth.split(" ", 1)[1].strip() if auth.lower().startswith("bearer ") else ""
            if not _verify_access_token(token):
                base = _base_url(request)
                return JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={
                        "WWW-Authenticate": f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource"'
                    },
                )
        return await call_next(request)


# ---------------------------------------------------------------------------
# ASGI App Assembly
# ---------------------------------------------------------------------------
mcp_http_app = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app: Starlette):
    async with mcp.session_manager.run():
        yield


app = Starlette(
    routes=[
        Route("/health", health, methods=["GET"]),
        Route("/.well-known/oauth-protected-resource", oauth_protected_resource, methods=["GET"]),
        Route("/.well-known/oauth-protected-resource/mcp", oauth_protected_resource, methods=["GET"]),
        Route("/.well-known/oauth-authorization-server", oauth_authorization_server, methods=["GET"]),
        Route("/oauth/authorize", oauth_authorize, methods=["GET", "POST"]),
        Route("/oauth/token", oauth_token, methods=["POST"]),
        Mount("/", app=mcp_http_app),
    ],
    lifespan=lifespan,
)
app.add_middleware(MCPAuthMiddleware)


if __name__ == "__main__":
    if "--stdio" in sys.argv:
        mcp.run(transport="stdio")
        raise SystemExit(0)
    if not (OAUTH_CLIENT_ID and OAUTH_CLIENT_SECRET and ADMIN_PIN):
        raise SystemExit("ERROR: OAUTH_CLIENT_ID, OAUTH_CLIENT_SECRET, and ADMIN_PIN must be set in .env")
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
