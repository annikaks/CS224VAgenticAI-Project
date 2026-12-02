# Context Management for Ultra-Long-Horizon Agents

Stanford CS224V project. Team: Tara Dixit and Annika Kaul Singh.

This repository contains source code, tests, configuration and setup instructions.
Experiment outputs, reports, talk notes and posters are kept separately.

## Code map

- `scripts/`: benchmark setup, MCP checks, baseline launchers and prototype-adapter code.
- `analysis/`: the original result aggregation, cost, integrity and regrading helpers.
- `configs/` and `pricing/`: experiment settings and the pricing lookup used by the code.
- `patches/`: compatibility changes for the pinned public benchmark.
- `student_work/trajectory_analysis/`: trace parser, repeated-call candidates, context-event checks and synthetic tests.
- `student_work/own_key_pilot/`: bounded experiment launcher, checkpoint instruction, request guard and copied-state grading code.
- `studies/matched_canvas/review_results.py`: reviews an externally supplied saved-evidence folder.
- `studies/workspace_copyback_check/`: synthetic workspace-copyback checks and snapshot-comparison code.

## Analyze local trajectories

The trace parser uses the Python standard library and does not call a model.
Give it your own run directory and choose a fresh output folder:

```bash
python3 student_work/trajectory_analysis/analyze.py /path/to/run --out /tmp/new-trace-review
```

Run its synthetic unit tests without an API key:

```bash
python3 -B -m unittest discover -s student_work/trajectory_analysis -p 'test_*.py'
```

Review an external copy of the saved matched-study evidence:

```bash
python3 studies/matched_canvas/review_results.py --evidence-dir /path/to/evidence
```

That command checks saved file hashes and aggregates saved official grades. It
neither calls a model nor independently re-evaluates a workbook. The input data
is not stored in this repository.

## Benchmark setup and model runs

The public LOCA-Bench dependency is a submodule pinned to commit
`8b6fac49d9edd92922593e703b74ea255357c3ec`.

```bash
git submodule update --init external/loca-bench
bash scripts/setup_env.sh
```

The setup script installs benchmark dependencies; inspect it before running.
See [patch instructions](patches/README.md) for the compatibility changes and
MCP preflight checks. Keep an API key in environment variables or an ignored
local `.env` file. Never commit credentials.

The existing baseline interface is:

```bash
bash scripts/run_baseline.sh react configs/derisk_8k.json gemini-3.5-flash-lite
```

Model runs use the configured API account. The separate bounded-launcher code
and its preview behavior are explained in [student_work](student_work/README.md).
Use fresh local output folders for new experiments. Generated outputs are ignored
by Git; no model calls are needed to inspect the code or run the parser tests.

The unit-test fixtures are synthetic;
they are not research results.
