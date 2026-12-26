# Tri-Agent Bridge MCP (`tri-agent-bridge`)

Talk to **Claude Code**, **Grok Build**, and **Antigravity** inside a **single chat** — **no copy-paste, no `.md` handoffs, and no BYOK (Bring Your Own API Keys).**

A zero-dependency Python stdio MCP server (`server.py`, pure stdlib) that connects the three CLIs using **your existing logged-in subscriptions**.

---

## Why This Exists

Running multiple coding agents side-by-side usually means either:
- Paying twice with separate API keys (**BYOK**), or
- Copy-pasting giant `.md` handoff files between terminals and burning your context window.

**`tri-agent-bridge` solves both:**
- **Subscription-Only (Zero BYOK):** Automatically strips `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY`, `XAI_API_KEY`, `GROK_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, and `OPENAI_API_KEY` from every subprocess call so every CLI strictly uses its logged-in subscription session.
- **Verified Provider Receipts:** Uses `--output-format json` and prepends a `[VERIFIED ...]` receipt line parsed straight from the official CLI output (`modelUsage`, token counts, duration, full `session_id`, and `req` ID). No guessing which model actually replied.
  ```text
  [VERIFIED claude.exe | model=claude-opus-5-5 | tokens=14in/8286out (cache=426848r/98724w) | 99.3s | session=4934d61b-... | req=1f4b2ccc]
  [VERIFIED grok.exe   | model=grok-4.7-build  | tokens=20609in/5507out (cache=1664r/0w)  | 79.2s | session=01a2b3c4-... | req=e4f74461]
  ```
- **Spontaneous `"Hey Opus"` / `"Hey Grok"` Continuous Reviews:** Reuses the full `session_id` across turns so follow-up questions feel like a real multi-agent back-and-forth review. Drop in the bundled [`rules/tri_agent_routing.md`](rules/tri_agent_routing.md) to trigger it automatically in Antigravity.
- **Anti-Loop & Safety Guards:**
  - `TRI_AGENT_DEPTH=1` prevents infinite agent ping-pong loops.
  - Read-only (`plan` mode) by default (`allow_edits: false`). Setting `allow_edits: true` lets the consulted agent modify files inside `cwd`.
  - Session memory persists locally via the CLI's own session store so follow-up `--resume` calls work cleanly across turns.
  - Default timeout is `150s` (with `max_turns=8` for Grok) to stay safely under typical 3-minute MCP client deadlines; raise server and client timeouts together for deeper reviews.
  - 12,000-character output cap keeps caller context windows lean.
- **Zero Dependencies & Cross-Platform:** Pure Python 3.10+ stdlib (`pip install` not required). Auto-discovers `claude`, `grok`, and `agy` via `PATH`, standard user install directories, or env overrides.

---

## Exposed MCP Tools

| Tool | Purpose | Default Model |
|---|---|---|
| `ask_claude` | Ask local Claude Code (`claude -p`) | `claude-opus-5-5` *(override via `TRI_AGENT_CLAUDE_MODEL`)* |
| `ask_grok` | Ask local Grok Build (`grok -p`) | `grok-4.7` *(override via `TRI_AGENT_GROK_MODEL`)* |
| `ask_antigravity` | Ask local Antigravity CLI (`agy -p`) | CLI default *(override via `model` arg)* |
| `bridge_status` | Show detected CLI paths, defaults, depth, and stripped API key vars | — |

---

## Prerequisites

1. Python 3.10+ installed.
2. Any combination of these CLIs installed and signed in via **subscription**:
   - **Claude Code:** `claude auth login --claudeai`
   - **Grok Build:** `grok login` (or `grok login --device-code` on headless/remote machines)
   - **Antigravity CLI:** `agy` signed in

---

## Setup

Clone this repo (e.g. `~/tri-agent-bridge` or `C:\Tools\tri_agent_mcp`) and register `server.py` in your agents:

### 1. Antigravity (`mcp_config.json`)
```json
{
  "mcpServers": {
    "tri-agent-bridge": {
      "command": "python3",
      "args": ["/path/to/tri-agent-bridge/server.py"]
    }
  }
}
```
*(On Windows, use `"python"` or the full path to `python.exe` with escaped backslashes instead of `"python3"` so you don't hit the Microsoft Store stub.)*

Optional spontaneous routing rule: copy [`rules/tri_agent_routing.md`](rules/tri_agent_routing.md) into `~/.gemini/config/rules/tri_agent_routing.md` so typing or speaking `"Hey Opus, ..."` or `"Hey Grok, ..."` automatically dispatches to the right agent with full `session_id` memory.

### 2. Claude Code
```bash
claude mcp add --scope user tri-agent-bridge -- python3 /path/to/tri-agent-bridge/server.py
```

### 3. Grok Build
```bash
grok mcp add --scope user tri-agent-bridge -- python3 /path/to/tri-agent-bridge/server.py
```

---

## Optional Environment Overrides

- `TRI_AGENT_CLAUDE_BIN` / `TRI_AGENT_GROK_BIN` / `TRI_AGENT_AGY_BIN` — custom executable paths
- `TRI_AGENT_CLAUDE_MODEL` — default model for `ask_claude` (default: `claude-opus-5-5`)
- `TRI_AGENT_GROK_MODEL` — default model for `ask_grok` (default: `grok-4.7`)

---

## Example Prompts

- *"Hey Opus, review `scan_screen.dart` for real-world edge cases."*
- *"Hey Grok, verify what both Opus and Antigravity said above and give your honest assessment."*
- *"Ask Claude and Grok to cross-check this diff before we ship."*

---

## License

[MIT](LICENSE)
