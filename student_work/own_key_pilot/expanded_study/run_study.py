"""Preview or resume the frozen 12-case Free Tier study; no calls without --execute."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
PILOT = HERE.parent
PROJECT = PILOT.parents[1]
SOURCE = PILOT / "loca_source"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)


def source_files():
    files = [p for p in SOURCE.rglob("*") if p.is_file() and p.suffix in [".py", ".json", ".yaml", ".yml", ".toml"]
             and not set(p.relative_to(SOURCE).parts).intersection({"__pycache__", ".venv", "node_modules", ".git", ".cache", "cache", "outputs", "tasks"})]
    return {p.relative_to(SOURCE).as_posix(): sha(p) for p in sorted(files)}


def prepare():
    base = json.loads((PILOT / "canvas_pilot.json").read_text())
    assert len(base["configurations"]) == 1
    assert not any(s.get("enabled", True) and s.get("type") == "python_execute"
                   for s in base["configurations"][0]["mcp_servers"].values()), "Python must stay disabled."
    (HERE / "configs").mkdir(exist_ok=True)
    cells, rng = [], random.Random(224)
    for seed in [123, 224, 321]:
        config = json.loads(json.dumps(base))
        config["configurations"][0]["env_params"]["seed"] = seed
        path = HERE / "configs" / f"canvas_seed{seed}.json"
        text = json.dumps(config, indent=2) + "\n"
        if path.exists():
            assert path.read_text() == text, f"Frozen config changed: {path}"
        else:
            path.write_text(text)
        conditions = [("react32", "react", 32000), ("clearing32", "clearing", 32000),
                      ("checkpoint32", "checkpoint", 32000), ("react64", "react", 64000)]
        rng.shuffle(conditions)
        for condition, arm, context in conditions:
            cell_id = f"seed{seed}_{condition}"
            cells.append({"cell_id": cell_id, "seed": seed, "condition": condition, "arm": arm,
                          "context_tokens": context, "config_path": str(path), "config_sha256": sha(path),
                          "run_area": str(HERE / "raw_runs" / cell_id)})
    tree = source_files()
    frozen = {"version": 1, "seeds": [123, 224, 321], "order_seed": 224, "cells": cells,
              "model": "gemini-3.5-flash-lite", "source_tree_files": tree,
              "source_tree_scope": ".py/.json/.yaml/.yml/.toml excluding caches, environments, node_modules, Git, outputs and tasks",
              "source_tree_sha256": hashlib.sha256(json.dumps(tree, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
              "source_file_sha256": sha(SOURCE / "inference/run_react.py"),
              "prompt_sha256": sha(PILOT / "checkpoint_prompt.txt"),
              "launcher_sha256": sha(PILOT / "run_pilot.py"),
              "guard_sha256": sha(PILOT / "http_guard/sitecustomize.py"),
              "request_cap": 20, "min_interval_seconds": 20, "max_tokens": 2048,
              "tool_cap": 40, "per_case_timeout_seconds": 900, "study_timeout_seconds": 5700,
              "pilot_seed42_excluded": True, "billing_upgrades_allowed": False}
    path = HERE / "protocol.json"
    if path.exists():
        protocol = json.loads(path.read_text())
        assert all(protocol.get(k) == v for k, v in frozen.items()), "Frozen protocol/source/prompt/config changed."
    else:
        protocol = {**frozen, "prepared_at_utc": datetime.now(timezone.utc).isoformat()}
        with path.open("x") as file:
            json.dump(protocol, file, indent=2)
    return protocol, sha(path)


def check_run(cell, protocol, previous=None):
    runs = [p for p in Path(cell["run_area"]).glob("*") if p.is_dir()]
    assert len(runs) == 1, "Expected exactly one fresh raw run; do not retry automatically."
    run = runs[0].resolve()
    plan = json.loads((run / "launcher_plan.json").read_text())
    budget = json.loads((run / "http_budget.json").read_text())
    finished = json.loads((run / "launcher_exit.json").read_text())
    requests = [json.loads(line) for line in (run / "http_attempts.jsonl").read_text().splitlines()]
    assert requests and all(r.get("http_status") == 200 and not r.get("network_exception_class") and not r.get("api_error") for r in requests), "Transport/quota failure: stop the entire study."
    assert not any(reason in ["length", "error"] for r in requests for reason in r.get("finish_reasons", [])), "Generation error/output cap needs manual classification."
    assert len(requests) == budget["attempts"] == finished["http_attempts"] <= 20
    assert budget["limit"] == 20 and plan["min_interval_seconds"] == 20
    assert plan["source_file_sha256"] == protocol["source_file_sha256"]
    assert plan["checkpoint_prompt_sha256"] == protocol["prompt_sha256"]
    assert plan["checkpoint_prompt_applied"] == (cell["arm"] == "checkpoint")
    assert plan["context_size"] == cell["context_tokens"] and plan["arm"] == cell["arm"]
    assert json.loads((run / "config_react.json").read_text()) == json.loads(Path(cell["config_path"]).read_text())
    traces = list(run.glob("tasks/*/state*/trajectory.json"))
    assert len(traces) == 1
    trace = json.loads(traces[0].read_text())
    completed = trace["metrics"]["completed"]
    messages = trace.get("conversation", {}).get("messages", trace.get("messages", []))
    terminal = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "assistant"), "")
    assert not (isinstance(terminal, str) and terminal.startswith(("Error: Failed to get response", "Error: Invalid parameter"))), "Terminal API error needs manual review."
    assert (completed is True and finished["return_code"] == 0) or (completed is False and budget["attempts"] == 20 and finished["return_code"] in [0, 1]), "Unexpected incomplete run or wall-clock timeout."
    evidence = {str(p.relative_to(run)): sha(p) for p in sorted(run.rglob("*")) if p.is_file()}
    if previous:
        assert previous["run_dir"] == str(run) and previous["run_file_hashes"] == evidence, "Finished raw evidence changed."
    return {"status": "finished", "run_dir": str(run), "return_code": finished["return_code"],
            "model_requests": budget["attempts"], "episode_completed": completed, "run_file_hashes": evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    protocol, protocol_hash = prepare()
    print("EXECUTION REQUESTED" if args.execute else "PREVIEW ONLY: configs/protocol saved; no API calls.", flush=True)
    for index, cell in enumerate(protocol["cells"]):
        print(f"{index + 1:02d}. {cell['cell_id']}: {cell['arm']}, {cell['context_tokens']} context, 20 requests, 20s spacing", flush=True)
    if not args.execute:
        return
    path = HERE / "progress.json"
    progress = json.loads(path.read_text()) if path.exists() else {"protocol_sha256": protocol_hash, "deadline_epoch": time.time() + 5700, "job_index": 0, "cases": {}}
    assert progress["protocol_sha256"] == protocol_hash, "Resume protocol mismatch."
    for index, cell in enumerate(protocol["cells"]):
        assert prepare()[1] == protocol_hash, "Frozen inputs changed before launch."
        previous = progress["cases"].get(cell["cell_id"])
        if previous:
            assert previous["status"] == "finished", "Previous unfinished/failed case requires manual review; no automatic retry."
            check_run(cell, protocol, previous)
            continue
        remaining = progress["deadline_epoch"] - time.time()
        assert remaining > 0, "95-minute study deadline reached."
        area = Path(cell["run_area"])
        assert not area.exists(), "Raw run area already exists; inspect before resuming."
        area.mkdir(parents=True)
        progress["job_index"] = index
        progress["cases"][cell["cell_id"]] = {"status": "running", "run_dir": None}
        save(path, progress)
        env = os.environ.copy()
        env.update({"LOCA_PILOT_CONFIG": cell["config_path"], "LOCA_PILOT_OUTPUTS": str(area), "LOCA_PILOT_SOURCE": str(SOURCE)})
        command = [str(PROJECT / ".venv/bin/python"), str(PILOT / "run_pilot.py"), "--execute", "--arm", cell["arm"], "--context-size", str(cell["context_tokens"]), "--request-spacing", "20"]
        process = None
        try:
            with (area / "controller.log").open("x") as log:
                process = subprocess.Popen(command, cwd=PILOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                process.wait(timeout=remaining)
            progress["cases"][cell["cell_id"]] = check_run(cell, protocol)
            progress["job_index"] = index + 1
            save(path, progress)
            print(f"FINISHED {index + 1}/12 {cell['cell_id']}: {progress['cases'][cell['cell_id']]['model_requests']} HTTP 200 requests", flush=True)
        except BaseException as error:
            if process is not None and process.poll() is None:
                process.send_signal(signal.SIGINT)  # Launcher closes its model-process group.
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
            runs = [p for p in area.glob("*") if p.is_dir()]
            progress["cases"][cell["cell_id"]] = {"status": "stopped", "run_dir": str(runs[0]) if len(runs) == 1 else None, "reason": str(error)}
            save(path, progress)
            raise SystemExit(f"STUDY STOPPED at {cell['cell_id']}: {error}. Evidence: {area}")
    progress["status"] = "finished"
    save(path, progress)
    print("All 12 matched cases finished; seed-42 development pilots remain separate.", flush=True)


if __name__ == "__main__":
    main()
