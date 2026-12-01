#!/usr/bin/env bash
# Run one baseline strategy against one LOCA-bench config.
#
# Usage: scripts/run_baseline.sh <strategy> <config> <model> [extra loca-run flags...]
#   strategy: react | react-reset | ptc | memory_tool
#     - react        -> `loca run -s react`                          (ReAct with truncation)
#     - react-reset  -> `loca run -s react --context-reset`           (tool-result clearing)
#     - ptc          -> `loca run -s ptc`                             (programmatic tool calling)
#     - memory_tool  -> `loca run -s memory_tool`                     (memory tool)
#   config: path to a LOCA-bench-format config JSON (e.g. configs/derisk_8k.json)
#   model: model name passed to `loca run -m` (must also exist in pricing/model_pricing.json
#          if you want scripts/../analysis/compute_cost.py to work)
#
# Cost controls (override via env vars, e.g. `MAX_CONTEXT_SIZE=16000 scripts/run_baseline.sh ...`):
#   MAX_CONTEXT_SIZE (default 32000): caps every API call's context window, independent of how
#     much data a task's environment holds (that's set by the config file instead). Deliberately
#     small so (a) the `react` baseline's built-in truncation actually triggers well before the
#     128K/256K configs, instead of just riding the model's real (much larger) window, and
#     (b) every call stays cheap regardless of config size.
#   MAX_TOKENS (default 4096): `loca run`'s own default is 32768 output tokens per call, which is
#     needlessly expensive for most agent turns here and dominates cost on output-priced models.
#   MAX_WORKERS (default 5): `loca run`'s own default is 20 parallel tasks. Running the full 15-task
#     derisk_8k.json config at 20 workers against gemini-3.1-flash-lite produced repeated 503s on
#     2/15 tasks that then exhausted all retries and were silently recorded as 0-token failures
#     (confirmed: both tasks ran fine in isolation with the same flags). This tier's rate limit
#     can't absorb 20 concurrent growing-context conversations; lower concurrency trades wall-clock
#     time for not quietly losing task results.
set -euo pipefail

if [[ $# -lt 3 ]]; then
  echo "Usage: $0 <react|react-reset|ptc|memory_tool> <config.json> <model> [extra loca-run flags...]" >&2
  exit 1
fi

STRATEGY="$1"; CONFIG="$2"; MODEL="$3"; shift 3

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCA_DIR="$ROOT/external/loca-bench"

# `loca run` checks os.environ directly before it ever imports the module that would
# load a .env file, so a .env on disk alone does nothing for it -- load it here instead.
if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

# LOCA-bench builds the request URL as f"{base_url}/chat/completions" with no slash
# normalization -- a trailing slash on LOCA_OPENAI_BASE_URL silently produces a double
# slash and a 404 from Google's endpoint (confirmed by reproducing it directly). Strip it.
LOCA_OPENAI_BASE_URL="${LOCA_OPENAI_BASE_URL%/}"
export LOCA_OPENAI_BASE_URL

# LOCA-bench's python_execute tool runs agent-written code unsandboxed on this machine, and
# agents reach for the host's real gcloud/gsutil/bq instead of the task's mock cloud tools.
# Before 2026-12-01 that hit the operator's real, logged-in Google Cloud account (real log
# writes, a real bucket upload). Give every agent process an empty gcloud config dir and no
# application-default credentials, so those CLIs and Google client libraries have no account.
CLOUDSDK_CONFIG="$(mktemp -d -t loca_no_gcloud)"
export CLOUDSDK_CONFIG
export CLOUDSDK_CORE_DISABLE_PROMPTS=1
export BOTO_CONFIG=/dev/null
unset GOOGLE_APPLICATION_CREDENTIALS GOOGLE_CLOUD_PROJECT CLOUDSDK_CORE_PROJECT

if [[ ! -f "$CONFIG" ]]; then
  echo "Config not found: $CONFIG" >&2
  exit 1
fi
CONFIG_ABS="$(cd "$(dirname "$CONFIG")" && pwd)/$(basename "$CONFIG")"
CONFIG_NAME="$(basename "$CONFIG" .json)"

MAX_CONTEXT_SIZE="${MAX_CONTEXT_SIZE:-32000}"
MAX_TOKENS="${MAX_TOKENS:-4096}"
MAX_WORKERS="${MAX_WORKERS:-5}"
COMMON_FLAGS=(--max-context-size "$MAX_CONTEXT_SIZE" --max-tokens "$MAX_TOKENS" --max-workers "$MAX_WORKERS")

case "$STRATEGY" in
  react)        LOCA_STRATEGY=react;        EXTRA_FLAGS=() ;;
  react-reset)
    LOCA_STRATEGY=react
    # reset-size must be below max-context-size or the reset never fires before the
    # generic truncation does; keep roughly 60% of the window as the reset threshold.
    RESET_SIZE="${RESET_SIZE:-$((MAX_CONTEXT_SIZE * 6 / 10))}"
    RESET_RATIO="${RESET_RATIO:-0.5}"
    EXTRA_FLAGS=(--context-reset --reset-size "$RESET_SIZE" --reset-ratio "$RESET_RATIO")
    ;;
  ptc)          LOCA_STRATEGY=ptc;          EXTRA_FLAGS=() ;;
  memory_tool)  LOCA_STRATEGY=memory_tool;  EXTRA_FLAGS=() ;;
  *)
    echo "Unknown strategy '$STRATEGY' (expected react|react-reset|ptc|memory_tool)" >&2
    exit 1
    ;;
esac

if [[ -z "${LOCA_OPENAI_API_KEY:-}" || -z "${LOCA_OPENAI_BASE_URL:-}" ]]; then
  echo "LOCA_OPENAI_API_KEY / LOCA_OPENAI_BASE_URL not set -- see scripts/setup_env.sh." >&2
  exit 1
fi

OUT_DIR="$ROOT/results/${STRATEGY}_${CONFIG_NAME}_${MODEL}_$(date +%Y%m%d_%H%M%S)"

echo "=== $STRATEGY | $CONFIG_NAME | $MODEL | max-context=$MAX_CONTEXT_SIZE max-tokens=$MAX_TOKENS max-workers=$MAX_WORKERS -> $OUT_DIR ==="
cd "$LOCA_DIR"
# shellcheck disable=SC1091
source .venv/bin/activate
loca run -c "$CONFIG_ABS" -s "$LOCA_STRATEGY" -m "$MODEL" -o "$OUT_DIR" \
  "${COMMON_FLAGS[@]}" "${EXTRA_FLAGS[@]}" "$@"
