"""Read one ordinary `loca run` directory without changing any input files."""

import json
import re

from trace_facts import (context_events, error_kinds, excerpt, load_json,
                         message_history, number, scan_history, token_usage)


def directory_hints(name):
    """Partner names are hints, not recorded model/strategy configuration."""
    hints = {"strategy": None, "model": None, "environment_size": None}
    for strategy in ["memory_tool", "react-reset", "react", "ptc"]:
        if name.startswith(strategy + "_"):
            hints["strategy"] = strategy
            # The partner ends names with YYYYMMDD_HHMMSS; models may contain underscores.
            body = re.sub(r"_\d{8}_\d{6}$", "", name[len(strategy) + 1:])
            match = re.search(r"(?:^|_)(\d+k)_", body, flags=re.IGNORECASE)
            if match:
                hints["environment_size"] = match.group(1).lower()
                hints["model"] = body[match.end():]
            break
    if hints["strategy"] is None:
        for strategy in ["memory_tool", "react", "ptc"]:
            if name.startswith("inf_" + strategy + "_"):
                hints["strategy"] = strategy
                break
    if hints["environment_size"] is None:
        sizes = set(re.findall(r"(?:^|_)(\d+k)(?=_|$)", name.lower()))
        if len(sizes) == 1:
            hints["environment_size"] = sizes.pop()
    return hints


def expected_tasks(config, warnings):
    """Mirror the pinned CLI's seed grouping; one configuration = one planned task."""
    if not config or not isinstance(config.get("configurations"), list):
        return None
    groups, expected = {}, {}
    for item in config["configurations"]:
        if not isinstance(item, dict) or not isinstance(item.get("env_params"), dict):
            warnings.append("Invalid expected config: task identities remain unknown.")
            return None
        parameters = item["env_params"].copy()
        parameters.pop("seed", None)
        key = json.dumps([item.get("env_class"), parameters, item.get("mcp_servers", {})], sort_keys=True)
        group = groups.setdefault(key, [])
        template = group[0] if group else item
        name = template.get("name") or str(template.get("env_class", "")).rsplit(".", 1)[-1]
        task_key = f"{name}/state{len(group)}"
        if not isinstance(name, str) or not name or "/" in name or "\\" in name or name in {".", ".."} or task_key in expected:
            warnings.append("Ambiguous config group names; expected identities cannot be reconstructed safely.")
            return None
        expected[task_key] = item
        group.append(item)
    return expected


def discover_runs(root):
    def is_run(path):
        return ((path / "tasks").is_dir() or (path / "results.json").is_file()
                or any(path.glob("config_*.json")))
    if is_run(root):
        return [root]
    return [path for path in sorted(root.iterdir()) if path.is_dir() and is_run(path)]


def task_folders(run):
    """Do not recurse into tool databases or agent workspaces."""
    tasks = run / "tasks"
    if not tasks.is_dir():
        return {}
    return {path.relative_to(tasks).as_posix(): path for path in sorted(tasks.glob("*/*"))
            if path.is_dir() and re.fullmatch(r"state\d+|run_\d+", path.name)}


def read_task(folder, task_key, expected, run_model, hints, prices):
    warnings = []
    trajectory = load_json(folder / "trajectory.json", warnings) or {}
    evaluation = load_json(folder / "eval.json", warnings)
    stats = load_json(folder / "token_stats.json", warnings)
    if trajectory and trajectory.get("schema_version") != "loca_traj_v1":
        warnings.append("Unknown/legacy schema: inspect field compatibility manually.")
    supported = trajectory.get("schema_version") == "loca_traj_v1" and trajectory.get("backend") == "openai"
    if trajectory and not supported:
        warnings.append("Detailed analysis is supported only for the pinned loca_traj_v1 OpenAI-compatible runner.")
    task = trajectory.get("task", {})
    payload = trajectory.get("provider_payload", {})
    metrics = trajectory.get("metrics", {})
    task = task if isinstance(task, dict) else {}
    payload = payload if isinstance(payload, dict) else {}
    metrics = metrics if isinstance(metrics, dict) else {}
    parameters = task.get("env_params", {})
    parameters = parameters if isinstance(parameters, dict) else {}
    seed = parameters.get("seed")
    valid_seed = isinstance(seed, int) and not isinstance(seed, bool)
    identity_ok = bool(task.get("config_name") and task.get("env_class") and valid_seed)
    if not identity_ok:
        warnings.append("Recorded task identity/seed incomplete; attribution is unverified.")
    state = re.fullmatch(r"(?:state|run_)(\d+)", task_key.split("/")[-1])
    if task.get("config_name") != task_key.split("/")[0] or (state and task.get("run_id") != int(state.group(1))):
        identity_ok = False
        warnings.append("Task name/run_id missing or mismatched with its state directory.")
    recorded_model = payload.get("model")
    if recorded_model is not None and not isinstance(recorded_model, str):
        warnings.append("Invalid recorded model; model attribution is unverified.")
        recorded_model = None
    if run_model is not None and not isinstance(run_model, str):
        warnings.append("Invalid run model metadata.")
        run_model = None
    model = recorded_model or run_model or hints["model"]
    model_source = ("trajectory.provider_payload.model" if recorded_model else
                    "results.metadata.model" if run_model else "directory_hint" if model else "unknown")
    if recorded_model and run_model and recorded_model != run_model:
        identity_ok = False
        warnings.append("Model mismatch between task trajectory and run metadata.")
    if expected and parameters != expected.get("env_params"):
        identity_ok = False
        warnings.append("Task parameters differ from expected configuration; possible rerun/merge or mismatch.")
    if expected and task.get("env_class") != expected.get("env_class"):
        identity_ok = False
        warnings.append("Task environment class differs from expected configuration.")
    history, history_source = message_history(trajectory)
    candidates = scan_history(history)
    conversation = trajectory.get("conversation", {})
    conversation = conversation if isinstance(conversation, dict) else {}
    history_pointer = "conversation.full_messages_history" if history_source in {"full_history", "empty_full_history"} else (
        "conversation.messages" if isinstance(conversation.get("messages"), list) else "messages")
    for candidate in candidates:
        candidate["history_source"] = history_source
        candidate["source_pointer"] = f"{history_pointer}[{candidate['message_index']}]"
    saved_errors = [("error", trajectory.get("error")), ("provider_payload.error", payload.get("error"))]
    if evaluation and evaluation.get("status") == "error":
        saved_errors.append(("eval.json.feedback", evaluation.get("feedback")))
    for pointer, value in saved_errors:
        if value:
            candidates.append({"kind": "execution_error", "evidence": excerpt(value), "source_pointer": pointer})
            for kind in error_kinds(value, "saved_error"):
                candidates.append({"kind": kind, "evidence": excerpt(value), "source_pointer": pointer})
    counts, events = context_events(trajectory)
    usage = token_usage(trajectory, stats)
    if stats and payload.get("usage_tracking") and stats.get("usage_tracking"):
        if stats["usage_tracking"] != payload["usage_tracking"]:
            warnings.append("Conflicting usage copies: token_stats.json chosen; investigate provenance.")
    assistant_indices = [i for i, message in enumerate(history)
                         if isinstance(message, dict) and message.get("role") == "assistant"]
    last_assistant = assistant_indices[-1] if assistant_indices else None
    terminal_error = any(candidate["kind"] in {"api_error", "harness_context_error", "quota_or_rate_limit"}
                         and candidate.get("message_index") == last_assistant for candidate in candidates)
    execution_status = evaluation.get("status") if evaluation else None
    execution_error = bool(execution_status == "error" or any(value for _, value in saved_errors) or terminal_error)
    if terminal_error:
        warnings.append("Terminal API/harness error recorded; an official zero is not a clean task failure.")
    accuracy = evaluation.get("accuracy") if evaluation else None
    accuracy = accuracy if number(accuracy) and 0 <= accuracy <= 1 else None
    for eval_field, metric_field in [("accuracy", "accuracy"), ("steps", "total_steps")]:
        if evaluation and number(evaluation.get(eval_field)) and number(metrics.get(metric_field)):
            if evaluation[eval_field] != metrics[metric_field]:
                identity_ok = False
                warnings.append(f"Evaluation/trajectory {eval_field} mismatch; investigate stale or merged files.")
    # Keep the recorded score even if an infrastructure failure makes it unusable for comparison.
    has_official_score = accuracy is not None
    has_complete_trace = (bool(assistant_indices) and metrics.get("completed") is True
                          and history_source == "full_history")
    execution_succeeded = execution_status == "success" and not execution_error
    usable = bool(supported and identity_ok and has_official_score
                  and has_complete_trace and execution_succeeded)
    task_outcome = "unknown" if accuracy is None else "passed" if accuracy == 1 else "not_passed"
    if not evaluation:
        warnings.append("Official evaluation missing/unreadable; do not substitute trajectory metrics.")
    if history_source != "full_history":
        warnings.append("Full chronological history missing; repeat/error evidence may be incomplete.")
    if trajectory and not assistant_indices:
        warnings.append("No recorded assistant response; completed task evidence is incomplete.")
    if trajectory and metrics.get("completed") is not True:
        warnings.append("Completion not confirmed by the recorded metrics.")
    if not trajectory:
        warnings.append("Trajectory missing/unreadable.")
    if counts["summary_count"]:
        warnings.append("Summary events present: extra model calls are not fully counted by the pinned runner.")
    if usage["usage_calls"] and number(metrics.get("total_steps")):
        if usage["usage_calls"] < metrics["total_steps"]:
            warnings.append("Fewer usage entries than recorded main steps; usage may be partial.")
    row = {"task_key": task_key, "task_name": task.get("config_name") or task_key.split("/")[0],
           "numeric_task_id": task.get("task_id"), "seed": seed if valid_seed else None,
           "schema_version": trajectory.get("schema_version"), "backend": trajectory.get("backend"),
           "expected_seed": expected.get("env_params", {}).get("seed") if expected else None,
           "model": model, "model_source": model_source,
           "execution_status": execution_status, "official_accuracy": accuracy,
           "task_outcome": task_outcome, "usable_outcome": usable,
           "execution_error": execution_error, "trace_completed": metrics.get("completed"),
           "steps": evaluation.get("steps") if evaluation else None,
           "history_source": history_source, "trace_present": bool(trajectory),
           "evaluation_present": bool(evaluation), "task_folder_present": folder.is_dir(),
           "quota_or_rate_limit_evidence": any(c["kind"] == "quota_or_rate_limit" for c in candidates),
           "tool_error_candidates": sum(c["kind"] == "tool_error" for c in candidates) if history_source != "missing" else None,
           "possible_repeats": sum(c["kind"] == "possible_repeat" for c in candidates) if history_source != "missing" else None,
           "evaluation_feedback": excerpt(evaluation.get("feedback", "")) if evaluation else "",
           "estimated_recorded_cost_usd": None, **counts, **usage}
    rates = prices.get(model, {})
    if (model_source != "directory_hint" and usage["prompt_tokens"] is not None
            and usage["completion_tokens"] is not None and isinstance(rates, dict)):
        if all(number(rates.get(key)) and rates[key] >= 0 for key in ["input_per_1m", "output_per_1m"]):
            row["estimated_recorded_cost_usd"] = (usage["prompt_tokens"] * rates["input_per_1m"]
                                                  + usage["completion_tokens"] * rates["output_per_1m"]) / 1_000_000
    row["warnings"] = " | ".join(warnings)
    return row, events, candidates


def read_run(run, config_override=None, prices=None):
    warnings = []
    results = load_json(run / "results.json", warnings) or {}
    metadata = results.get("metadata", {})
    metadata = metadata if isinstance(metadata, dict) else {}
    configs = sorted(run.glob("config_*.json"))
    config_path = config_override or (configs[0] if len(configs) == 1 else None)
    if len(configs) > 1 and not config_override:
        warnings.append("Multiple config snapshots; expected task identities remain unknown.")
    config = load_json(config_path, warnings) if config_path else None
    expected = expected_tasks(config, warnings)
    observed = task_folders(run)
    hints = directory_hints(run.name)
    if hints["strategy"] is None and config_path and config_path.name.startswith("config_"):
        hints["strategy"] = config_path.stem.removeprefix("config_")
    metadata_count = metadata.get("total_tasks")
    metadata_count = metadata_count if isinstance(metadata_count, int) and not isinstance(metadata_count, bool) and metadata_count >= 0 else None
    planned = len(expected) if expected is not None else metadata_count
    conflict = expected is not None and metadata_count is not None and len(expected) != metadata_count
    if conflict:
        warnings.append("Config task count and results metadata disagree (possibly resume); success rate withheld.")
    if planned is None:
        warnings.append("Expected task denominator unknown; supply the exact original --config.")
    if expected is None:
        warnings.append("Expected task identities unverified; folder count alone cannot establish completeness.")
    if not observed:
        warnings.append("No per-task state folders found; aggregate CSVs are not raw trajectories.")
    keys = sorted(set(observed) | set(expected or {}))
    tasks, events, candidates = [], [], []
    synthetic = (run / "SYNTHETIC_DATA.txt").is_file()
    for key in keys:
        folder = observed.get(key, run / "tasks" / key)
        row, task_events, task_candidates = read_task(folder, key, (expected or {}).get(key),
                                                     metadata.get("model"), hints, prices or {})
        row.update(run_dir=str(run.resolve()), run_name=run.name,
                   strategy_hint=hints["strategy"], strategy_source="name/config filename hint; flags unverified",
                   environment_size_label=hints["environment_size"], environment_size_source="directory hint; not measured context",
                   expected_task=(key in expected) if expected is not None else None,
                   data_kind="synthetic" if synthetic else "unverified_input")
        tasks.append(row)
        events.extend({"run_dir": str(run.resolve()), "task_key": key, **event} for event in task_events)
        candidates.extend({"run_dir": str(run.resolve()), "task_key": key, **candidate} for candidate in task_candidates)
    usable = [row for row in tasks if row["usable_outcome"]]
    missing = sum(not row["task_folder_present"] for row in tasks) if expected is not None else None
    unexpected = sum(not row["expected_task"] for row in tasks) if expected is not None else None
    if missing:
        warnings.append(f"{missing} planned task folder(s) missing; incomplete rate withheld.")
    if unexpected:
        warnings.append(f"{unexpected} unexpected task folder(s); verify input provenance.")
    mismatched = any("differ" in row["warnings"].lower() or "mismatch" in row["warnings"].lower() for row in tasks)
    complete = bool(expected is not None and planned and not conflict and not unexpected
                    and not mismatched and len(usable) == planned)
    summary = {"run_dir": str(run.resolve()), "run_name": run.name,
               "data_kind": "synthetic" if synthetic else "unverified_input",
               "strategy_hint": hints["strategy"], "expected_tasks": planned,
               "expected_source": str(config_path) if config_path else "results.metadata.total_tasks (count only)" if planned is not None else "unknown",
               "observed_task_folders": len(observed), "missing_tasks": missing,
               "unexpected_tasks": unexpected, "official_scores_present": sum(row["official_accuracy"] is not None for row in tasks),
               "usable_outcomes": len(usable), "passed_usable_tasks": sum(row["official_accuracy"] == 1 for row in usable),
               "infrastructure_or_execution_error_tasks": sum(row["execution_error"] for row in tasks),
               "quota_or_rate_limit_candidate_tasks": sum(row["quota_or_rate_limit_evidence"] for row in tasks),
               "outcomes_complete": complete,
               "success_rate": sum(row["official_accuracy"] == 1 for row in usable) / planned if complete else None,
               "mean_official_accuracy": sum(row["official_accuracy"] for row in usable) / planned if complete else None,
               "task_usage_records_present": sum(row["usage_status"] != "missing" for row in tasks),
               "warnings": " | ".join(warnings)}
    for field in ["prompt_tokens", "completion_tokens", "estimated_recorded_cost_usd"]:
        values = [row[field] for row in tasks if row[field] is not None]
        known_field = {"prompt_tokens": "known_prompt_tokens", "completion_tokens": "known_completion_tokens"}.get(field, field)
        known_values = [row[known_field] for row in tasks if row[known_field] is not None]
        summary["known_" + field + "_subtotal"] = sum(known_values) if known_values else None
        summary[field] = sum(values) if complete and len(values) == len(tasks) else None
    return summary, tasks, events, candidates
