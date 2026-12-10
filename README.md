# Context Management for Long Tasks

Stanford CS224V project by Annika Singh and Tara Dixit.

We studied why tool-using agents fail on long tasks. We analyzed failures in a provided context-management prototype and tested instructions for handling large results and finishing tasks. We also ran a separate experiment asking agents to save and reuse progress notes.

## What is included

- `scripts/`: setup, tool checks, baseline runs, and the prototype adapter.
- `configs/`: task settings and experiment configurations.
- `experiments/`: the FO, S1, and S2 instructions.
- `analysis/`: result summaries, failure labels, and analysis scripts.
- `student_work/trajectory_analysis/`: code for reviewing agent traces.
- `student_work/own_key_pilot/`: the bounded model launcher and note-taking experiment.
- `studies/matched_canvas/`: code for reviewing the separately saved study evidence.
- `patches/`: compatibility fixes for LOCA-Bench and its MCP tools.

The repository includes summary results, but not the full original run folders. This means readers can inspect the summaries and rerun experiments, but cannot independently check every original grade using this repository alone.

## 1. Get the code

The version used for the paper is:

`0ea39173d46270005e156ee2f3084513605db3d5`

```bash
git clone https://github.com/annikaks/CS224VAgenticAI-Project.git
cd CS224VAgenticAI-Project

git checkout 0ea39173d46270005e156ee2f3084513605db3d5
git submodule update --init external/loca-bench
```

The LOCA-Bench submodule is pinned to:

`8b6fac49d9edd92922593e703b74ea255357c3ec`

The scripts were developed on macOS. Other systems may need changes to paths or shell commands.

## 2. Run the trace-parser tests

These tests use made-up examples. They do not need an API key or make model calls.

```bash
python3 -B -m unittest discover \
  -s student_work/trajectory_analysis \
  -p 'test_*.py'
```

To analyze an existing run folder:

```bash
python3 student_work/trajectory_analysis/analyze.py \
  /path/to/run \
  --out /tmp/new-trace-review
```

Replace `/path/to/run` with the saved run folder. Choose a new output folder.

The analyzer identifies context changes and possible repeated tool calls. Its output helps with manual review; it does not prove what caused a failure.

## 3. Set up model runs

You need:

- Git
- Python 3.10
- `uv`
- Node.js 18 or newer and npm
- API access for the model you want to run

Before running setup, create a file named `.env` in the repository root:

```dotenv
LOCA_OPENAI_API_KEY=your_Gemini_API_key
LOCA_OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
```

Replace the key placeholder with your own key. Do not commit this file.

These variable names come from LOCA-Bench, even though the endpoint above is for Gemini.

Then run:

```bash
bash scripts/setup_env.sh
```

This installs dependencies, applies compatibility patches, and sets up the MCP tools. It creates the benchmark environment at `external/loca-bench/.venv`.

## 4. Check the MCP tools

Before starting a baseline run:

```bash
external/loca-bench/.venv/bin/python3 \
  scripts/check_mcp_servers.py \
  configs/derisk_8k.json
```

Before starting a prototype run:

```bash
external/loca-bench/.venv/bin/python3 \
  scripts/check_mcp_servers.py \
  --harness prototype \
  configs/derisk_8k.json
```

Use the configuration you plan to run. Fix any failed tool checks before continuing.

Earlier experiments had missing MCP tools, so those baseline results were withdrawn.

## 5. Run a baseline

This command makes real model requests using your API account:

```bash
MAX_WORKERS=1 \
MAX_CONTEXT_SIZE=32000 \
MAX_TOKENS=4096 \
bash scripts/run_baseline.sh \
  react \
  configs/derisk_8k.json \
  gemini-3.5-flash-lite
```

The configuration above contains 15 task families. This general baseline launcher does not have the separate study's 20-request cap.

Supported strategies are:

- `react`
- `react-reset`
- `ptc`
- `memory_tool`

New baseline outputs are saved under `results/`.

## 6. Run the prototype experiments

The prototype uses `gpt-6.1-terra`. The ReAct and PTC baselines use `gemini-3.5-flash-lite`.

Because these are different models, their score differences do not measure the effect of context management alone.

Prototype runs also require the externally provided compiled release and its login/access setup:

https://github.com/Yucheng-Jiang/context-management-codex-integration-release

The adapter expects the executable at `~/.ours/bin/ours`. A Gemini API key alone is not enough to run this prototype.

After setting up the release, an example FO run is:

```bash
python3 scripts/run_prototype.py \
  configs/ex5_store.json \
  --prompt-suffix experiments/ex5_store.txt \
  --context-window 32000 \
  --workers 1 \
  --max-attempts 1
```

This starts real prototype runs. The example limits infrastructure retries to one attempt.

Use these configurations and options for the follow-up conditions:

| Condition | Configuration | Additional option |
|---|---|---|
| FO comparison group | `configs/ex5_control.json` | None |
| FO | `configs/ex5_store.json` | `--prompt-suffix experiments/ex5_store.txt` |
| Stopping comparison group | `configs/ps_control.json` | None |
| S1 | `configs/ps_unattended.json` | `--prompt-suffix experiments/ps_unattended.txt` |
| S2 | `configs/ps_check.json` | `--follow-up experiments/ps_check_followup.txt` |

FO asks agents to save and filter large results. S1 explains that nobody will be available to help. S2 checks for unfinished work when the agent tries to stop.

The prototype driver resumes matching existing output folders and skips finished cases. Use a fresh checkout or move old outputs elsewhere when starting a separate experiment.

## 7. Experiment settings

The main prototype grid used these task-data sizes:

| Task-data size | Environment seeds | Planned runs |
|---|---|---:|
| 8K | 42 | 15 |
| 32K | 42, 123 | 30 |
| 128K | 42 | 15 |
| 256K | 42, 123 | 30 |

Task-data size describes the information available in the environment. It is different from the working-context limit.

The reported prototype working limit was 32K tokens. Original launch settings are not included for every run.

For the follow-up experiments:

- FO used five previously observed overflow cases, repeated twice per condition.
- S1 and S2 used four previously failing 8K cases, repeated twice per condition.
- Each intervention also checked two previously successful cases.
- S1 and S2 were separate conditions.
- FO and S1 were not tested together.

Environment seeds keep the task data consistent. They do not make the model respond identically each time.

## 8. Rebuild analysis from saved runs

These commands need the original raw run folders under `results/`. Keep their original names because some scripts use the names to identify experiments.

Run the answer-key check before calculating clean accuracy:

```bash
external/loca-bench/.venv/bin/python3 analysis/integrity.py

external/loca-bench/.venv/bin/python3 \
  analysis/aggregate_results.py \
  results \
  --out results/reproduced_summary.csv
```

Clean accuracy counts passes flagged for answer-key use as failures.

To rebuild the FO measurements, the original and follow-up run folders must all be present:

```bash
external/loca-bench/.venv/bin/python3 \
  analysis/ex5_metrics.py \
  > results/reproduced_fo_metrics.txt
```

These analysis commands do not call a model. Generating new failure labels with `failure_analysis.py judge` does make model API calls.

## 9. Separate note-taking experiment

This study used three environment seeds: 123, 224, and 321. Each was tested under four conditions:

- Basic ReAct with a 32K working window.
- Clearing older conversation content with a 32K window.
- Checkpoint prompting with a 32K window.
- Basic ReAct with a 64K window.

All conditions used `gemini-3.5-flash-lite`, one worker, a 20-request cap, 20-second request spacing, and a 2,048-token output cap. Python execution was disabled.

Clearing used `reset_size=28000` and `reset_ratio=0.85`. It removed 85% of eligible older tool-call groups, rounded down, while protecting the latest group.

The launchers need extra local setup beyond `setup_env.sh`: a root `.venv`, an isolated benchmark copy at `student_work/own_key_pilot/loca_source`, the compatibility and checkpoint patches, and the required MCP packages.

See `student_work/README.md` before using these launchers. They are not ready to run from a fresh clone with only the main setup script.

After that setup, this command prepares and previews the study without model calls:

```bash
.venv/bin/python \
  student_work/own_key_pilot/expanded_study/run_study.py
```

Adding `--execute` starts model calls.

The original study evidence is stored separately. If you have that evidence folder, review it with:

```bash
python3 studies/matched_canvas/review_results.py \
  --evidence-dir /path/to/evidence
```

This checks saved hashes and grades. It does not independently regrade the workbooks.

## 10. Reading the saved results

The main saved files are:

- `analysis/full10_summary.csv`: prototype and baseline summaries.
- `analysis/ex5_runs.csv`: FO outcomes.
- `analysis/ex5_metrics.txt`: FO output, runtime, and cost measurements.
- `analysis/ps_runs.csv`: S1 and S2 outcomes.
- `analysis/failure_analysis/labels.jsonl`: the 36 failure records.

Do not use `analysis/derisk_summary.csv` as the corrected baseline comparison; it contains the earlier withdrawn results.

The prototype CSV contains 89 scored runs and 54 passes. The report uses 90 runs, and the failure-label file contains 36 records. At 256K, the CSV reports 16/29, while the report uses 16/30. We use the scored CSV counts for accuracy and analyze the failure labels separately.

Printed characters measure recorded output before it is shortened for the agent. They are not exact working-context token counts. Costs are API-based estimates rather than subscription invoices.

A controlled test also found that copying files between prototype workspaces can overwrite an updated file. We do not know whether this affected the reported benchmark runs.

The follow-up cases were selected after observing failures. New runs may give different results, and the reported gains should not be treated as performance on an unseen test set.
