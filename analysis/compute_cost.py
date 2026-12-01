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
    # Cached prompt tokens (the prototype's Codex requests reuse a cached prefix) bill at the
    # cheaper cached-input rate; prompt_tokens includes them. The Gemini baseline runs report 0.
    cached_rate = rates.get("cached_input_per_1m", rates["input_per_1m"])

    def cost(v: dict) -> float:
        uncached = v["prompt_tokens"] - v["cached_tokens"]
        return (uncached * rates["input_per_1m"] + v["cached_tokens"] * cached_rate
                + v["completion_tokens"] * rates["output_per_1m"]) / 1_000_000

    per_task = defaultdict(lambda: {"prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0})
    for task_type, entry in iter_token_stats(run_dir):
        per_task[task_type]["prompt_tokens"] += entry.get("prompt_tokens", 0)
        per_task[task_type]["cached_tokens"] += entry.get("cached_tokens", entry.get("prompt_cache_hit_tokens", 0))
        per_task[task_type]["completion_tokens"] += entry.get("completion_tokens", 0)

    return {
        "model": model,
        "total_prompt_tokens": sum(v["prompt_tokens"] for v in per_task.values()),
        "total_cached_tokens": sum(v["cached_tokens"] for v in per_task.values()),
        "total_completion_tokens": sum(v["completion_tokens"] for v in per_task.values()),
        "total_cost_usd": round(sum(cost(v) for v in per_task.values()), 4),
        "per_task": {k: {**v, "cost_usd": round(cost(v), 4)} for k, v in per_task.items()},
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
