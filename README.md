# Context Management for Ultra-Long-Horizon Agents

CS224V class project. Team: Tara Dixit, Annika Kaul Singh. Mentor: Vidhyakshaya Kannan (project proposed by Yucheng Jiang).

This repo covers the implementation for **Phase 1**: building the four baseline context-management strategies and running **Experiment 1 ("Compare context strategies")** from the [experimentation plan](https://docs.google.com/document/d/1tPEPH3WmadyOQ6Z7Cjh2RHDbwanbWu5SrF0uz1EX6j4/edit) against the [project proposal / weekly progress doc](https://docs.google.com/document/d/1Fj1EMMdA1vUzEkOI9OhuTojT7N3ZPLQ0yxPb5plo7fQ/edit).

## 1. Background

The class-proposed project asks: can agents handle much longer-horizon, higher-data tasks if context management is automatic rather than ad hoc truncation/summarization? The mentor's group has a prototype — a lossless, reference-based harness that keeps every tool result in full, shows the model a bounded "working context" that names everything stored, and lets the agent read any stored item back by reference. On their internal benchmark it reportedly beats production ReAct-style agents (81% vs 58%) at roughly half the tokens, but accuracy still decays at the largest context sizes, and ultra-long horizons are largely untested.

Our job this quarter: stress-test that prototype, find where it breaks, compare it against the strongest standard baselines as horizon/data grow (accuracy, tokens, $ cost), root-cause the failures, and implement a task-agnostic fix.

**This phase only covers the baseline side of that comparison** — getting the four standard strategies running cleanly on the benchmark and producing the Experiment 1 numbers. Running/accessing the mentor's prototype harness itself is a separate, blocked item (see [Open Questions](#6-open-questions--risks)).

## 2. Benchmark: LOCA-bench

Experiment 1 runs on **LOCA-bench** ([arXiv:2602.07962](https://arxiv.org/abs/2602.07962), Zeng, Huang & He — ICML 2026; code: [github.com/hkust-nlp/LOCA-bench](https://github.com/hkust-nlp/LOCA-bench)), built on the GEM environment framework.

Key facts we're building against:
- **15 task types**, each instantiated over **5 states/seeds** (e.g. `ABTestingS2LEnv`, `CanvasArrangeExamS2LEnv`), with hand-written generators controlling distractors, exceptions, and how information is split across sources.
- **Context length is a controlled variable, not noise**: preset `task-configs/*.json` fix description/environment length at 8K, 16K, 32K, 64K, 96K, 128K tokens (the project's own doc also targets 256K), measured by running scripted tool calls and tokenizing with the GPT-4 tokenizer — task semantics stay fixed as length grows.
- **Built-in strategies via the `loca` CLI**: `react` (default reactive agent), `ptc` (programmatic tool calling / code execution), `memory_tool` (persistent store + retrieval), plus orthogonal context-management flags: `--context-reset` / `--reset-size` / `--reset-ratio` (tool-result clearing), `--thinking-reset` (thinking-block clearing), `--context-awareness`.
- **Model support**: OpenAI-compatible Chat Completions (`LOCA_OPENAI_API_KEY`/`LOCA_OPENAI_BASE_URL`), Claude Agent SDK / Claude Code (`loca run-claude-agent`), and raw Anthropic Messages API (`loca run-claude-api`).
- **Outputs per run** (`outputs/inf_{strategy}_{config}_{model}_{params}_{timestamp}/`): `results.json` (average accuracy/steps/tokens + per-task breakdown), per-state `eval.json` (status/accuracy/steps/feedback), `trajectory.json` (messages, tool calls, reset/trim events), `token_stats.json` (per-call token usage). There is **no built-in dollar-cost field** — we compute that ourselves from `token_stats.json` + a pricing table.

## 3. The four baselines → LOCA-bench mapping

| # | Baseline (our plan's name) | LOCA-bench invocation |
|---|---|---|
| 1 | ReAct with truncation | `loca run -s react` with no context-management flags — context grows until the provider/window forces a hard cutoff; this is the "do nothing clever" floor. |
| 2 | Tool-result clearing | `loca run -s react --context-reset --reset-size <N> --reset-ratio <r>` — periodically evicts old tool outputs from the live context. |
| 3 | Programmatic tool calling | `loca run -s ptc` — agent writes/executes code against tool APIs instead of inlining every result as a message. |
| 4 | Memory tool | `loca run -s memory_tool` — agent explicitly saves/retrieves facts via a memory tool instead of relying on raw context. |

`loca list-strategies` is the source of truth for exact flag names/defaults for the installed version — treat the table above as the mapping to validate against that output, not as final syntax.

## 4. Repo structure (implemented)

```
CS224VAgenticAI-Project/
├── README.md                     # this file
├── external/
│   └── loca-bench/               # git submodule: hkust-nlp/LOCA-bench, with its own .venv
├── configs/
│   ├── derisk_8k.json            # 15 task types x 1 seed, 8K   (too expensive per quota window, see README Step 1)
│   ├── derisk_128k.json          # 15 task types x 1 seed, 128K (same)
│   ├── scale_32k.json            # 15 task types x 3 seeds, 32K  (scaled pass, not yet reached)
│   ├── scale_256k.json           # 15 task types x 3 seeds, 256K (scaled pass, not yet reached)
│   ├── diverse5_8k.json          # 5 of the 15 task types x 1 seed, 8K   -- what Experiment 1 actually runs on
│   └── diverse5_128k.json        # 5 of the 15 task types x 1 seed, 128K
├── scripts/
│   ├── setup_env.sh              # venv + deps + MCP npm packages + API-key check
│   ├── make_subset_config.py     # generates configs/*.json from LOCA-bench's full 75-entry sets
│   ├── select_task_types.py      # generates configs/diverse5_*.json by keeping only named task types
│   ├── run_baseline.sh           # one (strategy, config, model) combo -> results/<run>/
│   ├── run_all_baselines.sh      # loops the 4 strategies over one config
│   └── run_remaining_experiment.sh  # runs whatever's left across diverse5_8k/128k unattended; quota-aware, resumable
├── pricing/
│   └── model_pricing.json        # $/1M input & output tokens per model, for cost calc
├── analysis/
│   ├── compute_cost.py           # token_stats.json + pricing -> $ per task/run
│   └── aggregate_results.py      # results.json across runs -> one comparison CSV
├── results/                      # raw `loca run` outputs (gitignored, kept out of git history)
└── docs/
    └── experiment_log.md         # running notes, mirrors the weekly-update doc
```

`external/loca-bench` is a submodule (rather than a copy), pinning an explicit commit of their benchmark so upstream changes don't silently break our wrappers.

**Strategy naming note:** our 4 baselines map to `scripts/run_baseline.sh`'s first argument as `react` (ReAct with truncation), `react-reset` (tool-result clearing — this is `loca run -s react --context-reset`, not a separate LOCA-bench strategy), `ptc` (programmatic tool calling), and `memory_tool` (memory tool).

## 5. Implementation plan

**Step 1 — Environment & access** ✅ done
- LOCA-bench is vendored at `external/loca-bench` (submodule, Python 3.10 `uv` venv inside it).
- `scripts/setup_env.sh` installs the Python package editable and the 2 MCP npm packages it needs. It deliberately **skips** `install.sh`'s nvm-managed Node install — on this machine nvm's installer conflicted with an existing `~/.npmrc` `prefix` setting, so we install the MCP packages with the system Node instead (confirmed working: Node v23, npm v10).
- **Resolved**: running on **Gemini** (budget constraint — only Gemini credit available), via its OpenAI-compatible endpoint (`LOCA_OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/`). Key is in a project-root `.env` (gitignored, never commit it). Note `loca run` reads `os.environ` directly and never actually loads `.env` itself (confirmed by reading `inference/run_react.py`'s import order and testing it) — `scripts/run_baseline.sh` and `scripts/setup_env.sh` now source `.env` themselves before invoking `loca`, so always go through those scripts rather than calling `loca` directly.
- **Fixed model**: `gemini-3.5-flash-lite` ($0.30/$2.50 per 1M input/output tokens). This is the 3rd model we've landed on — see "Free-tier daily quota" below for why. Priced in `pricing/model_pricing.json`, which also documents every model we tried and ruled out along the way.
- **Context size, capped for budget**: `scripts/run_baseline.sh` now defaults `--max-context-size 32000` and `--max-tokens 4096` (override via env vars `MAX_CONTEXT_SIZE`/`MAX_TOKENS`), instead of `loca run`'s own defaults (128000 / 32768). Reasoning: Gemini's real context window is far larger than any of our task sizes, so leaving `--max-context-size` at a Gemini-scale number would mean the `react` ("ReAct with truncation") baseline's built-in truncation (confirmed in `inference/run_react.py`: it trims oldest assistant/tool messages once `max_context_size` is exceeded, for *every* strategy, not just `react`) almost never fires even at the 256K config — defeating the point of that baseline and inflating cost. Capping it at 32K keeps every call cheap and makes all 4 strategies actually face real context pressure at the 128K/256K configs.
- **Free-tier daily quota was a real constraint for a while, now resolved.** Google's Gemini API free tier caps each model at a fixed number of requests/day, independent of the $50 budget. We hit this wall repeatedly on 2026-11-29 across several models (`gemini-2.5-flash-lite` deprecated outright; `gemini-3.1-flash-lite`/`gemini-3.5-flash-lite` capped at 500 req/day; `gemma-4-31b-it` unreliable `503`s; `gemini-3-flash-preview` only 20 req/day), which forced a temporary scope cut to 5 task types (`configs/diverse5_8k.json` / `diverse5_128k.json`, see `scripts/select_task_types.py`) — kept around as an early footnote in `analysis/derisk_summary.csv` but **not** part of the final comparison below. **Billing is now enabled** (as of 2026-11-30/12-01), which removed the free-tier cap entirely, so the full 15-task-type derisking pass below runs on `derisk_8k.json`/`derisk_128k.json` directly. One further wrinkle: Google's "Prepay" billing plan has a fixed credit ceiling even with a card on file (it doesn't auto-recharge unless auto-reload is explicitly turned on) — we hit that too mid-run (`HTTP 402`), contaminating `react-reset`/`ptc`'s first 128K attempt with credit-starvation failures; auto-reload is now on, and the contaminated runs were re-run clean. `scripts/run_remaining_experiment.sh` automates the run sequence unattended, auto-detecting the "run failed instantly" signature (from either cause) and stopping cleanly rather than wasting further spend on broken runs; it's kept as a general safety net even now that both the free-tier and prepay issues are resolved.

**Step 2 — Sanity check (derisking pass)** ✅ done, real data for all 4 strategies × 2 context sizes
- Full 15-task-type, 1-seed-each configs (`derisk_8k.json` / `derisk_128k.json`), `gemini-3.5-flash-lite`, via `scripts/run_remaining_experiment.sh` (see `analysis/derisk_summary.csv` for the raw rows):

  | strategy | 8K accuracy | 8K cost | 128K accuracy | 128K cost |
  |---|---|---|---|---|
  | react | 40.0% | $3.42 | 6.7% | $1.49 |
  | react-reset | 6.7% | $1.07 | 0.0% | $2.20 |
  | ptc | 33.3% | $3.07 | 20.0% | $3.90 |
  | memory_tool | 33.3% | $6.04 | 13.3% | $2.05 |

  First real cross-strategy signal: **every strategy's accuracy drops sharply from 8K to 128K** (react 40%→6.7%, ptc 33%→20%, memory_tool 33%→13%; react-reset is already near-zero at both sizes). `ptc` holds up relatively best at 128K. This is still n=15/1 seed, so treat it as a derisking-level signal, not a final finding — the scaled pass (3 seeds) would be needed to say more with confidence.
- Total project spend so far: **$38.77 of $50** — the scaled pass (`scale_32k`/`scale_256k`, 3 seeds × 15 types each) does not fit in the remaining ~$11 without raising the cap; treat it as a separate budget decision, not assumed-in scope.
- `react`'s derisk_8k numbers broadly track LOCA-bench's own reported ReAct baseline pattern (meaningfully-above-zero but far from saturated accuracy), consistent with the harness being wired correctly.

**Step 3 — Wrapper scripts** ✅ done
- `scripts/run_baseline.sh <strategy> <config> <model>`: resolves our 4 baseline names to the right `loca run -s ...` flags, writes output under `results/<strategy>_<config>_<model>_<timestamp>/`.
- `scripts/run_all_baselines.sh <config> <model>`: loops `react`, `react-reset`, `ptc`, `memory_tool` over one config.

**Step 4 — Scale up** ⏳ not started, budget decision pending
- `configs/scale_32k.json` / `configs/scale_256k.json` are generated (15 task types × 3 seeds), but at $38.77 of $50 already spent on derisking, the remaining ~$11 doesn't comfortably cover either scaled config (each likely costs roughly 3x a derisking config, based on measured per-task costs). Needs an explicit decision to raise the cap before running `scripts/run_remaining_experiment.sh <model> configs/scale_32k.json configs/scale_256k.json`.

**Step 5 — Metrics & cost** ✅ done, validated against real data
- `analysis/aggregate_results.py`: walks `results/*/`, computes accuracy/steps straight from `tasks/**/eval.json` (not the run's own possibly-stale `results.json`), writes `analysis/derisk_summary.csv`. Found and fixed a real bug here (2026-12-01): the run-directory name parser assumed strategy names never contain underscores, which silently mis-parsed every `memory_tool_*` run.
- `analysis/compute_cost.py`: sums `prompt_tokens`/`completion_tokens` from every `tasks/**/token_stats.json` and prices them via `pricing/model_pricing.json` — this is the piece `loca run`'s default OpenAI-compatible path never computes itself. Spot-checked by hand against raw token_stats.json for multiple tasks/runs — matches exactly.
- Trajectories (`trajectory.json`) are kept under `results/` for every run — needed for the project's next milestone (trace audit / root-causing), so don't prune `results/` once runs exist.

**Step 6 — Writeup**
- Feed the aggregated CSV into the weekly-update doc and final report: success rate / tokens / $ cost per strategy per context length, against Experiment 1's two questions (does the prototype beat these baselines, and how does the gap change with context size — the latter needs the prototype's own numbers, see below).

## 6. Open questions / risks

- **Using Gemini, not whatever model the mentor's prototype itself was evaluated on.** This was a budget call (only Gemini credit available), not a methodology choice — it means our 4-baseline comparison is internally consistent (same model throughout) but may not be directly comparable to the prototype's own reported numbers (81% vs 58%, from a different, unspecified model) without rerunning the prototype on Gemini too, or treating the prototype-vs-baseline comparison as a separate, model-matched run later.
- **Prototype access is now in progress (separate track, not this repo's main branch).** Turned out to be a binary-release CLI (`ours`, wrapping OpenAI Codex / `gpt-6.1-terra`) from `Yucheng-Jiang/context-management-codex-integration-release`, billed through a personal ChatGPT/Codex plan rather than the Gemini key — a separate cost pool from the $50 cap tracked here. Being worked on in a separate git worktree/session; `external/loca-bench`'s existing `run_claude_agent.py` (MCP-server-based agent path) looks like the right integration template, pending the CLI actually being installed and its flags confirmed.
- **256K context**: LOCA-bench's documented preset table tops out at 128K even though its README text and our experiment doc both mention 256K — confirm a 256K config exists/works before planning around it; budget for it explicitly (token costs likely dominate run cost at this size).
- **Cost ≠ built into LOCA-bench** — `compute_cost.py`'s pricing table needs to stay current with whatever provider pricing is active when runs happen; stale pricing silently skews the $ comparison.
- **Timeline**: per the weekly plan, Nov 30 is "run final tests, write analysis" and Dec 2 is presentation day. The baseline derisking pass (Step 2) finished 2026-12-01; the scaling pass (Step 4) is not started and budget-gated.

## 7. Quickstart

```bash
git submodule update --init external/loca-bench   # only needed once, e.g. after a fresh clone

# project-root .env (gitignored), picked up by scripts/setup_env.sh and scripts/run_baseline.sh
# (NOT by `loca run` itself -- see Step 1 above for why):
#   export LOCA_OPENAI_API_KEY=...
#   export LOCA_OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/

bash scripts/setup_env.sh    # venv + deps; confirms the keys above are visible

MODEL=gemini-3.5-flash-lite
# Runs whatever's left of react/react-reset/ptc/memory_tool over the given
# configs, stopping cleanly if a run fails instantly across most tasks
# (covers both the old free-tier quota wall and prepay-credit depletion --
# both resolved now that billing + auto-reload are on, kept as a safety net),
# and skipping anything already completed -- safe to just re-run.
bash scripts/run_remaining_experiment.sh "$MODEL" configs/derisk_8k.json configs/derisk_128k.json
cd analysis && python3 aggregate_results.py ../results/ --out derisk_summary.csv && cd ..

# scaling pass -- budget decision pending, see README Step 4 (not started):
bash scripts/run_remaining_experiment.sh "$MODEL" configs/scale_32k.json configs/scale_256k.json
```

`MODEL` must have an entry in `pricing/model_pricing.json` or `aggregate_results.py` will leave `total_cost_usd` blank for that run (accuracy/token columns are unaffected). `--max-context-size`/`--max-tokens` default to a budget-capped 32000/4096 (see `scripts/run_baseline.sh`); override with the `MAX_CONTEXT_SIZE`/`MAX_TOKENS` env vars if needed.
