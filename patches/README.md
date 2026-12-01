# Patches to the vendored LOCA-bench submodule

`external/loca-bench` is a git submodule pinned to an upstream commit; these are small,
local compatibility fixes discovered while getting Gemini (via its OpenAI-compatible
endpoint) working as our fixed baseline model. `scripts/setup_env.sh` applies the code
patch automatically and idempotently; the rest are plain pip installs it also runs.

- **`0001-gemini-direct-endpoint-compat.patch`**: upstream's `make_aihubmix_api_request`
  adds `json_data["provider"] = {"only": ["google-vertex"]}` whenever the model name
  contains "gemini". That's an aihubmix/OpenRouter routing hint; Google's own Gemini API
  rejects it with a hard 400 ("Unknown name \"provider\": Cannot find field."), which
  silently exhausts every retry with 0 tokens recorded (looks like a hang/failure, not an
  error, unless you flip `verbose = True` in that function to see the real response body).
  The patch only sends that field when actually talking to an aihubmix/openrouter base URL.
- **`mcp==1.30.0` pin**: `fastmcp`'s dependency on `mcp` has no upper bound, so a plain
  install can resolve `mcp` 2.x, which renamed `McpError` to `MCPError` and breaks `loca
  run` at import time. Not a patch file, just a `uv pip install "mcp==1.30.0"` after the
  editable install.
- **`pydantic-settings`**: imported by `inference` but not declared in `pyproject.toml`;
  plain `uv pip install pydantic-settings`.

Also **not a code patch, but easy to trip on**: `LOCA_OPENAI_BASE_URL` must not have a
trailing slash. `inference/run_react.py` builds the request URL as
`f"{base_url}/chat/completions"` with no normalization, so a trailing slash produces a
silent double-slash 404. `scripts/run_baseline.sh` and `scripts/setup_env.sh` strip it
automatically (`"${LOCA_OPENAI_BASE_URL%/}"`), but if you ever call `loca` directly
instead of through those scripts, strip it yourself.

- **`0002-pin-mcp-1x-for-mcp-convert-servers.patch`**: `mcp_convert/` (the google_cloud,
  woocommerce, google_sheet, snowflake and calendar servers) requires `mcp>=1.9.0` with no upper
  bound, and its `uv.lock` is gitignored, so a fresh lock resolves `mcp` 2.x. Its code is
  written against `mcp` 1.x, so all five servers crash on start (`'Server' object has no
  attribute 'list_tools'`). The patch pins `mcp<2`; `setup_env.sh` re-locks after applying it.
- **uvx tools `cli-mcp-server` (terminal) and `pdf-tools-mcp`**: same 2.x problem in their own
  uv tool environments. `setup_env.sh` installs both with `--with "mcp<2"`.

**These failures were silent.** LOCA-bench's MCP client only logs a warning when a server fails
to start and runs the agent without its tools. Every baseline run before 2026-12-01 was missing
the domain tool for 11 of the 15 task types, so those results are invalid (kept under
`results/_invalid_broken_mcp_tools/` for reference). `scripts/check_mcp_servers.py` now starts
every server each task needs and fails loudly; `run_remaining_experiment.sh`, `run_prototype.py`
and `setup_env.sh` all run it first.

If any of these get fixed upstream, drop the corresponding workaround.
