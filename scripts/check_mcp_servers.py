#!/usr/bin/env python3
"""Preflight: start every MCP server each task type needs and confirm it actually serves tools.

LOCA-bench's own client only logs a warning when a server fails to start and carries on
without it, so a broken server silently removes tools from the agent. Until 2026-12-01 that
happened to google_cloud, pdf_tools and terminal in every run (their uv/uvx installs pulled
mcp 2.x, which breaks them). Run this before any experiment; it exits non-zero if any server
a config needs is down.

Usage: external/loca-bench/.venv/bin/python3 scripts/check_mcp_servers.py configs/derisk_8k.json [...]
"""
import json
import os
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCA_DIR = ROOT / "external" / "loca-bench"
LOCA_PY = LOCA_DIR / ".venv" / "bin" / "python3"
sys.path.insert(0, str(LOCA_DIR))
os.chdir(LOCA_DIR)
from inference.run_react import setup_mcp_servers  # noqa: E402


def server_env(spec):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOGLE_", "CLOUDSDK_"))}
    env["PATH"] = f"{LOCA_PY.parent}:{env.get('PATH', '/usr/bin:/bin')}"
    env.update({"CLOUDSDK_CONFIG": tempfile.mkdtemp(prefix="loca_no_gcloud"), "BOTO_CONFIG": "/dev/null"})
    env.update(spec.get("env") or {})
    return env


def handshake(spec, timeout=90):
    """Return (tool_count, None) or (None, error)."""
    p = subprocess.Popen([spec["command"], *spec.get("args", [])], env=server_env(spec), cwd=spec.get("cwd"),
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "preflight", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    try:
        p.stdin.write("".join(json.dumps(m) + "\n" for m in msgs))
        p.stdin.flush()
        deadline = time.time() + timeout
        while time.time() < deadline:
            r, _, _ = select.select([p.stdout], [], [], deadline - time.time())
            if not r:
                break
            line = p.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == 2:
                return len(msg.get("result", {}).get("tools", [])), None
        p.kill()
        err = p.stderr.read()[-600:].strip()
        return None, err or f"no tools/list reply within {timeout}s"
    finally:
        if p.poll() is None:
            p.kill()


def main():
    configs = [Path(a) for a in sys.argv[1:]] or sorted((ROOT / "configs").glob("derisk_8k.json"))
    seen, failures = set(), []
    for config in configs:
        for task in json.loads((ROOT / config if not config.is_absolute() else config).read_text())["configurations"]:
            if task["name"] in seen:
                continue
            seen.add(task["name"])
            tmp = Path(tempfile.mkdtemp(prefix="preflight_"))
            (tmp / "agent_workspace").mkdir()
            (tmp / "local_db").mkdir()
            servers = setup_mcp_servers(task.get("mcp_servers", {}), tmp, tmp / "agent_workspace")["mcpServers"]
            for name, spec in servers.items():
                n, err = handshake(spec)
                status = f"ok ({n} tools)" if n else f"FAILED: {err.splitlines()[-1] if err else '?'}"
                print(f"{task['name']:32} {name:26} {status}", flush=True)
                if not n:
                    failures.append((task["name"], name))
    print(f"\n{len(failures)} failing server(s)" + (": " + ", ".join(f"{t}/{s}" for t, s in failures) if failures else ""))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
