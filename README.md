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
- **Free-tier daily quota, not dollar budget, turned out to be the real constraint.** Google's Gemini API free tier caps each model at a fixed number of requests/day, *independent of available credit or the $50 budget* (confirmed: having Gemini credit doesn't by itself move a project off "Free Tier" for this quota dimension — that needs billing explicitly enabled). We hit this wall repeatedly on 2026-11-29: `gemini-2.5-flash-lite` → deprecated outright; `gemini-3.1-flash-lite` → 500 req/day, exhausted by a single 15-task `react` run; `gemini-3.5-flash-lite` → same 500/day cap, same result; `gemma-4-31b-it` → not quota-limited but too unreliable (`503 currently experiencing high demand`); `gemini-3-flash-preview` → only 20 req/day. Landed on `gemini-3.5-flash-lite` as the model to stick with (to avoid further model-fragmentation across strategies), **and shrank scope from 15 to 5 task types** (`configs/diverse5_8k.json` / `diverse5_128k.json` — `ApplyPhDEmailS2LEnv`, `ABTestingS2LEnv`, `MachineOperatingS2LEnv`, `PayableInvoiceCheckerS2LEnv`, `WoocommerceStockAlertS2LEnv`, picked for domain diversity, see `scripts/select_task_types.py`) so a full 4-strategy comparison has a chance of fitting inside one day's 500-request window. In practice even that's tight: `react` + `react-reset` alone used nearly the whole window (see Step 2 below), so **expect roughly 2 strategies' worth of real progress per day** on the free tier. `scripts/run_remaining_experiment.sh` automates the whole remaining run sequence unattended: it pre-checks quota before starting, detects the "≥70% of tasks failed instantly with 0 tokens" signature this wall produces and stops cleanly instead of wasting further requests, and skips any (strategy, config) pair that already has valid data so it's safely re-runnable across multiple quota-reset windows.

**Step 2 — Sanity check (derisking pass)** ⏳ in progress, real data coming in
- `configs/derisk_8k.json` / `configs/derisk_128k.json` (15 task types × 1 seed) are generated but turned out too expensive per free-tier quota window (see Step 1); `configs/diverse5_8k.json` / `configs/diverse5_128k.json` (5 of the 15 task types) are what we're actually running Experiment 1 on.
- Real results so far (`gemini-3.5-flash-lite`, `diverse5_8k`, via `scripts/run_remaining_experiment.sh`, see `analysis/derisk_summary.csv`):

  | strategy | accuracy | avg steps | total cost |
  |---|---|---|---|
  | react | 20.0% | 41.6 | $1.23 |
  | react-reset | 0.0% | 60.8 | $1.27 |
  | ptc | — | — | pending (next quota window) |
  | memory_tool | — | — | pending |

  `react-reset` taking *more* steps than plain `react` while scoring worse on this tiny 5-task slice is noteworthy but not yet a real finding — too small a sample (5 tasks, 1 seed) to read into; revisit once `diverse5_128k` and/or the scaled configs add more data points.
- `ptc` and `memory_tool` on `diverse5_8k`, then all 4 strategies on `diverse5_128k`, are queued — re-run `scripts/run_remaining_experiment.sh gemini-3.5-flash-lite` each time the daily quota resets; it skips whatever's already done.
- Compare the `react` (no flags) numbers against LOCA-bench's own reported ReAct baseline to confirm the harness/config is wired correctly before trusting larger runs.

**Step 3 — Wrapper scripts** ✅ done
- `scripts/run_baseline.sh <strategy> <config> <model>`: resolves our 4 baseline names to the right `loca run -s ...` flags, writes output under `results/<strategy>_<config>_<model>_<timestamp>/`.
- `scripts/run_all_baselines.sh <config> <model>`: loops `react`, `react-reset`, `ptc`, `memory_tool` over one config.

**Step 4 — Scale up**
- `configs/scale_32k.json` / `configs/scale_256k.json` are generated (15 task types × 3 seeds). Run once derisking numbers look sane: `scripts/run_all_baselines.sh configs/scale_32k.json <model>`, then 256K (budget permitting — LOCA-bench's preset table only formally documents up to 128K even though 256K configs exist and a README line references 256K; watch for errors/timeouts specific to that size).

**Step 5 — Metrics & cost** ✅ scripts done, untested on real data
- `analysis/aggregate_results.py`: walks `results/*/results.json`, writes one CSV keyed by (strategy, config, model) with `avg_accuracy`, `avg_steps`, `total_api_tokens`, and `total_cost_usd`.
- `analysis/compute_cost.py`: sums `prompt_tokens`/`completion_tokens` from every `tasks/**/token_stats.json` and prices them via `pricing/model_pricing.json` — this is the piece `loca run`'s default OpenAI-compatible path never computes itself (confirmed by reading `inference/run_react.py`: no `cost` field is ever written for `react`/`ptc`/`memory_tool`, unlike the separate `run-claude-agent`/`run-claude-api` paths). **The pricing table has placeholder list prices — replace them with whatever your `LOCA_OPENAI_BASE_URL` endpoint actually bills before trusting the $ column.**
- Both scripts pass a synthetic self-test (fake `results.json`/`token_stats.json`) but haven't run against real LOCA-bench output yet — rerun once Step 2 produces real data, and fix whatever the real directory/JSON shapes break.
- Trajectories (`trajectory.json`) are kept under `results/` for every run — needed for the project's next milestone (trace audit / root-causing), so don't prune `results/` once runs exist.

**Step 6 — Writeup**
- Feed the aggregated CSV into the weekly-update doc and final report: success rate / tokens / $ cost per strategy per context length, against Experiment 1's two questions (does the prototype beat these baselines, and how does the gap change with context size — the latter needs the prototype's own numbers, see below).

## 6. Open questions / risks

- **Using Gemini, not whatever model the mentor's prototype itself was evaluated on.** This was a budget call (only Gemini credit available), not a methodology choice — it means our 4-baseline comparison is internally consistent (same model throughout) but may not be directly comparable to the prototype's own reported numbers (81% vs 58%, from a different, unspecified model) without rerunning the prototype on Gemini too, or treating the prototype-vs-baseline comparison as a separate, model-matched run later.
- **Access to the mentor's prototype harness itself is not yet defined here.** Experiment 1's actual question ("does the lossless prototype outperform these baselines") needs its numbers too, not just the 4 baselines'. Confirm with Vidya/Yucheng whether it's a strategy we can select via `loca` directly, a separate codebase, or an API endpoint, and what access/keys it needs.
- **256K context**: LOCA-bench's documented preset table tops out at 128K even though its README text and our experiment doc both mention 256K — confirm a 256K config exists/works before planning around it; budget for it explicitly (token costs likely dominate run cost at this size).
- **Cost ≠ built into LOCA-bench** — `compute_cost.py`'s pricing table needs to stay current with whatever provider pricing is active when runs happen; stale pricing silently skews the $ comparison.
- **Timeline**: per the weekly plan, Nov 30 is "run final tests, write analysis" and Dec 2 is presentation day — Steps 1–4 above should be done well before Nov 30 to leave time for Step 5/6 and for the root-cause-analysis work that depends on these traces.
- **Free-tier quota cadence likely conflicts with the Nov 30 deadline.** At ~2 strategies' worth of progress per day (see Step 1), `diverse5_8k` alone needs ~2 days, `diverse5_128k` a further 1-2, before any scaling pass. If Nov 30 is firm, enabling paid billing on the Gemini project is the one lever that removes the 500/day cap and would very likely let the whole remaining run finish in a single sitting instead of over most of a week.

## 7. Quickstart

```bash
git submodule update --init external/loca-bench   # only needed once, e.g. after a fresh clone

# project-root .env (gitignored), picked up by scripts/setup_env.sh and scripts/run_baseline.sh
# (NOT by `loca run` itself -- see Step 1 above for why):
#   export LOCA_OPENAI_API_KEY=...
#   export LOCA_OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/

bash scripts/setup_env.sh    # venv + deps; confirms the keys above are visible

MODEL=gemini-3.5-flash-lite
# Runs whatever's left of react/react-reset/ptc/memory_tool x diverse5_8k/128k,
# stopping cleanly if the free-tier daily quota (500 req/day) runs out, and
# skipping anything already completed -- safe to just re-run this every day
# until it finishes.
bash scripts/run_remaining_experiment.sh "$MODEL"
cd analysis && python3 aggregate_results.py ../results/ --out derisk_summary.csv && cd ..

# once derisking numbers look sane (and quota/budget allow):
bash scripts/run_all_baselines.sh configs/scale_32k.json "$MODEL"
bash scripts/run_all_baselines.sh configs/scale_256k.json "$MODEL"
```

`MODEL` must have an entry in `pricing/model_pricing.json` or `aggregate_results.py` will leave `total_cost_usd` blank for that run (accuracy/token columns are unaffected). `--max-context-size`/`--max-tokens` default to a budget-capped 32000/4096 (see `scripts/run_baseline.sh`); override with the `MAX_CONTEXT_SIZE`/`MAX_TOKENS` env vars if needed.
