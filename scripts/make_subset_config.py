#!/usr/bin/env python3
"""Build a smaller LOCA-bench config by keeping only the first N seeds per task type.

LOCA-bench's task-configs/final_*_set_config.json files each hold 15 task types x 5
seeds (75 "configurations" entries), in task-type-grouped order. Experiment 1's
derisking pass needs 1 seed/task type; the scaled pass needs 3/5 seeds/task type.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Path to a LOCA-bench task-configs/final_*_set_config.json")
    parser.add_argument("--num-seeds", type=int, required=True, help="Seeds to keep per task type")
    parser.add_argument("--out", type=Path, required=True, help="Output config path")
    args = parser.parse_args()

    data = json.loads(args.source.read_text())
    configs = data["configurations"]

    kept = []
    seen_per_name = defaultdict(int)
    for cfg in configs:
        name = cfg["name"]
        if seen_per_name[name] < args.num_seeds:
            kept.append(cfg)
            seen_per_name[name] += 1

    skipped_names = [n for n, c in seen_per_name.items() if c < args.num_seeds]
    if skipped_names:
        raise SystemExit(f"Fewer than {args.num_seeds} seeds available for: {skipped_names}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"configurations": kept}, indent=2))
    print(f"Wrote {len(kept)} configs ({len(seen_per_name)} task types x {args.num_seeds} seeds) -> {args.out}")


if __name__ == "__main__":
    main()
