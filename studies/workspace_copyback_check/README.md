# Workspace-copyback check code

`validate_copyback.py` extracts a file-copy loop from the pinned public
`scripts/run_prototype.py` and exercises it with disposable synthetic files.
It does not execute the compiled prototype, call a model or run a benchmark task.
The script checks the source hash before executing the isolated loop.

Choose a fresh local output folder:

```bash
python3 -B studies/workspace_copyback_check/validate_copyback.py --output-dir /tmp/new-copyback-check
```

`guard/check_workspace_coherence.py` compares two workspace snapshots. It reports
differing files; it does not decide which version is correct or prevent writes.
Run its standard-library unit tests:

```bash
python3 -B -m unittest discover -s studies/workspace_copyback_check/guard -p 'test_*.py'
```

Only code and instructions are tracked here. Generated check outputs are local.
The tests use synthetic files and must not be counted as agent experiments.
