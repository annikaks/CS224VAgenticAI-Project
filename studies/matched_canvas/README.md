# Review externally saved study results

Only the review script is kept here. Saved trajectories, grades, reports,
spreadsheets and presentation files are stored locally outside GitHub.

With Python 3.9 or newer, point the script to an external evidence folder:

```bash
python3 studies/matched_canvas/review_results.py --evidence-dir /path/to/local/evidence
```

The folder must contain `MANIFEST.json` and the original
`student_work/own_key_pilot/expanded_study/` evidence layout. The script verifies
the saved file hashes, protocol, grades, task matching and provider usage, then
recomputes the condition summary. It uses only the standard library, requires no
API key and makes no model calls. It reviews saved official grades; it does not
independently re-evaluate workbooks.

To write a regenerated summary, choose a new folder outside the evidence:

```bash
python3 studies/matched_canvas/review_results.py --evidence-dir /path/to/local/evidence --out /tmp/new-study-review
```

Source code, tests and configuration inputs are in
[`student_work/`](../../student_work/README.md). Model reruns need existing
dependencies, fresh local paths/configuration and separately authorized API
access. Keys, installed environments and confidential prototype binaries are
excluded.
