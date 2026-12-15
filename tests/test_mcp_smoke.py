import json
import os
import subprocess
import sys
from pathlib import Path


def test_smoke_mcp_client_emits_tool_call_and_tool_end(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    env["LOG_DIR"] = str(tmp_path / "logs")
    env.pop("SERVICE_NAME", None)  # servers.* imported in-process by other tests set it for this process

    proc = subprocess.run(
        [sys.executable, "-m", "scripts.smoke_mcp_client"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    # stdout may contain the tool result; stderr may contain logs.
    # The MCP server itself must not print banners to stdout; client output is allowed.

    agent_log = tmp_path / "logs" / "agent.jsonl"
    server_log = tmp_path / "logs" / "smoke-mcp.jsonl"
    assert agent_log.exists()
    assert server_log.exists()

    agent_events = [json.loads(line) for line in agent_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    server_events = [json.loads(line) for line in server_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    ping_tool_calls = [e for e in agent_events if e["event"] == "tool_call" and e.get("tool") == "ping"]
    ping_tool_ends = [e for e in server_events if e["event"] == "tool_end" and e.get("tool") == "ping"]
    assert len(ping_tool_calls) == 1
    assert len(ping_tool_ends) == 1
    assert '"ok": true' in proc.stdout.lower() or '"ok":true' in proc.stdout.lower()
    assert "hello" in proc.stdout.lower()


def test_smoke_server_has_no_stdout_print_calls():
    repo = Path(__file__).resolve().parents[1]
    source = (repo / "scripts" / "smoke_mcp_server.py").read_text(encoding="utf-8")
    assert "print(" not in source
