"""Offline controller checks. Fake subprocesses cannot send model requests."""

import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("study_controller_test_target", HERE / "run_study.py")
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)



def synthetic_protocol(folder):
    """Build mock inputs in a temporary folder; no real experiment is bundled."""
    config = folder / "mock_config.json"
    config.write_text(json.dumps({"configurations": [{"name": "SYNTHETIC_TEST_ONLY"}]}))
    cells = []
    for seed in [123, 224, 321]:
        for condition, arm, context in [("react32", "react", 32000),
                                         ("clearing32", "clearing", 32000),
                                         ("checkpoint32", "checkpoint", 32000),
                                         ("react64", "react", 64000)]:
            cell_id = f"seed{seed}_{condition}"
            cells.append({"cell_id": cell_id, "seed": seed, "condition": condition,
                          "arm": arm, "context_tokens": context, "config_path": str(config),
                          "run_area": str(folder / "raw_runs" / cell_id)})
    return {"cells": cells, "source_file_sha256": "SYNTHETIC_SOURCE_HASH",
            "prompt_sha256": "SYNTHETIC_PROMPT_HASH"}


def write_fake_run(cell, protocol, status):
    run = Path(cell["run_area"]) / "mock_raw"
    task = run / "tasks/CanvasArrangeExamS2LEnv/state0"
    task.mkdir(parents=True)
    files = {
        "launcher_plan.json": {"min_interval_seconds": 20, "context_size": cell["context_tokens"],
            "arm": cell["arm"], "source_file_sha256": protocol["source_file_sha256"],
            "checkpoint_prompt_sha256": protocol["prompt_sha256"],
            "checkpoint_prompt_applied": cell["arm"] == "checkpoint"},
        "http_budget.json": {"limit": 20, "attempts": 20},
        "launcher_exit.json": {"return_code": 1, "http_attempts": 20},
        "config_react.json": json.loads(Path(cell["config_path"]).read_text()),
    }
    for name, data in files.items():
        (run / name).write_text(json.dumps(data))
    (task / "trajectory.json").write_text(json.dumps({"metrics": {"completed": False}}))
    responses = [{"attempt": index + 1, "http_status": 200} for index in range(20)]
    responses[-1]["http_status"] = status
    (run / "http_attempts.jsonl").write_text("\n".join(json.dumps(row) for row in responses))
    return run


class StudyControllerTest(unittest.TestCase):
    def exercise(self, quota_failure):
        with tempfile.TemporaryDirectory(prefix="cs224v_study_mock_") as temporary:
            folder = Path(temporary)
            protocol = synthetic_protocol(folder)
            calls = []

            class FakeProcess:
                pid = -1
                def __init__(self, command, **kwargs):
                    cell = protocol["cells"][len(calls)]
                    self.run = write_fake_run(cell, protocol, 429 if quota_failure else 200)
                    calls.append(cell["cell_id"])
                def wait(self, **kwargs):
                    return 1
                def poll(self):
                    return 1

            with patch.object(study, "HERE", folder), patch.object(study, "prepare", return_value=(protocol, "MOCK_PROTOCOL")), patch.object(study.subprocess, "Popen", FakeProcess), patch.object(sys, "argv", ["run_study.py", "--execute"]):
                if quota_failure:
                    with self.assertRaisesRegex(SystemExit, "Transport/quota failure"):
                        study.main()
                else:
                    study.main()
            progress = json.loads((folder / "progress.json").read_text())
            self.assertEqual(len(calls), 1 if quota_failure else 12)
            self.assertEqual(len(progress["cases"]), len(calls))
            if quota_failure:
                self.assertEqual(next(iter(progress["cases"].values()))["status"], "stopped")
            else:
                self.assertEqual(progress["job_index"], 12)
                self.assertTrue(all(row["status"] == "finished" for row in progress["cases"].values()))
                cell = protocol["cells"][0]
                saved = progress["cases"][cell["cell_id"]]
                study.check_run(cell, protocol, saved)
                (Path(saved["run_dir"]) / "new_file.txt").write_text("Changed evidence")
                with self.assertRaisesRegex(AssertionError, "Finished raw evidence changed"):
                    study.check_run(cell, protocol, saved)

    def test_expected_request_cap_continues_all_cases(self):
        self.exercise(False)

    def test_quota_error_stops_before_next_case(self):
        self.exercise(True)

    def test_false_completed_api_error_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="cs224v_false_complete_") as temporary:
            protocol = synthetic_protocol(Path(temporary))
            cell = copy.deepcopy(protocol["cells"][0])
            cell["run_area"] = temporary
            run = write_fake_run(cell, protocol, 200)
            trace = run / "tasks/CanvasArrangeExamS2LEnv/state0/trajectory.json"
            trace.write_text(json.dumps({"metrics": {"completed": True}, "conversation": {
                "messages": [{"role": "assistant", "content": "Error: Failed to get response after multiple retries."}]}}))
            with self.assertRaisesRegex(AssertionError, "Terminal API error"):
                study.check_run(cell, protocol)
            trace.write_text(json.dumps({"metrics": {"completed": False}}))
            log = run / "http_attempts.jsonl"
            records = [json.loads(line) for line in log.read_text().splitlines()]
            records[-1]["finish_reasons"] = ["length"]
            log.write_text("\n".join(json.dumps(row) for row in records))
            with self.assertRaisesRegex(AssertionError, "Generation error/output cap"):
                study.check_run(cell, protocol)


if __name__ == "__main__":
    unittest.main(verbosity=2)
