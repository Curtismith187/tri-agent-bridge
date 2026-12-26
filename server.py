"""Zero-dependency local MCP stdio bridge for Antigravity, Claude Code, and Grok Build.

Subscription-only by design:
- Strips API key env vars (ANTHROPIC_API_KEY, XAI_API_KEY, GROK_API_KEY, GEMINI_API_KEY, etc.)
  so all 3 CLIs strictly use their logged-in subscription sessions.
- Enforces TRI_AGENT_DEPTH=1 anti-loop guard to prevent infinite agent ping-pong.
- Defaults to read-only (`plan` mode) with tight timeouts and output truncation to protect
  both subscription quota and caller context windows.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Any

SERVER_NAME = "tri-agent-bridge"
SERVER_VERSION = "1.2.1"
PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18"}

DEFAULT_CLAUDE_MODEL = os.environ.get("TRI_AGENT_CLAUDE_MODEL", "claude-opus-5-5").strip()
DEFAULT_GROK_MODEL = os.environ.get("TRI_AGENT_GROK_MODEL", "grok-4.7").strip()


def _candidate_paths(env_var: str, cli_name: str, rel_paths: list[str]) -> list[str]:
    candidates: list[str] = []
    override = os.environ.get(env_var, "").strip()
    if override:
        candidates.append(override)
    which_hit = shutil.which(cli_name)
    if which_hit:
        candidates.append(which_hit)
    home = os.path.expanduser("~")
    for rel in rel_paths:
        candidates.append(os.path.join(home, rel))
    if os.name != "nt":
        candidates.extend([f"/usr/local/bin/{cli_name}", f"/usr/bin/{cli_name}"])
    return candidates


def _discover_bin(env_var: str, cli_name: str, rel_paths: list[str]) -> str | None:
    for path in _candidate_paths(env_var, cli_name, rel_paths):
        if path and os.path.isfile(path):
            return path
    return None


def _get_claude_bin() -> str | None:
    return _discover_bin(
        "TRI_AGENT_CLAUDE_BIN",
        "claude",
        [
            os.path.join(".local", "bin", "claude.exe"),
            os.path.join(".local", "bin", "claude"),
            os.path.join(".claude", "local", "claude.exe"),
            os.path.join(".claude", "local", "claude"),
        ],
    )


def _get_grok_bin() -> str | None:
    return _discover_bin(
        "TRI_AGENT_GROK_BIN",
        "grok",
        [
            os.path.join(".grok", "bin", "grok.exe"),
            os.path.join(".grok", "bin", "grok"),
            os.path.join(".local", "bin", "grok.exe"),
            os.path.join(".local", "bin", "grok"),
        ],
    )


def _get_agy_bin() -> str | None:
    return _discover_bin(
        "TRI_AGENT_AGY_BIN",
        "agy",
        [
            os.path.join("AppData", "Local", "agy", "bin", "agy.exe"),
            os.path.join(".local", "bin", "agy.exe"),
            os.path.join(".local", "bin", "agy"),
        ],
    )

STRIPPED_API_KEY_VARS = {
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "XAI_API_KEY",
    "GROK_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
}

DEFAULT_TIMEOUT_SEC = 150
MAX_TIMEOUT_SEC = 300
MAX_OUTPUT_CHARS = 12000


def _parse_int(raw: Any, default: int) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _resolve_bin(found: str | None, env_var: str, fallback_name: str) -> str:
    if found and os.path.isfile(found):
        return found
    raise FileNotFoundError(
        f"'{fallback_name}' CLI not found on PATH or standard user locations. "
        f"Install it or set {env_var} to its full path."
    )


def _subscription_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() not in STRIPPED_API_KEY_VARS
    }
    depth = _parse_int(env.get("TRI_AGENT_DEPTH"), 0)
    env["TRI_AGENT_DEPTH"] = str(depth + 1)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _check_depth_guard() -> str | None:
    depth = _parse_int(os.environ.get("TRI_AGENT_DEPTH"), 0)
    if depth >= 1:
        return (
            "Blocked recursive tri-agent bridge call (TRI_AGENT_DEPTH="
            f"{depth}). Return your answer directly instead of calling another agent."
        )
    return None


def _wrap_prompt(prompt: str, concise: bool) -> str:
    clean = prompt.strip()
    if not concise:
        return clean
    return (
        "You are being consulted via the local Tri-Agent MCP bridge. "
        "Reply directly, concisely, and factually (avoid filler or huge file dumps).\n\n"
        f"{clean}"
    )


def _clamp_timeout(raw: Any) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SEC
    return max(15, min(MAX_TIMEOUT_SEC, val))


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n... [truncated {len(text) - limit} chars to preserve context]"


def _format_json_receipt(
    cli_name: str,
    raw_stdout: str,
    requested_model: str,
) -> tuple[str, bool]:
    """Parses CLI `--output-format json` payload and prepends a verified receipt header."""
    data: dict[str, Any] | None = None
    try:
        parsed = json.loads(raw_stdout)
        if isinstance(parsed, dict):
            data = parsed
    except Exception:
        start = raw_stdout.find("{")
        end = raw_stdout.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(raw_stdout[start : end + 1])
                if isinstance(parsed, dict):
                    data = parsed
            except Exception:
                data = None

    if data is None:
        return raw_stdout, False

    text = str(data.get("result") or data.get("text") or "").strip()
    is_error = bool(data.get("is_error", False))

    model_usage = data.get("modelUsage") or {}
    models: list[str] = []
    if isinstance(model_usage, dict):
        for key, val in model_usage.items():
            if isinstance(val, dict) and val.get("canonicalModel"):
                models.append(str(val["canonicalModel"]))
            else:
                models.append(str(key))
    if not models and requested_model:
        models.append(requested_model)

    segments = [f"VERIFIED {cli_name}"]
    if models:
        segments.append(f"model={','.join(models)}")

    usage = data.get("usage") or {}
    if isinstance(usage, dict):
        in_tok = usage.get("input_tokens")
        out_tok = usage.get("output_tokens")
        if in_tok is not None or out_tok is not None:
            cache_r = usage.get("cache_read_input_tokens", 0) or 0
            cache_w = usage.get("cache_creation_input_tokens", 0) or 0
            segments.append(
                f"tokens={in_tok if in_tok is not None else 0}in/"
                f"{out_tok if out_tok is not None else 0}out "
                f"(cache={cache_r}r/{cache_w}w)"
            )

    duration_ms = data.get("duration_ms")
    if isinstance(duration_ms, (int, float)):
        segments.append(f"{duration_ms / 1000:.1f}s")

    session_id = str(data.get("session_id") or data.get("sessionId") or "")
    if session_id:
        segments.append(f"session={session_id}")

    req_id = str(data.get("uuid") or data.get("request_id") or data.get("requestId") or "")[:8]
    if req_id:
        segments.append(f"req={req_id}")

    header = "[" + " | ".join(segments) + "]"
    body = text if text else "(no output)"
    return f"{header}\n\n{body}", is_error


def _run_cli(
    cmd: list[str],
    *,
    cwd: str | None,
    timeout_sec: int,
    stdin_text: str | None = None,
    parse_json_receipt: bool = False,
    requested_model: str = "",
) -> dict[str, Any]:
    work_dir = cwd if (cwd and os.path.isdir(cwd)) else os.getcwd()
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_text,
            cwd=work_dir,
            env=_subscription_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return {
            "isError": True,
            "content": [
                {
                    "type": "text",
                    "text": f"Timed out after {timeout_sec}s running: {os.path.basename(cmd[0])}",
                }
            ],
        }
    except Exception as exc:
        return {
            "isError": True,
            "content": [{"type": "text", "text": f"Failed to launch CLI: {exc}"}],
        }

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()

    if proc.returncode != 0:
        detail = stderr or stdout or f"exit code {proc.returncode}"
        return {
            "isError": True,
            "content": [
                {
                    "type": "text",
                    "text": _truncate(
                        f"{os.path.basename(cmd[0])} exited with code {proc.returncode}:\n{detail}"
                    ),
                }
            ],
        }

    if parse_json_receipt and stdout:
        formatted, is_error = _format_json_receipt(
            os.path.basename(cmd[0]),
            stdout,
            requested_model,
        )
        return {
            "isError": is_error,
            "content": [{"type": "text", "text": _truncate(formatted)}],
        }

    body = stdout or stderr or "(no output)"
    return {
        "isError": False,
        "content": [{"type": "text", "text": _truncate(body)}],
    }


def handle_ask_claude(args: dict[str, Any]) -> dict[str, Any]:
    blocked = _check_depth_guard()
    if blocked:
        return {"isError": True, "content": [{"type": "text", "text": blocked}]}

    prompt = str(args.get("prompt", "")).strip()
    if not prompt:
        return {"isError": True, "content": [{"type": "text", "text": "Missing required 'prompt'."}]}

    cwd = args.get("cwd")
    allow_edits = bool(args.get("allow_edits", False))
    concise = bool(args.get("concise", True))
    model = str(args.get("model", "")).strip() or DEFAULT_CLAUDE_MODEL
    session_id = str(args.get("session_id", "")).strip()
    timeout_sec = _clamp_timeout(args.get("timeout_seconds"))

    exe = _resolve_bin(_get_claude_bin(), "TRI_AGENT_CLAUDE_BIN", "claude")
    cmd = [
        exe,
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        "acceptEdits" if allow_edits else "plan",
    ]
    if session_id:
        cmd.extend(["--resume", session_id])
    if model:
        cmd.extend(["--model", model])

    return _run_cli(
        cmd,
        cwd=cwd,
        timeout_sec=timeout_sec,
        stdin_text=_wrap_prompt(prompt, concise),
        parse_json_receipt=True,
        requested_model=model,
    )


def handle_ask_grok(args: dict[str, Any]) -> dict[str, Any]:
    blocked = _check_depth_guard()
    if blocked:
        return {"isError": True, "content": [{"type": "text", "text": blocked}]}

    prompt = str(args.get("prompt", "")).strip()
    if not prompt:
        return {"isError": True, "content": [{"type": "text", "text": "Missing required 'prompt'."}]}

    cwd = args.get("cwd")
    allow_edits = bool(args.get("allow_edits", False))
    concise = bool(args.get("concise", True))
    model = str(args.get("model", "")).strip() or DEFAULT_GROK_MODEL
    session_id = str(args.get("session_id", "")).strip()
    max_turns = args.get("max_turns", 8)
    timeout_sec = _clamp_timeout(args.get("timeout_seconds"))

    exe = _resolve_bin(_get_grok_bin(), "TRI_AGENT_GROK_BIN", "grok")
    cmd = [
        exe,
        "-p",
        _wrap_prompt(prompt, concise),
        "--output-format",
        "json",
        "--no-memory",
        "--no-subagents",
        "--permission-mode",
        "acceptEdits" if allow_edits else "plan",
        "--max-turns",
        str(max(1, min(15, _parse_int(max_turns, 8)))),
    ]
    if cwd and os.path.isdir(cwd):
        cmd.extend(["--cwd", cwd])
    if session_id:
        cmd.extend(["-r", session_id])
    if model:
        cmd.extend(["-m", model])

    return _run_cli(
        cmd,
        cwd=cwd,
        timeout_sec=timeout_sec,
        parse_json_receipt=True,
        requested_model=model,
    )


def handle_ask_antigravity(args: dict[str, Any]) -> dict[str, Any]:
    blocked = _check_depth_guard()
    if blocked:
        return {"isError": True, "content": [{"type": "text", "text": blocked}]}

    prompt = str(args.get("prompt", "")).strip()
    if not prompt:
        return {"isError": True, "content": [{"type": "text", "text": "Missing required 'prompt'."}]}

    cwd = args.get("cwd")
    allow_edits = bool(args.get("allow_edits", False))
    concise = bool(args.get("concise", True))
    model = str(args.get("model", "")).strip()
    conversation_id = str(args.get("conversation_id", "")).strip()
    timeout_sec = _clamp_timeout(args.get("timeout_seconds"))

    exe = _resolve_bin(_get_agy_bin(), "TRI_AGENT_AGY_BIN", "agy")
    cmd = [
        exe,
        "-p",
        _wrap_prompt(prompt, concise),
        "--output-format",
        "text",
        "--disable-slash-commands",
        "--mode",
        "accept-edits" if allow_edits else "plan",
        "--print-timeout",
        f"{timeout_sec}s",
    ]
    if conversation_id:
        cmd.extend(["--conversation", conversation_id])
    if model:
        cmd.extend(["--model", model])

    return _run_cli(cmd, cwd=cwd, timeout_sec=timeout_sec + 10)


def handle_bridge_status(_: dict[str, Any]) -> dict[str, Any]:
    claude_bin = _get_claude_bin()
    grok_bin = _get_grok_bin()
    agy_bin = _get_agy_bin()
    lines = [
        f"{SERVER_NAME} v{SERVER_VERSION} (verified JSON receipts + subscription-only mode)",
        f"- claude: {bool(claude_bin)} ({claude_bin or 'not found'}) [default: {DEFAULT_CLAUDE_MODEL}]",
        f"- grok:   {bool(grok_bin)} ({grok_bin or 'not found'}) [default: {DEFAULT_GROK_MODEL}]",
        f"- agy:    {bool(agy_bin)} ({agy_bin or 'not found'})",
        f"- TRI_AGENT_DEPTH: {os.environ.get('TRI_AGENT_DEPTH', '0')}",
        "- API key vars stripped on every call: " + ", ".join(sorted(STRIPPED_API_KEY_VARS)),
    ]
    return {"isError": False, "content": [{"type": "text", "text": "\n".join(lines)}]}


COMMON_PROPERTIES: dict[str, Any] = {
    "prompt": {
        "type": "string",
        "description": "Focused question, code review request, or task to send.",
    },
    "cwd": {
        "type": "string",
        "description": "Optional working directory / repo path for the agent.",
    },
    "allow_edits": {
        "type": "boolean",
        "description": "Default false (read-only plan mode). Set true only when edits are requested.",
        "default": False,
    },
    "concise": {
        "type": "boolean",
        "description": "Default true. Instructs the target agent to keep its reply tight.",
        "default": True,
    },
    "model": {
        "type": "string",
        "description": "Optional model override for the target CLI.",
    },
    "timeout_seconds": {
        "type": "integer",
        "description": "Optional timeout in seconds (15..300, default 150).",
        "default": 150,
    },
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "ask_claude",
        "description": (
            "Ask local Claude Code (subscription session, no API key) for a code review, "
            "second opinion, debugging analysis, or targeted task."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **COMMON_PROPERTIES,
                "session_id": {
                    "type": "string",
                    "description": "Optional Claude session ID to resume.",
                },
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "ask_grok",
        "description": (
            "Ask local Grok Build (subscription session, no API key) for a code review, "
            "second opinion, debugging analysis, or targeted task."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **COMMON_PROPERTIES,
                "session_id": {
                    "type": "string",
                    "description": "Optional Grok session ID or title to resume.",
                },
                "max_turns": {
                    "type": "integer",
                    "description": "Max turns for Grok (1..15, default 8).",
                    "default": 8,
                },
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "ask_antigravity",
        "description": (
            "Ask local Antigravity CLI (`agy`, subscription session, no API key) for a code review, "
            "second opinion, debugging analysis, or targeted task."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **COMMON_PROPERTIES,
                "conversation_id": {
                    "type": "string",
                    "description": "Optional Antigravity conversation ID to resume.",
                },
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "bridge_status",
        "description": "Check Tri-Agent MCP Bridge health, installed CLIs, and subscription-only guard.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

TOOL_HANDLERS = {
    "ask_claude": handle_ask_claude,
    "ask_grok": handle_ask_grok,
    "ask_antigravity": handle_ask_antigravity,
    "bridge_status": handle_bridge_status,
}


def _read_message() -> tuple[dict[str, Any] | None, bool]:
    """Reads either newline-delimited JSON or Content-Length framed JSON from stdin."""
    stream = sys.stdin.buffer
    while True:
        line = stream.readline()
        if not line:
            return None, False
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{"):
            return json.loads(stripped.decode("utf-8")), False

        # Content-Length header framing
        headers: dict[str, str] = {}
        while True:
            if b":" in line:
                k, v = line.decode("ascii", errors="ignore").split(":", 1)
                headers[k.strip().lower()] = v.strip()
            line = stream.readline()
            if not line or line in (b"\r\n", b"\n"):
                break
        length = int(headers.get("content-length", "0"))
        if length <= 0:
            continue
        payload = stream.read(length)
        if not payload:
            return None, True
        return json.loads(payload.decode("utf-8")), True


def _write_message(msg: dict[str, Any], use_content_length: bool) -> None:
    encoded = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    out = sys.stdout.buffer
    if use_content_length:
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        out.write(header + encoded)
    else:
        out.write(encoded + b"\n")
    out.flush()


def main() -> None:
    while True:
        try:
            req, use_cl = _read_message()
        except Exception as exc:
            sys.stderr.write(f"[tri-agent-bridge] parse error: {exc}\n")
            sys.stderr.flush()
            continue

        if req is None:
            break

        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications have no id and expect no response.
        if req_id is None:
            continue

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or "")
            negotiated = client_proto if client_proto in SUPPORTED_PROTOCOLS else PROTOCOL_VERSION
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }
        elif method == "ping":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        elif method == "tools/call":
            name = params.get("name")
            tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            handler = TOOL_HANDLERS.get(name)
            if handler is None:
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            else:
                try:
                    result = handler(tool_args)
                except Exception as exc:
                    result = {
                        "isError": True,
                        "content": [{"type": "text", "text": f"{name} failed: {exc}"}],
                    }
                resp = {"jsonrpc": "2.0", "id": req_id, "result": result}
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }

        _write_message(resp, use_cl)


if __name__ == "__main__":
    main()
