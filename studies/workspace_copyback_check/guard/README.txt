Read only prototype workspace check

This student-written helper compares file hashes in the prototype's native
workspace and LOCA's MCP-tool workspace before final copyback. It does not copy,
delete, overwrite, evaluate, or run a model. It requires only Python's standard
library; no installation is needed.

Run from this folder:

  python3 check_workspace_coherence.py /path/to/ours_run/workspace /path/to/agent_workspace

Exit status 0: no differing common files were found.
Exit status 1: a file present in both workspaces has different bytes; review it.
Exit status 2: an input could not be checked.

New files on only one side are reported separately. They may be legitimate and
do not produce exit status 1. The prototype-only top-level data_structures and
trace folders are excluded, matching the adapter's copyback selection. Symbolic
links are skipped and listed. Exit status 0 does not certify integration safety.

Run the explicitly synthetic unit tests:

  python3 -m unittest -v test_workspace_coherence.py

This check detects final snapshot divergence. It cannot tell which copy is
correct, prove both agents saw the same state during execution, or repair the
split-workspace design. It is not integrated into the partner's adapter, so it
does not currently block its grader or prevent overwrites automatically.

Research interpretation: this is an actionable harness-validation diagnostic,
not a context-management optimization or a benchmark-performance improvement.
The tests contain invented file contents and are not LOCA agent trajectories.
