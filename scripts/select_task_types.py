#!/usr/bin/env python3
"""Build a config subset keeping only the given task type names (in that order).

Used to shrink Experiment 1's scope to a smaller, diverse set of task types when
full 15-task-type runs don't fit inside the Gemini free-tier daily request quota.
"""
import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Path to a LOCA-bench-format config JSON")
    parser.add_argument("--names", required=True, help="Comma-separated task type (config 'name') values to keep")
    parser.add_argument("--out", type=Path, required=True, help="Output config path")
    args = parser.parse_args()

    wanted = args.names.split(",")
    data = json.loads(args.source.read_text())
    by_name = {}
    for cfg in data["configurations"]:
        by_name.setdefault(cfg["name"], []).append(cfg)

    missing = [n for n in wanted if n not in by_name]
    if missing:
        raise SystemExit(f"Not found in {args.source}: {missing}")

    kept = [cfg for n in wanted for cfg in by_name[n]]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"configurations": kept}, indent=2))
    print(f"Wrote {len(kept)} configs ({len(wanted)} task types) -> {args.out}")


if __name__ == "__main__":
    main()
