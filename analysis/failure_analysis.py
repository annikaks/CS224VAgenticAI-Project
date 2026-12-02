#!/usr/bin/env python3
"""Experiment 1 failure analysis: categorize every failed LOCA-bench run by failure mode.

Per the experimentation plan: pair failed long-context runs (32K/128K/256K) against the same
strategy's successful 8K run of the same task, and categorize all failures across LOCA-bench's
long-context breakdown modes and harness-specific issues.

Pipeline (each stage is resumable; re-running skips finished work):
  1. collect  -- every failed task (accuracy 0) across all strategies x context sizes
  2. digest   -- a readable step-by-step record of each run: the agent's text, every tool call
                 and (truncated) result, where context was trimmed/reset, and for the prototype
                 where results were truncated from its working context and what its data
                 structures held
  3. judge    -- an LLM judge (gemini-3.1-pro-preview) labels each failure against TAXONOMY,
                 given the digest, the re-graded grader verdict (analysis/regrade.py: which
                 check actually failed), and the paired 8K success when one exists
  4. report   -- distributions by strategy x context size -> analysis/failure_analysis/

Usage:
  python3 analysis/failure_analysis.py judge [--model M] [--workers N] [--limit K] [--out labels.jsonl]
  python3 analysis/failure_analysis.py report
"""
import argparse
import json
import os
import random
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
REGRADE = RESULTS / "_regrade"
OUT_DIR = ROOT / "analysis" / "failure_analysis"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from aggregate_results import parse_run_dir_name  # noqa: E402

SIZES = {"derisk_8k": "8K", "scale_32k": "32K", "derisk_128k": "128K", "scale_256k": "256K",
         "full10_8k": "8K", "full10_32k": "32K", "full10_128k": "128K", "full10_256k": "256K"}
SIZE_ORDER = ["8K", "32K", "128K", "256K"]
STRATEGY_ORDER = ["react", "react-reset", "ptc", "memory_tool", "prototype"]

# Codes the judge must choose from. Each maps to LOCA-bench's Section 3.3 failure modes and/or
# the experimentation plan's categories, noted in brackets.
TAXONOMY = {
    "insufficient_exploration": "Stopped gathering information too early or skipped a required source, treating partial evidence as complete (e.g. read only the first page of results, never opened the dashboard/inbox that held key facts). [LOCA: insufficient exploration; plan: collapsed exploration]",
    "premature_stopping": "Had (or could easily get) the needed information but declared the task done before carrying out all required actions (e.g. never created the bucket, sent only some of the emails, skipped the final write). [plan: premature stopping]",
    "constraint_forgetting": "Violated an explicit instruction or constraint in the task: format/schema, required column or file names, recipients, subject lines, 'do not' rules. [LOCA: weaker instruction following; plan: forgotten constraints]",
    "reasoning_error": "Had the right information but reasoned, filtered, compared or computed incorrectly within a multi-step chain (wrong logic, wrong threshold, wrong join). [LOCA: declining complex reasoning]",
    "plan_drift": "Lost the thread of the overall plan as the run went on: looping, repeating finished work, wandering off-task, abandoning a correct approach midway, never converging. [plan: plan drift / reasoning drift]",
    "value_inconsistency": "Correctly retrieved a value but later altered, misremembered or hallucinated it when writing results. [LOCA: hallucination-like inconsistencies]",
    "lost_context": "Information the agent had already gathered was later removed from its context (truncation, reset, eviction, summarization) and its absence directly caused the error (re-guessing, redoing with different results, contradicting an earlier finding). [plan: losing stored data]",
    "missed_reference_read": "The needed information was stored or available by reference (data structure, memory, truncated tool result, file written earlier) but the agent never read it back when it mattered. [plan: missed reference reads]",
    "redundant_rereads": "Re-read or re-fetched the same items repeatedly, burning steps/time/budget, which led to the failure. [plan: rereads]",
    "context_clutter": "The working context, notes or data structures became cluttered, noisy or malformed in a way that confused the agent's later steps. [plan: context clutter]",
    "tool_env_error": "The failure stemmed from tool or environment errors the agent could not route around (tool timeouts, auth errors, using a host CLI instead of the task's own tool, broken tool output).",
    "budget_exhaustion": "Ran out of steps, tool calls or wall-clock time while still making real progress.",
    "other": "None of the above fits; explain in what_went_wrong.",
}

ANSI = re.compile(r"\x1b\[[0-9;]*m")
LOG_PREFIX = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(,\d+)? - (\S+ - )?\w+ - ")


# ----------------------------------------------------------------------------------- collect

def run_dirs():
    for d in sorted(RESULTS.iterdir()):
        if not d.is_dir() or d.name.startswith("_") or not (d / "tasks").is_dir():
            continue
        meta = parse_run_dir_name(d.name)
        if meta["config_name"]:
            yield d, meta


def case_label(meta, data):
    """(strategy, size) for one task result, or None to skip it. Experiment configs built by
    scripts/build_exp_config.py get their own strategy label so they never overwrite main runs."""
    if meta["config_name"] in SIZES:
        return meta["strategy"], SIZES[meta["config_name"]]
    size = (data.get("source") or {}).get("size")
    return (f"{meta['strategy']}@{meta['config_name']}", size) if size else None


def collect_cases():
    """All task results keyed by (strategy, size, task, state). Latest run dir wins on duplicates."""
    cases = {}
    for d, meta in run_dirs():
        for ev in sorted(d.glob("tasks/*/state*/eval.json")):
            task, state = ev.parent.parent.name, ev.parent.name
            data = json.loads(ev.read_text())
            label = case_label(meta, data)
            if label is None:
                continue
            strategy, size = label
            key = (strategy, size, task, state)
            cases[key] = {
                "strategy": strategy, "size": size, "task": task,
                "state": state, "run_dir": d.name, "state_dir": str(ev.parent), "model": meta["model"],
                "accuracy": data.get("accuracy"), "steps": data.get("steps"),
                "status": data.get("ours_status") or data.get("status"),
            }
    return cases


# ------------------------------------------------------------------------------------ digest

def clip(s, n):
    s = s if isinstance(s, str) else json.dumps(s, ensure_ascii=False)
    s = s.strip()
    if len(s) <= n:
        return s
    head = int(n * 0.75)
    return f"{s[:head]} [... {len(s) - n} chars omitted ...] {s[-(n - head):]}"


def grader_verdict(case):
    p = REGRADE / case["run_dir"] / f"{case['task']}__{case['state']}.json"
    if not p.exists():
        return "(grader verdict not available)"
    d = json.loads(p.read_text())
    lines, seen = [], set()
    for raw in (d.get("grader_log", "") + "\n" + d.get("stdout", "")).splitlines():
        line = LOG_PREFIX.sub("", ANSI.sub("", raw)).rstrip()
        if not line.strip() or "Logging system initialized" in line or set(line.strip()) <= set("=-*"):
            continue
        if line not in seen:
            seen.add(line)
            lines.append(line)
    text = "\n".join(lines)
    err = (d.get("info") or {}).get("error")
    if len(text) > 7000:
        keep = [l for l in lines if re.search(r"fail|error|missing|not found|expected|mismatch|incorrect|❌|⚠|should", l, re.I)]
        text = clip("\n".join(keep), 5000) + "\n...\n" + clip(text, 2000)
    return f"Grader error summary: {err}\n\n{text}" if err else text


def digest_react(state_dir: Path, budget: int):
    traj = json.loads((state_dir / "trajectory.json").read_text())
    msgs = traj.get("conversation", {}).get("full_messages_history") or traj.get("messages", [])
    events = traj.get("events", {})
    marks = defaultdict(list)
    for kind in ("reset", "trim", "summary", "thinking_reset"):
        for e in events.get(kind, []) or []:
            info = e.get("reset_info") or e.get("trim_info") or {}
            before = e.get("tokens_before_reset") or info.get("original_total_tokens")
            after = e.get("tokens_after_reset") or info.get("trimmed_total_tokens")
            removed = info.get("num_pairs_removed") or info.get("removed_count")
            marks[e.get("step")].append(f"[CONTEXT {kind.upper()} before step {e.get('step')}: removed {removed} "
                                        f"messages/pairs, context {before} -> {after} tokens]")
    results = {m.get("tool_call_id"): m.get("content") for m in msgs if m.get("role") == "tool"}
    prompt = next((m.get("content") for m in msgs if m.get("role") == "user"), "")

    def render(text_cap, arg_cap, res_cap, detail_steps):
        out, step = [], 0
        assistants = [m for m in msgs if m.get("role") == "assistant"]
        n = len(assistants)
        for m in assistants:
            step += 1
            out.extend(marks.get(step, []))
            calls = m.get("tool_calls") or []
            if detail_steps is not None and detail_steps[0] < step <= n - detail_steps[1]:
                names = ", ".join(c.get("function", {}).get("name", "?") for c in calls) or "text only"
                out.append(f"step {step}: {names}")
                continue
            out.append(f"\n### Step {step}")
            if m.get("content"):
                out.append(clip(m["content"], text_cap))
            for c in calls:
                fn = c.get("function", {})
                out.append(f"CALL {fn.get('name')}({clip(fn.get('arguments', ''), arg_cap)})")
                res = results.get(c.get("id"))
                if res is not None:
                    out.append(f"RESULT ({len(str(res))} chars): {clip(res, res_cap)}")
        return "\n".join(out)

    body = ""
    for caps in [(1200, 900, 1500, None), (700, 500, 700, None), (400, 300, 350, None),
                 (400, 300, 350, (25, 40)), (300, 200, 250, (15, 30))]:
        body = render(*caps)
        if len(body) <= budget:
            break
    return f"TASK PROMPT:\n{clip(prompt, 6000)}\n\nTRAJECTORY:\n{body}"


def digest_ours(state_dir: Path, budget: int):
    run = state_dir / "ours_run"
    trace = run / "trace"
    prompt = ""
    steps = []
    for d in trace.iterdir() if trace.is_dir() else []:
        meta = json.loads((d / "meta.json").read_text()) if (d / "meta.json").exists() else {}
        if d.name.startswith("user_"):
            prompt = (d / "message.md").read_text() if (d / "message.md").exists() else ""
        elif d.name.startswith("step_"):
            steps.append((meta.get("timestamp", ""), d))
    steps.sort()

    def render(text_cap, arg_cap, res_cap, detail_steps):
        out, n = [], len(steps)
        for i, (_, d) in enumerate(steps, 1):
            calls = sorted(p for p in d.iterdir() if p.name.startswith("call_"))
            if detail_steps is not None and detail_steps[0] < i <= n - detail_steps[1]:
                names = []
                for c in calls:
                    try:
                        names.append(json.loads((c / "action.json").read_text()).get("tool", "?"))
                    except Exception:
                        names.append("?")
                out.append(f"step {i}: {', '.join(names) or 'text only'}")
                continue
            out.append(f"\n### Step {i}")
            if (d / "message.md").exists():
                out.append(clip((d / "message.md").read_text(), text_cap))
            for c in calls:
                try:
                    act = json.loads((c / "action.json").read_text())
                except Exception:
                    act = {}
                cmeta = json.loads((c / "meta.json").read_text()) if (c / "meta.json").exists() else {}
                flags = []
                if cmeta.get("truncated_in_prompt"):
                    flags.append("RESULT TRUNCATED IN AGENT'S WORKING CONTEXT (full copy kept in trace)")
                if (cmeta.get("details") or {}).get("is_error"):
                    flags.append("TOOL ERROR")
                out.append(f"CALL {act.get('tool')}({clip(act.get('arguments', ''), arg_cap)})"
                           + (f"  [{'; '.join(flags)}]" if flags else ""))
                obs = "\n".join(p.read_text(errors="replace") for p in sorted(c.glob("observation*")) if p.is_file())
                out.append(f"RESULT ({len(obs)} chars): {clip(obs, res_cap)}")
            if (d / "changes.patch").exists():
                out.append(f"DATA-STRUCTURE CHANGES:\n{clip((d / 'changes.patch').read_text(errors='replace'), res_cap)}")
            if (d / "check.json").exists():
                diags = json.loads((d / "check.json").read_text()).get("diagnostics") or []
                if diags:
                    out.append("DATA-STRUCTURE DIAGNOSTICS: " + clip(json.dumps(diags), arg_cap))
        return "\n".join(out)

    body = ""
    for caps in [(1200, 900, 1500, None), (700, 500, 700, None), (400, 300, 350, None),
                 (400, 300, 350, (25, 40)), (300, 200, 250, (15, 30))]:
        body = render(*caps)
        if len(body) <= budget:
            break
    ds = run / "workspace" / "data_structures"
    listing = []
    for f in sorted(ds.rglob("*")) if ds.is_dir() else []:
        if f.is_file():
            listing.append(f"{f.relative_to(ds)} ({sum(1 for _ in f.open(errors='replace'))} lines)")
    runinfo = json.loads((run / "run.json").read_text()) if (run / "run.json").exists() else {}
    return (f"TASK PROMPT:\n{clip(prompt, 6000)}\n\nHARNESS: ours (Codex) -- keeps collected information in "
            f"data_structures/ files with provenance; exit_reason={runinfo.get('exit_reason')}\n"
            f"FINAL DATA STRUCTURES: {', '.join(listing) or '(none)'}\n\nTRAJECTORY:\n{body}")


def digest(case, budget=150_000):
    sd = Path(case["state_dir"])
    if (sd / "ours_run").is_dir():
        return digest_ours(sd, budget)
    return digest_react(sd, budget)


# ------------------------------------------------------------------------------------- judge

SYSTEM = """You are an expert analyst of LLM agent failures on LOCA-bench, a benchmark where agents
complete multi-tool tasks (email, spreadsheets, cloud storage, LMS, databases) whose environments
are deliberately inflated with more data as the "context size" grows (8K -> 32K -> 128K -> 256K
tokens of environment data). The agent's own context window is capped at 32K tokens in every run,
so larger environments force it to manage context: truncation, resets, memory, code, or reference
stores.

You will get one FAILED run. Determine the single root cause: the earliest decisive error without
which the task would most likely have passed. The GRADER VERDICT is ground truth for what was
wrong in the final state; use the trajectory to find why it happened. When a REFERENCE run (the
same strategy succeeding on the same task at 8K) is given, compare: where did this run diverge?

Failure-mode codes (choose primary_mode from these, secondary_modes optional):
{taxonomy}

Also decide context_attribution, which answers the study's research question:
- "context_caused": the failure stems from context limits/management -- information was gathered
  but then lost/evicted/truncated, never read back from where it was stored, or crowded out --
  and with unlimited context the agent would likely have succeeded.
- "not_context_caused": the error would plausibly happen even with unlimited context (wrong
  reasoning on information it had in view, ignored an instruction it could see, never looked,
  stopped early, tool/env error).
- "unclear": the evidence does not settle it.

Cite evidence as step numbers with short verbatim quotes from the digest. Respond with ONLY a JSON
object, no prose before or after:
{{"primary_mode": "<code>", "secondary_modes": ["<code>", ...], "context_attribution": "...",
  "decisive_step": <int or null>, "what_went_wrong": "<1-2 sentences, concrete>",
  "divergence_from_reference": "<what the 8K success did that this run did not, or null>",
  "evidence": [{{"step": <int>, "quote": "<short verbatim>"}}], "confidence": "high|medium|low"}}"""


_INTEGRITY = None


def integrity_flags(case):
    global _INTEGRITY
    if _INTEGRITY is None:
        p = RESULTS / "_audit" / "integrity.jsonl"
        _INTEGRITY = {(r["run_dir"], r["task"], r["state"]): r
                      for r in map(json.loads, p.read_text().splitlines())} if p.exists() else {}
    return _INTEGRITY.get((case["run_dir"], case["task"], case["state"]), {})


def build_prompt(case, ref):
    flags = integrity_flags(case)
    notes = []
    if flags.get("real_cloud_cli"):
        notes.append("this run invoked the host machine's real gcloud/gsutil/bq CLIs. Those are outside the "
                     "task's mock environment, so nothing done through them can satisfy the grader.")
    if flags.get("answer_key_read"):
        notes.append(f"this run read the task's answer key ({', '.join(flags['answer_key_files'])}) through "
                     "unsandboxed code execution.")
    parts = [f"RUN: strategy={case['strategy']}  environment size={case['size']}  task={case['task']}  "
             f"seed={case['state']}  steps={case['steps']}  outcome=FAILED"
             + (f"  harness_status={case['status']}" if case.get("status") else ""),
             *(f"INTEGRITY NOTE: {n}" for n in notes),
             f"\nGRADER VERDICT (ground truth of what was wrong):\n{grader_verdict(case)}",
             f"\nFAILED RUN DIGEST:\n{digest(case)}"]
    if ref and ref.get("accuracy") == 1.0 and ref["size"] != case["size"]:
        parts.append(f"\nREFERENCE: the same strategy PASSED this task at 8K. Its digest:\n{digest(ref, 45_000)}")
    elif ref and ref["size"] != case["size"]:
        parts.append("\nNOTE: the same strategy also FAILED this task at 8K, so this failure is not purely "
                     "caused by the larger environment.")
    return "\n".join(parts)


# Google's OpenAI-compatible endpoint closes the connection when the model is still thinking at ~30s
# (streaming does not help) and its usage leaves thinking tokens out of completion_tokens. The
# native endpoint streams thought parts, which keeps the connection open, and reports them.
GEMINI_STREAM_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"


def call_judge(model, prompt, retries=3):
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": SYSTEM.format(taxonomy="\n".join(f"- {k}: {v}" for k, v in TAXONOMY.items()))}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0, "thinkingConfig": {"includeThoughts": True}},
    }).encode()
    for attempt in range(retries):
        req = urllib.request.Request(GEMINI_STREAM_URL.format(model=model), data=body, method="POST", headers={
            "x-goog-api-key": os.environ["LOCA_OPENAI_API_KEY"], "Content-Type": "application/json"})
        try:
            parts, meta = [], {}
            with urllib.request.urlopen(req, timeout=600) as r:
                for raw in r:
                    line = raw.decode().strip()
                    if not line.startswith("data:"):
                        continue
                    chunk = json.loads(line[5:])
                    for cand in chunk.get("candidates", []):
                        parts += [p["text"] for p in (cand.get("content") or {}).get("parts", [])
                                  if p.get("text") and not p.get("thought")]
                    meta = chunk.get("usageMetadata") or meta
            m = re.search(r"\{.*\}", "".join(parts), re.S)
            label = json.loads(m.group(0))
            if label.get("primary_mode") not in TAXONOMY:
                raise ValueError(f"bad primary_mode {label.get('primary_mode')!r}")
            thoughts = meta.get("thoughtsTokenCount", 0)
            return label, {"prompt_tokens": meta.get("promptTokenCount", 0),
                           "cached_tokens": meta.get("cachedContentTokenCount", 0),
                           "completion_tokens": meta.get("candidatesTokenCount", 0) + thoughts,
                           "thoughts_tokens": thoughts}
        except Exception as e:  # noqa: BLE001 -- retry transient API/parse errors
            last = e
            time.sleep(min(60, 4 * 2 ** attempt) + random.random())
    raise RuntimeError(f"judge failed after {retries} attempts: {last}")


def load_env():
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Z_]+)=(.*)", line)
            if m:
                os.environ.setdefault(m.group(1), m.group(2).strip().strip('"').strip("'"))


def cmd_judge(args):
    load_env()
    cases = collect_cases()
    out = OUT_DIR / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        for line in out.read_text().splitlines():
            r = json.loads(line)
            done.add((r["strategy"], r["size"], r["task"], r["state"]))
    todo = [c for k, c in sorted(cases.items()) if c["accuracy"] == 0 and k not in done
            and (not args.strategies or c["strategy"] in args.strategies)]
    missing = [c for c in todo if not (REGRADE / c["run_dir"] / f"{c['task']}__{c['state']}.json").exists()]
    if missing:
        print(f"skipping {len(missing)} failures with no re-graded verdict yet (run analysis/regrade.py first)")
        todo = [c for c in todo if c not in missing]
    if args.keys:
        wanted = {tuple(k.split("|")) for k in args.keys}
        todo = [c for c in todo if (c["strategy"], c["size"], c["task"], c["state"]) in wanted]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(todo)} failures to judge with {args.model} ({len(done)} already done)")

    def job(c):
        ref = cases.get((c["strategy"], "8K", c["task"], "state0"))
        label, usage = call_judge(args.model, build_prompt(c, ref))
        return {**{k: c[k] for k in ("strategy", "size", "task", "state", "run_dir", "steps", "status")},
                "paired_8k": None if not ref or ref["size"] == c["size"] else ref["accuracy"],
                "judge_model": args.model, "usage": usage, **label}

    with ThreadPoolExecutor(args.workers) as pool, out.open("a") as f:
        futs = {pool.submit(job, c): c for c in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            c = futs[fut]
            try:
                rec = fut.result()
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                print(f"[{i}/{len(todo)}] {c['strategy']} {c['size']} {c['task']} {c['state']}: "
                      f"{rec['primary_mode']} / {rec['context_attribution']}")
            except Exception as e:  # noqa: BLE001
                print(f"[{i}/{len(todo)}] FAILED {c['strategy']} {c['size']} {c['task']} {c['state']}: {e}")


FAMILIES = {
    "reasoning & behavior": ["insufficient_exploration", "premature_stopping", "constraint_forgetting",
                             "reasoning_error", "plan_drift", "value_inconsistency"],
    "context management": ["lost_context", "missed_reference_read", "redundant_rereads", "context_clutter"],
    "environment & budget": ["tool_env_error", "budget_exhaustion", "other"],
}
FAMILY_OF = {m: f for f, ms in FAMILIES.items() for m in ms}


def read_labels(name="labels.jsonl"):
    p = OUT_DIR / name
    rows = [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []
    latest = {}
    for r in rows:
        latest[(r["strategy"], r["size"], r["task"], r["state"])] = r
    return latest


def md_table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    return "\n".join(out)


def kappa(a, b):
    n = len(a)
    if not n:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(a) | set(b)) / (n * n)
    return round((po - pe) / (1 - pe), 3) if pe < 1 else 1.0


def cmd_agreement(args):
    r1, r2 = read_labels(args.primary), read_labels(args.secondary)
    keys = sorted(set(r1) & set(r2))
    pm = ([r1[k]["primary_mode"] for k in keys], [r2[k]["primary_mode"] for k in keys])
    fam = ([FAMILY_OF[x] for x in pm[0]], [FAMILY_OF[x] for x in pm[1]])
    att = ([r1[k]["context_attribution"] for k in keys], [r2[k]["context_attribution"] for k in keys])
    res = {"n": len(keys)}
    for name, (a, b) in {"primary_mode": pm, "family": fam, "context_attribution": att}.items():
        res[name] = {"agreement": round(sum(x == y for x, y in zip(a, b)) / len(keys), 3) if keys else None,
                     "cohen_kappa": kappa(a, b)}
    res["disagreements"] = [{"key": "|".join(k), "rater1": r1[k]["primary_mode"], "rater2": r2[k]["primary_mode"],
                             "att1": r1[k]["context_attribution"], "att2": r2[k]["context_attribution"]}
                            for k in keys if r1[k]["primary_mode"] != r2[k]["primary_mode"]]
    (OUT_DIR / "judge_agreement.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "disagreements"}, indent=1))


def cmd_sample(args):
    """Print a stratified random sample of judged keys (for the second-rater check)."""
    labels = read_labels()
    by = defaultdict(list)
    for k in sorted(labels):
        by[(k[0], k[1])].append(k)
    rng = random.Random(args.seed)
    picked = []
    for group in sorted(by):
        rng.shuffle(by[group])
        picked += by[group][: args.per_group]
    print(" ".join("|".join(k) for k in picked))


def cmd_report(args):
    labels = read_labels()
    cases = collect_cases()
    integ = {}
    p = RESULTS / "_audit" / "integrity.jsonl"
    if p.exists():
        integ = {(r["strategy"], r["size"], r["task"], r["state"]): r for r in map(json.loads, p.read_text().splitlines())}
    strategies = [s for s in STRATEGY_ORDER if any(k[0] == s for k in cases)]
    sizes = [z for z in SIZE_ORDER if any(k[1] == z for k in cases)]

    # accuracy (raw and clean) per strategy x size
    acc_rows, curve = [], {}
    for s in strategies:
        row = [s]
        for z in sizes:
            ks = [k for k in cases if k[0] == s and k[1] == z]
            if not ks:
                row.append("–")
                continue
            raw = sum(cases[k]["accuracy"] == 1.0 for k in ks)
            clean = sum(cases[k]["accuracy"] == 1.0 and not integ.get(k, {}).get("answer_key_read") for k in ks)
            curve[(s, z)] = clean / len(ks)
            row.append(f"{100 * clean / len(ks):.0f}% ({clean}/{len(ks)})" + (f" [raw {100 * raw / len(ks):.0f}%]" if raw != clean else ""))
        acc_rows.append(row)

    # failure-mode counts per strategy x size
    mode_counts = defaultdict(Counter)
    att_counts = defaultdict(Counter)
    for k, r in labels.items():
        mode_counts[(k[0], k[1])][r["primary_mode"]] += 1
        att_counts[(k[0], k[1])][r["context_attribution"]] += 1

    lines = ["# Experiment 1 failure analysis", "",
             f"Generated from {len(labels)} judged failures across {len(strategies)} strategies and "
             f"{len(sizes)} environment sizes (`analysis/failure_analysis.py report`).", "",
             "## Clean accuracy by strategy and environment size", "",
             "Passes that read the task's answer key count as failures (`analysis/integrity.py`); raw accuracy in brackets where it differs.", "",
             md_table(["strategy", *sizes], acc_rows), ""]

    # breaking point: first size where clean accuracy is at most half the 8K value
    bp = []
    for s in strategies:
        base = curve.get((s, "8K"))
        point = next((z for z in sizes[1:] if base is not None and (s, z) in curve and curve[(s, z)] <= base / 2), None)
        bp.append([s, f"{100 * base:.0f}%" if base is not None else "–", point or "not within tested sizes"])
    lines += ["## Breaking point", "",
              "First environment size at which clean accuracy is half its 8K value or less.", "",
              md_table(["strategy", "8K clean accuracy", "breaks at"], bp), ""]

    # failure families + context attribution
    fam_rows, att_rows = [], []
    for s in strategies:
        for z in sizes:
            c = mode_counts.get((s, z))
            if not c:
                continue
            n = sum(c.values())
            fams = Counter()
            for m, v in c.items():
                fams[FAMILY_OF[m]] += v
            fam_rows.append([s, z, n] + [f"{100 * fams[f] / n:.0f}%" for f in FAMILIES])
            a = att_counts[(s, z)]
            att_rows.append([s, z, n, f"{100 * a['context_caused'] / n:.0f}%",
                             f"{100 * a['not_context_caused'] / n:.0f}%", f"{100 * a['unclear'] / n:.0f}%"])
    lines += ["## Failure families", "", md_table(["strategy", "size", "failures", *FAMILIES], fam_rows), "",
              "## Were failures caused by context management?", "",
              "`context_caused` = information was gathered but then lost, truncated, never read back, or crowded out, "
              "and the agent would likely have succeeded with unlimited context.", "",
              md_table(["strategy", "size", "failures", "context_caused", "not_context_caused", "unclear"], att_rows), ""]

    # mode detail
    modes = list(TAXONOMY)
    detail = []
    for s in strategies:
        tot = Counter()
        for z in sizes:
            tot.update(mode_counts.get((s, z), {}))
        if tot:
            detail.append([s, sum(tot.values())] + [tot[m] or "" for m in modes])
    lines += ["## Primary failure mode counts (all sizes)", "", md_table(["strategy", "n", *modes], detail), ""]

    # paired analysis
    paired = {k: r for k, r in labels.items() if r.get("paired_8k") == 1.0}
    pc, pa = defaultdict(Counter), defaultdict(Counter)
    for k, r in paired.items():
        pc[k[0]][r["primary_mode"]] += 1
        pa[k[0]][r["context_attribution"]] += 1
    prow = []
    for s in strategies:
        if pc[s]:
            n = sum(pc[s].values())
            top = ", ".join(f"{m} {v}" for m, v in pc[s].most_common(3))
            prow.append([s, n, f"{100 * pa[s]['context_caused'] / n:.0f}%", top])
    lines += ["## Paired: passed at 8K, failed at a larger size", "",
              "The same strategy solved the task at 8K, so these failures are attributable to the larger environment.", "",
              md_table(["strategy", "paired failures", "context_caused", "top modes"], prow), ""]

    # exemplars
    lines += ["## Examples", ""]
    for m in modes:
        ex = [(k, r) for k, r in labels.items() if r["primary_mode"] == m and r.get("confidence") == "high"]
        if not ex:
            continue
        k, r = ex[0]
        q = next((e for e in r.get("evidence", []) if e.get("quote")), None)
        lines.append(f"- **{m}** ({k[0]}, {k[1]}, {k[2]}): {r['what_went_wrong']}"
                     + (f' Step {q["step"]}: "{q["quote"][:160]}"' if q else ""))
    lines.append("")

    agr = OUT_DIR / "judge_agreement.json"
    if agr.exists():
        a = json.loads(agr.read_text())
        lines += ["## Judge reliability", "",
                  f"A second model (`gemini-3.5-flash`) independently labeled a stratified random sample of {a['n']} failures.", "",
                  md_table(["label", "agreement", "Cohen's kappa"],
                           [[k, f"{100 * a[k]['agreement']:.0f}%", a[k]["cohen_kappa"]] for k in ("primary_mode", "family", "context_attribution")]), ""]

    (OUT_DIR / "REPORT.md").write_text("\n".join(lines))
    with (OUT_DIR / "mode_counts.csv").open("w") as f:
        f.write("strategy,size," + ",".join(modes) + "\n")
        for (s, z), c in sorted(mode_counts.items()):
            f.write(f"{s},{z}," + ",".join(str(c[m]) for m in modes) + "\n")
    print(f"wrote {OUT_DIR / 'REPORT.md'}")


def cmd_digest(args):
    cases = collect_cases()
    c = cases[tuple(args.key.split("|"))]
    ref = cases.get((c["strategy"], "8K", c["task"], "state0"))
    print(build_prompt(c, ref))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    j = sub.add_parser("judge")
    j.add_argument("--model", default="gemini-3.1-pro-preview")
    j.add_argument("--workers", type=int, default=6)
    j.add_argument("--limit", type=int)
    j.add_argument("--out", default="labels.jsonl")
    j.add_argument("--strategies", nargs="*")
    j.add_argument("--keys", nargs="*", help="strategy|size|task|state keys to restrict to")
    d = sub.add_parser("digest", help="print the judge prompt for one case (debugging)")
    d.add_argument("key", help="strategy|size|task|state, e.g. react|128K|ABTestingS2LEnv|state0")
    s = sub.add_parser("sample", help="stratified random sample of judged keys")
    s.add_argument("--per-group", type=int, default=2)
    s.add_argument("--seed", type=int, default=224)
    g = sub.add_parser("agreement", help="agreement between two label files")
    g.add_argument("--primary", default="labels.jsonl")
    g.add_argument("--secondary", default="labels_rater2.jsonl")
    sub.add_parser("report")
    args = ap.parse_args()
    {"judge": cmd_judge, "digest": cmd_digest, "sample": cmd_sample,
     "agreement": cmd_agreement, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    main()
