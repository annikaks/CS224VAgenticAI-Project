#!/usr/bin/env python3
"""Preflight: start every MCP server each task type needs, the way the harness will, and
confirm it serves tools.

Both harnesses start each server with ONLY its spec's env: LOCA-bench's client (fastmcp's
StdioTransport) and Codex alike. Under that env `uvx` skips pinned tool installs and resolves
the newest mcp (2.x), which crashes servers written for mcp 1.x. LOCA-bench's client only logs
a warning and runs the agent without the tools, so the check has to reproduce the real launch:
  --harness loca       (default) discover tools through LOCA-bench's own MCPTool client
  --harness prototype  JSON-RPC handshake with the env scripts/run_prototype.py gives Codex

Usage: external/loca-bench/.venv/bin/python3 scripts/check_mcp_servers.py [--harness H] configs/*.json
Exits non-zero if any server a config needs serves no tools.
"""
import argparse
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

LOCA_PROBE = r'''
import json, sys
from gem.tools.mcp_tool import MCPTool
tool = MCPTool({"mcpServers": json.loads(sys.argv[1])}, validate_on_init=False)
print("TOOLCOUNT", len(tool.get_available_tools()), flush=True)
try:
    tool.close()
except Exception:
    pass
'''


def check_loca(name, spec, timeout=150):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOGLE_", "CLOUDSDK_"))}
    env.update({"PATH": f"{LOCA_PY.parent}:{env.get('PATH', '/usr/bin:/bin')}",
                "CLOUDSDK_CONFIG": tempfile.mkdtemp(prefix="loca_no_gcloud"), "BOTO_CONFIG": "/dev/null"})
    try:
        p = subprocess.run([str(LOCA_PY), "-c", LOCA_PROBE, json.dumps({name: spec})], cwd=LOCA_DIR, env=env,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"no tool list within {timeout}s"
    for line in p.stdout.splitlines():
        if line.startswith("TOOLCOUNT"):
            n = int(line.split()[1])
            return (n, None) if n else (None, "server started but served 0 tools (crashed on start?)")
    return None, (p.stderr.strip().splitlines() or ["?"])[-1]


def check_prototype(name, spec, timeout=60):
    sys.path.insert(0, str(ROOT / "scripts"))
    import run_prototype  # noqa: E402 -- reuse its exact env/command normalization
    servers = {name: json.loads(json.dumps(spec))}
    run_prototype.normalize_servers(servers)
    s = servers[name]
    p = subprocess.Popen([s["command"], *s.get("args", [])], env=s["env"], cwd=s.get("cwd"),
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
            line = p.stdout.readline() if r else ""
            if not line:
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == 2:
                n = len(msg.get("result", {}).get("tools", []))
                return (n, None) if n else (None, "0 tools")
        p.kill()
        return None, (p.stderr.read().strip().splitlines() or [f"no reply within {timeout}s"])[-1]
    finally:
        if p.poll() is None:
            p.kill()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("configs", nargs="+", type=Path)
    ap.add_argument("--harness", choices=["loca", "prototype"], default="loca")
    args = ap.parse_args()
    sys.path.insert(0, str(LOCA_DIR))
    os.chdir(LOCA_DIR)
    from inference.run_react import setup_mcp_servers

    check = check_loca if args.harness == "loca" else check_prototype
    seen, failures = set(), []
    for config in args.configs:
        config = config if config.is_absolute() else ROOT / config
        for task in json.loads(config.read_text())["configurations"]:
            if task["name"] in seen:
                continue
            seen.add(task["name"])
            tmp = Path(tempfile.mkdtemp(prefix="preflight_"))
            (tmp / "agent_workspace" / "memory").mkdir(parents=True)
            (tmp / "local_db").mkdir()
            servers = setup_mcp_servers(task.get("mcp_servers", {}), tmp, tmp / "agent_workspace")["mcpServers"]
            for name, spec in servers.items():
                n, err = check(name, spec)
                print(f"{task['name']:32} {name:26} {f'ok ({n} tools)' if n else 'FAILED: ' + str(err)[:200]}", flush=True)
                if not n:
                    failures.append(f"{task['name']}/{name}")
    print(f"\n[{args.harness}] {len(failures)} failing server(s)" + (": " + ", ".join(failures) if failures else ""))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
