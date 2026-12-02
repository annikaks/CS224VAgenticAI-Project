#!/usr/bin/env bash
# Cheap end-to-end check before the full baseline re-run (~$1-2 of Gemini).
#   1. thinking-token probe: does the OpenAI-compatible endpoint report the thinking tokens
#      Google bills? (compares against the native endpoint's thoughtsTokenCount)
#   2. 5 task types chosen to cover every MCP server (snowflake, pdf_tools, terminal, email,
#      google_sheet, woocommerce, canvas, excel, memory, calendar, google_cloud) x 3 strategies
#      on derisk_8k, through the real driver (MCP preflight included)
#   3. analysis/validate_smoke.py: tools worked, graded, re-grade reproduces, integrity clean,
#      token accounting consistent
# Usage: scripts/smoke_test_baselines.sh [model]   (strategies: run_remaining_experiment.sh default, react-reset ptc memory_tool)
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source .env; set +a
MODEL="${1:-gemini-3.5-flash-lite}"
BASE="${LOCA_OPENAI_BASE_URL%/}"

echo "=== 1. thinking-token probe ($MODEL)"
PROMPT='A train leaves at 3:17pm going 47 mph; another leaves the same station at 4:02pm going 61 mph on the same track. At what time does the second catch the first? Show the answer only.'
compat=$(curl -s -X POST "$BASE/chat/completions" -H "Authorization: Bearer $LOCA_OPENAI_API_KEY" \
  -H "Content-Type: application/json" \
  -d "$(python3 -c 'import json,sys;print(json.dumps({"model":sys.argv[1],"messages":[{"role":"user","content":sys.argv[2]}]}))' "$MODEL" "$PROMPT")")
native=$(curl -s -X POST "https://generativelanguage.googleapis.com/v1beta/models/$MODEL:generateContent" \
  -H "x-goog-api-key: $LOCA_OPENAI_API_KEY" -H "Content-Type: application/json" \
  -d "$(python3 -c 'import json,sys;print(json.dumps({"contents":[{"parts":[{"text":sys.argv[1]}]}]}))' "$PROMPT")")
python3 - "$compat" "$native" <<'EOF'
import json, sys
c, n = json.loads(sys.argv[1]), json.loads(sys.argv[2])
if "error" in (c if isinstance(c, dict) else c[0]) or "error" in n:
    sys.exit(f"API error, not running anything else:\n{str(c)[:300]}\n{str(n)[:300]}")
u, m = c.get("usage", {}), n.get("usageMetadata", {})
print(f"  compat usage : {u}")
print(f"  native usage : {m}")
thoughts = m.get("thoughtsTokenCount", 0)
billed_out = m.get("candidatesTokenCount", 0) + thoughts
print(f"  native billed output (answer+thinking) = {billed_out}; compat completion_tokens = {u.get('completion_tokens')}")
if thoughts and u.get("completion_tokens", 0) < billed_out * 0.5:
    print("  !! compat endpoint appears to UNDER-report thinking tokens -> our logged cost is too low")
else:
    print("  compat completion_tokens looks like it includes thinking")
EOF

echo "=== 2. smoke run (5 task types x 3 strategies, derisk_8k)"
python3 scripts/select_task_types.py configs/derisk_8k.json --out configs/smoke_8k.json \
  --names PayableInvoiceCheckerS2LEnv,UpdateMaterialInventoryS2LEnv,CanvasArrangeExamS2LEnv,SetConfCrDdlS2LEnv,MachineOperatingS2LEnv
scripts/run_remaining_experiment.sh "$MODEL" configs/smoke_8k.json

echo "=== 3. validation"
python3 analysis/validate_smoke.py smoke_8k --model "$MODEL"
