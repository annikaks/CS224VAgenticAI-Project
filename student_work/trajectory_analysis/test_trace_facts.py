"""Offline unit tests using SYNTHETIC messages and token records only.

These examples were invented to test the parser. They are not agent trajectories,
benchmark measurements, or evidence that a context-management method works.
Run with: python3 -m unittest test_trace_facts.py
"""

import copy
import unittest

from trace_facts import context_events, message_history, scan_history, token_usage


def synthetic_call(call_id, arguments):
    """Make one invented tool call in the format used by LOCA's runner."""
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "synthetic_lookup", "arguments": arguments},
    }


class MessageHistoryTests(unittest.TestCase):
    def test_complete_history_is_preferred_to_final_active_context(self):
        full = [
            {"role": "user", "content": "Synthetic task."},
            {"role": "assistant", "content": "Synthetic earlier turn."},
        ]
        trajectory = {
            "conversation": {
                "full_messages_history": full,
                "messages": [full[0]],
            },
            "messages": [full[0]],
        }
        messages, source = message_history(trajectory)
        self.assertEqual(messages, full)
        self.assertIsInstance(source, str)
        self.assertTrue(source)

    def test_legacy_final_messages_are_available_as_a_labeled_fallback(self):
        legacy = [{"role": "assistant", "content": "Synthetic final turn."}]
        messages, source = message_history({"messages": legacy})
        self.assertEqual(messages, legacy)
        self.assertIsInstance(source, str)
        self.assertTrue(source)

    def test_missing_history_returns_no_invented_messages(self):
        messages, source = message_history({})
        self.assertEqual(messages, [])
        self.assertIsInstance(source, str)


class TokenUsageTests(unittest.TestCase):
    def test_missing_usage_is_unknown_not_zero(self):
        result = token_usage({}, None)
        self.assertEqual(result["usage_status"], "missing")
        self.assertIsNone(result["prompt_tokens"])
        self.assertIsNone(result["completion_tokens"])

    def test_empty_usage_list_is_not_a_measured_zero(self):
        result = token_usage({}, {"usage_tracking": []})
        self.assertEqual(result["usage_status"], "missing")
        self.assertIsNone(result["prompt_tokens"])
        self.assertIsNone(result["completion_tokens"])

    def test_explicit_zero_usage_remains_zero(self):
        stats = {"usage_tracking": [{"prompt_tokens": 0, "completion_tokens": 0}]}
        result = token_usage({}, stats)
        self.assertEqual(result["usage_status"], "recorded")
        self.assertEqual(result["prompt_tokens"], 0)
        self.assertEqual(result["completion_tokens"], 0)
        self.assertEqual(result["usage_calls"], 1)

    def test_per_call_usage_is_summed(self):
        stats = {
            "usage_tracking": [
                {"prompt_tokens": 10, "completion_tokens": 2},
                {"prompt_tokens": 20, "completion_tokens": 3},
            ]
        }
        result = token_usage({}, stats)
        self.assertEqual(result["usage_status"], "recorded")
        self.assertEqual(result["prompt_tokens"], 30)
        self.assertEqual(result["completion_tokens"], 5)
        self.assertEqual(result["usage_calls"], 2)

    def test_missing_one_field_marks_partial_usage(self):
        stats = {
            "usage_tracking": [
                {"prompt_tokens": 10, "completion_tokens": 2},
                {"prompt_tokens": 7},
            ]
        }
        result = token_usage({}, stats)
        self.assertEqual(result["usage_status"], "partial")
        self.assertEqual(result["prompt_tokens"], 17)
        self.assertIsNone(result["completion_tokens"])
        self.assertEqual(result["known_prompt_tokens"], 17)
        self.assertEqual(result["known_completion_tokens"], 2)

    def test_provider_usage_is_a_fallback(self):
        trajectory = {
            "provider_payload": {
                "usage_tracking": [{"prompt_tokens": 11, "completion_tokens": 4}]
            }
        }
        result = token_usage(trajectory, None)
        self.assertEqual(result["prompt_tokens"], 11)
        self.assertEqual(result["completion_tokens"], 4)
        self.assertEqual(result["usage_status"], "recorded")

    def test_same_usage_in_two_files_is_not_double_counted(self):
        usage = [{"prompt_tokens": 10, "completion_tokens": 2}]
        trajectory = {"provider_payload": {"usage_tracking": usage}}
        result = token_usage(trajectory, {"usage_tracking": usage})
        self.assertEqual(result["prompt_tokens"], 10)
        self.assertEqual(result["completion_tokens"], 2)
        self.assertEqual(result["usage_calls"], 1)


class ContextEventTests(unittest.TestCase):
    def test_known_empty_event_lists_mean_zero_recorded_events(self):
        counts, rows = context_events({"events": {"reset": [], "trim": []}})
        self.assertEqual(counts["reset_count"], 0)
        self.assertEqual(counts["trim_count"], 0)
        self.assertEqual(rows, [])

    def test_error_envelope_without_events_means_unknown(self):
        trajectory = {
            "metrics": {"accuracy": 0, "completed": False},
            "provider_payload": {"error": "Synthetic infrastructure failure."},
        }
        counts, rows = context_events(trajectory)
        self.assertIsNone(counts["reset_count"])
        self.assertIsNone(counts["trim_count"])
        self.assertEqual(rows, [])

    def test_one_recorded_event_type_does_not_establish_the_other(self):
        counts, _ = context_events({"events": {"reset": []}})
        self.assertEqual(counts["reset_count"], 0)
        self.assertIsNone(counts["trim_count"])

    def test_reset_and_trim_records_are_preserved_without_mutating_input(self):
        trajectory = {
            "events": {
                "reset": [{
                    "step": 3,
                    "tokens_before_reset": 25000,
                    "tokens_after_reset": 15000,
                    "reset_info": {
                        "num_pairs_removed": 1,
                        "removed_assistant_indices": [1],
                        "removed_tool_indices": [2],
                    },
                    "messages_after_reset_sample": [],
                }],
                "trim": [{
                    "step": 4,
                    "context": "main_api_call",
                    "trim_info": {
                        "removed_count": 2,
                        "original_total_tokens": 29000,
                        "trimmed_total_tokens": 26000,
                        "messages_after_trim_sample": [],
                    },
                }],
            }
        }
        unchanged = copy.deepcopy(trajectory)
        counts, rows = context_events(trajectory)
        self.assertEqual(counts["reset_count"], 1)
        self.assertEqual(counts["trim_count"], 1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(trajectory, unchanged)


class HistoryFlagTests(unittest.TestCase):
    def test_reordered_json_arguments_are_a_possible_repeat(self):
        messages = [
            {"role": "user", "content": "Synthetic task."},
            {"role": "assistant", "tool_calls": [
                synthetic_call("synthetic_1", '{"item": 7, "mode": "read"}')
            ]},
            {"role": "tool", "tool_call_id": "synthetic_1", "content": "Synthetic result."},
            {"role": "assistant", "tool_calls": [
                synthetic_call("synthetic_2", '{"mode": "read", "item": 7}')
            ]},
        ]
        repeats = [row for row in scan_history(messages) if row["kind"] == "possible_repeat"]
        self.assertEqual(len(repeats), 1)
        self.assertEqual(repeats[0]["message_index"], 3)
        self.assertEqual(repeats[0]["assistant_turn"], 2)

    def test_different_arguments_are_not_flagged_as_repeats(self):
        messages = [
            {"role": "assistant", "tool_calls": [synthetic_call("synthetic_1", '{"item": 7}')]},
            {"role": "assistant", "tool_calls": [synthetic_call("synthetic_2", '{"item": 8}')]},
        ]
        self.assertFalse(any(row["kind"] == "possible_repeat" for row in scan_history(messages)))

    def test_official_tool_error_prefix_is_surfaced(self):
        messages = [
            {"role": "assistant", "tool_calls": [synthetic_call("synthetic_1", "{}")]},
            {"role": "tool", "tool_call_id": "synthetic_1", "content": "[Tool execution error: synthetic timeout]"},
        ]
        errors = [row for row in scan_history(messages) if row["kind"] == "tool_error"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["message_index"], 1)
        self.assertEqual(errors[0]["assistant_turn"], 1)

    def test_ordinary_error_word_is_not_an_infrastructure_failure(self):
        messages = [{"role": "tool", "content": "Synthetic note: error is the name of a column."}]
        kinds = {row["kind"] for row in scan_history(messages)}
        self.assertNotIn("tool_error", kinds)
        self.assertNotIn("api_error", kinds)
        self.assertNotIn("quota_or_rate_limit", kinds)

    def test_generic_retry_exhaustion_is_not_proof_of_quota(self):
        messages = [{"role": "assistant", "content": "Error: Failed to get response after multiple retries."}]
        kinds = {row["kind"] for row in scan_history(messages)}
        self.assertIn("api_error", kinds)
        self.assertNotIn("quota_or_rate_limit", kinds)

    def test_explicit_quota_evidence_is_surfaced(self):
        messages = [{"role": "assistant", "content": "Error: Request failed with 429 RESOURCE_EXHAUSTED: quota exceeded."}]
        kinds = {row["kind"] for row in scan_history(messages)}
        self.assertIn("quota_or_rate_limit", kinds)

    def test_explicit_quota_error_does_not_require_generic_api_prefix(self):
        messages = [{"role": "assistant", "content": "Error: RESOURCE_EXHAUSTED quota exceeded."}]
        kinds = {row["kind"] for row in scan_history(messages)}
        self.assertIn("quota_or_rate_limit", kinds)

    def test_harness_context_error_is_not_a_manual_memory_cause_label(self):
        messages = [{"role": "assistant", "content": "ERROR: Cannot fit messages within available context (synthetic budget)."}]
        kinds = {row["kind"] for row in scan_history(messages)}
        self.assertIn("harness_context_error", kinds)
        self.assertNotIn("information_lost", kinds)

    def test_user_quoting_an_error_is_not_an_api_failure(self):
        messages = [{"role": "user", "content": "Error: Failed to get response after multiple retries."}]
        self.assertEqual(scan_history(messages), [])

    def test_user_quoting_a_context_error_is_not_a_harness_failure(self):
        messages = [{"role": "user", "content": "ERROR: Cannot fit messages within available context (synthetic example)."}]
        self.assertEqual(scan_history(messages), [])


if __name__ == "__main__":
    unittest.main()
