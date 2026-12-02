#!/usr/bin/env python3
"""Build an experiment config from exact task runs of existing configs.

Each --pick is CONFIG:TASK:STATE[:REPEATS], where STATE is the task's occurrence index in CONFIG
(the same numbering run_prototype.py and regrade.py use: state1 = the task's second entry). The
entry is copied unchanged, so its environment and seed match the original run, plus a "source"
field that run_prototype.py copies into eval.json, so analysis knows each run's original size.

The output name must be exactly two underscore-separated words (e.g. ex5_store): aggregate_results.py
splits run-dir names that way, and run_prototype.py reuses any existing run dir with the same name.

Usage: python3 scripts/build_exp_config.py --out configs/ex5_store.json \
           --pick derisk_128k:AcademicWarningS2LEnv:0:2 --pick scale_256k:CanvasArrangeExamS2LEnv:1:2
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIZES = {"derisk_8k": "8K", "scale_32k": "32K", "derisk_128k": "128K", "scale_256k": "256K",
         "full10_8k": "8K", "full10_32k": "32K", "full10_128k": "128K", "full10_256k": "256K"}


def entry(config: str, task: str, state: int) -> dict:
    seen = 0
    for cfg in json.loads((ROOT / "configs" / f"{config}.json").read_text())["configurations"]:
        if cfg["name"] == task:
            if seen == state:
                return cfg
            seen += 1
    raise SystemExit(f"{config} has no {task} state{state} (only {seen} entries)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--pick", action="append", required=True, help="CONFIG:TASK:STATE[:REPEATS]")
    args = ap.parse_args()
    if len(args.out.stem.split("_")) != 2:
        raise SystemExit(f"config name {args.out.stem!r} must be exactly two underscore-separated words")

    configurations = []
    for pick in args.pick:
        config, task, state, *rest = pick.split(":")
        if config not in SIZES:
            raise SystemExit(f"unknown source config {config!r}; add it to SIZES")
        cfg = entry(config, task, int(state))
        for _ in range(int(rest[0]) if rest else 1):
            configurations.append({**cfg, "source": {"config": config, "state": int(state), "size": SIZES[config]}})
    args.out.write_text(json.dumps({"configurations": configurations}, indent=2))
    print(f"wrote {len(configurations)} runs -> {args.out}")


if __name__ == "__main__":
    main()
