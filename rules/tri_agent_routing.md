---
trigger: always_on
---

# Spontaneous Tri-Agent Routing (`Hey Opus` / `Hey Grok`)

When the user addresses **Claude / Opus** (e.g. `"Hey Opus"`, `"Opus"`, `"Ask Claude"`, `"Claude"`) or **Grok** (e.g. `"Hey Grok"`, `"Grok"`, `"Ask Grok"`) in chat or voice:

1. Immediately invoke the matching `tri-agent-bridge` MCP tool:
   - **Claude / Opus** → `call_mcp_tool(ServerName="tri-agent-bridge", ToolName="ask_claude", ...)` (default model: `claude-opus-5-5`).
   - **Grok** → `call_mcp_tool(ServerName="tri-agent-bridge", ToolName="ask_grok", ...)` (default model: `grok-4.7`).
2. Pass a **concise, faithful summary** of the claim, diff, or decision being discussed (plus `cwd` when inspecting a local repo). Keep `allow_edits: false` unless the user explicitly asks that agent to edit files.
3. **Continuous memory via `session_id`:** Reuse the **full** `session_id` returned in the previous `[VERIFIED ...]` receipt for that agent inside the same conversation so follow-ups feel like a natural continuous back-and-forth review without `.md` handoffs.
4. **Clear attribution:** Always show each agent's `[VERIFIED ...]` receipt line and clearly label whose voice is speaking (**Opus 5.5**, **Grok 4.7**, **Antigravity**). Never fabricate or paraphrase away an error from either CLI.
5. **Sequential cross-checks:** When the user asks one agent to check what the other said (e.g. *"Hey Grok, verify what both Opus and Antigravity said"*), run them sequentially in the right order and feed the actual prior replies into the follow-up prompt.
