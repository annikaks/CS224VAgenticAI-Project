#!/usr/bin/env bash
# Run all 4 baseline strategies against one config, sequentially.
# Usage: scripts/run_all_baselines.sh <config> <model>
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "Usage: $0 <config.json> <model>" >&2
  exit 1
fi

CONFIG="$1"; MODEL="$2"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

for STRATEGY in react react-reset ptc memory_tool; do
  "$ROOT/scripts/run_baseline.sh" "$STRATEGY" "$CONFIG" "$MODEL"
done
