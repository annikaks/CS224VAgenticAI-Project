"""Preview one-task Gemini pilot commands. Only --execute starts model calls."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import signal
import subprocess
import sys

PILOT = Path(__file__).resolve().parent
PROJECT = PILOT.parents[1]
BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


def file_sha256(path):
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def command_for(arm, source, config, output, context_size=32000):
    command = [
        str(PROJECT / ".venv/bin/python"), "-m", "loca.cli.main", "run",
        "-c", str(config), "-s", "react", "-m", "gemini-3.5-flash-lite",
        "--max-workers", "1", "--max-tool-uses", "40", "--max-tokens", "2048",
        "--max-retries", "1", "--max-context-size", str(context_size), "-o", str(output),
    ]
    if arm == "clearing":
        command += ["--context-reset", "--reset-size", "28000", "--reset-ratio", "0.85"]
    return command


def stop_process_group(process):
    # Stop the runner and processes in its Unix process group.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=["react", "clearing", "checkpoint", "both"], default="both")
    parser.add_argument("--context-size", type=int, choices=[32000, 64000], default=32000)
    parser.add_argument("--request-spacing", type=int, choices=[10, 20], default=10)
    parser.add_argument("--execute", action="store_true", help="Start the paid model pilot.")
    args = parser.parse_args()
    source = Path(os.environ.get("LOCA_PILOT_SOURCE", PILOT / "loca_source")).resolve()
    config = Path(os.environ.get("LOCA_PILOT_CONFIG", PILOT / "canvas_pilot.json")).resolve()
    output_root = Path(os.environ.get("LOCA_PILOT_OUTPUTS", PILOT / "outputs")).resolve()
    prompt_file = PILOT / "checkpoint_prompt.txt"
    source_file = source / "inference/run_react.py"
    if not source.is_dir() or not config.is_file():
        parser.error("The isolated source directory and one-task config must exist first.")
    if len(json.loads(config.read_text())["configurations"]) != 1:
        parser.error("The pilot configuration must contain exactly one task instance.")
    if args.execute and args.arm == "checkpoint" and not prompt_file.is_file():
        parser.error("Create and review checkpoint_prompt.txt before executing checkpoint.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + secrets.token_hex(3)
    arms = ["react", "clearing"] if args.arm == "both" else [args.arm]
    plans = [(arm, output_root / f"{stamp}_{arm}") for arm in arms]
    print("EXECUTION REQUESTED" if args.execute else "DRY RUN: no model calls; no outputs created.")
    print(f"Each arm: at most 20 Gemini POST attempts, spaced {args.request_spacing} seconds apart, and 900 seconds.")
    for arm, output in plans:
        print(f"\n{arm}: cwd={source}")
        if arm == "checkpoint":
            print(f"Checkpoint prompt file: {prompt_file}")
            print("Uses ReAct control settings with no context-reset flag.")
        print(shlex.join(command_for(arm, source, config, output, args.context_size)))
    if not args.execute:
        return

    # Load credentials locally. Never print values or place them in the command.
    from dotenv import dotenv_values
    env = os.environ.copy()
    for name, value in dotenv_values(PROJECT / ".env").items():
        if value is not None:
            env.setdefault(name, value)
    if not env.get("LOCA_OPENAI_API_KEY", "").strip():
        parser.error("Set LOCA_OPENAI_API_KEY locally in the environment or cs224v/.env.")
    if env.get("LOCA_OPENAI_BASE_URL", BASE_URL).rstrip("/") != BASE_URL:
        parser.error("This launcher requires the direct Google Gemini compatibility endpoint.")
    env["LOCA_OPENAI_BASE_URL"] = BASE_URL
    env["PATH"] = f"{PROJECT / '.venv/bin'}:{PROJECT / '.tools/node/bin'}:{env['PATH']}"
    env["PYTHONPATH"] = f"{PILOT / 'http_guard'}:{source}:{env.get('PYTHONPATH', '')}"
    env["npm_config_offline"] = "true"
    env["UV_OFFLINE"] = "true"

    for arm, output in plans:
        # Explicitly disable the policy in controls, even if the shell sets it.
        env.pop("CS224V_CHECKPOINT_PROMPT_FILE", None)
        if arm == "checkpoint":
            env["CS224V_CHECKPOINT_PROMPT_FILE"] = str(prompt_file)
        output.mkdir(parents=True, exist_ok=False)
        counter = output / "http_budget.json"
        counter.write_text(json.dumps({
            "attempts": 0, "limit": 20, "min_interval_seconds": args.request_spacing,
        }, indent=2) + "\n")
        env["CS224V_HTTP_COUNTER"] = str(counter)
        command = command_for(arm, source, config, output, args.context_size)
        (output / "launcher_plan.json").write_text(json.dumps({
            "arm": arm, "cwd": str(source), "command": command,
            "timeout_seconds": 900, "http_attempt_limit": 20,
            "context_size": args.context_size, "min_interval_seconds": args.request_spacing,
            "source_file": str(source_file), "source_file_sha256": file_sha256(source_file),
            "checkpoint_prompt_file": str(prompt_file),
            "checkpoint_prompt_sha256": file_sha256(prompt_file),
            "checkpoint_prompt_applied": arm == "checkpoint",
        }, indent=2) + "\n")
        with (output / "launcher.log").open("x") as log:
            process = subprocess.Popen(command, cwd=source, env=env, stdout=log,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            try:
                return_code = process.wait(timeout=900)
            except subprocess.TimeoutExpired:
                stop_process_group(process)
                return_code = 124
            except KeyboardInterrupt:
                stop_process_group(process)
                raise SystemExit("Pilot interrupted; partial files remain saved.")
        (output / "launcher_exit.json").write_text(json.dumps({
            "return_code": return_code, "http_attempts": json.loads(counter.read_text())["attempts"],
        }, indent=2) + "\n")
        print(f"{arm}: process exit {return_code}; inspect saved evaluation and log in {output}")
        if return_code != 0:
            raise SystemExit("Stopped after an unsuccessful process; inspect it before the next arm.")


if __name__ == "__main__":
    main()
