"""End-to-end OFFLINE tests with temporary, explicitly SYNTHETIC LOCA fixtures.

Every input below is invented by make_synthetic_demo.py or this test. None of
these tests measures an agent, a model endpoint, or research performance.
"""

import csv
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from analyze import analyze
from make_synthetic_demo import build_demo, save, trajectory
from run_reader import directory_hints, read_run


def tree_hashes(folder):
    """Include every synthetic input file when checking for accidental writes."""
    return {
        path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in folder.rglob("*") if path.is_file()
    }


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="synthetic_loca_test_")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.raw = build_demo(self.folder / "synthetic_input")
        self.output = self.folder / "synthetic_analysis"
        self.react_run = next(path for path in self.raw.iterdir()
                              if path.is_dir() and path.name.startswith("react_"))

    def task_folder(self, letter):
        return self.react_run / "tasks" / f"SyntheticTask{letter}" / "state0"

    def find_task(self, tasks, letter, strategy="react"):
        matching = [row for row in tasks
                    if row["task_key"] == f"SyntheticTask{letter}/state0"
                    and row["strategy_hint"] == strategy]
        self.assertEqual(len(matching), 1)
        return matching[0]

    def complete_synthetic_task(self, letter, score=1):
        """Write a consistent one-call SYNTHETIC task for price/coverage tests."""
        folder = self.task_folder(letter)
        trace = trajectory(f"SyntheticTask{letter}", score)
        history = [trace["conversation"]["full_messages_history"][0],
                   {"role": "assistant", "content": "SYNTHETIC final response."}]
        trace["conversation"] = {"full_messages_history": history, "messages": history.copy()}
        trace["metrics"]["total_steps"] = 1
        save(folder / "trajectory.json", trace)
        save(folder / "eval.json", {
            "status": "success", "accuracy": score, "steps": 1,
            "feedback": "SYNTHETIC one-call evaluation fixture.",
        })
        save(folder / "token_stats.json", {
            "usage_tracking": [{"step": 1, "prompt_tokens": 50, "completion_tokens": 5}]
        })

    def test_missing_planned_tasks_remain_in_summary_and_task_rows(self):
        summaries, tasks = analyze(self.raw, self.output)
        self.assertEqual(len(summaries), 2)
        self.assertEqual(len(tasks), 6)  # Three planned tasks in each run.
        for summary in summaries:
            self.assertEqual(summary["expected_tasks"], 3)
            self.assertEqual(summary["observed_task_folders"], 2)
            self.assertEqual(summary["missing_tasks"], 1)
            self.assertFalse(summary["outcomes_complete"])
            self.assertIsNone(summary["success_rate"])
        missing = self.find_task(tasks, "C")
        self.assertFalse(missing["task_folder_present"])
        self.assertIsNone(missing["official_accuracy"])
        self.assertEqual(missing["expected_seed"], 42)

    def test_generic_terminal_api_error_is_not_quota_or_task_success(self):
        _, tasks = analyze(self.raw, self.output)
        row = self.find_task(tasks, "B")
        self.assertEqual(row["execution_status"], "success")
        self.assertEqual(row["official_accuracy"], 0)
        self.assertEqual(row["task_outcome"], "not_passed")
        self.assertTrue(row["execution_error"])
        self.assertFalse(row["usable_outcome"])
        self.assertFalse(row["quota_or_rate_limit_evidence"])

    def test_missing_eval_is_not_replaced_with_trajectory_accuracy(self):
        (self.task_folder("A") / "eval.json").unlink()
        _, tasks = analyze(self.raw, self.output)
        row = self.find_task(tasks, "A")
        self.assertTrue(row["trace_present"])
        self.assertFalse(row["evaluation_present"])
        self.assertIsNone(row["official_accuracy"])
        self.assertEqual(row["task_outcome"], "unknown")
        self.assertFalse(row["usable_outcome"])

    def test_missing_token_file_does_not_become_zero(self):
        (self.task_folder("A") / "token_stats.json").unlink()
        _, tasks = analyze(self.raw, self.output)
        row = self.find_task(tasks, "A")
        self.assertEqual(row["usage_status"], "missing")
        self.assertIsNone(row["prompt_tokens"])
        self.assertIsNone(row["completion_tokens"])
        self.assertIsNone(row["estimated_recorded_cost_usd"])

    def test_explicit_synthetic_prices_produce_a_recorded_call_estimate(self):
        self.complete_synthetic_task("A")
        prices = self.folder / "synthetic_prices.json"
        # These invented rates test arithmetic; they are not real model prices.
        save(prices, {"synthetic_model_not_a_real_endpoint": {
            "input_per_1m": 2.0, "output_per_1m": 4.0,
        }})
        _, tasks = analyze(self.raw, self.output, pricing=prices)
        row = self.find_task(tasks, "A")
        self.assertEqual(row["usage_status"], "recorded")
        self.assertEqual(row["prompt_tokens"], 50)
        self.assertEqual(row["completion_tokens"], 5)
        self.assertAlmostEqual(row["estimated_recorded_cost_usd"], 0.00012)

    def test_missing_model_price_keeps_tokens_but_leaves_cost_unknown(self):
        self.complete_synthetic_task("A")
        prices = self.folder / "synthetic_prices.json"
        save(prices, {"another_synthetic_model": {
            "input_per_1m": 2.0, "output_per_1m": 4.0,
        }})
        _, tasks = analyze(self.raw, self.output, pricing=prices)
        row = self.find_task(tasks, "A")
        self.assertEqual(row["prompt_tokens"], 50)
        self.assertEqual(row["completion_tokens"], 5)
        self.assertIsNone(row["estimated_recorded_cost_usd"])

    def test_partial_token_fields_keep_known_subtotals_and_missing_total(self):
        save(self.task_folder("A") / "token_stats.json", {
            "usage_tracking": [
                {"step": 1, "prompt_tokens": 100, "completion_tokens": 5},
                {"step": 2, "prompt_tokens": 200},
            ]
        })
        _, tasks = analyze(self.raw, self.output)
        row = self.find_task(tasks, "A")
        self.assertEqual(row["usage_status"], "partial")
        self.assertEqual(row["known_prompt_tokens"], 300)
        self.assertEqual(row["known_completion_tokens"], 5)
        self.assertIsNone(row["completion_tokens"])
        self.assertIsNone(row["estimated_recorded_cost_usd"])

    def test_fewer_saved_usage_calls_than_steps_marks_totals_partial(self):
        # The demo deliberately records two usage entries for three main steps.
        summaries, tasks = analyze(self.raw, self.output)
        row = self.find_task(tasks, "A")
        self.assertEqual(row["usage_calls"], 2)
        self.assertEqual(row["usage_status"], "partial")
        self.assertEqual(row["known_prompt_tokens"], 300)
        self.assertEqual(row["known_completion_tokens"], 13)
        self.assertIsNone(row["prompt_tokens"])
        self.assertIsNone(row["completion_tokens"])
        self.assertIsNone(row["estimated_recorded_cost_usd"])
        for summary in summaries:
            self.assertEqual(summary["known_prompt_tokens_subtotal"], 300)
            self.assertEqual(summary["known_completion_tokens_subtotal"], 13)
            self.assertIsNone(summary["prompt_tokens"])
            self.assertIsNone(summary["completion_tokens"])

    def test_recorded_model_overrides_directory_hint_and_warns_on_conflict(self):
        path = self.task_folder("A") / "trajectory.json"
        data = json.loads(path.read_text())
        data["provider_payload"]["model"] = "synthetic_recorded_model_with_underscores"
        save(path, data)
        _, tasks = analyze(self.raw, self.output)
        row = self.find_task(tasks, "A")
        self.assertEqual(row["model"], "synthetic_recorded_model_with_underscores")
        self.assertEqual(row["model_source"], "trajectory.provider_payload.model")
        self.assertIn("mismatch", row["warnings"].lower())

    def test_memory_tool_directory_hint_preserves_model_underscores(self):
        hints = directory_hints(
            "memory_tool_diverse5_128k_synthetic_model_with_underscores_20261130_001808"
        )
        self.assertEqual(hints["strategy"], "memory_tool")
        self.assertEqual(hints["environment_size"], "128k")
        self.assertEqual(hints["model"], "synthetic_model_with_underscores")

    def test_input_file_hashes_are_unchanged_and_saved_in_manifest(self):
        before = tree_hashes(self.raw)
        analyze(self.raw, self.output)
        self.assertEqual(tree_hashes(self.raw), before)
        manifest = json.loads((self.output / "analysis_manifest.json").read_text())
        self.assertEqual(manifest["model_api_calls"], 0)
        self.assertEqual(manifest["data_kind"], "synthetic")
        self.assertTrue(manifest["input_sha256_before_and_after"])
        for filename, expected_hash in manifest["input_sha256_before_and_after"].items():
            self.assertEqual(hashlib.sha256(Path(filename).read_bytes()).hexdigest(), expected_hash)

    def test_existing_output_is_rejected_without_overwriting_it(self):
        self.output.mkdir()
        sentinel = self.output / "keep_this.txt"
        sentinel.write_text("SYNTHETIC sentinel: do not overwrite.")
        with self.assertRaises(ValueError):
            analyze(self.raw, self.output)
        self.assertEqual(sentinel.read_text(), "SYNTHETIC sentinel: do not overwrite.")

    def test_output_inside_raw_input_is_rejected(self):
        bad_output = self.raw / "new_analysis"
        with self.assertRaises(ValueError):
            analyze(self.raw, bad_output)
        self.assertFalse(bad_output.exists())

    def test_separate_rerun_folders_are_not_silently_deduplicated(self):
        copied = self.raw / self.react_run.name.replace("_000000", "_010000")
        shutil.copytree(self.react_run, copied)
        summaries, tasks = analyze(self.raw, self.output)
        self.assertEqual(len(summaries), 3)
        self.assertEqual(len(tasks), 9)
        attempts = [row for row in tasks
                    if row["task_key"] == "SyntheticTaskA/state0"
                    and row["strategy_hint"] == "react"]
        self.assertEqual(len(attempts), 2)
        self.assertEqual(len({row["run_dir"] for row in attempts}), 2)
        self.assertTrue(all("possible rerun" in row["warnings"] for row in attempts))

    def test_complete_synthetic_run_can_report_a_rate(self):
        # Replace the intentionally missing/error cases with invented valid files.
        for letter, score in [("A", 1), ("B", 0), ("C", 1)]:
            folder = self.task_folder(letter)
            trace = trajectory(f"SyntheticTask{letter}", score)
            trace["metrics"]["total_steps"] = 1
            save(folder / "trajectory.json", trace)
            save(folder / "eval.json", {
                "status": "success", "accuracy": score, "steps": 1,
                "feedback": "SYNTHETIC evaluation fixture only.",
            })
            save(folder / "token_stats.json", {
                "usage_tracking": [{"step": 1, "prompt_tokens": 50, "completion_tokens": 5}]
            })
        summary, tasks, _, _ = read_run(self.react_run)
        self.assertEqual(len(tasks), 3)
        self.assertTrue(summary["outcomes_complete"])
        self.assertEqual(summary["usable_outcomes"], 3)
        self.assertEqual(summary["passed_usable_tasks"], 2)
        self.assertAlmostEqual(summary["success_rate"], 2 / 3)
        self.assertEqual(summary["prompt_tokens"], 150)
        self.assertEqual(summary["completion_tokens"], 15)

    def test_malformed_trajectory_json_is_reported_without_crashing(self):
        (self.task_folder("A") / "trajectory.json").write_text("{ synthetic broken JSON")
        _, tasks = analyze(self.raw, self.output)
        row = self.find_task(tasks, "A")
        self.assertFalse(row["trace_present"])
        self.assertFalse(row["usable_outcome"])
        self.assertIn("Cannot read trajectory.json", row["warnings"])
        self.assertIsNone(row["reset_count"])
        self.assertIsNone(row["trim_count"])

    def test_count_only_metadata_does_not_establish_expected_identities(self):
        (self.react_run / "config_react.json").unlink()
        summary, tasks, _, _ = read_run(self.react_run)
        self.assertEqual(summary["expected_tasks"], 3)
        self.assertEqual(len(tasks), 2)
        self.assertIsNone(summary["missing_tasks"])
        self.assertFalse(summary["outcomes_complete"])
        self.assertIsNone(summary["success_rate"])
        self.assertTrue(all(row["expected_task"] is None for row in tasks))

    def test_scheduled_count_conflict_withholds_an_otherwise_complete_rate(self):
        for letter in ["A", "B", "C"]:
            self.complete_synthetic_task(letter)
        path = self.react_run / "results.json"
        results = json.loads(path.read_text())
        results["metadata"]["total_tasks"] = 4  # The config schedules three.
        save(path, results)
        summary, _, _, _ = read_run(self.react_run)
        self.assertEqual(summary["expected_tasks"], 3)
        self.assertEqual(summary["usable_outcomes"], 3)
        self.assertEqual(summary["missing_tasks"], 0)
        self.assertEqual(summary["unexpected_tasks"], 0)
        self.assertFalse(summary["outcomes_complete"])
        self.assertIsNone(summary["success_rate"])
        self.assertIn("disagree", summary["warnings"])

    def test_wrong_recorded_task_name_withholds_usable_outcome(self):
        self.complete_synthetic_task("A")
        path = self.task_folder("A") / "trajectory.json"
        data = json.loads(path.read_text())
        data["task"]["config_name"] = "DifferentSyntheticTask"
        save(path, data)
        _, tasks, _, _ = read_run(self.react_run)
        row = self.find_task(tasks, "A")
        self.assertEqual(row["task_key"], "SyntheticTaskA/state0")
        self.assertEqual(row["official_accuracy"], 1)
        self.assertFalse(row["usable_outcome"])
        self.assertIn("mismatch", row["warnings"].lower())

    def test_inconsistent_or_empty_traces_are_not_usable_outcomes(self):
        path = self.task_folder("A") / "trajectory.json"
        original = json.loads(path.read_text())
        changes = [
            ("seed mismatch", ("task", "env_params", "seed"), 43),
            ("state mismatch", ("task", "run_id"), 1),
            ("score mismatch", ("metrics", "accuracy"), 0),
            ("step mismatch", ("metrics", "total_steps"), 99),
            ("empty history", ("conversation", "full_messages_history"), []),
        ]
        for label, keys, replacement in changes:
            with self.subTest(label=label):
                data = json.loads(json.dumps(original))
                parent = data
                for key in keys[:-1]:
                    parent = parent[key]
                parent[keys[-1]] = replacement
                save(path, data)
                _, tasks, _, _ = read_run(self.react_run)
                row = self.find_task(tasks, "A")
                self.assertFalse(row["usable_outcome"])

    def test_reports_are_labeled_synthetic_and_manual_causes_stay_blank(self):
        analyze(self.raw, self.output)
        self.assertIn("SYNTHETIC TEST DATA", (self.output / "report.txt").read_text())
        with (self.output / "manual_labels.csv").open(newline="") as file:
            labels = list(csv.DictReader(file))
        self.assertTrue(labels)
        self.assertTrue(all(not row["category"] for row in labels))
        self.assertTrue(all(not row["hypothesized_cause"] for row in labels))


if __name__ == "__main__":
    unittest.main()
