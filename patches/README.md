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

If any of these get fixed upstream, drop the corresponding workaround.
