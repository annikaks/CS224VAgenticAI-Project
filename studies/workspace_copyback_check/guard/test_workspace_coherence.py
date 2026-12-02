"""Synthetic file-state tests only. These are NOT agent benchmark results."""

import tempfile
import unittest
from pathlib import Path

from check_workspace_coherence import compare_workspaces, file_hashes


class SyntheticWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="synthetic_workspace_guard_")
        self.native = Path(self.temporary.name) / "native"
        self.tools = Path(self.temporary.name) / "tools"
        self.native.mkdir()
        self.tools.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def test_stale_seed_and_tool_edit_are_flagged_without_mutation(self):
        (self.native / "answer.txt").write_text("initial seed")
        (self.tools / "answer.txt").write_text("MCP updated answer")
        before = (file_hashes(self.native), file_hashes(self.tools))
        report = compare_workspaces(self.native, self.tools)
        self.assertEqual(report["divergent_common_files"], ["answer.txt"])
        self.assertEqual(before, (file_hashes(self.native), file_hashes(self.tools)))

    def test_matching_common_files_are_not_flagged(self):
        for folder in [self.native, self.tools]:
            (folder / "answer.txt").write_text("same bytes")
        report = compare_workspaces(self.native, self.tools)
        self.assertEqual(report["divergent_common_files"], [])
        self.assertEqual(report["matching_common_file_count"], 1)

    def test_new_tool_file_is_reported_without_common_file_failure(self):
        (self.tools / "new.txt").write_text("new MCP output")
        report = compare_workspaces(self.native, self.tools)
        self.assertEqual(report["tool_only_files"], ["new.txt"])
        self.assertEqual(report["divergent_common_files"], [])

    def test_new_native_file_is_reported_without_common_file_failure(self):
        (self.native / "new.txt").write_text("new native output")
        report = compare_workspaces(self.native, self.tools)
        self.assertEqual(report["native_only_files"], ["new.txt"])
        self.assertEqual(report["divergent_common_files"], [])

    def test_prototype_only_data_structures_are_excluded(self):
        (self.native / "data_structures").mkdir()
        (self.native / "data_structures/notes.txt").write_text("synthetic memory")
        report = compare_workspaces(self.native, self.tools)
        self.assertEqual(report["native_only_files"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
