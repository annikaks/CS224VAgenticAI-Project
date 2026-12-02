"""Offline LOCA analysis. Run `python3 analyze.py --help` for examples."""

import argparse
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path

from run_reader import discover_runs, read_run, task_folders
from trace_facts import load_json


CATEGORIES = {
    "information_lost": "Evidence was in active context, removed, and later needed.",
    "retrieval_failure": "Useful evidence remained available but was not retrieved.",
    "outdated_or_incorrect_information": "An action used stale or incorrect evidence.",
    "unnecessary_repeated_work": "Repeated work was unnecessary after checking state changes.",
    "forgotten_constraint": "A previously available requirement was not followed.",
    "reasoning_mistake": "Evidence was available but reasoning was incorrect.",
    "tool_or_infrastructure_error": "A tool, API, quota, or execution problem interrupted work.",
    "premature_stopping": "The agent stopped with required work unfinished.",
    "cause_unclear": "The available evidence does not establish a cause.",
}
LABEL_FIELDS = ["run_dir", "task_key", "model", "seed", "category", "observed_behavior",
                "hypothesized_cause", "relevant_steps", "message_indices", "evidence_pointer",
                "supporting_evidence", "contrary_evidence", "confidence", "reviewer", "notes"]


def column_names(rows):
    """Keep each column once, in the order it first appears."""
    columns = []
    for row in rows:
        for name in row:
            if name not in columns:
                columns.append(name)
    return columns


def write_csv(path, rows, fields=None):
    if fields is None:
        fields = column_names(rows)
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def input_hashes(runs, config=None, pricing=None):
    paths = set()
    for run in runs:
        paths.update(run.glob("config_*.json"))
        paths.update(path for path in [run / "results.json", run / "tasks/task_mapping.json",
                                      run / "SYNTHETIC_DATA.txt"] if path.is_file())
        for folder in task_folders(run).values():
            paths.update(path for path in [folder / "trajectory.json", folder / "eval.json",
                                          folder / "token_stats.json"] if path.is_file())
    paths.update(path for path in [config, pricing] if path and path.is_file())
    return {str(path.resolve()): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(paths)}


def make_report(summaries, tasks, events, candidates, synthetic):
    def show(value):
        return "unknown" if value is None else str(value)

    heading = "SYNTHETIC TEST DATA — NOT RESEARCH RESULTS" if synthetic else "UNVERIFIED INPUT — OFFLINE LOCA AUDIT"
    lines = [heading, "", "Blank CSV fields mean unknown/missing; they do not mean zero.",
             "No model, tool, benchmark evaluator, or prototype was run by this analyzer.", ""]
    for summary in summaries:
        lines.extend([f"Run: {summary['run_name']}",
                      f"  Planned tasks: {show(summary['expected_tasks'])}; observed folders: {summary['observed_task_folders']}; missing: {show(summary['missing_tasks'])}",
                      f"  Usable outcomes: {summary['usable_outcomes']}; recorded passes among them: {summary['passed_usable_tasks']}",
                      f"  Complete outcomes: {summary['outcomes_complete']}; success rate: {show(summary['success_rate'])}",
                      f"  Execution/API-error tasks: {summary['infrastructure_or_execution_error_tasks']}; quota/rate-limit candidates: {summary['quota_or_rate_limit_candidate_tasks']}",
                      f"  Warnings: {summary['warnings'] or 'none at run level'}"])
        for row in tasks:
            if row["run_dir"] == summary["run_dir"]:
                lines.extend([f"    {row['task_key']}: official score={show(row['official_accuracy'])}; execution={show(row['execution_status'])}; usable={row['usable_outcome']}",
                              f"      reset={show(row['reset_count'])}; trim={show(row['trim_count'])}; usage={row['usage_status']}; history={row['history_source']}",
                              f"      execution_error={row['execution_error']}; tool-error candidates={show(row['tool_error_candidates'])}; possible repeats={show(row['possible_repeats'])}",
                              f"      warnings: {row['warnings'] or 'none'}"])
        lines.append("")
    lines.extend([f"Recorded context events: {len(events)}; review candidates: {len(candidates)}", "",
                  "HOW TO READ THE OUTPUT", "task_summary.csv: one row per expected/observed task, including missing tasks.",
                  "run_summary.csv: denominator/coverage before any rate; incomplete rates are blank.",
                  "context_events.csv: event steps, counts, token estimates, active-local indices and retained IDs.",
                  "review_candidates.csv: possible repeats/error evidence; these are not causal labels.",
                  "manual_labels.csv: add observations and hypotheses separately; categories remain blank until reviewed.", "",
                  "LIMITS / PENDING REAL-TRACE VALIDATION", 
                  "A directory hint is not a recorded strategy/model/context configuration.",
                  "An empty recorded event list differs from an absent event section.",
                  "Removed indices refer to the active list, not full_messages_history. Exact removed content reconstruction is pending.",
                  "Identical calls may be necessary after state changes; no automatic unnecessary-work label is assigned.",
                  "Generic retry failure does not establish quota exhaustion. Some HTTP causes are discarded upstream.",
                  "Usage covers saved calls only; the upstream runner can default missing provider counters to zero and omit retries/summary calls.",
                  "Costs, if supplied, use list prices on recorded input/output, ignoring cache discounts; they are not billed costs.",
                  "All run folders are separate attempts. The analyzer cannot recover overwritten/merged rerun provenance.",
                  "Original prototype-focused experiment 2 remains unresolved; this tool does not evaluate the prototype."])
    return "\n".join(lines) + "\n"


def analyze(input_dir, output_dir, config=None, pricing=None, synthetic=False):
    input_dir, output_dir = input_dir.resolve(), output_dir.resolve()
    if not input_dir.is_dir():
        raise ValueError("Input directory does not exist.")
    if config and not config.is_file():
        raise ValueError("The supplied expected config does not exist.")
    if pricing and not pricing.is_file():
        raise ValueError("The supplied pricing file does not exist.")
    if output_dir.exists():
        raise ValueError("Output directory already exists. Choose a NEW path; existing outputs are never overwritten.")
    if output_dir.is_relative_to(input_dir):
        raise ValueError("Choose an output directory outside the raw input tree.")
    runs = discover_runs(input_dir)
    if not runs:
        raise ValueError("No raw LOCA run folders found. A summary CSV or code-only repository is not a trajectory directory.")
    before = input_hashes(runs, config, pricing)
    warnings = []
    prices = load_json(pricing, warnings) if pricing else {}
    if pricing and (prices is None or warnings):
        raise ValueError("Cannot read the supplied pricing JSON.")
    summaries, tasks, events, candidates = [], [], [], []
    for run in runs:
        summary, run_tasks, run_events, run_candidates = read_run(run, config, prices)
        summaries.append(summary)
        tasks.extend(run_tasks)
        events.extend(run_events)
        candidates.extend(run_candidates)
    synthetic = synthetic or any(row["data_kind"] == "synthetic" for row in summaries)
    if synthetic:
        for row in summaries + tasks:
            row["data_kind"] = "synthetic"
    # Keep different attempts. A matching task/model label is only a possible rerun.
    identities = {}
    for row in tasks:
        if row["seed"] is not None and row["model"]:
            identity = (row["task_name"], row["seed"], row["model"], row["strategy_hint"], row["environment_size_label"])
            identities.setdefault(identity, []).append(row)
    for group in identities.values():
        if len({row["run_dir"] for row in group}) > 1:
            for row in group:
                row["warnings"] += " | Matching task/model labels in another run: possible rerun; keep all attempts; effective settings may differ."
    after = input_hashes(runs, config, pricing)
    if before != after:
        raise ValueError("Inputs changed during analysis. Analyze a completed, stable copy.")
    output_dir.mkdir(parents=True)
    write_csv(output_dir / "task_summary.csv", tasks, fields=list(tasks[0]) if tasks else ["task_key", "warnings"])
    write_csv(output_dir / "run_summary.csv", summaries)
    event_columns = column_names(events) or ["run_dir", "task_key", "event_type", "step"]
    candidate_columns = column_names(candidates) or ["run_dir", "task_key", "kind", "message_index", "evidence"]
    write_csv(output_dir / "context_events.csv", events, fields=event_columns)
    write_csv(output_dir / "review_candidates.csv", candidates, fields=candidate_columns)
    labels = [{field: row.get(field, "") for field in LABEL_FIELDS}
              for row in tasks if row["task_outcome"] != "passed" or not row["usable_outcome"]]
    write_csv(output_dir / "manual_labels.csv", labels, LABEL_FIELDS)
    write_csv(output_dir / "failure_categories.csv", [{"category": key, "meaning": value} for key, value in CATEGORIES.items()])
    (output_dir / "report.txt").write_text(make_report(summaries, tasks, events, candidates, synthetic))
    (output_dir / "analysis_manifest.json").write_text(json.dumps({
        "data_kind": "synthetic" if synthetic else "unverified_input", "model_api_calls": 0,
        "supported_loca_commit": "8b6fac49d9edd92922593e703b74ea255357c3ec",
        "input_sha256_before_and_after": before,
        "note": "Source hashes unchanged; this is analysis, not an experiment or billing record."
    }, indent=2) + "\n")
    return summaries, tasks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="One raw run directory, or its parent containing several runs.")
    parser.add_argument("--out", type=Path, help="NEW directory outside the input tree.")
    parser.add_argument("--config", type=Path, help="Exact expected LOCA config if no snapshot is available; only standard CLI grouping is supported.")
    parser.add_argument("--pricing", type=Path, help="Optional explicit model -> input_per_1m/output_per_1m price table; no prices are downloaded.")
    parser.add_argument("--synthetic", action="store_true", help="Label all outputs as synthetic tests, never research results.")
    args = parser.parse_args()
    output = args.out or Path(__file__).parent / "analysis_outputs" / datetime.now().strftime("audit_%Y%m%d_%H%M%S_%f")
    try:
        summaries, tasks = analyze(args.input, output, args.config, args.pricing, args.synthetic)
    except (ValueError, OSError) as error:
        parser.exit(2, f"Analysis stopped: {error}\n")
    print(f"Analyzed {len(summaries)} run folder(s), {len(tasks)} expected/observed task rows.")
    print(f"Read {output.resolve() / 'report.txt'}")
    print("No model calls made. Synthetic runs, if supplied, are not research results.")


if __name__ == "__main__":
    main()
