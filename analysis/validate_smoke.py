#!/usr/bin/env python3
"""Validate a baseline smoke run before spending on the full re-run.

For every results/<strategy>_<config>_<model>_*/tasks/*/state*/ run dir it checks that:
  - the agent got past step 1 and the run did not die on API errors (402/429/no response)
  - no tool call hit a missing/broken tool ("Unknown tool", "not found", server not started)
  - the agent used more than generic tools (i.e. the domain MCP tools actually worked)
  - the task was graded (eval.json) and a re-grade reproduces the grade
  - there were no answer-key reads or real-cloud CLI calls (integrity.check)
  - token accounting is internally consistent (total == prompt + completion)

Usage: python3 analysis/validate_smoke.py <config_name> [--model gemini-3.5-flash-lite]
Exits non-zero if any check fails.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from integrity import check as integrity_check  # noqa: E402

GENERIC_SERVERS = {"claim_done", "python_execute", "memory", "filesystem", "terminal"}
SERVERS: dict[str, list[str]] = {}  # task name -> MCP servers its config needs (filled in main)
BROKEN_TOOL = re.compile(r"Unknown tool|Tool .{0,40} not found|tool not found|No such tool|not available|"
                         r"Failed to connect|Connection closed|server .{0,30}(failed|not running)", re.I)
API_ERROR = re.compile(r"Failed to get response|prepayment credits|RESOURCE_EXHAUSTED|\b402\b|\b429\b", re.I)


def check_task(state: Path) -> list[str]:
    problems = []
    ev = state / "eval.json"
    if not ev.exists():
        return ["no eval.json (not graded)"]
    e = json.loads(ev.read_text())
    if e.get("status") != "success":
        problems.append(f"eval status {e.get('status')}")
    if (e.get("steps") or 0) <= 1:
        problems.append(f"only {e.get('steps')} step(s)")

    traj = json.loads((state / "trajectory.json").read_text())
    msgs = traj.get("conversation", {}).get("full_messages_history") or traj.get("messages", [])
    names = [c.get("function", {}).get("name", "") for m in msgs for c in (m.get("tool_calls") or [])]
    tool_out = [str(m.get("content")) for m in msgs if m.get("role") == "tool"]
    broken = [t[:120] for t in tool_out if BROKEN_TOOL.search(t[:500])]
    if broken:
        problems.append(f"{len(broken)} broken-tool result(s), e.g. {broken[0]!r}")
    # servers whose tools the agent actually invoked (direct call, or from ptc code)
    call_text = json.dumps([c for m in msgs for c in (m.get("tool_calls") or [])])
    domain = sorted(s for s in SERVERS.get(state.parent.name, []) if s not in GENERIC_SERVERS and f"{s}_" in call_text)
    log_text = " ".join(p.read_text(errors="replace")[-20000:] for p in (state / "logs").glob("*") if p.is_file()) \
        if (state / "logs").is_dir() else ""
    if API_ERROR.search(log_text) or any(API_ERROR.search(str(m.get("content"))[:300]) for m in msgs if m.get("role") == "assistant"):
        problems.append("API errors in logs (credits/rate limit/no response)")

    ts = state / "token_stats.json"
    if not ts.exists():
        problems.append("no token_stats.json")
    else:
        rows = json.loads(ts.read_text()).get("usage_tracking", [])
        bad = [r for r in rows if r.get("total_tokens", 0) != r.get("prompt_tokens", 0) + r.get("completion_tokens", 0)]
        if bad:
            problems.append(f"{len(bad)} step(s) where total != prompt+completion (hidden thinking tokens?)")

    integ = integrity_check(state)
    if integ.get("answer_key_read"):
        problems.append(f"answer-key read: {integ.get('answer_key_files')}")
    if integ.get("real_cloud_cli"):
        problems.append("real cloud CLI call")
    return problems, domain, e.get("accuracy")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config_name")
    ap.add_argument("--model", default="gemini-3.5-flash-lite")
    ap.add_argument("--root", type=Path, default=RESULTS, help="where to look for run dirs")
    args = ap.parse_args()
    run_dirs = sorted(d for d in args.root.glob(f"*_{args.config_name}_{args.model}_*") if (d / "tasks").is_dir())
    if not run_dirs:
        sys.exit(f"no run dirs for {args.config_name}")

    for t in json.loads((ROOT / "configs" / f"{args.config_name}.json").read_text())["configurations"]:
        SERVERS[t["name"]] = list(t.get("mcp_servers", {}))
    subprocess.run([sys.executable, str(ROOT / "analysis" / "regrade.py"), *map(str, run_dirs)], check=False)
    failures, used = 0, {}
    for d in run_dirs:
        cost = subprocess.run([sys.executable, str(ROOT / "analysis" / "compute_cost.py"), str(d), args.model],
                              capture_output=True, text=True).stdout
        m = re.search(r'"total_cost_usd": ([\d.]+)', cost)
        print(f"\n== {d.name}  cost=${m.group(1) if m else '?'}")
        for state in sorted(d.glob("tasks/*/state*")):
            out = check_task(state)
            problems, domain, acc = out if isinstance(out, tuple) else (out, [], None)
            rg = RESULTS / "_regrade" / d.name / f"{state.parent.name}__{state.name}.json"
            if not rg.exists():
                problems.append("re-grade missing")
            elif not json.loads(rg.read_text()).get("consistent"):
                problems.append("re-grade disagrees with original grade")
            failures += bool(problems)
            used.setdefault(state.parent.name, set()).update(domain)
            print(f"  {'FAIL' if problems else 'ok  '} {state.parent.name:32} acc={acc} domain_servers_used={domain}")
            for p in problems:
                print(f"       - {p}")
    # every domain server a task needs must have been exercised by at least one strategy
    print("\n== domain-server coverage (across strategies)")
    for task, got in sorted(used.items()):
        missing = [s for s in SERVERS.get(task, []) if s not in GENERIC_SERVERS and s not in got]
        failures += bool(missing)
        print(f"  {'FAIL' if missing else 'ok  '} {task:32} used={sorted(got)}" + (f" NEVER USED={missing}" if missing else ""))
    print(f"\n{failures} check(s) failed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
