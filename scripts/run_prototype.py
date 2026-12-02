#!/usr/bin/env python3
"""Run the mentor's `ours` prototype (Codex 0.159 / gpt-6.1-terra) on LOCA-bench configs.

Each task is set up with LOCA-bench's own code (env reset + per-task MCP servers, the path
`loca run-claude-agent` uses); only the agent differs: `ours run --mcp-servers` drives the
task's tools, Codex's own workspace is copied back, and the task's grader
(env.step("claim_done")) scores the result. Approach from the prototype-derisk session's
run_ours_task.py adapter.

Output mirrors `loca run`, so analysis/ reads prototype and baseline runs alike:
  results/prototype_<config>_gpt-6.1-terra_<ts>/tasks/<Task>/state<k>/
      eval.json, token_stats.json (one entry per model request, with cached tokens),
      ours_run/ (trace/, requests/, workspace/, run.json), plus the task's own state
      (agent_workspace/, local_db/, groundtruth_workspace/, ...) for re-grading.

Every task runs with no Google Cloud credentials (see scripts/run_baseline.sh), in the ours
process and in each MCP server's env. Infrastructure failures (usage_limit,
sandbox_unavailable, error) are retried, never scored.

Usage (system python is fine for the driver; tasks run under LOCA-bench's venv):
  python3 scripts/run_prototype.py configs/derisk_8k.json [more configs...] [--workers 4]
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCA_DIR = ROOT / "external" / "loca-bench"
LOCA_PY = LOCA_DIR / ".venv" / "bin" / "python3"
OURS_BIN = Path.home() / ".ours" / "bin" / "ours"
MODEL = "gpt-6.1-terra"
INFRA_FAILURES = {"usage_limit", "sandbox_unavailable", "error"}


def no_cloud_env() -> dict:
    return {"CLOUDSDK_CONFIG": tempfile.mkdtemp(prefix="loca_no_gcloud"), "CLOUDSDK_CORE_DISABLE_PROMPTS": "1",
            "BOTO_CONFIG": "/dev/null"}


def isolated_environ() -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "CLOUDSDK_CORE_PROJECT")}
    env.update(no_cloud_env())
    # LOCA-bench's own MCP client (used for task setup) launches servers as plain `python`,
    # which `loca run` resolves from its activated venv.
    env["PATH"] = f"{LOCA_PY.parent}:{env.get('PATH', '/usr/bin:/bin')}"
    return env


def normalize_servers(servers: dict) -> None:
    """Prepare MCP server specs for Codex, in place.

    Codex starts each server with only the env given here, so pass an explicit minimal one
    (never the whole parent env: the spec file lands on disk), pin the venv's python (which
    `loca run` gets from its activated venv), and give no Google Cloud credentials.
    """
    base = {k: os.environ[k] for k in ("HOME", "USER", "LANG", "TMPDIR", "SHELL") if k in os.environ}
    base["PATH"] = f"{LOCA_PY.parent}:{os.environ.get('PATH', '/usr/bin:/bin')}"
    cloud = no_cloud_env()
    for spec in servers.values():
        if spec.get("command") in ("python", "python3"):
            spec["command"] = str(LOCA_PY)
        # Under a minimal env uvx resolves the newest mcp (2.x), which these servers can't run on.
        if spec.get("command") == "uvx" and "--with" not in spec.get("args", []):
            spec["args"] = ["--with", "mcp<2", *spec.get("args", [])]
        spec["env"] = {**base, **{k: v for k, v in (spec.get("env") or {}).items()
                                  if k not in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "CLOUDSDK_CORE_PROJECT")},
                       **cloud}


# ------------------------------------------------------------------- one task (LOCA venv)

def run_single(config: Path, index: int, state_dir: Path, context_window: int, wall_clock_s: int,
               model_info_dir: Path, prompt_suffix: Path | None, follow_up: Path | None) -> None:
    sys.path.insert(0, str(LOCA_DIR))
    os.chdir(LOCA_DIR)
    from inference.run_react import dynamic_import_class, setup_mcp_servers
    from gem.tools.mcp_tool import MCPTool
    from gem.tools.tool_env_wrapper import ToolEnvWrapperOpenAI

    task_cfg = json.loads(config.read_text())["configurations"][index]
    agent_ws = state_dir / "agent_workspace"
    for d in (state_dir / "local_db", agent_ws / "memory"):
        d.mkdir(parents=True, exist_ok=True)

    params = {}
    for k, v in task_cfg.get("env_params", {}).items():
        if isinstance(v, str):
            v = v.replace("{task_workspace}", str(state_dir)).replace("{agent_workspace}", str(agent_ws))
        params[k] = v
    params.setdefault("task_dir", str(state_dir))
    env = dynamic_import_class(task_cfg["env_class"])(**params)
    mcp_config = setup_mcp_servers(task_cfg.get("mcp_servers", {}), state_dir, agent_ws)
    wrapped = ToolEnvWrapperOpenAI(env, tools=[MCPTool(mcp_config, validate_on_init=False)], max_tool_uses=500)
    _, _, prompt, _ = wrapped.reset()
    if prompt_suffix:
        prompt += "\n\n" + prompt_suffix.read_text().strip()
    condition = {"model_info_dir": os.path.relpath(model_info_dir, ROOT),
                 "prompt_suffix": os.path.relpath(prompt_suffix, ROOT) if prompt_suffix else None,
                 "follow_up": os.path.relpath(follow_up, ROOT) if follow_up else None}

    servers = mcp_config["mcpServers"]
    normalize_servers(servers)
    mcp_file = state_dir / "mcp_servers.json"
    mcp_file.write_text(json.dumps(servers, indent=2))

    runs_root = state_dir / "_ours_runs"
    runs_root.mkdir(exist_ok=True)
    task_id = f"{config.stem}-{index}-{task_cfg['name']}"
    proc = subprocess.run(
        [str(OURS_BIN), "run", "--model", MODEL, "--context-window", str(context_window), "--lane", "subscription",
         "--model-info-dir", str(model_info_dir), "--prompt", prompt, "--mcp-servers", str(mcp_file),
         *(["--follow-up", follow_up.read_text().strip()] if follow_up else []),
         "--task", task_id, "--runs-root", str(runs_root), "--wall-clock-s", str(wall_clock_s), "--seed", str(agent_ws)],
        cwd=ROOT, capture_output=True, text=True, env=isolated_environ())
    (state_dir / "ours_stdout.txt").write_text(proc.stdout[-20000:] + "\n--- stderr ---\n" + proc.stderr[-20000:])
    made = sorted(runs_root.iterdir())
    if not made:
        raise RuntimeError(f"ours created no run dir (exit {proc.returncode})")
    run_dir = state_dir / "ours_run"
    shutil.move(str(made[-1]), run_dir)
    shutil.rmtree(runs_root, ignore_errors=True)

    run_json = json.loads((run_dir / "run.json").read_text()) if (run_dir / "run.json").exists() else {}
    exit_reason = run_json.get("exit_reason") or run_json.get("status") or "unknown"

    # Codex's native file tools edit run_dir/workspace, not the MCP servers' agent_workspace.
    src = run_dir / "workspace"
    if src.is_dir():
        for item in src.iterdir():
            if item.name in ("data_structures", "trace") or item.is_symlink():
                continue
            dest = agent_ws / item.name
            if item.is_dir():
                shutil.copytree(item, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dest)

    usage = []
    index_file = run_dir / "requests" / "index.jsonl"
    if index_file.exists():
        for line in index_file.read_text().splitlines():
            r = json.loads(line)
            u = r.get("usage") or {}
            if r.get("kind", "request") != "request" or not u:
                continue
            usage.append({"step": len(usage) + 1, "prompt_tokens": u.get("input_tokens", 0),
                          "cached_tokens": (u.get("input_tokens_details") or {}).get("cached_tokens", 0),
                          "completion_tokens": u.get("output_tokens", 0), "total_tokens": u.get("total_tokens", 0)})
    (state_dir / "token_stats.json").write_text(json.dumps({"usage_tracking": usage}, indent=1))

    # Codex reports provider-side outages ("Selected model is at capacity") as a failed turn;
    # those are infrastructure failures, not the agent's.
    if exit_reason == "failed" and re.search(r"at capacity|overloaded|temporarily unavailable|rate.?limit",
                                             str(run_json.get("exit_detail") or ""), re.I):
        exit_reason = "provider_capacity"
    if exit_reason in INFRA_FAILURES | {"provider_capacity"}:
        (state_dir / "eval.json").write_text(json.dumps(
            {"status": "infra_error", "accuracy": None, "steps": len(usage), "feedback": "", "ours_status": exit_reason,
             "condition": condition, "source": task_cfg.get("source")}))
        return
    _, reward, _, _, info = wrapped.env.step("claim_done")
    (state_dir / "eval.json").write_text(json.dumps(
        {"status": "success", "accuracy": float(reward), "steps": len(usage),
         "feedback": json.dumps(info, default=str)[:4000], "ours_status": exit_reason,
         "condition": condition, "source": task_cfg.get("source")}, indent=1))


# ------------------------------------------------------------------------- driver

def task_slots(config: Path):
    seen = {}
    for i, cfg in enumerate(json.loads(config.read_text())["configurations"]):
        k = seen.get(cfg["name"], 0)
        seen[cfg["name"]] = k + 1
        yield i, cfg["name"], k


def finished(state_dir: Path) -> bool:
    ev = state_dir / "eval.json"
    return ev.exists() and json.loads(ev.read_text()).get("status") == "success"


def run_dir_for(config: Path) -> Path:
    existing = sorted((ROOT / "results").glob(f"prototype_{config.stem}_{MODEL}_*"))
    if existing:
        return existing[-1]
    d = ROOT / "results" / f"prototype_{config.stem}_{MODEL}_{datetime.now():%Y%m%d_%H%M%S}"
    (d / "tasks").mkdir(parents=True)
    return d


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("configs", nargs="*", type=Path)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--context-window", type=int, default=32000)
    ap.add_argument("--wall-clock-s", type=int, default=2400)
    ap.add_argument("--max-attempts", type=int, default=6)
    ap.add_argument("--only", nargs="*", help="restrict to these task names")
    ap.add_argument("--model-info-dir", type=Path, default=ROOT / "model_info",
                    help="Codex model-info dir (holds the per-result truncation cap)")
    ap.add_argument("--prompt-suffix", type=Path, help="file whose text is appended to every task prompt")
    ap.add_argument("--follow-up", type=Path, help="file whose text is sent as the user's next message")
    ap.add_argument("--single", nargs=3, metavar=("CONFIG", "INDEX", "STATE_DIR"), help=argparse.SUPPRESS)
    args = ap.parse_args()
    # The --single worker chdirs into LOCA-bench, so every path it receives must be absolute.
    model_info_dir = args.model_info_dir.resolve()
    prompt_suffix = args.prompt_suffix.resolve() if args.prompt_suffix else None
    follow_up = args.follow_up.resolve() if args.follow_up else None
    if not (model_info_dir / f"{MODEL}.json").exists():
        sys.exit(f"no {MODEL}.json in {model_info_dir}")

    if args.single:
        run_single(Path(args.single[0]), int(args.single[1]), Path(args.single[2]), args.context_window, args.wall_clock_s,
                   model_info_dir, prompt_suffix, follow_up)
        return

    jobs = []
    for config in args.configs:
        config = config.resolve()
        rd = run_dir_for(config)
        mapping = {}
        for i, name, k in task_slots(config):
            mapping.setdefault(name, len(mapping))
            sd = rd / "tasks" / name / f"state{k}"
            if (args.only and name not in args.only) or finished(sd):
                continue
            jobs.append((config, i, sd))
        (rd / "tasks" / "task_mapping.json").write_text(json.dumps(mapping, indent=2))
    print(f"{len(jobs)} prototype tasks to run", flush=True)
    pre = subprocess.run([str(LOCA_PY), str(ROOT / "scripts" / "check_mcp_servers.py"), "--harness", "prototype",
                          *map(str, args.configs)],
                         capture_output=True, text=True)
    if pre.returncode != 0:
        sys.exit(f"MCP preflight failed; not running with missing tools:\n{pre.stdout[-3000:]}")
    print("MCP preflight: all servers up", flush=True)

    def attempt(job):
        config, i, sd = job
        for n in range(1, args.max_attempts + 1):
            if sd.exists():
                shutil.rmtree(sd)
            sd.mkdir(parents=True)
            p = subprocess.run([str(LOCA_PY), __file__, "--single", str(config), str(i), str(sd),
                                "--context-window", str(args.context_window), "--wall-clock-s", str(args.wall_clock_s),
                                "--model-info-dir", str(model_info_dir),
                                *(["--prompt-suffix", str(prompt_suffix)] if prompt_suffix else []),
                                *(["--follow-up", str(follow_up)] if follow_up else [])],
                               capture_output=True, text=True, env=isolated_environ())
            ev = json.loads((sd / "eval.json").read_text()) if (sd / "eval.json").exists() else None
            if ev and ev.get("status") == "success":
                return f"{config.stem} {sd.parent.name} {sd.name}: acc={ev['accuracy']} steps={ev['steps']} ({ev['ours_status']})"
            reason = ev.get("ours_status") if ev else (p.stderr.strip().splitlines() or ["?"])[-1][:200]
            (sd.parent / f"{sd.name}.attempt{n}.log").write_text(p.stdout[-5000:] + "\n" + p.stderr[-10000:])
            wait = 900 if reason == "usage_limit" else 300 if reason == "provider_capacity" else 30 * n
            print(f"  retry {n}/{args.max_attempts} {config.stem} {sd.parent.name} {sd.name}: {reason}; waiting {wait}s", flush=True)
            time.sleep(wait)
        return f"GAVE UP {config.stem} {sd.parent.name} {sd.name}"

    with ThreadPoolExecutor(args.workers) as pool:
        futs = [pool.submit(attempt, j) for j in jobs]
        for n, f in enumerate(as_completed(futs), 1):
            print(f"[{n}/{len(jobs)}] {f.result()}", flush=True)


if __name__ == "__main__":
    main()
