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

## 4. Repo structure (proposed)

```
CS224VAgenticAI-Project/
├── README.md                     # this file
├── external/
│   └── loca-bench/               # git submodule: hkust-nlp/LOCA-bench
├── configs/
│   ├── derisk.json               # 15 task types x 1 seed, 8k/32k/64k/128k
│   └── scale.json                # 15 task types x 3 seeds, 32k/256k
├── scripts/
│   ├── setup_env.sh              # uv venv, install.sh, API key checks
│   ├── run_baseline.sh           # one (strategy, config, model) combo
│   └── run_all_baselines.sh      # loops the 4 strategies x configs
├── pricing/
│   └── model_pricing.json        # $/1K input & output tokens per model, for cost calc
├── analysis/
│   ├── compute_cost.py           # token_stats.json + pricing -> $ per task/run
│   └── aggregate_results.py      # results.json across runs -> one comparison table/CSV
├── results/                      # raw `loca` outputs (gitignored, kept out of git history)
└── docs/
    └── experiment_log.md         # running notes, mirrors the weekly-update doc
```

`external/loca-bench` as a submodule (rather than a copy) keeps us on an explicit, pinned commit of their benchmark and makes it obvious if upstream changes break our wrappers.

## 5. Implementation plan

**Step 1 — Environment & access**
- Add LOCA-bench as a submodule, run `install.sh` inside a Python 3.10 `uv` venv per their instructions.
- Confirm API keys (`LOCA_OPENAI_API_KEY` / `LOCA_ANTHROPIC_API_KEY`) are set — this was the Nov 2 blocker from Vidya; resolve before anything else.
- Pick and fix the base LLM for all four strategies (the plan requires holding the model constant across strategies — confirm with mentor if it should be the same model the prototype paper used, for apples-to-apples comparison).

**Step 2 — Sanity check (derisking pass)**
- Run all 15 task types × 1 seed at 8K and 128K (the two anchor sizes in the plan) for each of the 4 strategies.
- Compare resulting `react`/no-context-management numbers against the LOCA-bench paper's own reported ReAct baseline to confirm our harness/config is wired correctly before trusting larger runs.
- This is the cheapest, fastest signal that configs, model choice, and scripts are correct — do not skip it even under time pressure.

**Step 3 — Wrapper scripts**
- `run_baseline.sh <strategy> <config> <model>`: thin wrapper around `loca run` (or `run-claude-agent`/`run-claude-api` depending on model) that sets output directory naming, retries on transient API errors, and tees logs.
- `run_all_baselines.sh`: loops the 4 strategies over `configs/derisk.json` then `configs/scale.json`, so a full Experiment 1 pass is one command.

**Step 4 — Scale up**
- Once derisking numbers look sane, move to 3 seeds × {32K, 256K} per the plan (budget permitting — fall back to 128K if 256K configs/cost aren't feasible; note this explicitly in the results rather than silently dropping it).

**Step 5 — Metrics & cost**
- `aggregate_results.py`: walk `results/**/results.json`, produce one table keyed by (strategy, task type, context size) with accuracy, mean tokens/task.
- `compute_cost.py`: join `token_stats.json` input/output token counts against `pricing/model_pricing.json` to get $/task and $/strategy; this is the piece LOCA-bench doesn't give us for free.
- Save full trajectories (`trajectory.json`) for every run — the project plan's next milestone (trace audit / failure root-causing) depends on having these, so don't discard raw outputs even once aggregated.

**Step 6 — Writeup**
- Feed the aggregated table into the weekly-update doc and the final report: success rate / tokens / $ cost per strategy per context length, called out against the two questions Experiment 1 is meant to answer (does the prototype beat these baselines, and how does the gap change with context size — the latter half needs the prototype's own numbers, see below).

## 6. Open questions / risks

- **Access to the mentor's prototype harness itself is not yet defined here.** Experiment 1's actual question ("does the lossless prototype outperform these baselines") needs its numbers too, not just the 4 baselines'. Confirm with Vidya/Yucheng whether it's a strategy we can select via `loca` directly, a separate codebase, or an API endpoint, and what access/keys it needs.
- **256K context**: LOCA-bench's documented preset table tops out at 128K even though its README text and our experiment doc both mention 256K — confirm a 256K config exists/works before planning around it; budget for it explicitly (token costs likely dominate run cost at this size).
- **Cost ≠ built into LOCA-bench** — `compute_cost.py`'s pricing table needs to stay current with whatever provider pricing is active when runs happen; stale pricing silently skews the $ comparison.
- **Timeline**: per the weekly plan, Nov 30 is "run final tests, write analysis" and Dec 2 is presentation day — Steps 1–4 above should be done well before Nov 30 to leave time for Step 5/6 and for the root-cause-analysis work that depends on these traces.

## 7. Quickstart (once Step 1 is done)

```bash
git submodule update --init external/loca-bench
bash scripts/setup_env.sh
bash scripts/run_baseline.sh react configs/derisk.json <model>
bash scripts/run_all_baselines.sh configs/derisk.json
python analysis/aggregate_results.py results/ --out analysis/derisk_summary.csv
```
