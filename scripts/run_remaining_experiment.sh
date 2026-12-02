#!/usr/bin/env bash
# Runs the remaining (strategy, config) combinations for Experiment 1 unattended,
# in priority order, stopping automatically the moment a run shows the Gemini
# free-tier quota-exhaustion signature -- rather than blindly continuing to burn
# further quota on runs that would also fail and need manual cleanup after.
# Kept as a general safety net even with billing enabled (2026-11-30), in case
# of other widespread API failures (outages, auth issues).
#
# Usage: scripts/run_remaining_experiment.sh [model] [configs...]
#   model defaults to gemini-3.5-flash-lite (the committed model as of 2026-11-29;
#   see README Step 1 / pricing/model_pricing.json for why).
#   configs default to the full 15-task-type derisking configs (derisk_8k,
#   derisk_128k) now that billing removes the free-tier quota wall -- pass
#   configs/diverse5_8k.json etc. explicitly if you want the smaller subset,
#   or configs/scale_32k.json / scale_256k.json for the scaled pass.
#
# Order (highest-value first, in case something still interrupts a run):
# react and react-reset are the two most central comparisons so they go first
# within each config; ptc is historically cheap; memory_tool is less tested.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODEL="${1:-gemini-3.5-flash-lite}"
shift || true
LOG_DIR="${LOG_DIR:-${TMPDIR:-/tmp}/loca-runs}"
mkdir -p "$LOG_DIR"

if [[ $# -gt 0 ]]; then
  CONFIGS=("$@")
else
  CONFIGS=(configs/derisk_8k.json configs/derisk_128k.json)
fi
STRATEGIES=(${STRATEGIES:-react-reset ptc memory_tool})  # override: STRATEGIES="react ptc" ...

# Cheap pre-flight check -- one tiny request to confirm the quota is actually
# back before launching a whole (strategy, config) run.
check_quota_available() {
  if [[ -f "$ROOT/.env" ]]; then
    set -a; source "$ROOT/.env"; set +a
  fi
  local base="${LOCA_OPENAI_BASE_URL%/}"
  local resp
  resp="$(curl -s -X POST "$base/chat/completions" \
    -H "Authorization: Bearer $LOCA_OPENAI_API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"$MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":5}")"
  if echo "$resp" | grep -q "RESOURCE_EXHAUSTED"; then
    echo "Quota still exhausted for $MODEL:"
    echo "$resp" | grep -oE "retry in [^\"]*" || true
    return 1
  fi
  return 0
}

if ! check_quota_available; then
  echo "=== Not starting -- quota isn't back yet. Re-run this script once it resets. ==="
  exit 3
fi

# LOCA-bench's client silently drops any MCP server that fails to start, so refuse to run
# unless every server these configs need actually serves tools.
if ! "$ROOT/external/loca-bench/.venv/bin/python3" "$ROOT/scripts/check_mcp_servers.py" "${CONFIGS[@]}" > "$LOG_DIR/mcp_preflight.log" 2>&1; then
  echo "!!! MCP preflight failed -- see $LOG_DIR/mcp_preflight.log. Not running with missing tools."
  exit 4
fi
echo "=== MCP preflight: all servers up ==="

# Returns 0 (quota appears dead) if >=70% of the run's tasks show the
# "failed on step 1 with 0 tokens, last message is the retry-exhaustion error"
# signature we've seen 3 times now (gemini-3.1-flash-lite, gemini-3.5-flash-lite,
# gemini-3-flash-preview all did this identically when their daily quota ran out
# mid-run or had none left at all).
is_quota_dead() {
  local run_dir="$1"
  python3 - "$run_dir" <<'PYEOF'
import json, sys
from pathlib import Path

run_dir = Path(sys.argv[1])
evals = list(run_dir.glob("tasks/*/state0/eval.json"))
if not evals:
    print("no eval.json files found -- treating as dead/invalid")
    sys.exit(0)

dead = 0
for e in evals:
    try:
        ev = json.loads(e.read_text())
    except Exception:
        continue
    traj_path = e.parent / "trajectory.json"
    if not traj_path.exists():
        continue
    try:
        traj = json.loads(traj_path.read_text())
    except Exception:
        continue
    msgs = traj.get("messages", [])
    last_content = (msgs[-1].get("content") or "") if msgs else ""
    if ev.get("steps") == 1 and "Error: Failed to get response" in last_content:
        dead += 1

ratio = dead / len(evals)
print(f"{dead}/{len(evals)} tasks show the quota-exhaustion signature ({ratio:.0%})")
sys.exit(0 if ratio >= 0.7 else 1)
PYEOF
}

# Returns 0 if a prior, valid (non-quota-dead) run of this strategy/config/model
# already exists under results/ -- lets this script be re-run across multiple
# quota-reset windows (e.g. 8k today, 128k tomorrow) without redoing work or
# needing manual resume-state tracking.
already_done() {
  local strategy="$1" config_name="$2"
  for d in "$ROOT"/results/"${strategy}_${config_name}_${MODEL}"_*/; do
    [[ -d "$d" ]] || continue
    if ! is_quota_dead "$d" >/dev/null 2>&1; then
      echo "$d"
      return 0
    fi
  done
  return 1
}

for CONFIG in "${CONFIGS[@]}"; do
  for STRATEGY in "${STRATEGIES[@]}"; do
    CONFIG_NAME="$(basename "$CONFIG" .json)"

    if EXISTING="$(already_done "$STRATEGY" "$CONFIG_NAME")"; then
      echo "=== Skipping $STRATEGY | $CONFIG_NAME -- already have valid data: $EXISTING ==="
      continue
    fi

    LOGFILE="$LOG_DIR/${STRATEGY}_${CONFIG_NAME}_$(date +%s).log"
    echo "=== Starting $STRATEGY | $CONFIG_NAME | $MODEL (log: $LOGFILE) ==="

    "$ROOT/scripts/run_baseline.sh" "$STRATEGY" "$CONFIG" "$MODEL" > "$LOGFILE" 2>&1
    RUN_EXIT=$?

    OUT_DIR="$(grep -oE -- '-> [^ ]+ ===' "$LOGFILE" | head -1 | sed -E 's/-> (.*) ===/\1/')"

    if [[ $RUN_EXIT -ne 0 ]]; then
      echo "!!! run_baseline.sh exited non-zero for $STRATEGY/$CONFIG_NAME -- see $LOGFILE"
      echo "    (this is NOT the usual quota signature -- a real error. Stopping for manual review.)"
      exit 1
    fi

    if [[ -z "$OUT_DIR" || ! -d "$OUT_DIR" ]]; then
      echo "!!! Could not determine output dir from $LOGFILE -- stopping for manual review."
      exit 1
    fi

    if is_quota_dead "$OUT_DIR"; then
      echo "!!! Quota appears exhausted during $STRATEGY/$CONFIG_NAME."
      echo "    Removing invalid run dir: $OUT_DIR"
      rm -rf "$OUT_DIR"
      echo "--- Stopping sequence here. Whatever ran before this is real, valid data. ---"
      exit 2
    fi

    echo "=== OK: $STRATEGY | $CONFIG_NAME completed with real data -> $OUT_DIR ==="
  done
done

echo "=== All strategies x configs completed successfully. ==="
