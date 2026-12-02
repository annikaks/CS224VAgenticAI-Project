"""Check and summarize the saved study. Standard library only; no API calls."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORDER = ["react32", "clearing32", "checkpoint32", "react64"]
LABELS = {"react32": "Basic agent 32K", "clearing32": "Clearing 32K",
          "checkpoint32": "Checkpoint prompt 32K", "react64": "Basic agent 64K control"}


def read_json(path):
    return json.loads(path.read_text())


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_evidence_files(evidence):
    """The archive manifest lists the original bytes, including the raw traces."""
    manifest = read_json(evidence / "MANIFEST.json")
    prefix = "CS224V_Matched_Results/"
    expected = {"MANIFEST.json"}
    for entry in manifest:
        require(entry["path"].startswith(prefix), "Unexpected manifest prefix.")
        relative = Path(entry["path"][len(prefix):])
        require(not relative.is_absolute() and ".." not in relative.parts,
                "Manifest path leaves the evidence folder.")
        require(".env" not in relative.parts and "groundtruth_workspace" not in relative.parts,
                "Excluded private or answer-key path.")
        file = evidence / relative
        require(file.is_file() and not file.is_symlink(), "Missing evidence file: " + str(relative))
        require(file.stat().st_size == entry["bytes"] and sha256(file) == entry["sha256"],
                "Evidence bytes changed: " + str(relative))
        expected.add(relative.as_posix())
    actual = {file.relative_to(evidence).as_posix() for file in evidence.rglob("*") if file.is_file()}
    # Python may create bytecode while running the included offline unit tests.
    actual = {name for name in actual if "__pycache__" not in Path(name).parts}
    require(actual == expected, "Unexpected or missing files in the saved evidence.")
    return len(manifest)


def check_study(evidence):
    study = evidence / "student_work/own_key_pilot/expanded_study"
    protocol = study / "protocol.json"
    progress = read_json(study / "progress.json")
    grades = read_json(study / "results_export/grades.json")
    summary = read_json(study / "results_export/report/summary.json")
    require(grades["manifest_sha256"] == summary["manifest_sha256"] ==
            progress["protocol_sha256"] == sha256(protocol), "Protocol hashes disagree.")
    require(summary["planned_cells"] == summary["scored_cells"] == 12 and
            summary["unknown_or_excluded_cells"] == 0, "The twelve planned scores are not complete.")
    require(grades["raw_files_unchanged"] and grades["raw_hashes_before"] == grades["raw_hashes_after"],
            "Saved grading integrity checks failed.")
    grade_rows = {row["cell_id"]: row for row in grades["cells"]}
    cells = summary["cells"]
    require(len(grade_rows) == len(cells) == len({row["cell_id"] for row in cells}) == 12,
            "Expected twelve distinct cells.")
    for seed in [123, 224, 321]:
        key = str(seed)
        require(grades["within_seed_groundtruth_values_match"][key] and
                grades["within_seed_environment_parameters_match"][key] and
                grades["groundtruth_cells_recorded_per_seed"][key] == 4,
                "The four conditions are not matched for seed " + key)
        controls = grades["grader_controls_NOT_AGENT_RESULTS"][key]
        require(controls["oracle_NOT_AGENT_RESULT"]["regrade_accuracy"] == 1 and
                controls["blank_NOT_AGENT_RESULT"]["regrade_accuracy"] == 0,
                "Grader controls failed for seed " + key)

    parameters_by_seed = {}
    for row in cells:
        require(row == grade_rows[row["cell_id"]], "Summary differs from saved official grades.")
        require(row["primary_eligible"] and row["official_score"] in [0, 1], "Invalid saved score.")
        # Historical absolute paths remain untouched. Use only their run-folder name locally.
        original = Path(row["run_dir"])
        require(original.parent.name == row["cell_id"], "Unexpected historical run path.")
        raw = study / "raw_runs" / row["cell_id"] / original.name
        traces = list(raw.glob("tasks/*/state*/trajectory.json"))
        require(len(traces) == 1, "Expected one saved trajectory per cell.")
        trace = read_json(traces[0])
        task = trace["task"]
        require(task["env_class"].split(".")[-1] == "CanvasArrangeExamS2LEnv" and
                task["env_params"]["seed"] == row["seed"], "Trajectory task identity differs.")
        require(trace["metrics"]["completed"] == row["normal_completion"], "Completion fields differ.")
        previous = parameters_by_seed.setdefault(row["seed"], task["env_params"])
        require(previous == task["env_params"], "Saved task parameters differ within a seed.")
        expected = grades["raw_hashes_after"][str(original)]
        for file in raw.rglob("*"):
            if file.is_file():
                relative = file.relative_to(raw).as_posix()
                require(sha256(file) == expected.get(relative), "Raw run file differs from grader evidence.")
        logs = [json.loads(line) for line in (raw / "http_attempts.jsonl").read_text().splitlines()]
        require(len(logs) == row["model_requests"] and
                [entry["attempt"] for entry in logs] == list(range(1, len(logs) + 1)),
                "HTTP request accounting differs.")
        require(all(entry.get("http_status") == 200 and not entry.get("api_error") and
                    not entry.get("network_exception_class") for entry in logs), "API exclusion found.")
        for field in ["prompt_tokens", "completion_tokens", "total_tokens"]:
            values = [entry.get("usage", {}).get(field) for entry in logs]
            require(all(type(value) is int and value >= 0 for value in values), "Missing provider usage.")
            require(sum(values) == row[field], "Provider token totals disagree.")
        if not row["normal_completion"]:
            require(row["model_requests"] == 20, "Incomplete run did not reach the planned cap.")
    return cells


def condition_rows(cells):
    rows = []
    for name in ORDER:
        members = [row for row in cells if row["condition"] == name]
        require(len(members) == 3, "Expected three instances per condition.")
        rows.append({"condition": name, "planned": 3,
                     "correct_workbooks": sum(row["official_score"] == 1 for row in members),
                     "normal_completions": sum(row["normal_completion"] for row in members),
                     "model_requests": sum(row["model_requests"] for row in members),
                     "provider_total_tokens": sum(row["total_tokens"] for row in members)})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, required=True,
                        help="External local evidence folder; no experiment data is bundled in this repository.")
    parser.add_argument("--out", type=Path, help="Optional NEW folder for regenerated JSON and CSV.")
    args = parser.parse_args()
    evidence = args.evidence_dir.resolve()
    require(evidence.is_dir(), "The supplied external evidence folder does not exist.")
    checked = check_evidence_files(evidence)
    cells = check_study(evidence)
    rows = condition_rows(cells)
    print(f"Verified {checked} saved evidence files and all 12 planned scores.")
    print("Condition | Correct workbooks | Normal completions | Model requests | Provider total tokens")
    for row in rows:
        print(f"{LABELS[row['condition']]} | {row['correct_workbooks']}/3 | "
              f"{row['normal_completions']}/3 | {row['model_requests']} | {row['provider_total_tokens']:,}")
    requests = sum(row["model_requests"] for row in rows)
    tokens = sum(row["provider_total_tokens"] for row in rows)
    print(f"Total: {requests} model requests; {tokens:,} provider-reported tokens.")
    print("Three matched task groups; six grader controls passed; zero API exclusions.")
    print("This reviews SAVED official scores. It does not re-evaluate workbooks or call a model.")
    print("One task family; three environment seeds. Checkpoint's cap pass is not normal completion.")
    if args.out:
        output = args.out.resolve()
        require(not output.is_relative_to(evidence), "Output must stay outside the immutable evidence.")
        require(not output.exists(), "Choose a new output folder; do not overwrite earlier results.")
        output.mkdir(parents=True)
        report = {"kind": "offline_saved_grade_review", "model_api_calls": 0,
                  "planned_cells": 12, "scored_cells": 12, "conditions": rows,
                  "model_requests": requests, "provider_total_tokens": tokens,
                  "grading_note": "Aggregates saved official grades; no workbook re-evaluation."}
        (output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
        with (output / "conditions.csv").open("w", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print("Wrote regenerated summary:", output)


if __name__ == "__main__":
    main()
