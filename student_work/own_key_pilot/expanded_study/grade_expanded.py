"""Grade saved expanded-study workspaces on copies. Never call a model."""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import openpyxl

PILOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PILOT))
from grade_at_cap import grade, hashes, REGRADER  # Reuse the existing copy-only grader.
sys.path.insert(0, str(PILOT.parent / "trajectory_analysis"))
from trace_facts import context_events, message_history, scan_history


def read_json(path):
    return json.loads(path.read_text())


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def http_usage(logs):
    """Use actual provider fields; do not inherit upstream zero defaults."""
    result = {"usage_source": "http_attempts.jsonl", "usage_calls": len(logs)}
    complete = True
    any_known = False
    for field, known in [("prompt_tokens", "known_prompt_tokens"),
                         ("completion_tokens", "known_completion_tokens"),
                         ("total_tokens", "known_total_tokens")]:
        values = []
        for entry in logs:
            value = entry.get("usage", {}).get(field)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                values.append(value)
        result[known] = sum(values) if values else None
        result[field] = sum(values) if logs and len(values) == len(logs) else None
        complete = complete and result[field] is not None
        any_known = any_known or bool(values)
    result["usage_status"] = "recorded" if complete else "partial" if any_known else "missing"
    return result


def checkpoint_activity(history, state):
    """Count attempted note operations separately from actual file creation."""
    reads, writes = 0, 0
    for message in history:
        for call in message.get("tool_calls", []):
            function = call.get("function", {})
            name = function.get("name", "")
            arguments = function.get("arguments", {})
            if "progress.md" not in json.dumps(arguments):
                continue
            if "read" in name:
                reads += 1
            if "write" in name or "edit" in name:
                writes += 1
    note = state / "agent_workspace/progress.md"
    return {"checkpoint_file_present": note.is_file(),
            "checkpoint_file_bytes": note.stat().st_size if note.is_file() else 0,
            "attempted_checkpoint_reads": reads, "attempted_checkpoint_writes": writes}


def frozen_settings(manifest):
    return manifest.get("frozen", manifest.get("freeze", manifest))


def verify_current_source(manifest):
    """Check the current source/prompt without changing the frozen protocol."""
    expected = frozen_settings(manifest)
    source = PILOT / "loca_source/inference/run_react.py"
    prompt = PILOT / "checkpoint_prompt.txt"
    if sha256(source) != expected["source_file_sha256"]:
        raise ValueError("Current runner source changed after the policy freeze.")
    if sha256(prompt) != expected.get("prompt_sha256", expected.get("checkpoint_prompt_sha256")):
        raise ValueError("Current checkpoint prompt changed after the policy freeze.")
    files = expected.get("source_tree_files", manifest.get("source_tree_files"))
    if files is not None:
        source_root = PILOT / "loca_source"
        excluded = {"__pycache__", ".venv", "node_modules", ".git", ".cache", "cache", "outputs", "tasks"}
        paths = [path for path in source_root.rglob("*") if path.is_file()
                 and path.suffix in (".py", ".json", ".yaml", ".yml", ".toml")
                 and not set(path.relative_to(source_root).parts).intersection(excluded)]
        actual = {path.relative_to(source_root).as_posix(): sha256(path) for path in sorted(paths)}
        digest = hashlib.sha256(json.dumps(actual, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if actual != files or digest != expected.get("source_tree_sha256", manifest.get("source_tree_sha256")):
            raise ValueError("Current source-tree file hashes differ from the frozen protocol.")
    for key, path in [("launcher_sha256", PILOT / "run_pilot.py"),
                      ("guard_sha256", PILOT / "http_guard/sitecustomize.py")]:
        if expected.get(key) is not None and sha256(path) != expected[key]:
            raise ValueError("Current frozen helper changed: " + path.name)
    return {"runner_sha256": sha256(source), "prompt_sha256": sha256(prompt),
            "source_tree_files_checked": len(files) if files is not None else None}


def read_manifest(path, progress_path=None):
    manifest = read_json(path)
    cells = manifest.get("cells", manifest.get("planned_cells", []))
    if len(cells) != 12 or len({cell["cell_id"] for cell in cells}) != 12:
        raise ValueError("The frozen manifest must contain 12 uniquely identified cells.")
    progress_path = progress_path or path.parent / "progress.json"
    progress_record = read_json(progress_path) if progress_path.is_file() else {}
    progress = progress_record.get("cases", {})
    if progress and progress_record.get("protocol_sha256") != sha256(path):
        raise ValueError("Progress belongs to a different frozen protocol.")
    cells = [dict(cell, **{"run_dir": progress.get(cell["cell_id"], {}).get("run_dir", cell.get("run_dir"))})
             for cell in cells]
    return manifest, cells


def run_path(cell, manifest_path):
    path = Path(cell.get("run_dir") or cell["run_area"])
    return path.resolve() if path.is_absolute() else (manifest_path.parent / path).resolve()


def workbook_values(path):
    """Compare sheet names and cell values, rather than ZIP timestamps or hashes."""
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        return {sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)]
                for sheet in workbook.worksheets}
    finally:
        workbook.close()


def inspect_cell(cell, manifest, manifest_path):
    """Retain every planned cell, including missing and infrastructure-failed cells."""
    raw = run_path(cell, manifest_path)
    row = {"cell_id": cell["cell_id"], "seed": cell["seed"],
           "condition": cell["condition"], "context_tokens": cell["context_tokens"], "run_dir": str(raw),
           "cell_status": "pending", "official_score": None,
           "primary_eligible": False, "episode_completed": None,
           "normal_completion": None, "model_requests": None,
           "trim_count": None, "reset_count": None,
           "repeat_candidates": None, "prompt_tokens": None,
           "completion_tokens": None, "known_prompt_tokens": None,
           "known_completion_tokens": None, "usage_status": "missing",
           "total_tokens": None, "known_total_tokens": None,
           "warnings": []}
    if not cell.get("run_dir") or not (raw / "launcher_exit.json").is_file():
        return row, None
    try:
        if cell.get("run_area") and not raw.is_relative_to(Path(cell["run_area"]).resolve()):
            raise ValueError("Recorded run directory is outside this cell's declared run area.")
        if any(path.is_symlink() for path in raw.rglob("*")):
            raise ValueError("Raw run contains a symlink.")
        finished = read_json(raw / "launcher_exit.json")
        budget = read_json(raw / "http_budget.json")
        plan = read_json(raw / "launcher_plan.json")
        traces = list(raw.glob("tasks/*/state*/trajectory.json"))
        configs = list(raw.glob("config*.json"))
        if len(traces) != 1 or len(configs) != 1:
            raise ValueError("Expected one trajectory and one saved config.")
        state = traces[0].parent
        trace = read_json(traces[0])
        config = read_json(configs[0])["configurations"][0]
        if cell.get("config_path"):
            planned_config = Path(cell["config_path"])
            if not planned_config.is_absolute():
                planned_config = manifest_path.parent / planned_config
            if sha256(planned_config) != cell["config_sha256"]:
                raise ValueError("The frozen cell config file changed.")
            if read_json(planned_config)["configurations"][0] != config:
                raise ValueError("Saved run config differs from the frozen cell config.")
        task = trace["task"]
        if task["env_class"] != config["env_class"] or task["env_params"] != config["env_params"]:
            raise ValueError("Saved config contradicts trajectory task metadata.")
        if task["env_params"].get("seed") != cell["seed"]:
            raise ValueError("Recorded environment seed contradicts the planned cell.")
        if config["mcp_servers"]["python_execute"]["enabled"] is not False:
            raise ValueError("Python execution was not disabled.")
        attempts = budget["attempts"]
        row["model_requests"] = attempts
        if not isinstance(attempts, int) or isinstance(attempts, bool) or not 1 <= attempts <= 20:
            raise ValueError("Request count is outside the frozen 1-to-20 budget.")
        if budget["limit"] != 20 or finished["http_attempts"] != attempts:
            raise ValueError("Launcher and HTTP counter disagree.")
        if plan.get("min_interval_seconds") != 20 or budget.get("min_interval_seconds") != 20:
            raise ValueError("This study requires the same 20-second request spacing.")
        command = plan["command"]
        for option, value in [("--max-context-size", cell["context_tokens"]),
                              ("--max-tokens", 2048), ("--max-tool-uses", 40)]:
            if int(command[command.index(option) + 1]) != value:
                raise ValueError("Frozen command setting differs: " + option)
        checkpoint = cell["condition"] == "checkpoint32"
        if plan.get("checkpoint_prompt_applied") is not checkpoint:
            raise ValueError("Checkpoint prompt application contradicts the condition.")
        if ("--context-reset" in command) != (cell["condition"] == "clearing32"):
            raise ValueError("Context reset flag contradicts the condition.")
        row["request_spacing_seconds"] = plan["min_interval_seconds"]
        logs = [json.loads(line) for line in (raw / "http_attempts.jsonl").read_text().splitlines()]
        row["http_status_counts"] = {str(status): sum(entry.get("http_status") == status for entry in logs)
                                     for status in {entry.get("http_status") for entry in logs}}
        if len(logs) != attempts or [entry.get("attempt") for entry in logs] != list(range(1, attempts + 1)):
            raise ValueError("HTTP log does not cover every counted request.")
        history, _ = message_history(trace)
        candidates = scan_history(history)
        last_assistant_index = None
        for index, message in enumerate(history):
            if isinstance(message, dict) and message.get("role") == "assistant":
                last_assistant_index = index
        terminal_api_error = any(
            item["kind"] in ("api_error", "quota_or_rate_limit", "harness_context_error")
            and item.get("message_index") == last_assistant_index for item in candidates)
        row["repeat_candidates"] = sum(item["kind"] == "possible_repeat" for item in candidates)
        row.update(checkpoint_activity(history, state))
        counts, _ = context_events(trace)
        row.update({key: counts[key] for key in ("trim_count", "reset_count")})
        row.update(http_usage(logs))
        row["episode_completed"] = trace.get("metrics", {}).get("completed")
        claimed_done = any(call.get("function", {}).get("name") == "claim_done_claim_done"
                           for message in history if isinstance(message, dict)
                           for call in message.get("tool_calls", []) if isinstance(call, dict))
        native_eval = read_json(state / "eval.json") if (state / "eval.json").is_file() else None
        # Canvas also evaluates a normal final message without the claim_done tool.
        # Keep valid premature stopping as a task outcome, rather than excluding it.
        row["claimed_done_tool"] = claimed_done
        row["normal_completion"] = (row["episode_completed"] is True and native_eval is not None
                                    and native_eval.get("status") == "success")
        row["native_score"] = native_eval.get("accuracy") if native_eval else None
        if row["normal_completion"]:
            metrics = trace["metrics"]
            if native_eval.get("steps") != metrics.get("total_steps") or native_eval.get("accuracy") != metrics.get("accuracy"):
                raise ValueError("Native evaluation contradicts metrics.")
        row["model"] = trace.get("provider_payload", {}).get("model")
        expected = frozen_settings(manifest)
        if plan.get("source_file_sha256") != expected["source_file_sha256"]:
            raise ValueError("Frozen source_file_sha256 does not match launcher metadata.")
        prompt_hash = expected.get("prompt_sha256", expected.get("checkpoint_prompt_sha256"))
        if prompt_hash is not None and plan.get("prompt_sha256", plan.get("checkpoint_prompt_sha256")) != prompt_hash:
            raise ValueError("Frozen checkpoint prompt hash does not match launcher metadata.")
        expected_model = expected.get("model", manifest.get("model"))
        if expected_model is not None and row["model"] != expected_model:
            raise ValueError("Recorded model does not match the frozen model.")
        if any(entry.get("http_status") != 200 or entry.get("network_exception_class") or entry.get("api_error") for entry in logs):
            row["cell_status"] = "excluded_infrastructure"
            row["warnings"].append("Non-200 or unknown HTTP status; excluded from primary scores.")
        elif terminal_api_error:
            row["cell_status"] = "excluded_infrastructure"
            row["warnings"].append("Saved terminal API or harness error; excluded from primary scores.")
        elif not row["normal_completion"] and not (attempts == 20 and row["episode_completed"] is False):
            raise ValueError("Neither normal completion nor an incomplete 20-request capped attempt.")
        elif row["normal_completion"] and finished.get("return_code") != 0:
            raise ValueError("Normally completed episode has an unexpected launcher exit code.")
        elif not row["normal_completion"] and finished.get("return_code") not in (0, 1):
            raise ValueError("Capped episode has an unexpected launcher exit code.")
        else:
            row["cell_status"] = "ready_for_grading"
        details = {"state": state, "config": config, "trace": trace,
                   "groundtruth": workbook_values(state / "groundtruth_workspace/exam_schedule.xlsx")}
        return row, details
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        row["cell_status"] = "invalid_or_missing_evidence"
        row["warnings"].append(str(error))
        return row, None


def load_worker():
    spec = importlib.util.spec_from_file_location("expanded_partner_regrader", REGRADER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.WORKER


def grade_study(manifest_path, output, progress_path=None):
    manifest, cells = read_manifest(manifest_path, progress_path)
    source_check = verify_current_source(manifest)
    # Pending cells may still be running. Hash only finished, recorded runs.
    raw_paths = [run_path(cell, manifest_path) for cell in cells
                 if cell.get("run_dir") and (run_path(cell, manifest_path) / "launcher_exit.json").is_file()]
    forbidden = [Path(cell["run_area"]).resolve() for cell in cells]
    if output.exists() or any(output.is_relative_to(raw) for raw in forbidden + raw_paths):
        raise ValueError("Choose a new output file outside every raw run directory.")
    before = {str(raw): hashes(raw) for raw in raw_paths if raw.is_dir()}
    worker = load_worker()
    rows, details_by_id, controls, targets, environments = [], {}, {}, {}, {}
    for cell in cells:
        row, details = inspect_cell(cell, manifest, manifest_path)
        rows.append(row)
        if details:
            details_by_id[row["cell_id"]] = details
            targets.setdefault(str(row["seed"]), []).append(details["groundtruth"])
            environments.setdefault(str(row["seed"]), []).append((details["config"]["env_class"], details["config"]["env_params"]))
    matches = {seed: all(value == values[0] for value in values) for seed, values in targets.items()}
    environment_matches = {seed: all(value == values[0] for value in values) for seed, values in environments.items()}
    try:
        with tempfile.TemporaryDirectory(prefix="cs224v_expanded_grades_") as folder:
            temporary = Path(folder)
            for row in rows:
                if row["cell_status"] != "ready_for_grading":
                    continue
                seed = str(row["seed"])
                details = details_by_id[row["cell_id"]]
                if not matches[seed] or not environment_matches[seed]:
                    row["cell_status"] = "invalid_groundtruth_mismatch"
                    continue
                try:
                    if controls.get(seed, {}).get("error"):
                        raise ValueError("The grader controls failed for this seed.")
                    if seed not in controls:
                        checked = {}
                        for label, workbook, expected in [("oracle_NOT_AGENT_RESULT", "groundtruth_workspace", 1.0),
                                                          ("blank_NOT_AGENT_RESULT", "initial_workspace", 0.0)]:
                            copied = temporary / ("seed" + seed + "_" + label)
                            shutil.copytree(details["state"], copied)
                            shutil.copyfile(copied / workbook / "exam_schedule.xlsx", copied / "agent_workspace/exam_schedule.xlsx")
                            result = grade(copied, details["config"], worker, temporary / (seed + label + ".json"))
                            if result["regrade_accuracy"] != expected:
                                raise ValueError("Grader control failed: " + label)
                            checked[label] = result
                        controls[seed] = checked
                    result = grade(details["state"], details["config"], worker, temporary / (row["cell_id"] + ".json"))
                    score = result["regrade_accuracy"]
                    if row["normal_completion"] and row["native_score"] != score:
                        raise ValueError("Copy-only grade disagrees with native evaluation.")
                    row.update(cell_status="graded", official_score=score, primary_eligible=True,
                               grade_method="official grader on copied final state, within 20 requests",
                               grader_result=result)
                except (OSError, ValueError, RuntimeError, shutil.Error, subprocess.TimeoutExpired) as error:
                    if seed not in controls:
                        controls[seed] = {"error": str(error)}
                    row["cell_status"] = "grader_error"
                    row["warnings"].append(str(error))
    finally:
        after = {str(raw): hashes(raw) for raw in raw_paths if raw.is_dir()}
        if before != after:
            raise RuntimeError("Raw files changed during offline grading; do not trust this report.")
    report = {"kind": "expanded_copy_only_final_state_grades", "model_api_calls": 0,
              "manifest": str(manifest_path), "manifest_sha256": sha256(manifest_path),
              "planned_cells": 12, "cells": rows, "grader_controls_NOT_AGENT_RESULTS": controls,
              "within_seed_groundtruth_values_match": matches,
              "groundtruth_cells_recorded_per_seed": {seed: len(values) for seed, values in targets.items()},
              "within_seed_environment_parameters_match": environment_matches,
              "current_source_verification": source_check,
              "worker_source": str(REGRADER), "worker_sha256": hashlib.sha256(worker.encode()).hexdigest(),
              "analysis_helper_sha256": sha256(Path(__file__)),
              "raw_hashes_before": before, "raw_hashes_after": after, "raw_files_unchanged": True}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as file:
        json.dump(report, file, indent=2, default=str)
        file.write("\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--progress", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    report = grade_study(args.manifest.resolve(), args.out.resolve(), args.progress)
    print("Saved", args.out, "with", sum(row["primary_eligible"] for row in report["cells"]), "graded cells out of 12 planned.")


if __name__ == "__main__":
    main()
