"""Summarize all 12 planned cells. Missing results stay unknown. No model calls."""

import argparse
import csv
import json
from pathlib import Path

from grade_expanded import hashes, inspect_cell, read_json, read_manifest, run_path, sha256


def summarize(manifest_path, output, grades_path=None, progress_path=None):
    manifest, cells = read_manifest(manifest_path, progress_path)
    raw_paths = [run_path(cell, manifest_path) for cell in cells]
    if output.exists() or any(output.is_relative_to(raw) for raw in raw_paths):
        raise ValueError("Choose a new report directory outside every raw run directory.")
    grades = read_json(grades_path) if grades_path else None
    saved = {}
    if grades:
        if grades["manifest_sha256"] != sha256(manifest_path) or grades.get("raw_files_unchanged") is not True:
            raise ValueError("Grades do not match this frozen manifest or failed their integrity check.")
        saved = {row["cell_id"]: row for row in grades["cells"]}
        if len(saved) != 12 or set(saved) != {cell["cell_id"] for cell in cells}:
            raise ValueError("Grade report must retain exactly the 12 planned cells.")
    rows = []
    for cell in cells:
        current, _ = inspect_cell(cell, manifest, manifest_path)
        row = saved.get(cell["cell_id"], current).copy()
        if row.get("primary_eligible"):
            raw = run_path(cell, manifest_path)
            expected_hashes = grades["raw_hashes_after"].get(str(raw))
            if expected_hashes is None or hashes(raw) != expected_hashes:
                row.update(cell_status="changed_since_grading", official_score=None, primary_eligible=False)
                row["warnings"] = row["warnings"] + ["Raw hashes changed after offline grading."]
        rows.append(row)
    conditions = sorted({cell["condition"] for cell in cells})
    seeds = sorted({cell["seed"] for cell in cells})
    by_cell = {(row["seed"], row["condition"]): row for row in rows}
    condition_results = []
    for condition in conditions:
        planned = [row for row in rows if row["condition"] == condition]
        valid = [row for row in planned if row["primary_eligible"]]
        condition_results.append({"condition": condition, "planned": len(planned),
                                  "scored": len(valid), "unknown_or_excluded": len(planned) - len(valid),
                                  "passes": sum(row["official_score"] == 1.0 for row in valid),
                                  "failures": sum(row["official_score"] == 0.0 for row in valid),
                                  "mean_score_all_planned": (sum(row["official_score"] for row in valid) / len(planned)
                                                              if len(valid) == len(planned) else None)})
    paired = []
    for condition in conditions:
        if condition == "react32":
            continue
        pairs = []
        for seed in seeds:
            baseline = by_cell.get((seed, "react32"))
            treatment = by_cell.get((seed, condition))
            matched_targets = (grades and grades.get("within_seed_groundtruth_values_match", {}).get(str(seed)) is True
                               and grades.get("groundtruth_cells_recorded_per_seed", {}).get(str(seed)) == 4)
            if baseline and treatment and baseline["primary_eligible"] and treatment["primary_eligible"] and matched_targets:
                pairs.append({"seed": seed, "react32_score": baseline["official_score"],
                              "comparison_score": treatment["official_score"]})
        paired.append({"comparison": condition + " vs react32", "paired_seed_count": len(pairs), "planned_seed_count": len(seeds),
                       "comparison_wins": sum(pair["comparison_score"] > pair["react32_score"] for pair in pairs),
                       "react32_wins": sum(pair["comparison_score"] < pair["react32_score"] for pair in pairs),
                       "ties": sum(pair["comparison_score"] == pair["react32_score"] for pair in pairs), "pairs": pairs})
    report = {"kind": "expanded_planned_cell_summary", "model_api_calls": 0,
              "manifest": str(manifest_path), "manifest_sha256": sha256(manifest_path),
              "planned_cells": 12, "scored_cells": sum(row["primary_eligible"] for row in rows),
              "unknown_or_excluded_cells": sum(not row["primary_eligible"] for row in rows),
              "cells": rows, "conditions": condition_results, "paired_seed_counts": paired,
              "limits": ["Three held-out environment seeds in one task family; no general benchmark conclusion.",
                         "The checkpoint condition tests the frozen prompt, not an enforced checkpoint mechanism.",
                         "Exact repeated calls are candidates for manual review, not proof of unnecessary work.",
                         "Scores use the same final-state grader within a 20-request cap; normal completion is reported separately.",
                         "HTTP/API infrastructure exclusions and missing cells remain unknown in the 12-cell planned denominator.",
                         "Oracle/blank controls are grader checks, never agent results."]}
    output.mkdir(parents=True)
    with (output / "summary.json").open("x") as file:
        json.dump(report, file, indent=2, default=str)
        file.write("\n")
    fields = ["cell_id", "seed", "condition", "cell_status", "official_score", "primary_eligible",
              "normal_completion", "episode_completed", "model_requests", "trim_count", "reset_count",
              "repeat_candidates", "usage_status", "prompt_tokens", "completion_tokens",
              "known_prompt_tokens", "known_completion_tokens", "total_tokens", "known_total_tokens",
              "checkpoint_file_present", "checkpoint_file_bytes", "attempted_checkpoint_reads",
              "attempted_checkpoint_writes", "run_dir", "warnings"]
    with (output / "cells.csv").open("x", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row, warnings="; ".join(row["warnings"])))
    lines = ["Expanded held-out development study", "", "Planned: 12 cells = 3 seeds x 4 conditions.",
             f"Scored: {report['scored_cells']}; unknown or excluded: {report['unknown_or_excluded_cells']}.",
             "Missing scores are not failures and are not silently removed.", "",
             "Cell | status | score | normal completion | requests | trims | resets | repeated-call candidates"]
    for row in rows:
        values = [row[key] for key in ("cell_id", "cell_status", "official_score", "normal_completion",
                                       "model_requests", "trim_count", "reset_count", "repeat_candidates")]
        lines.append(" | ".join("unknown" if value is None else str(value) for value in values))
    lines += ["", "Matched seed comparisons (comparison wins / react32 wins / ties):"]
    for pair in paired:
        lines.append(f"{pair['comparison']}: {pair['paired_seed_count']}/{pair['planned_seed_count']} paired seeds; "
                     f"{pair['comparison_wins']} / {pair['react32_wins']} / {pair['ties']}")
    lines += ["", "Limits:"] + ["- " + limit for limit in report["limits"]]
    (output / "REPORT.txt").write_text("\n".join(lines) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--progress", type=Path)
    parser.add_argument("--grades", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    report = summarize(args.manifest.resolve(), args.out.resolve(), args.grades, args.progress)
    print("Saved", args.out, "with", report["scored_cells"], "scored cells out of 12 planned.")


if __name__ == "__main__":
    main()
