#!/usr/bin/env python3
"""Compute $ cost for a `loca run` output directory from its token_stats.json files.

LOCA-bench's own `loca analyze` only fills in cost for the run-claude-agent /
run-claude-api paths; the default OpenAI-compatible path (react/ptc/memory_tool,
used for our 4 baselines) never gets a `cost` field, so we derive it ourselves
from prompt/completion token counts in each task's token_stats.json.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

PRICING_PATH = Path(__file__).parent.parent / "pricing" / "model_pricing.json"


def load_pricing() -> dict:
    return json.loads(PRICING_PATH.read_text())


def iter_token_stats(run_dir: Path):
    tasks_dir = run_dir / "tasks"
    for stats_file in tasks_dir.rglob("token_stats.json"):
        task_type = stats_file.relative_to(tasks_dir).parts[0]
        data = json.loads(stats_file.read_text())
        for entry in data.get("usage_tracking", []):
            yield task_type, entry


def compute_cost(run_dir: Path, model: str, pricing: dict) -> dict:
    if model not in pricing:
        raise KeyError(
            f"No pricing entry for model '{model}' in {PRICING_PATH}. Add one before trusting cost numbers."
        )
    rates = pricing[model]
    per_task = defaultdict(lambda: {"prompt_tokens": 0, "completion_tokens": 0})
    for task_type, entry in iter_token_stats(run_dir):
        per_task[task_type]["prompt_tokens"] += entry.get("prompt_tokens", 0)
        per_task[task_type]["completion_tokens"] += entry.get("completion_tokens", 0)

    total_prompt = sum(v["prompt_tokens"] for v in per_task.values())
    total_completion = sum(v["completion_tokens"] for v in per_task.values())
    total_cost = (
        total_prompt / 1_000_000 * rates["input_per_1m"]
        + total_completion / 1_000_000 * rates["output_per_1m"]
    )
    return {
        "model": model,
        "total_prompt_tokens": total_prompt,
        "total_completion_tokens": total_completion,
        "total_cost_usd": round(total_cost, 4),
        "per_task": {
            k: {
                **v,
                "cost_usd": round(
                    v["prompt_tokens"] / 1_000_000 * rates["input_per_1m"]
                    + v["completion_tokens"] / 1_000_000 * rates["output_per_1m"],
                    4,
                ),
            }
            for k, v in per_task.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="A loca run output directory (contains tasks/)")
    parser.add_argument("model", help="Model name as passed to `loca run -m`, must match pricing/model_pricing.json")
    args = parser.parse_args()

    result = compute_cost(args.run_dir, args.model, load_pricing())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
