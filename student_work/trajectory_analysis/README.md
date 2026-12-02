# LOCA trajectory analysis

This tool reads saved LOCA-Bench runs and writes a new CSV/text analysis folder.
It makes no model calls and does not change its input files. Saved experiment
outputs and reports are kept separately from this code repository.

## What the code does

- Reads recorded task, model, configuration and official-evaluation fields.
- Separates process completion, task correctness, incomplete runs and API errors.
- Extracts recorded context trimming and reset events.
- Flags identical tool/argument calls and tool-error candidates for manual review.
- Preserves missing tasks in planned counts and missing usage as unknown.
- Creates a manual-label template with observations and hypotheses kept separate.
- Checks input file hashes before and after analysis.

Repeated calls are candidates, not proof of unnecessary work. A trim event is
not proof that it caused a task failure. Confirm important fact loss by checking
saved active-context snapshots and the later actions in the trace.

## Run the offline tests

From the repository root, using Python 3.9 or newer:

```bash
python3 -B -m unittest discover -s student_work/trajectory_analysis -p 'test_*.py'
```

The tests create temporary synthetic inputs. Their artificial scores are not
research measurements. No API key or extra package is required.

## Create a synthetic demonstration

Choose new input and output folders; existing folders are never overwritten:

```bash
python3 student_work/trajectory_analysis/make_synthetic_demo.py --out /tmp/new-loca-demo
python3 student_work/trajectory_analysis/analyze.py /tmp/new-loca-demo --out /tmp/new-loca-demo-review --synthetic
```

The generated report is explicitly marked as synthetic test data. The demo
includes a missing task, missing usage, an API error, a reset and repeated calls.
None of those files is a real benchmark result.

## Analyze real saved runs

Supply one completed run directory or a parent containing several runs:

```bash
python3 student_work/trajectory_analysis/analyze.py /path/to/local/runs --out /tmp/new-trace-review
```

Useful inputs include the saved run configuration, `results.json`, and each
state's `trajectory.json`, `eval.json` and `token_stats.json` when available.
Missing information remains unknown. Optional `--config` supplies an exact
expected configuration; optional `--pricing` supplies an explicit local pricing
table. The code does not download prices or infer a billing charge.

## Output files

- `run_summary.csv` and `task_summary.csv`: recorded outcomes, coverage and usage.
- `context_events.csv`: available trim/reset event details.
- `review_candidates.csv`: repeated-call and error candidates with trace references.
- `manual_labels.csv` and `failure_categories.csv`: manual review fields and categories.
- `report.txt`: readable summary and interpretation limits.
- `analysis_manifest.json`: input hashes and supported-source information.

Categories remain blank until reviewed. The category/template CSV files tracked
with the source define the output format; they contain no saved research labels.

## Scope and related code

Detailed extraction supports the pinned `loca_traj_v1` OpenAI-compatible trace
schema at LOCA-Bench commit `8b6fac49d9edd92922593e703b74ea255357c3ec`.
Other formats require validation before their detailed fields can be trusted.

The separate [checkpoint and execution helpers](../own_key_pilot/) implement a
checkpoint instruction, bounded model runs and copied-state grading. The prompt
asks for note updates and reads; it does not enforce them. This analyzer reports
observed behavior and does not establish that an intervention improves accuracy.
Actual model results and manual trace reviews are supplied separately.
