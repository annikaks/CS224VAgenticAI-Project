#!/usr/bin/env bash
# One-time (and idempotent) environment setup for running LOCA-bench baselines.
#
# Deviates from external/loca-bench/install.sh in one way: it skips that script's
# nvm-managed Node install, since nvm's installer conflicts with a pre-existing
# ~/.npmrc `prefix` setting on at least one dev machine here. We install the two
# MCP npm packages LOCA-bench needs with whatever `node`/`npm` is already on PATH
# instead (any reasonably recent Node works fine for them).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCA_DIR="$ROOT/external/loca-bench"

# `loca run` reads os.environ directly, before it ever imports the module that loads a
# .env file (see inference/run_react.py) -- so a .env on disk alone is not enough for it.
# We load it here ourselves; scripts/run_baseline.sh does the same for actual runs.
if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi
# See scripts/run_baseline.sh: a trailing slash here produces a silent double-slash 404.
LOCA_OPENAI_BASE_URL="${LOCA_OPENAI_BASE_URL%/}"
export LOCA_OPENAI_BASE_URL

if [[ ! -d "$LOCA_DIR" ]]; then
  echo "external/loca-bench is missing -- run: git submodule update --init external/loca-bench" >&2
  exit 1
fi

if [[ ! -d "$LOCA_DIR/.venv" ]]; then
  echo "[setup] Creating LOCA-bench venv (Python 3.10)..."
  (cd "$LOCA_DIR" && uv venv --python 3.10)
fi

# shellcheck disable=SC1091
source "$LOCA_DIR/.venv/bin/activate"

echo "[setup] Installing LOCA-bench Python package (editable)..."
uv pip install --no-cache-dir \
  fire python-dotenv tiktoken uv reportlab cryptography ruff black pandas numpy \
  pydantic-core openpyxl pillow
(cd "$LOCA_DIR" && uv pip install -e .)

# pyproject.toml doesn't declare this, but `inference` imports it directly (discovered
# when `loca run` failed with "No module named 'pydantic_settings'").
uv pip install --no-cache-dir pydantic-settings

# fastmcp only requires mcp>=1.24.0 (no upper bound), so a plain editable install can pull
# in mcp 2.x -- which renamed McpError to MCPError and breaks the install (discovered when
# `loca run` failed with "cannot import name 'McpError' from 'mcp.shared.exceptions'").
# Pin to the last 1.x release instead.
uv pip install --no-cache-dir "mcp==1.30.0"

# Apply our Gemini-direct-endpoint compat patch (see patches/README.md) if not already applied.
PATCH="$ROOT/patches/0001-gemini-direct-endpoint-compat.patch"
if [[ -f "$PATCH" ]]; then
  if (cd "$LOCA_DIR" && git apply --reverse --check "$PATCH" 2>/dev/null); then
    echo "[setup] Gemini compat patch already applied."
  elif (cd "$LOCA_DIR" && git apply --check "$PATCH" 2>/dev/null); then
    echo "[setup] Applying Gemini compat patch..."
    (cd "$LOCA_DIR" && git apply "$PATCH")
  else
    echo "[setup] WARNING: Gemini compat patch doesn't apply cleanly -- check patches/README.md and external/loca-bench's current commit." >&2
  fi
fi

if ! command -v node >/dev/null 2>&1; then
  echo "[setup] ERROR: no 'node' on PATH. Install Node (>=18) yourself, then re-run this script." >&2
  exit 1
fi
echo "[setup] Using node: $(node --version) ($(command -v node))"

echo "[setup] Installing LOCA-bench's MCP npm packages globally..."
npm install -g @modelcontextprotocol/server-filesystem @modelcontextprotocol/server-memory

echo "[setup] Pre-caching uvx-run MCP tools (best-effort)..."
uv tool install cli-mcp-server || true
uv tool install pdf-tools-mcp || true

echo
echo "[setup] loca CLI:"
loca --version || true

MISSING=()
[[ -z "${LOCA_OPENAI_API_KEY:-}" ]] && MISSING+=("LOCA_OPENAI_API_KEY")
[[ -z "${LOCA_OPENAI_BASE_URL:-}" ]] && MISSING+=("LOCA_OPENAI_BASE_URL")
if (( ${#MISSING[@]} )); then
  echo
  echo "[setup] Missing env vars: ${MISSING[*]}"
  echo "  export LOCA_OPENAI_API_KEY=..."
  echo "  export LOCA_OPENAI_BASE_URL=..."
  echo "(put these in your own shell profile, never in a file committed to this repo)"
  echo "To run the baselines against Anthropic models instead, see external/loca-bench/README.md's"
  echo "'Evaluate with Claude Code and Anthropic Official API Endpoints' section (LOCA_ANTHROPIC_API_KEY)."
else
  echo "[setup] API env vars are set."
fi

echo
echo "[setup] Done."
