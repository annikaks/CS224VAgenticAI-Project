# Offline LOCA trajectory analysis

This is Tara's student work for trajectory/failure analysis. It reads files and
writes a new analysis folder. It makes no model calls, runs no tools or benchmark
tasks, installs nothing, and does not modify Annika's repository or raw outputs.

The full official LOCA source is available locally at commit
`8b6fac49d9edd92922593e703b74ea255357c3ec`. The original review packet had only
reported aggregate results. On December 1, the analyzer was also applied to six
local model attempts on one Canvas instance: two API-ended attempts, three runs
stopped at a request cap, and one completed 64K control. It kept incomplete/API-ended
outcomes out of completed-run rates. This is limited real-trace validation,
alongside 45 synthetic tests; broader validation and the prototype schema remain
pending. A checkpoint-prompt pilot was tested separately in `../own_key_pilot/`,
without demonstrated checkpoint uptake.

## Start with the offline tests

Only Python's standard library is used. No installation or API key is needed.

```bash
cd student_work/trajectory_analysis  # from the repository root
python3 -m unittest discover -v
```

Successful output ends with `OK`. All fixtures are synthetic and created in
temporary directories. Their artificial scores are not research measurements.

## Try the included synthetic example

The `synthetic_demo/input_runs/` files are deliberately artificial. They demonstrate
missing tasks, missing usage, a generic API failure, a recorded reset, and possible
repeated tool calls. Analyze them into a NEW folder:

```bash
python3 analyze.py synthetic_demo/input_runs --out analysis_outputs/my_first_check --synthetic
```

Open `analysis_outputs/my_first_check/report.txt`. It starts with
`SYNTHETIC TEST DATA — NOT RESEARCH RESULTS`. Missing task C stays in the planned
denominator. The overall success-rate field is blank because the run is incomplete;
the code does not silently average only the tasks that happened to finish.

If the output folder already exists, choose another name. This refusal protects
existing work. To create a fresh demonstration input, use:

```bash
python3 make_synthetic_demo.py --out /tmp/loca_synthetic_demo_new
```

That command creates synthetic JSON files only. It never executes a benchmark.

## Apply it to Annika's real files

Copy completed run folders from Annika's machine to a stable local directory.
Never copy `.env` or API keys. For each original run, the minimum useful files are:

```text
one_original_run/
  config_react.json                 # or config_ptc/config_memory_tool.json
  results.json                     # run model, planned-count metadata
  tasks/
    task_mapping.json              # optional; does not contain seeds/counts
    TaskFamily/
      state0/
        trajectory.json
        eval.json
        token_stats.json           # if missing, usage remains unknown
```

Preserve every original attempt, including failed and isolated reruns. Also obtain
the exact command, effective limits, LOCA commit, actual applied patch/dependency
versions, and any notes describing replaced/merged task folders. The analyzer
cannot reconstruct overwritten attempt history. Full generated workspaces and
databases are useful later for replay, but not required for the first file audit.

For one run, or a parent folder containing several runs:

```bash
python3 analyze.py /absolute/path/to/annika_results --out analysis_outputs/annika_audit_01
```

If the run lacks its saved config, supply the exact expected configuration:

```bash
python3 analyze.py /absolute/path/to/one_run \
  --config /absolute/path/to/the_original_config.json \
  --out analysis_outputs/annika_audit_02
```

`--config` applies to all input runs, so use it only when they share that exact
configuration. The default uses each run's own snapshot. Expected identities use
the pinned standard `loca run` grouping, with one run per configuration. A resumed
invocation's count can differ from the full config; the conflict is surfaced and
the success rate is withheld. `task_mapping.json` alone is not an expected set.

Optional calculated costs use the supplied price table, never downloaded prices:

```bash
python3 analyze.py /absolute/path/to/annika_results \
  --pricing ../../references/partner-project/pricing/model_pricing.json \
  --out analysis_outputs/annika_audit_with_price_estimates
```

Check those rates before reporting dollars. These are estimates for saved calls,
not invoices. Free-tier access, caching, retries and omitted usage change billing.
Unknown model prices leave cost blank while retaining available token counts.

## What each file does

| File | Purpose |
| --- | --- |
| `analyze.py` | Command-line entry point, output CSVs/report, input hashes and manual-label rows. |
| `run_reader.py` | Expected/observed task matching, run identity, official outcomes, completeness and cost calculation. |
| `trace_facts.py` | Known trajectory fields, saved usage, context events, possible repeats and recognizable errors. |
| `make_synthetic_demo.py` | Creates explicitly artificial input files in a new folder. |
| `test_trace_facts.py`, `test_pipeline.py` | Offline unit and end-to-end checks with synthetic inputs. |
| `manual_labels_template.csv` | Empty table for manually separating observations from proposed causes. |
| `failure_categories.csv` | Suggested categories and meanings; no automatic cause labels. |
| `SOURCE_NOTES.txt` | Exact source locations supporting the implementation and the partner-script review. |

The reader and analysis are our additions. LOCA still owns generation, execution,
trajectory recording and the official evaluator. This code imports none of LOCA's
execution modules. The earlier partner patch was reviewed, but is not applied here.

## Outputs and meanings

- `task_summary.csv`: one row per expected or observed state. `official_accuracy`
  preserves the evaluator's score; `execution_status` preserves runner status.
  `task_outcome=passed` means a recorded score of 1, but `usable_outcome` also checks
  execution errors, completion, matching task identity and a complete-history field.
  A recorded zero during an infrastructure failure stays visible and is separated
  from a clean benchmark failure.
- `run_summary.csv`: planned tasks, missing/unexpected tasks, coverage, execution
  errors, and known passes. Rates require a known expected set, consistent metadata,
  and all expected outcomes usable. Blank rates mean incomplete/unknown, not zero.
  Known token subtotals are labeled separately from complete totals.
- `context_events.csv`: observed reset/trim steps, token estimates, removal counts,
  active-local indices and retained tool-result IDs when recorded. A post-event
  snapshot is located by `source_pointer` in the original trajectory.
- `review_candidates.csv`: possible identical tool/argument repeats and recognizable
  saved errors, with message locations. Arguments are hashed, not copied. Indices
  are zero-based; `assistant_turn` is a one-based assistant-message ordinal, not a
  guaranteed cross-backend runner step. Repeats may be necessary after state changes.
- `manual_labels.csv`: a row for each failed/unscored/incomplete task; cause fields
  stay blank until a person reviews evidence.
- `failure_categories.csv`: category guide copied into each analysis folder.
- `report.txt`: readable coverage, per-task facts, warnings and limitations.
- `analysis_manifest.json`: SHA-256 input hashes checked before/after, synthetic-data
  label and zero analyzer model calls. It records file provenance, not scientific validity.

Blank values mean unknown. Explicit numeric zero remains zero. An empty recorded
event list means zero recorded events; an absent section is unknown. Identical
usage copies in trajectory and token-stat files are never added twice. Fewer saved
usage entries than main steps produces partial usage and blank complete totals.

## Manual failure analysis

Fill `observed_behavior` with what the trace shows, and `hypothesized_cause` with
your explanation. Use `low`, `medium` or `high` confidence and record contrary
evidence. Copy another row if a task has multiple observations.

For a suspected information-loss failure, record five pieces of evidence:

1. Where the agent originally received the important fact/constraint.
2. Which reset/trim actually occurred, and what its saved active-context snapshot retained.
3. Where the agent later needed that fact and what it did instead.
4. Whether the fact survived in assistant text, a summary, a file or an accessible
   tool. Absence from active context alone does not establish unavailable information.
5. Whether API/tool failures, changed task state or ordinary reasoning better explain the outcome.

If these cannot be established, use `cause_unclear` or leave the hypothesis
tentative. Never infer a cause from the aggregate 1/5 versus 0/5 comparison.

## Pending features and research decisions

- Genuine output examples are absent. Real-trace validation remains necessary.
- Exact removed text is not reconstructed: reset indices are active-list indices,
  not full-history indices, and trims do not save removed identities. Inspect
  snapshots manually until a reliable pre-event-state reconstruction is validated.
- The pinned OpenAI-compatible ReAct/PTC/memory-tool runner is supported. Other
  schemas/backends and consolidated-only `all_trajectories.json` inputs need examples
  before adding support. Unsupported input does not become a trusted success rate.
- Strategy and environment-size labels often come from names, so their source is
  explicitly marked as a hint. Model metadata takes precedence over name hints.
  Environment size is not active input length, cumulative tokens or task horizon.
- Generic API retry errors lose their underlying HTTP cause upstream. Only explicit
  surviving error text supports a quota/rate-limit candidate; it cannot prove a daily quota.
- The runner may already substitute zeros for missing provider fields. This analyzer
  cannot recover that missing information or unrecorded retries/summary-call usage.
- Merged reruns cannot be identified reliably from the final files alone. Separate
  run folders remain separate attempts; no latest/best selection is performed.

Next research step: audit the genuine matched ReAct/clearing traces on Annika's
Gemini model and settings. If they show recurring, needed information loss, choose
one small checkpoint/retrieval change, hold the trigger/model/tasks/budgets/evaluator
fixed, count added calls, and reserve other seeds for evaluation. If infrastructure
or reasoning dominates, address that instead. No intervention is justified yet.

The original experiment 2 concerns large-environment prototype failures. Baseline
analysis is preparatory or a narrowed study; this analyzer does not establish
prototype behavior, integrate the compiled prototype, or reproduce ADAPT.
