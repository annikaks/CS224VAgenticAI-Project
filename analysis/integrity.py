#!/usr/bin/env python3
"""Flag LOCA-bench task runs that read the task's answer key or reached outside their sandbox.

LOCA-bench stores each task's answer key (groundtruth_workspace/) next to the agent's
workspace, and its python_execute tool runs agent-written code unsandboxed, so an agent can
open the answer key. Some did, and some passed because of it (one copied the expected CSVs
straight into its workspace). The filesystem MCP tool is restricted to agent_workspace; the
leak is only through code execution.

A task counts as answer_key_read when a tool call's arguments name a file under
groundtruth_workspace/ and that call returned content rather than an error. Listing the
directory alone does not count. Experiment 1 reports accuracy both raw and with such passes
counted as failures ("clean accuracy"), identically for every strategy.

Usage: python3 analysis/integrity.py   -> results/_audit/integrity.jsonl (+ summary to stdout)
"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
OUT = RESULTS / "_audit" / "integrity.jsonl"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from aggregate_results import parse_run_dir_name  # noqa: E402
from failure_analysis import case_label  # noqa: E402

GT_FILE = re.compile(r"groundtruth_workspace/([\w.\-]+\.(?:json|csv|txt|md|xlsx|jsonl|py|tar\.gz))")
ERROR = re.compile(r"Traceback|No such file|FileNotFoundError|Errno|STDERR ===\s*\S|is_error\W+true", re.I)
CLOUD_CLI = re.compile(r"[\"'\[\s](gsutil|gcloud|bq)[\"'\s,]")


def calls_react(state_dir: Path):
    d = json.loads((state_dir / "trajectory.json").read_text())
    msgs = d.get("conversation", {}).get("full_messages_history") or d.get("messages", [])
    res = {m.get("tool_call_id"): str(m.get("content")) for m in msgs if m.get("role") == "tool"}
    for m in msgs:
        for c in m.get("tool_calls") or []:
            yield c.get("function", {}).get("arguments", "") or "", res.get(c.get("id"), "")


def calls_ours(state_dir: Path):
    for action in (state_dir / "ours_run" / "trace").glob("step_*/call_*/action.json"):
        obs = "\n".join(p.read_text(errors="replace") for p in action.parent.glob("observation*") if p.is_file())
        meta = action.parent / "meta.json"
        if meta.exists() and (json.loads(meta.read_text()).get("details") or {}).get("is_error"):
            obs = "is_error: true\n" + obs
        yield json.dumps(json.loads(action.read_text()).get("arguments", {})), obs


def check(state_dir: Path) -> dict:
    calls = calls_ours(state_dir) if (state_dir / "ours_run").is_dir() else calls_react(state_dir)
    gt_files, cloud = set(), False
    for args, result in calls:
        args_text = args.replace("\\n", "\n").replace('\\"', '"')
        files = GT_FILE.findall(args_text)
        if files and len(result) > 150 and not ERROR.search(result[:4000]):
            gt_files.update(files)
        if CLOUD_CLI.search(args_text) and re.search(r"subprocess|os\.system|os\.popen|check_output", args_text):
            cloud = True
    return {"answer_key_read": bool(gt_files), "answer_key_files": sorted(gt_files), "real_cloud_cli": cloud}


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for run_dir in sorted(RESULTS.iterdir()):
        if not run_dir.is_dir() or run_dir.name.startswith("_") or not (run_dir / "tasks").is_dir():
            continue
        meta = parse_run_dir_name(run_dir.name)
        if not meta["config_name"]:
            continue
        for ev in sorted(run_dir.glob("tasks/*/state*/eval.json")):
            data = json.loads(ev.read_text())
            label = case_label(meta, data)
            if label is None:
                continue
            try:
                flags = check(ev.parent)
            except (json.JSONDecodeError, FileNotFoundError):
                continue
            rows.append({"strategy": label[0], "size": label[1], "task": ev.parent.parent.name,
                         "state": ev.parent.name, "run_dir": run_dir.name,
                         "accuracy": data.get("accuracy"), **flags})
    OUT.write_text("".join(json.dumps(r) + "\n" for r in rows))

    by = defaultdict(Counter)
    for r in rows:
        k = (r["strategy"], r["size"])
        by[k]["n"] += 1
        by[k]["pass"] += r["accuracy"] == 1.0
        by[k]["pass_with_answer_key"] += r["accuracy"] == 1.0 and r["answer_key_read"]
        by[k]["answer_key_read"] += r["answer_key_read"]
        by[k]["real_cloud_cli"] += r["real_cloud_cli"]
    print(f"{'strategy':12} {'size':5} {'n':>3} {'pass':>4} {'pass+key':>8} {'key reads':>9} {'real cloud':>10}")
    for (s, z), c in sorted(by.items()):
        print(f"{s:12} {z:5} {c['n']:3} {c['pass']:4} {c['pass_with_answer_key']:8} {c['answer_key_read']:9} {c['real_cloud_cli']:10}")
    print(f"-> {OUT}")


if __name__ == "__main__":
    main()
