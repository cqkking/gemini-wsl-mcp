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
from typing import Annotated, Any
from urllib.parse import urlencode, urlparse

import uvicorn
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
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
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://platform.openai.com/apps-manage/oauth",
)
EXTRA_REDIRECT_URIS = {
    u.strip()
    for u in os.environ.get("ALLOWED_REDIRECT_URI", "").split(",")
    if u.strip()
}
MAX_DCR_CLIENTS = 64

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
        return {"access_tokens": {}, "refresh_tokens": {}, "clients": {}}
    try:
        data = json.loads(TOKEN_STORE_PATH.read_text(encoding="utf-8"))
        return {
            "access_tokens": data.get("access_tokens", {}),
            "refresh_tokens": data.get("refresh_tokens", {}),
            "clients": data.get("clients", {}),
        }
    except Exception:
        return {"access_tokens": {}, "refresh_tokens": {}, "clients": {}}


def _save_tokens(data: dict[str, dict[str, Any]]) -> None:
    now = time.time()
    data["access_tokens"] = {k: v for k, v in data.get("access_tokens", {}).items() if v.get("exp", 0) > now}
    data["refresh_tokens"] = {k: v for k, v in data.get("refresh_tokens", {}).items() if v.get("exp", 0) > now}
    clients = data.get("clients", {})
    if len(clients) > MAX_DCR_CLIENTS:
        sorted_ids = sorted(clients, key=lambda cid: clients[cid].get("created_at", 0))
        for cid in sorted_ids[:-MAX_DCR_CLIENTS]:
            clients.pop(cid, None)
    data["clients"] = clients
    tmp_path = TOKEN_STORE_PATH.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(TOKEN_STORE_PATH)


def _get_registered_client(client_id: str) -> dict[str, Any] | None:
    if not client_id:
        return None
    if OAUTH_CLIENT_ID and hmac.compare_digest(client_id, OAUTH_CLIENT_ID):
        return {
            "client_id": OAUTH_CLIENT_ID,
            "client_secret": OAUTH_CLIENT_SECRET,
            "token_endpoint_auth_method": "client_secret_post",
            "is_static": True,
        }
    store = _load_tokens()
    return store.get("clients", {}).get(client_id)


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
    if uri in EXTRA_REDIRECT_URIS:
        return True
    if any(uri.startswith(prefix) for prefix in ALLOWED_REDIRECT_PREFIXES):
        return True
    parsed = urlparse(uri)
    if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"):
        return True
    return False


def _base_url(request: Request) -> str:
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", f"127.0.0.1:{PORT}"))
    return f"{scheme}://{host}".rstrip("/")


# ---------------------------------------------------------------------------
# Path Resolution & Subprocess Helpers
# ---------------------------------------------------------------------------
SENSITIVE_DIR_NAMES = {".ssh", ".aws", ".gnupg"}
SENSITIVE_FILE_SUFFIXES = {".key", ".pem", ".p12", ".pfx"}
SENSITIVE_FILE_NAMES = {"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "tokens.json"}
ALLOWED_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}


def _is_sensitive_path(candidate: Path) -> bool:
    parts_lower = [part.lower() for part in candidate.parts]
    if any(part in SENSITIVE_DIR_NAMES for part in parts_lower):
        return True
    name = candidate.name.lower()
    if name in SENSITIVE_FILE_NAMES:
        return True
    if candidate.suffix.lower() in SENSITIVE_FILE_SUFFIXES:
        return True
    if (name == ".env" or name.startswith(".env.")) and name not in ALLOWED_ENV_TEMPLATES:
        return True
    return False


def _safe_path(rel_path: str = ".") -> Path:
    p = Path(rel_path).expanduser()
    candidate = p.resolve() if p.is_absolute() else (WORKSPACE_ROOT / p).resolve()
    if not UNRESTRICTED_MODE:
        if not candidate.is_relative_to(WORKSPACE_ROOT):
            raise ValueError(f"Path escapes WORKSPACE_ROOT ({WORKSPACE_ROOT}): {rel_path}")
        if _is_sensitive_path(candidate):
            raise ValueError(
                f"Access to sensitive path is blocked in Safe Mode: {rel_path}"
            )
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


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def list_dir(
    rel_path: Annotated[
        str,
        Field(
            description=(
                "Directory path relative to WORKSPACE_ROOT (defaults to '.'), "
                "or an absolute path when UNRESTRICTED_MODE=true."
            )
        ),
    ] = ".",
) -> str:
    """List immediate files and subdirectories in a local directory (non-recursive, includes dotfiles, sorted directories-first, capped at 200 entries).

    Use this to explore directory layout; use `search_text` to search file contents, `read_file` to inspect a file,
    or `wsl_shell` for recursive listings. Read-only and non-destructive; returns an error string if the path is not
    a directory or escapes WORKSPACE_ROOT in Safe Mode.
    """
    target = _safe_path(rel_path)
    if not target.is_dir():
        return f"ERROR: Not a directory: {rel_path}"
    items = []
    for p in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        kind = "dir" if p.is_dir() else "file"
        size = p.stat().st_size if p.is_file() else 0
        items.append(f"[{kind}] {p.name}" + (f" ({size} B)" if kind == "file" else ""))
    return "\n".join(items[:200]) or "(empty directory)"


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def read_file(
    rel_path: Annotated[
        str,
        Field(
            description=(
                "File path relative to WORKSPACE_ROOT, or an absolute path when UNRESTRICTED_MODE=true."
            )
        ),
    ],
    start_line: Annotated[
        int,
        Field(description="1-indexed first line to read (inclusive; values < 1 are clamped to 1)."),
    ] = 1,
    end_line: Annotated[
        int,
        Field(description="1-indexed last line to read (inclusive; clamped to total file lines)."),
    ] = 200,
) -> str:
    """Read a 1-indexed inclusive line range from a local UTF-8 text file (output truncated at 24,000 chars).

    Use this to inspect code or logs before editing with `replace_in_file`; use `list_dir` to browse directories
    or `search_text` to find matching lines first. Read-only; returns an error if the file does not exist or escapes
    WORKSPACE_ROOT in Safe Mode.
    """
    target = _safe_path(rel_path)
    if not target.is_file():
        return f"ERROR: File not found: {rel_path}"
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, start_line)
    end = min(len(lines), max(start, end_line))
    numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)]
    header = f"# {rel_path} (lines {start}-{end} of {len(lines)})\n"
    return _truncate(header + "\n".join(numbered))


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def search_text(
    pattern: Annotated[
        str,
        Field(description="Literal string or regular expression pattern passed to ripgrep (or grep fallback)."),
    ],
    rel_path: Annotated[
        str,
        Field(
            description=(
                "File or directory path relative to WORKSPACE_ROOT to search recursively (defaults to '.'), "
                "or an absolute path when UNRESTRICTED_MODE=true."
            )
        ),
    ] = ".",
) -> str:
    """Recursively search local files for a text or regex pattern using ripgrep (or grep fallback), capped at 50 matches per file (30s timeout).

    Use this to locate symbols or strings before calling `read_file`; use `list_dir` to browse directory names.
    Read-only; output is truncated at 24,000 characters.
    """
    target = _safe_path(rel_path)
    if shutil.which("rg"):
        cmd = ["rg", "-n", "--max-count", "50"]
        if not UNRESTRICTED_MODE:
            cmd.extend([
                "--glob", "!.ssh/**",
                "--glob", "!.aws/**",
                "--glob", "!.gnupg/**",
                "--glob", "!.env",
                "--glob", "!.env.*",
                "--glob", ".env.example",
                "--glob", ".env.sample",
                "--glob", ".env.template",
                "--glob", "!*.key",
                "--glob", "!*.pem",
                "--glob", "!*.p12",
                "--glob", "!*.pfx",
                "--glob", "!tokens.json",
            ])
        cmd.extend(["--", pattern, str(target)])
    else:
        cmd = ["grep", "-rn", "-m", "50"]
        if not UNRESTRICTED_MODE:
            cmd.extend([
                "--exclude-dir=.ssh",
                "--exclude-dir=.aws",
                "--exclude-dir=.gnupg",
                "--exclude=.env",
                "--exclude=.env.local",
                "--exclude=.env.production",
                "--exclude=*.key",
                "--exclude=*.pem",
                "--exclude=*.p12",
                "--exclude=*.pfx",
                "--exclude=tokens.json",
            ])
        cmd.extend(["--", pattern, str(target)])
    return _run_subprocess(cmd, cwd=WORKSPACE_ROOT, timeout=30)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def write_file(
    rel_path: Annotated[
        str,
        Field(
            description=(
                "Destination file path relative to WORKSPACE_ROOT, or an absolute path when UNRESTRICTED_MODE=true. "
                "Missing parent directories are created automatically."
            )
        ),
    ],
    content: Annotated[
        str,
        Field(description="Complete UTF-8 text content to write; replaces the entire existing file if it already exists."),
    ],
) -> str:
    """Create a new local UTF-8 text file or irreversibly overwrite an existing file in full (auto-creating parent directories).

    Use this only for creating new files or full-file rewrites; prefer `replace_in_file` for targeted edits to
    existing files, and `scp_upload` for remote hosts. Non-atomic full overwrite; raises an error if the path escapes
    WORKSPACE_ROOT in Safe Mode.
    """
    target = _safe_path(rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"OK: Wrote {len(content)} chars to {rel_path}"


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=False,
    )
)
def replace_in_file(
    rel_path: Annotated[
        str,
        Field(
            description=(
                "Existing file path relative to WORKSPACE_ROOT, or an absolute path when UNRESTRICTED_MODE=true."
            )
        ),
    ],
    old_text: Annotated[
        str,
        Field(description="Exact literal (non-regex) substring to replace; must match uniquely once in the file."),
    ],
    new_text: Annotated[
        str,
        Field(description="Exact literal replacement text substituted for `old_text`."),
    ],
) -> str:
    """Replace one exact literal (non-regex) occurrence of `old_text` with `new_text` in an existing local UTF-8 file.

    Prefer this over `write_file` for surgical edits to existing files; use `write_file` to create new files or rewrite
    an entire file. Does not create missing files and leaves the file untouched with an error if `old_text` matches
    0 times or more than once (provide more surrounding context to disambiguate).
    """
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


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=False,
    )
)
def git_cmd(
    subcommand: Annotated[
        str,
        Field(
            description=(
                "Git subcommand to run (e.g. 'status', 'diff', 'log', 'commit'). "
                "Strictly restricted to the Safe Mode allowlist unless UNRESTRICTED_MODE=true."
            )
        ),
    ],
    args: Annotated[
        list[str] | None,
        Field(description="Optional list of argument strings passed verbatim after the git subcommand (no shell expansion)."),
    ] = None,
    rel_cwd: Annotated[
        str,
        Field(
            description=(
                "Repository working directory relative to WORKSPACE_ROOT (defaults to '.'), "
                "or an absolute path when UNRESTRICTED_MODE=true."
            )
        ),
    ] = ".",
) -> str:
    """Run a local `git` subcommand directly without a shell (blocking, 60s timeout, output truncated at 24,000 chars).

    Use this instead of `wsl_shell` or `run_dev_cmd` for Git operations. In Safe Mode only allowlisted subcommands
    (status, diff, log, branch, show, rev-parse, add, commit, checkout, switch, stash, restore) are allowed; all
    subcommands are permitted when UNRESTRICTED_MODE=true.
    """
    sub = subcommand.strip()
    if not UNRESTRICTED_MODE and sub not in ALLOWED_GIT_SUBCOMMANDS:
        return f"ERROR: Disallowed git subcommand '{sub}' in Safe Mode. Allowed: {sorted(ALLOWED_GIT_SUBCOMMANDS)}"
    cwd = _safe_path(rel_cwd)
    return _run_subprocess(["git", sub] + (args or []), cwd=cwd, timeout=60)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=False,
    )
)
def run_dev_cmd(
    tool: Annotated[
        str,
        Field(
            description=(
                "Executable name to run. Strictly restricted in Safe Mode to the allowlist: "
                "cargo, rustc, rustfmt, pytest, python3, npm, pnpm, node, make, just, go "
                "(any binary is allowed when UNRESTRICTED_MODE=true)."
            )
        ),
    ],
    args: Annotated[
        list[str] | None,
        Field(description="Optional list of CLI argument strings passed verbatim to the executable (no shell expansion)."),
    ] = None,
    rel_cwd: Annotated[
        str,
        Field(
            description=(
                "Working directory relative to WORKSPACE_ROOT (defaults to '.'), "
                "or an absolute path when UNRESTRICTED_MODE=true."
            )
        ),
    ] = ".",
) -> str:
    """Run a local build, test, or package-manager CLI directly without a shell (blocking, 180s timeout, output truncated at 24,000 chars).

    In Safe Mode `tool` is strictly enforced against the allowlist (cargo, rustc, rustfmt, pytest, python3, npm, pnpm,
    node, make, just, go); any executable is permitted when UNRESTRICTED_MODE=true. Use `git_cmd` for Git, `wsl_shell`
    for shell pipelines or arbitrary commands, and `ssh_exec` for remote hosts.
    """
    exe = tool.strip()
    if not UNRESTRICTED_MODE and exe not in ALLOWED_DEV_TOOLS:
        return f"ERROR: Disallowed tool '{exe}' in Safe Mode. Allowed: {sorted(ALLOWED_DEV_TOOLS)}"
    cwd = _safe_path(rel_cwd)
    if not cwd.is_dir():
        return f"ERROR: Working directory not found: {rel_cwd}"
    return _run_subprocess([exe] + (args or []), cwd=cwd, timeout=CMD_TIMEOUT_SEC)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=True,
    )
)
def wsl_shell(
    command: Annotated[
        str,
        Field(description="Shell command string executed via `bash -lc` on the local WSL2/Linux host."),
    ],
    cwd: Annotated[
        str,
        Field(
            description=(
                "Working directory relative to WORKSPACE_ROOT (defaults to '.') or an absolute path; "
                "falls back to WORKSPACE_ROOT if the directory does not exist."
            )
        ),
    ] = ".",
    timeout_sec: Annotated[
        int,
        Field(description="Execution timeout in seconds, clamped to [5, 600] (defaults to 180)."),
    ] = 180,
) -> str:
    """Run an arbitrary `bash -lc` command on the local WSL2/Linux host (requires UNRESTRICTED_MODE=true; blocking, output truncated at 24,000 chars).

    Disabled in Safe Mode. Prefer specialized tools (`read_file`, `search_text`, `git_cmd`, `run_dev_cmd`) for routine
    workspace tasks and `ssh_exec` for remote hosts. Arbitrary commands may irreversibly modify local state.
    """
    if not UNRESTRICTED_MODE:
        return "ERROR: wsl_shell is disabled in Safe Mode. Set UNRESTRICTED_MODE=true in .env to enable."
    target_cwd = _safe_path(cwd)
    if not target_cwd.is_dir():
        target_cwd = WORKSPACE_ROOT
    return _run_subprocess(["bash", "-lc", command], cwd=target_cwd, timeout=min(max(timeout_sec, 5), 600))


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def list_hosts() -> str:
    """List configured SSH host aliases from `hosts.json` and optional local Tailscale status if installed.

    Read-only. Call this first to discover valid host aliases and custom ports before invoking `ssh_exec`,
    `scp_upload`, or `scp_download`.
    """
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


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=True,
    )
)
def ssh_exec(
    host: Annotated[
        str,
        Field(
            description=(
                "Host alias from `hosts.json` (required in Safe Mode; call `list_hosts` to inspect), "
                "or a hostname, IP, or `user@host` target when UNRESTRICTED_MODE=true."
            )
        ),
    ],
    command: Annotated[
        str,
        Field(description="Remote shell command string to execute on the target host."),
    ],
    user: Annotated[
        str,
        Field(
            description=(
                "SSH login username used only when `host` is not a `hosts.json` alias and omits `user@` "
                "(defaults to 'root')."
            )
        ),
    ] = "root",
    port: Annotated[
        int,
        Field(description="SSH TCP port used unless overridden by the `hosts.json` alias entry (defaults to 22)."),
    ] = 22,
    timeout_sec: Annotated[
        int,
        Field(description="Command timeout in seconds, clamped to [5, 600] (defaults to 60; SSH connect timeout is 10s)."),
    ] = 60,
) -> str:
    """Execute a command on a remote host over non-interactive SSH (standard SSH keys or Tailscale SSH; blocking, returns exit code and stdout/stderr truncated at 24,000 chars).

    Requires passwordless SSH key or Tailscale SSH authentication (`BatchMode=yes`). In Safe Mode only aliases defined
    in `hosts.json` are permitted (call `list_hosts` first). Use `wsl_shell` for local commands and
    `scp_upload`/`scp_download` for file transfers; arbitrary remote commands may modify or damage remote state.
    """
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


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=True,
        openWorldHint=True,
    )
)
def scp_upload(
    local_path: Annotated[
        str,
        Field(
            description=(
                "Local source file or directory path relative to WORKSPACE_ROOT "
                "(or an absolute path when UNRESTRICTED_MODE=true)."
            )
        ),
    ],
    host: Annotated[
        str,
        Field(
            description=(
                "Host alias from `hosts.json` (required in Safe Mode; call `list_hosts` to inspect), "
                "or a hostname, IP, or `user@host` target when UNRESTRICTED_MODE=true."
            )
        ),
    ],
    remote_path: Annotated[
        str,
        Field(
            description=(
                "Destination file or directory path on the remote host; existing remote files at this path are overwritten."
            )
        ),
    ],
    user: Annotated[
        str,
        Field(
            description=(
                "SSH login username used only when `host` is not a `hosts.json` alias and omits `user@` "
                "(defaults to 'root')."
            )
        ),
    ] = "root",
    port: Annotated[
        int,
        Field(description="SSH TCP port used unless overridden by the `hosts.json` alias entry (defaults to 22)."),
    ] = 22,
) -> str:
    """Recursively upload a local file or directory to a remote host via non-interactive `scp -r` (300s timeout, overwrites existing remote files).

    Requires passwordless SSH key or Tailscale SSH authentication (`BatchMode=yes`). In Safe Mode `host` must be an
    alias in `hosts.json` (call `list_hosts` first). Use `scp_download` to pull files from a remote host, `write_file`
    for local files, and `ssh_exec` to run remote commands.
    """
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


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=True,
        openWorldHint=True,
    )
)
def scp_download(
    host: Annotated[
        str,
        Field(
            description=(
                "Host alias from `hosts.json` (required in Safe Mode; call `list_hosts` to inspect), "
                "or a hostname, IP, or `user@host` target when UNRESTRICTED_MODE=true."
            )
        ),
    ],
    remote_path: Annotated[
        str,
        Field(description="Source file or directory path on the remote host passed verbatim to `scp -r`."),
    ],
    local_path: Annotated[
        str,
        Field(
            description=(
                "Local destination file or directory path relative to WORKSPACE_ROOT "
                "(or absolute when UNRESTRICTED_MODE=true). Parent directories are auto-created and existing files may be overwritten."
            )
        ),
    ],
    user: Annotated[
        str,
        Field(
            description=(
                "SSH login username used only when `host` is not a `hosts.json` alias and omits `user@` "
                "(defaults to 'root')."
            )
        ),
    ] = "root",
    port: Annotated[
        int,
        Field(description="SSH TCP port used unless overridden by the `hosts.json` alias entry (defaults to 22)."),
    ] = 22,
) -> str:
    """Recursively download a file or directory from a remote host to the local machine via non-interactive `scp -r` (300s timeout, overwrites existing local files).

    Requires passwordless SSH key or Tailscale SSH authentication (`BatchMode=yes`). Auto-creates local parent
    directories. In Safe Mode `host` must be an alias in `hosts.json` (call `list_hosts` first). Use `scp_upload` to
    push files, `read_file` for local files, and `ssh_exec` for remote commands.
    """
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
        "registration_endpoint": f"{base}/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
        "scopes_supported": ["mcp:tools"],
    })


async def oauth_register(request: Request) -> Response:
    """RFC 7591 Dynamic Client Registration for Claude, ChatGPT Connectors, and mcp-remote."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)

    redirect_uris = body.get("redirect_uris")
    if not isinstance(redirect_uris, list) or not redirect_uris or not all(
        isinstance(u, str) and _is_redirect_uri_allowed(u) for u in redirect_uris
    ):
        return JSONResponse(
            {"error": "invalid_redirect_uri", "error_description": "All redirect_uris must be allowlisted."},
            status_code=400,
        )

    auth_method = str(body.get("token_endpoint_auth_method", "none"))
    if auth_method not in ("none", "client_secret_post", "client_secret_basic"):
        return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)

    client_id = f"dcr-{secrets.token_urlsafe(16)}"
    client_secret = "" if auth_method == "none" else secrets.token_urlsafe(32)
    client_name = str(body.get("client_name", "MCP Client"))[:120]
    now = int(time.time())

    record: dict[str, Any] = {
        "client_id": client_id,
        "client_name": client_name,
        "redirect_uris": redirect_uris,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": auth_method,
        "client_id_issued_at": now,
        "created_at": now,
    }
    if client_secret:
        record["client_secret"] = client_secret
        record["client_secret_expires_at"] = 0

    store = _load_tokens()
    store["clients"][client_id] = record
    _save_tokens(store)

    resp = {k: v for k, v in record.items() if k != "created_at"}
    return JSONResponse(resp, status_code=201)


async def oauth_authorize(request: Request) -> Response:
    if request.method == "GET":
        params = request.query_params
        client_id = params.get("client_id", "")
        redirect_uri = params.get("redirect_uri", "")
        state = params.get("state", "")
        scope = params.get("scope", "mcp:tools")
        code_challenge = params.get("code_challenge", "")
        code_challenge_method = params.get("code_challenge_method", "")

        client = _get_registered_client(client_id)
        if not client:
            return HTMLResponse("<h3>Invalid client_id</h3>", status_code=400)
        if not _is_redirect_uri_allowed(redirect_uri):
            return HTMLResponse(f"<h3>Disallowed redirect_uri: {html.escape(redirect_uri)}</h3>", status_code=400)
        if not client.get("is_static") and redirect_uri not in client.get("redirect_uris", []):
            return HTMLResponse("<h3>redirect_uri not registered for this client</h3>", status_code=400)
        if client.get("token_endpoint_auth_method") == "none" and not code_challenge:
            return HTMLResponse("<h3>PKCE code_challenge required for public clients</h3>", status_code=400)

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
    client = _get_registered_client(client_id)
    if not client or not _is_redirect_uri_allowed(redirect_uri):
        return HTMLResponse("<h3>Invalid client_id or redirect_uri</h3>", status_code=400)
    if not client.get("is_static") and redirect_uri not in client.get("redirect_uris", []):
        return HTMLResponse("<h3>redirect_uri not registered for this client</h3>", status_code=400)
    if client.get("token_endpoint_auth_method") == "none" and not code_challenge:
        return HTMLResponse("<h3>PKCE code_challenge required for public clients</h3>", status_code=400)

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

    client = _get_registered_client(client_id)
    if not client:
        return JSONResponse({"error": "invalid_client"}, status_code=401)
    if client.get("token_endpoint_auth_method") != "none":
        expected_secret = str(client.get("client_secret", ""))
        if not expected_secret or not hmac.compare_digest(client_secret, expected_secret):
            return JSONResponse({"error": "invalid_client"}, status_code=401)

    grant_type = str(body.get("grant_type", ""))

    if grant_type == "authorization_code":
        code = str(body.get("code", ""))
        redirect_uri = str(body.get("redirect_uri", ""))
        code_verifier = str(body.get("code_verifier", ""))

        record = AUTH_CODES.pop(code, None)
        if not record or record["exp"] < time.time():
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        if record["client_id"] != client_id:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        if redirect_uri and record["redirect_uri"] != redirect_uri:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        if client.get("token_endpoint_auth_method") == "none" and not record.get("code_challenge"):
            return JSONResponse({"error": "invalid_grant", "error_description": "PKCE required"}, status_code=400)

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
        if not entry or entry.get("exp", 0) < time.time() or entry.get("client_id") != client_id:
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
        Route("/oauth/register", oauth_register, methods=["POST"]),
        Route("/oauth/authorize", oauth_authorize, methods=["GET", "POST"]),
        Route("/oauth/token", oauth_token, methods=["POST"]),
        Mount("/", app=mcp_http_app),
    ],
    lifespan=lifespan,
)
app.add_middleware(MCPAuthMiddleware)


def main() -> None:
    if "--stdio" in sys.argv:
        mcp.run(transport="stdio")
        raise SystemExit(0)
    if not (OAUTH_CLIENT_ID and OAUTH_CLIENT_SECRET and ADMIN_PIN):
        raise SystemExit("ERROR: OAUTH_CLIENT_ID, OAUTH_CLIENT_SECRET, and ADMIN_PIN must be set in .env")
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
