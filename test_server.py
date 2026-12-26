"""Zero-dependency unit and stdio smoke tests for tri-agent-bridge."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import server


class TriAgentBridgeTests(unittest.TestCase):
    def test_subscription_env_strips_api_and_cloud_vars_and_handles_bad_depth(self) -> None:
        fake_env = {
            "PATH": os.environ.get("PATH", ""),
            "ANTHROPIC_API_KEY": "dummy-anthropic",
            "ANTHROPIC_AUTH_TOKEN": "dummy-token",
            "ANTHROPIC_BASE_URL": "https://example.invalid",
            "CLAUDE_CODE_USE_BEDROCK": "1",
            "CLAUDE_CODE_USE_VERTEX": "1",
            "CLAUDE_CODE_USE_FOUNDRY": "1",
            "XAI_API_KEY": "dummy-xai",
            "GROK_API_KEY": "dummy-grok",
            "GEMINI_API_KEY": "dummy-gemini",
            "GOOGLE_API_KEY": "dummy-google",
            "OPENAI_API_KEY": "dummy-openai",
            "TRI_AGENT_DEPTH": "oops",
        }
        with mock.patch.dict(os.environ, fake_env, clear=True):
            cleaned = server._subscription_env()
        for var in server.STRIPPED_API_KEY_VARS:
            self.assertNotIn(var, cleaned)
        self.assertEqual(cleaned["TRI_AGENT_DEPTH"], "1")
        self.assertEqual(cleaned["PYTHONIOENCODING"], "utf-8")

    def test_check_depth_guard_handles_valid_and_invalid_values(self) -> None:
        with mock.patch.dict(os.environ, {"TRI_AGENT_DEPTH": "0"}, clear=False):
            self.assertIsNone(server._check_depth_guard())
        with mock.patch.dict(os.environ, {"TRI_AGENT_DEPTH": "oops"}, clear=False):
            self.assertIsNone(server._check_depth_guard())
        with mock.patch.dict(os.environ, {"TRI_AGENT_DEPTH": "1"}, clear=False):
            blocked = server._check_depth_guard()
            self.assertIsNotNone(blocked)
            self.assertIn("TRI_AGENT_DEPTH=1", blocked or "")

    def test_handle_ask_claude_persists_sessions_and_supports_resume(self) -> None:
        captured_cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **_: object) -> dict[str, object]:
            captured_cmds.append(cmd)
            return {"isError": False, "content": [{"type": "text", "text": "ok"}]}

        with (
            mock.patch.dict(os.environ, {"TRI_AGENT_DEPTH": "0"}, clear=False),
            mock.patch.object(server, "_resolve_bin", return_value="claude"),
            mock.patch.object(server, "_run_cli", side_effect=fake_run),
        ):
            server.handle_ask_claude({"prompt": "first turn"})
            server.handle_ask_claude({"prompt": "second turn", "session_id": "sess-123"})

        self.assertEqual(len(captured_cmds), 2)
        self.assertNotIn("--no-session-persistence", captured_cmds[0])
        self.assertNotIn("--resume", captured_cmds[0])
        self.assertIn("--resume", captured_cmds[1])
        resume_idx = captured_cmds[1].index("--resume")
        self.assertEqual(captured_cmds[1][resume_idx + 1], "sess-123")

    def test_handle_ask_grok_defaults_invalid_max_turns_to_8(self) -> None:
        captured_cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **_: object) -> dict[str, object]:
            captured_cmds.append(cmd)
            return {"isError": False, "content": [{"type": "text", "text": "ok"}]}

        with (
            mock.patch.dict(os.environ, {"TRI_AGENT_DEPTH": "0"}, clear=False),
            mock.patch.object(server, "_resolve_bin", return_value="grok"),
            mock.patch.object(server, "_run_cli", side_effect=fake_run),
        ):
            res = server.handle_ask_grok({"prompt": "check diff", "max_turns": "abc"})

        self.assertFalse(res["isError"])
        self.assertEqual(len(captured_cmds), 1)
        idx = captured_cmds[0].index("--max-turns")
        self.assertEqual(captured_cmds[0][idx + 1], "8")

    def test_stdio_missing_cli_returns_error_without_crashing_server(self) -> None:
        script_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py")
        with tempfile.TemporaryDirectory() as empty_home:
            env = {
                **os.environ,
                "PATH": "",
                "HOME": empty_home,
                "USERPROFILE": empty_home,
                "TRI_AGENT_AGY_BIN": os.path.join(empty_home, "__missing_agy__.exe"),
                "TRI_AGENT_DEPTH": "0",
            }
            requests = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "1999-01-01"},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "ask_antigravity", "arguments": {"prompt": "hi"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "bridge_status", "arguments": {}},
                },
            ]
            stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
            proc = subprocess.run(
                [sys.executable, script_path],
                input=stdin_payload,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=15,
            )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 3, msg=proc.stdout)

        init_resp, missing_resp, status_resp = (json.loads(line) for line in lines)
        self.assertEqual(init_resp["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], "1.2.1")

        self.assertTrue(missing_resp["result"]["isError"])
        self.assertIn("not found", missing_resp["result"]["content"][0]["text"].lower())

        self.assertFalse(status_resp["result"]["isError"])
        self.assertIn("v1.2.1", status_resp["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
