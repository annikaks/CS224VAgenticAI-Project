"""Check capped workspace quality on copies with LOCA's grader; no model calls."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
PILOT = Path(__file__).resolve().parent
PROJECT = PILOT.parents[1]
REGRADER = PROJECT / "analysis/regrade.py"


def hashes(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def grade(state, config, worker, output):
    env = os.environ.copy()
    for name in ["LOCA_OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "CS224V_HTTP_COUNTER"]:
        env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.run([
        str(PROJECT / ".venv/bin/python"), "-c", worker, str(state),
        config["env_class"], json.dumps(config["env_params"]),
        str(PILOT / "loca_source"), str(output),
    ], env=env, capture_output=True, text=True, timeout=120)
    if process.returncode != 0 or not output.is_file():
        raise RuntimeError("Grader worker failed: " + process.stderr[-3000:])
    result = json.loads(output.read_text())
    if result.get("error") or result.get("regrade_accuracy") not in [0.0, 1.0]:
        raise RuntimeError("No valid official grade: " + json.dumps(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    raw, output = args.run_dir.resolve(), args.out.resolve()
    if output.exists() or output.is_relative_to(raw) or output.is_relative_to(PILOT / "outputs"):
        parser.error("Choose a NEW output path outside every raw pilot output directory.")
    if any(p.is_symlink() for p in raw.rglob("*")):
        parser.error("Raw state has symlinks; inspect them before copying/grading.")
    before = hashes(raw)
    budget = json.loads((raw / "http_budget.json").read_text())
    finished = json.loads((raw / "launcher_exit.json").read_text())
    if budget["attempts"] != 20 or budget["limit"] != 20 or finished["http_attempts"] != 20:
        parser.error("This check requires a finished launcher at the 20-request cap.")
    traces = list(raw.glob("tasks/*/state*/trajectory.json"))
    if len(traces) != 1:
        parser.error("Expected exactly one task trajectory.")
    trace = json.loads(traces[0].read_text())
    if trace["metrics"]["completed"] is not False:
        parser.error("This check is only for an incomplete episode at the request cap.")
    config = json.loads((PILOT / "canvas_pilot.json").read_text())["configurations"][0]
    assert config["env_class"] == trace["task"]["env_class"]
    assert config["env_params"] == trace["task"]["env_params"]

    # Import the pinned public helper and reuse its WORKER string unchanged.
    sys.path.insert(0, str(REGRADER.parent))
    spec = importlib.util.spec_from_file_location("partner_regrade_at_cap", REGRADER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    state = traces[0].parent
    try:
        with tempfile.TemporaryDirectory(prefix="cs224v_budget_grader_") as temporary:
            temp = Path(temporary)
            actual = grade(state, config, module.WORKER, temp / "actual.json")
            controls = {}
            for name, workbook, expected in [
                ("oracle_NOT_AGENT_RESULT", "groundtruth_workspace", 1.0),
                ("blank_NOT_AGENT_RESULT", "initial_workspace", 0.0),
            ]:
                copy = temp / name
                shutil.copytree(state, copy)
                # Answer-key access exists only in this disposable grader control.
                shutil.copyfile(copy / workbook / "exam_schedule.xlsx",
                                copy / "agent_workspace/exam_schedule.xlsx")
                checked = grade(copy, config, module.WORKER, temp / (name + ".json"))
                assert checked["regrade_accuracy"] == expected, (name, checked)
                controls[name] = checked
    finally:
        after = hashes(raw)
        assert before == after, "Original raw files changed; do not trust this check."

    report = {
        "kind": "official_final_state_check_at_request_cap", "raw_run": str(raw),
        "original_episode_completed": False, "model_api_calls": 0,
        "http_request_budget": 20, "official_final_state_score": actual["regrade_accuracy"],
        "interpretation": "Budgeted state quality; not a normally completed benchmark episode.",
        "grader_result": actual, "grader_controls_NOT_AGENT_RESULTS": controls,
        "worker_source": str(REGRADER),
        "worker_sha256": hashlib.sha256(module.WORKER.encode()).hexdigest(),
        "original_file_hashes_before": before, "original_file_hashes_after": after,
        "original_files_unchanged": True,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as file:
        json.dump(report, file, indent=2)
        file.write("\n")
    print(f"Budgeted final-state score: {actual['regrade_accuracy']}; original episode incomplete.")
    print(f"Controls passed (oracle=1, blank=0); raw hashes unchanged. Saved {output}")


if __name__ == "__main__":
    main()
