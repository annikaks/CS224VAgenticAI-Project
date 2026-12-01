#!/usr/bin/env python3
"""Aggregate multiple `loca run` output directories into one Experiment-1 comparison table.

Expects each run directory to follow scripts/run_baseline.sh's naming convention:
    results/<strategy>_<config_name>_<model>_<timestamp>/

Accuracy/steps are recomputed directly from tasks/**/eval.json rather than trusted from the
run's own results.json. Reason: if any task's state dir gets patched/merged in after the fact
(e.g. a task that failed under high concurrency and was re-run in isolation and copied back in
-- this happened for real during Experiment 1's derisk_8k pass), results.json still reflects
whatever was true when `loca run` originally finished and silently goes stale. eval.json files
are the ground truth per task. $ cost similarly comes straight from tasks/**/token_stats.json
(via compute_cost.py), never from results.json, which doesn't track cost at all for this path.
"""
import argparse
import csv
import json
from pathlib import Path

from compute_cost import compute_cost, load_pricing


KNOWN_STRATEGIES = ["memory_tool", "react-reset", "react", "ptc", "prototype"]  # longest/most-specific first


def parse_run_dir_name(name: str) -> dict:
    # run_baseline.sh writes <strategy>_<config_name>_<model>_<timestamp>; strategy, config_name
    # and model may all themselves contain underscores (e.g. "memory_tool", "diverse5_8k"), so
    # anchor strategy against the known strategy names and timestamp (last 2 parts:
    # YYYYMMDD_HHMMSS) from the right, rather than assuming single-token splits.
    strategy = next((s for s in KNOWN_STRATEGIES if name.startswith(s + "_")), None)
    if strategy is None:
        return {"strategy": name, "config_name": "", "model": "", "timestamp": ""}
    rest = name[len(strategy) + 1 :]
    parts = rest.split("_")
    if len(parts) < 3:
        return {"strategy": strategy, "config_name": "", "model": "", "timestamp": ""}
    timestamp = "_".join(parts[-2:])
    middle = parts[:-2]
    # config names here are "derisk_8k" / "derisk_128k" / "scale_32k" / "scale_256k" / "diverse5_8k" (2 tokens)
    config_name = "_".join(middle[:2])
    model = "_".join(middle[2:])
    return {"strategy": strategy, "config_name": config_name, "model": model, "timestamp": timestamp}


def load_answer_key_reads(results_dir: Path) -> set:
    """(run_dir, task, state) of runs that read their task's answer key (see integrity.py)."""
    path = results_dir / "_audit" / "integrity.jsonl"
    if not path.exists():
        return set()
    return {(r["run_dir"], r["task"], r["state"])
            for r in map(json.loads, path.read_text().splitlines()) if r["answer_key_read"]}


def summarize_from_evals(run_dir: Path, answer_key_reads: set = frozenset()) -> dict:
    accuracies, clean, steps_list = [], [], []
    for eval_file in (run_dir / "tasks").rglob("eval.json"):
        data = json.loads(eval_file.read_text())
        if data.get("accuracy") is not None:
            accuracies.append(data["accuracy"])
            key = (run_dir.name, eval_file.parent.parent.name, eval_file.parent.name)
            clean.append(0.0 if key in answer_key_reads else data["accuracy"])
        if data.get("steps") is not None:
            steps_list.append(data["steps"])
    return {
        "num_tasks": len(accuracies),
        "avg_accuracy": round(sum(accuracies) / len(accuracies), 4) if accuracies else None,
        # Passes that read the task's answer key count as failures here.
        "clean_accuracy": round(sum(clean) / len(clean), 4) if clean else None,
        "avg_steps": round(sum(steps_list) / len(steps_list), 2) if steps_list else None,
    }


def summarize_peak_tokens(run_dir: Path) -> dict:
    # Peak tokens = the largest single model call in a task (prompt + completion): the most
    # context the model had to hold at once. Experiment 1 reports it alongside accuracy and $.
    peaks = []
    for stats_file in (run_dir / "tasks").rglob("token_stats.json"):
        entries = json.loads(stats_file.read_text()).get("usage_tracking", [])
        if entries:
            peaks.append(max(e.get("prompt_tokens", 0) + e.get("completion_tokens", 0) for e in entries))
    return {
        "avg_peak_tokens": round(sum(peaks) / len(peaks)) if peaks else None,
        "max_peak_tokens": max(peaks) if peaks else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results_dir", type=Path, help="Directory containing one subdir per loca run (default: results/)")
    parser.add_argument("--out", type=Path, required=True, help="Output CSV path")
    args = parser.parse_args()

    pricing = load_pricing()
    answer_key_reads = load_answer_key_reads(args.results_dir)
    rows = []
    for run_dir in sorted(args.results_dir.iterdir()):
        if not run_dir.is_dir() or not (run_dir / "tasks").is_dir():
            continue

        meta = parse_run_dir_name(run_dir.name)
        row = {"run_dir": run_dir.name, **meta, **summarize_from_evals(run_dir, answer_key_reads),
               **summarize_peak_tokens(run_dir)}

        try:
            cost = compute_cost(run_dir, meta["model"], pricing)
            row["total_prompt_tokens"] = cost["total_prompt_tokens"]
            row["total_completion_tokens"] = cost["total_completion_tokens"]
            row["total_cost_usd"] = cost["total_cost_usd"]
        except KeyError as e:
            row["total_prompt_tokens"] = None
            row["total_completion_tokens"] = None
            row["total_cost_usd"] = None
            print(f"[warn] {run_dir.name}: {e}")

        rows.append(row)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "run_dir", "strategy", "config_name", "model", "timestamp", "num_tasks",
        "avg_accuracy", "clean_accuracy", "avg_steps", "avg_peak_tokens", "max_peak_tokens",
        "total_prompt_tokens", "total_completion_tokens", "total_cost_usd",
    ]
    with args.out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows -> {args.out}")


if __name__ == "__main__":
    main()
