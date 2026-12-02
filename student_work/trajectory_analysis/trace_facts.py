"""Read recorded facts from LOCA's loca_traj_v1 format. No model calls."""

import hashlib
import json
import math
import re


def number(value):
    """A missing or invalid number is unknown, rather than zero."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load_json(path, warnings):
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data
    except (OSError, ValueError) as error:
        warnings.append(f"Cannot read {path.name}: {error}")
        return None


def excerpt(value, limit=240):
    """Keep evidence short and mask common secret formats in error messages."""
    text = str(value)
    for pattern in [r"sk-[A-Za-z0-9_-]{16,}", r"AIza[A-Za-z0-9_-]{25,}",
                    r"Bearer\s+[A-Za-z0-9._-]+"]:
        text = re.sub(pattern, "[REDACTED]", text, flags=re.IGNORECASE)
    return text[:limit].replace("\n", " ")


def message_history(trajectory):
    conversation = trajectory.get("conversation", {})
    if isinstance(conversation, dict):
        history = conversation.get("full_messages_history")
        if isinstance(history, list):
            return history, "full_history" if history else "empty_full_history"
        if isinstance(conversation.get("messages"), list):
            return conversation["messages"], "final_context_only"
    if isinstance(trajectory.get("messages"), list):
        return trajectory["messages"], "final_context_only"
    return [], "missing"


def token_usage(trajectory, stats):
    """The two files duplicate usage. Prefer token_stats; never add both."""
    payload = trajectory.get("provider_payload", {})
    candidates = [("token_stats.json", stats), ("provider_payload", payload)]
    entries, source = [], "missing"
    for label, data in candidates:
        if isinstance(data, dict) and isinstance(data.get("usage_tracking"), list):
            if data["usage_tracking"]:
                entries, source = data["usage_tracking"], label
                break
    result = {"usage_source": source, "usage_calls": len(entries), "usage_status": "missing"}
    for field, short in [("prompt_tokens", "prompt"), ("completion_tokens", "completion")]:
        values = [entry[field] for entry in entries if isinstance(entry, dict)
                  and number(entry.get(field)) and entry[field] >= 0]
        result[f"known_{short}_tokens"] = sum(values) if values else None
        result[field] = sum(values) if entries and len(values) == len(entries) else None
    prompts = [entry.get("prompt_tokens") for entry in entries if isinstance(entry, dict)]
    prompts = [value for value in prompts if number(value) and value >= 0]
    result["peak_prompt_tokens"] = max(prompts) if prompts else None
    if entries:
        complete = result["prompt_tokens"] is not None and result["completion_tokens"] is not None
        result["usage_status"] = "recorded" if complete else "partial"
        steps = trajectory.get("metrics", {}).get("total_steps") if isinstance(trajectory.get("metrics"), dict) else None
        if number(steps) and len(entries) < steps:
            result["usage_status"] = "partial"
            result["prompt_tokens"] = result["completion_tokens"] = None
    return result


def context_events(trajectory):
    """Report removals the runner logged; do not reconstruct missing pre-event state."""
    events = trajectory.get("events", {})
    if not isinstance(events, dict):
        events = {}
    counts, rows = {}, []
    for kind in ["reset", "trim", "summary", "thinking_reset"]:
        recorded = events.get(kind)
        counts[f"{kind}_count"] = len(recorded) if isinstance(recorded, list) else None
        if not isinstance(recorded, list):
            continue
        for index, event in enumerate(recorded):
            if not isinstance(event, dict):
                rows.append({"event_type": kind, "event_index": index,
                             "removal_evidence": "malformed event; inspect source"})
                continue
            row = {"event_type": kind, "event_index": index, "step": event.get("step"),
                   "source_pointer": f"events.{kind}[{index}]"}
            if kind == "reset":
                info = event.get("reset_info", {})
                if not isinstance(info, dict):
                    info = {}
                snapshot = event.get("messages_after_reset_sample")
                row.update(tokens_before=event.get("tokens_before_reset"),
                           tokens_after=event.get("tokens_after_reset"),
                           messages_before=event.get("messages_before_count"),
                           messages_after=event.get("messages_after_count"),
                           removed_pair_count=info.get("num_pairs_removed"),
                           removed_active_tool_indices=json.dumps(info.get("removed_tool_indices")),
                           removed_active_assistant_indices=json.dumps(info.get("removed_assistant_indices")),
                           reset_threshold=event.get("reset_size"))
                row["removal_evidence"] = "recorded active-list indices; exact removed content pending"
            elif kind == "trim":
                info = event.get("trim_info", {})
                if not isinstance(info, dict):
                    info = {}
                snapshot = info.get("messages_after_trim_sample")
                row.update(tokens_before=info.get("original_total_tokens"),
                           tokens_after=info.get("trimmed_total_tokens"),
                           messages_before=info.get("original_message_count"),
                           messages_after=info.get("trimmed_message_count"),
                           removed_message_count=info.get("removed_count"))
                row["removal_evidence"] = "recorded count; removed message identities pending"
            else:
                snapshot = None
                row["removal_evidence"] = "event recorded; detailed reconstruction pending"
            if isinstance(snapshot, list):
                retained = [message.get("tool_call_id") for message in snapshot
                            if isinstance(message, dict) and message.get("role") == "tool"]
                row["retained_tool_result_ids"] = json.dumps(retained)
            rows.append(row)
    return counts, rows


def error_kinds(text, role):
    """Only recognizable saved error evidence is a flag; generic retry != quota."""
    text = str(text).strip()
    lower = text.lower()
    kinds = []
    api_prefixes = ("error: failed to get response", "error: invalid parameter format",
                    "error: request failed", "error: invalid response format")
    tool_error = (text.startswith(("[Tool execution error", "[Tool execution failed",
                                  "MCP tool execution failed for"))
                  or (text.startswith("Tool '") and "not found" in text))
    if role == "tool" and tool_error:
        kinds.append("tool_error")
    if role == "assistant" and lower.startswith(api_prefixes):
        kinds.append("api_error")
    if role in {"assistant", "saved_error"} and lower.startswith(("error: context trimming", "error: cannot fit messages")):
        kinds.append("harness_context_error")
    # Only error channels/recognized errors are inspected for quota-like text.
    if role == "saved_error" or kinds or (role == "assistant" and lower.startswith("error:")):
        if any(marker in lower for marker in ["resource_exhausted", "quota exceeded",
                                               "quota exhausted", "rate limit", "http 429"]):
            kinds.append("quota_or_rate_limit")
    return kinds


def scan_history(messages):
    """Possible repeats are observations, not claims that a call was unnecessary."""
    seen, candidates, assistant_turn = {}, [], 0
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role == "assistant":
            assistant_turn += 1
        for kind in error_kinds(message.get("content", ""), role):
            candidates.append({"kind": kind, "message_index": index,
                               "assistant_turn": assistant_turn,
                               "evidence": excerpt(message.get("content", ""))})
        if role != "assistant" or not isinstance(message.get("tool_calls"), list):
            continue
        for call in message["tool_calls"]:
            if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                continue
            function = call["function"]
            name, arguments = function.get("name"), function.get("arguments")
            if not name or arguments is None:
                continue
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    continue  # Malformed arguments cannot be compared reliably.
            normalized = json.dumps(arguments, sort_keys=True, ensure_ascii=False)
            key = (name, normalized)
            if key in seen:
                previous_index, previous_turn = seen[key]
                candidates.append({"kind": "possible_repeat", "message_index": index,
                                   "assistant_turn": assistant_turn, "tool_name": name,
                                   "previous_message_index": previous_index,
                                   "previous_assistant_turn": previous_turn,
                                   "arguments_sha256": hashlib.sha256(normalized.encode()).hexdigest(),
                                   "evidence": "Same tool and normalized arguments; check state changes manually."})
            else:
                seen[key] = (index, assistant_turn)
    return candidates
