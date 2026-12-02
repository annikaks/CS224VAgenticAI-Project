#!/usr/bin/env python3
"""Ex5 per-run metrics: original overflowed runs vs plain reruns (control) vs store-and-query (O2).

Groups runs by the original run each reproduces. Cost uses gpt-6.1-terra API rates.
Usage: python3 analysis/ex5_metrics.py > analysis/ex5_metrics.txt
"""
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

R = Path(__file__).resolve().parent.parent / "results"
RATES = {"in": 1.00, "cached": 0.05, "out": 5.00}  # gpt-6.1-terra, USD per 1M (pricing/model_pricing.json)
ORIG_DIRS = {c: next(R.glob(f"prototype_{c}_gpt-6.1-terra_*")) for c in ("derisk_128k", "scale_32k", "scale_256k")}


def metrics(st: Path) -> dict:
    ev = json.loads((st / "eval.json").read_text())
    run = st / "ours_run"
    usage = json.loads((st / "token_stats.json").read_text()).get("usage_tracking", [])
    cost = sum(((u["prompt_tokens"] - u.get("cached_tokens", 0)) * RATES["in"] + u.get("cached_tokens", 0) * RATES["cached"]
                + u["completion_tokens"] * RATES["out"]) for u in usage) / 1e6
    peak = max((u["prompt_tokens"] + u["completion_tokens"] for u in usage), default=0)
    printed, calls = [], Counter()
    for a in (run / "trace").glob("step_*/call_*/action.json"):
        d = json.loads(a.read_text())
        obs = sum(len(p.read_text(errors="replace")) for p in a.parent.glob("observation*") if p.is_file())
        if d.get("tool") == "exec":
            printed.append(obs)  # what the agent's code printed, before Codex's 10K cut
        else:
            calls[(d.get("tool"), json.dumps(d.get("arguments"), sort_keys=True))] += 1
    rj = json.loads((run / "run.json").read_text())
    try:
        wall = (datetime.fromisoformat(str(rj["ended"]).replace("Z", "+00:00"))
                - datetime.fromisoformat(str(rj["started"]).replace("Z", "+00:00"))).total_seconds() / 60
    except Exception:
        wall = None
    ds = run / "workspace" / "data_structures"
    return {"acc": ev["accuracy"], "exit": ev.get("ours_status"), "steps": len(usage), "peak": peak, "cost": cost,
            "wall_min": wall, "printed_total": sum(printed), "printed_max": max(printed, default=0),
            "tool_calls": sum(calls.values()), "repeat_calls": sum(v - 1 for v in calls.values() if v > 1),
            "data_structures": len(list(ds.glob("*.jsonl"))) if ds.is_dir() else 0}


groups = defaultdict(lambda: defaultdict(list))
for cond in ("ex5_control", "ex5_store"):
    d = next(R.glob(f"prototype_{cond}_gpt-6.1-terra_*"), None)
    for ev in sorted(d.glob("tasks/*/state*/eval.json")) if d else []:
        src = json.loads(ev.read_text())["source"]
        key = (ev.parent.parent.name, src["config"], src["state"])
        groups[key][cond].append(metrics(ev.parent))
for (task, config, state) in groups:
    groups[(task, config, state)]["original"].append(metrics(ORIG_DIRS[config] / "tasks" / task / f"state{state}"))

fmt = lambda v, f: "-" if v is None else format(v, f)
print(f"{'run':44} {'cond':9} {'pass':>4} {'ovfl':>4} {'steps':>5} {'peakK':>5} {'cost$':>6} {'wall':>5} {'printK':>7} {'maxPrK':>6} {'calls':>5} {'repeat':>6} {'DS':>3}")
for key in sorted(groups):
    label = f"{key[0].replace('S2LEnv', '')} {key[1].split('_')[1]} s{key[2]}"
    for cond in ("original", "ex5_control", "ex5_store"):
        for m in groups[key].get(cond, []):
            print(f"{label:44} {cond.replace('ex5_', ''):9} {m['acc']:4.0f} {('Y' if m['exit'] == 'context_window' else '-'):>4} "
                  f"{m['steps']:5} {m['peak'] / 1000:5.1f} {m['cost']:6.3f} {fmt(m['wall_min'], '5.1f')} "
                  f"{m['printed_total'] / 1000:7.1f} {m['printed_max'] / 1000:6.1f} {m['tool_calls']:5} {m['repeat_calls']:6} {m['data_structures']:3}")
        label = ""

print("\nTotals per condition (target runs only; regression runs excluded):")
targets = [k for k in groups if "ex5_control" in groups[k]]
for cond in ("original", "ex5_control", "ex5_store"):
    ms = [m for k in targets for m in groups[k].get(cond, [])]
    if not ms:
        continue
    avg = lambda f: sum(m[f] for m in ms if m[f] is not None) / max(1, sum(m[f] is not None for m in ms))
    print(f"  {cond:12} n={len(ms):2}  pass {sum(m['acc'] == 1 for m in ms)}/{len(ms)}  overflow {sum(m['exit'] == 'context_window' for m in ms)}/{len(ms)}"
          f"  avg steps {avg('steps'):.1f}  avg peak {avg('peak') / 1000:.1f}K  avg cost ${avg('cost'):.3f}  avg wall {avg('wall_min'):.1f}m"
          f"  avg printed {avg('printed_total') / 1000:.0f}K  avg repeats {avg('repeat_calls'):.0f}  runs w/ data_structures {sum(m['data_structures'] > 0 for m in ms)}/{len(ms)}")
