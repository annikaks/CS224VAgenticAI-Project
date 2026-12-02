#!/usr/bin/env python3
"""Re-run LOCA-bench's grader on finished tasks to recover *why* each one passed or failed.

At run time each env's grader logs its detailed checks (which product was missed, which
column name was wrong, ...) to a logger that mostly never reaches disk, and eval.json only
keeps a pass/fail. The agent's final state (agent_workspace/, local_db/, groundtruth) is
preserved per task, so the grader can be replayed afterwards, deterministically and with no
model calls.

Every env's constructor calls reset(), which regenerates task data. So the env is built on a
throwaway directory, every path attribute is then repointed at a *copy* of the preserved task
state, and only then is the grader (env.step) called. The original results are never touched.
Each re-grade is checked against the task's original accuracy; a mismatch is flagged rather
than trusted.

Usage: python3 analysis/regrade.py results/<run_dir> [<run_dir> ...] [--workers 8]
Writes results/_regrade/<run_dir>/<TaskName>__state<k>.json
"""
import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCA_DIR = ROOT / "external" / "loca-bench"
LOCA_PY = LOCA_DIR / ".venv" / "bin" / "python3"
OUT_ROOT = ROOT / "results" / "_regrade"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aggregate_results import parse_run_dir_name  # noqa: E402

WORKER = r'''
import contextlib, importlib, io, json, os, shutil, sys, tempfile, traceback
from pathlib import Path

state_dir, env_class, env_params, loca_dir, out_path = sys.argv[1:6]
sys.path.insert(0, loca_dir)
os.chdir(loca_dir)
tmp = Path(tempfile.mkdtemp(prefix="regrade_"))
A, B = tmp / "A", tmp / "B"
result = {"state_dir": state_dir}
try:
    shutil.copytree(state_dir, A, symlinks=True,
                    ignore=shutil.ignore_patterns("trajectory.json", "token_stats.json", "ours_run", "requests"))
    B.mkdir()
    mod, cls = env_class.rsplit(".", 1)
    Env = getattr(importlib.import_module(mod), cls)
    params = {}
    for k, v in json.loads(env_params).items():
        if isinstance(v, str):
            v = v.replace("{task_workspace}", str(B)).replace("{agent_workspace}", str(B / "agent_workspace"))
        params[k] = v
    params["task_dir"] = str(B)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        env = Env(**params)

    b, a = str(B), str(A)
    def repoint(v):
        if isinstance(v, Path) and str(v).startswith(b):
            return Path(a + str(v)[len(b):])
        if isinstance(v, str) and v.startswith(b):
            return a + v[len(b):]
        if isinstance(v, dict):
            return {k: repoint(x) for k, x in v.items()}
        if isinstance(v, list):
            return [repoint(x) for x in v]
        return v
    for k, v in list(vars(env).items()):
        if k != "logger":
            setattr(env, k, repoint(v))

    (A / "logs").mkdir(exist_ok=True)
    (A / "logs" / "env.log").write_text("")
    if hasattr(env, "_setup_logging"):
        env._setup_logging()
    with contextlib.redirect_stdout(io.StringIO()) as so:
        obs, reward, term, trunc, info = env.step("claim_done")
    result.update({
        "regrade_accuracy": float(reward),
        "observation": obs if isinstance(obs, str) else str(obs),
        "info": json.loads(json.dumps(info, default=str)),
        "grader_log": (A / "logs" / "env.log").read_text(errors="replace"),
        "stdout": so.getvalue()[-20000:],
    })
except Exception:
    result["error"] = traceback.format_exc()[-5000:]
finally:
    shutil.rmtree(tmp, ignore_errors=True)
Path(out_path).write_text(json.dumps(result, indent=1))
'''


def config_entries(config_name: str) -> dict:
    """(task_name, state_index) -> config entry, in the config file's own order."""
    entries, seen = {}, {}
    for cfg in json.loads((ROOT / "configs" / f"{config_name}.json").read_text())["configurations"]:
        k = seen.get(cfg["name"], 0)
        entries[(cfg["name"], k)] = cfg
        seen[cfg["name"]] = k + 1
    return entries


def regrade_task(state_dir: Path, cfg: dict, out_path: Path) -> dict:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [str(LOCA_PY), "-c", WORKER, str(state_dir), cfg["env_class"],
         json.dumps(cfg.get("env_params", {})), str(LOCA_DIR), str(out_path)],
        capture_output=True, text=True, timeout=3600,
    )
    if not out_path.exists():
        out_path.write_text(json.dumps({"state_dir": str(state_dir), "error": proc.stderr[-5000:]}, indent=1))
    result = json.loads(out_path.read_text())
    orig = json.loads((state_dir / "eval.json").read_text()).get("accuracy")
    result["original_accuracy"] = orig
    result["consistent"] = result.get("regrade_accuracy") == orig if "regrade_accuracy" in result else None
    out_path.write_text(json.dumps(result, indent=1))
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dirs", nargs="+", type=Path)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--failed-only", action="store_true", help="only re-grade tasks with accuracy 0")
    args = ap.parse_args()

    jobs = []
    for run_dir in args.run_dirs:
        meta = parse_run_dir_name(run_dir.name)
        entries = config_entries(meta["config_name"])
        for eval_file in sorted(run_dir.glob("tasks/*/state*/eval.json")):
            task, state = eval_file.parent.parent.name, eval_file.parent.name
            if args.failed_only and json.loads(eval_file.read_text()).get("accuracy") != 0:
                continue
            out = OUT_ROOT / run_dir.name / f"{task}__{state}.json"
            # A task rerun after its last re-grade has a newer eval.json; its old verdict is stale.
            if (out.exists() and json.loads(out.read_text()).get("consistent") is not None
                    and out.stat().st_mtime >= eval_file.stat().st_mtime):
                continue
            jobs.append((eval_file.parent.resolve(), entries[(task, int(state[len("state"):]))], out))

    print(f"{len(jobs)} tasks to re-grade")
    bad = 0
    with ThreadPoolExecutor(args.workers) as pool:
        futs = {pool.submit(regrade_task, *j): j for j in jobs}
        for f in as_completed(futs):
            r = f.result()
            if r.get("consistent") is not True:
                bad += 1
                print(f"[!] {futs[f][0]}: consistent={r.get('consistent')} "
                      f"orig={r.get('original_accuracy')} regrade={r.get('regrade_accuracy')} "
                      f"err={(r.get('error') or '')[-300:]!r}")
    print(f"done; {len(jobs) - bad}/{len(jobs)} reproduced the original grade")


if __name__ == "__main__":
    main()
