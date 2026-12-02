# Added research code

This folder contains source code, tests, configuration inputs and a checkpoint
instruction. Experiment outputs, reports, presentation notes and posters are
kept separately outside GitHub.

## Analyze local traces without an API key

The trajectory analyzer uses Python's standard library. Supply a local LOCA run
folder and a new output directory outside that input folder:

```bash
python3 student_work/trajectory_analysis/analyze.py /path/to/local/runs --out /tmp/new-trace-review
```

It separates missing information from zero, records context events, and flags
possible repeated calls for manual review. It does not run a model or grader.
The CSV files in `trajectory_analysis/` are empty schemas/category definitions,
not saved experiment results.

Run the offline tests from the repository root:

```bash
python3 -B -m unittest discover -s student_work/trajectory_analysis -p 'test_*.py'
python3 -B -m unittest discover -s student_work/own_key_pilot/expanded_study -p 'test_*.py'
python3 -B -m unittest discover -s student_work/own_key_pilot -p 'test_*.py'
```

These tests create synthetic temporary inputs. Controller subprocesses and HTTP
responses are mocked; they cannot make model requests.

## Model execution and grading helpers

`own_key_pilot/run_pilot.py` previews commands by default. Only `--execute`
starts model calls. `http_guard/sitecustomize.py` enforces the request cap and
spacing. `checkpoint_prompt.txt` is the optional instruction; the included patch
adds its hook to an isolated copy of the pinned benchmark source.

`expanded_study/run_study.py` prepares a fresh protocol/configuration and previews
the planned runs by default. Its execution also requires `--execute`.
`grade_expanded.py` grades copied workspaces; `summarize_expanded.py` and
`plot_results.py` process externally saved outputs. The shared copied-state
grader uses the repository's `analysis/regrade.py`.

Model execution/grading require the existing project dependencies, a local
`.venv/bin/python`, and an isolated benchmark checkout at
`student_work/own_key_pilot/loca_source/` with the included compatibility and
checkpoint patches. Those installed environments and source copies are not
bundled. Prepare local paths/configuration before using these helpers; do not
reuse a historical protocol with stale paths. Keys belong only in the ignored
local `.env` or environment variables. Review current account quotas and billing
before explicitly running a model. No model calls are needed for code review or
the offline tests above.

The upstream benchmark remains the `external/loca-bench` submodule. These added
helpers are separate from its source. No compiled prototype is included.
