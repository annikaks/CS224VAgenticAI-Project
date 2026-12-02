"""Create small, clearly SYNTHETIC LOCA-shaped files for offline demonstrations."""

import argparse
import json
from pathlib import Path


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def configuration():
    return {"configurations": [
        {"name": f"SyntheticTask{letter}", "env_class": f"synthetic_fixture.SyntheticTask{letter}",
         "env_params": {"seed": 42}, "mcp_servers": {}} for letter in ["A", "B", "C"]
    ]}


def tool_call(call_id, arguments):
    return {"id": call_id, "type": "function",
            "function": {"name": "synthetic_lookup", "arguments": json.dumps(arguments)}}


def trajectory(name, accuracy, error=None, reset=False):
    history = [{"role": "user", "content": "SYNTHETIC FIXTURE ONLY. Not a benchmark task."},
               {"role": "assistant", "content": None, "tool_calls": [tool_call("call_a", {"item": 1})]},
               {"role": "tool", "tool_call_id": "call_a", "content": "SYNTHETIC: the code is BLUE."}]
    if reset:
        history += [{"role": "assistant", "content": None, "tool_calls": [tool_call("call_b", {"item": 1})]},
                    {"role": "tool", "tool_call_id": "call_b", "content": "SYNTHETIC: the code is BLUE."}]
    history.append({"role": "assistant", "content": error or "SYNTHETIC final response."})
    final_context = [history[0], *history[3:]] if reset else history.copy()
    events = {"reset": [], "trim": [], "summary": [], "thinking_reset": []}
    if reset:
        events["reset"] = [{"step": 2, "tokens_before_reset": 20000, "tokens_after_reset": 12000,
                            "reset_size": 19200, "messages_before_count": 5, "messages_after_count": 4,
                            "reset_info": {"num_pairs_removed": 1, "removed_assistant_indices": [1],
                                           "removed_tool_indices": [2]},
                            "messages_after_reset_sample": [history[0], {"role": "assistant", "content": None},
                                                            history[3], history[4]]}]
        final_context = events["reset"][0]["messages_after_reset_sample"] + [history[-1]]
    return {"schema_version": "loca_traj_v1", "backend": "openai",
            "task": {"config_name": name, "env_class": f"synthetic_fixture.{name}",
                     "env_params": {"seed": 42}, "config_id": 0, "run_id": 0},
            "conversation": {"full_messages_history": history, "messages": final_context},
            "events": events, "metrics": {"accuracy": accuracy, "total_steps": 3, "completed": True},
            "provider_payload": {"model": "synthetic_model_not_a_real_endpoint"}}


def build_demo(output):
    if output.exists():
        raise ValueError("Choose a NEW demo directory; existing files are never overwritten.")
    output.mkdir(parents=True)
    (output / "SYNTHETIC_DATA.txt").write_text("ALL FILES ARE SYNTHETIC TEST FIXTURES. NO MODEL CALLS OR RESEARCH RESULTS.\n")
    for strategy in ["react", "react-reset"]:
        run = output / f"{strategy}_demo_8k_synthetic_model_not_a_real_endpoint_20261130_000000"
        run.mkdir()
        (run / "SYNTHETIC_DATA.txt").write_text("SYNTHETIC TEST DATA. NOT RESEARCH RESULTS.\n")
        save(run / "config_react.json", configuration())
        save(run / "results.json", {"metadata": {"model": "synthetic_model_not_a_real_endpoint", "total_tasks": 3}})
        for letter in ["A", "B"]:  # Task C is intentionally absent to test the denominator.
            name = f"SyntheticTask{letter}"
            folder = run / "tasks" / name / "state0"
            error = None
            score = 1 if strategy == "react" and letter == "A" else 0
            if letter == "B":
                error = "Error: Failed to get response after multiple retries."
            trace = trajectory(name, score, error, reset=(strategy == "react-reset" and letter == "A"))
            save(folder / "trajectory.json", trace)
            save(folder / "eval.json", {"status": "success", "accuracy": score,
                                        "steps": 3, "feedback": "SYNTHETIC evaluator output, not a real evaluation."})
            if letter == "A":
                save(folder / "token_stats.json", {"usage_tracking": [
                    {"step": 1, "prompt_tokens": 100, "completion_tokens": 5},
                    {"step": 2, "prompt_tokens": 200, "completion_tokens": 8}]})
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        build_demo(args.out)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Demo stopped: {error}\n")
    print(f"Created SYNTHETIC test fixtures at {args.out.resolve()}; no model calls.")
