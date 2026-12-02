"""Controlled source-derived workspace checks. No model or LOCA agent is run."""

import argparse
import ast
import csv
import hashlib
import json
from pathlib import Path
import platform
import shutil
import tempfile


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "scripts/run_prototype.py"
COMMIT = "8638b7aa846465e101e3c076716752baa4d1213b"
SOURCE_SHA256 = "31ef94a75602ed1ced6d9880ec6517ce5974bc8c344489c0e4e1ca25fcb999ef"


def extract_copyback(source=SOURCE):
    """Read the inspected source and isolate its actual file-copy loop."""
    assert hashlib.sha256(source.read_bytes()).hexdigest() == SOURCE_SHA256, "Pinned source differs; inspect it before executing."
    text = source.read_text()
    tree = ast.parse(text)
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run_single")
    loops = [node for node in ast.walk(function) if isinstance(node, ast.For)
             and ast.unparse(node.target) == "item" and ast.unparse(node.iter) == "src.iterdir()"]
    assert len(loops) == 1, "Source changed; inspect it before repeating this check."
    loop = loops[0]
    excerpt = "\n".join(text.splitlines()[loop.lineno - 1:loop.end_lineno])
    module = ast.Module(body=[loop], type_ignores=[])
    return compile(module, str(source), "exec"), excerpt, loop.lineno, loop.end_lineno


def check_case(case, native_edit=None, tool_edit=None, new_tool_file=False, source=SOURCE):
    """Reproduce the documented seed-copy semantics using disposable files only."""
    code, _, _, _ = extract_copyback(source)
    with tempfile.TemporaryDirectory(prefix="cs224v_synthetic_workspace_") as temporary:
        folder = Path(temporary)
        tool_workspace = folder / "agent_workspace"
        native_workspace = folder / "ours_workspace"
        tool_workspace.mkdir()
        (tool_workspace / "answer.txt").write_text("INITIAL_SEED")
        shutil.copytree(tool_workspace, native_workspace)
        if native_edit:
            (native_workspace / "answer.txt").write_text(native_edit)
        if tool_edit:
            (tool_workspace / "answer.txt").write_text(tool_edit)
        if new_tool_file:
            (tool_workspace / "new_note.txt").write_text("NEW_TOOL_FILE")
        filename = "new_note.txt" if new_tool_file else "answer.txt"
        before = (tool_workspace / filename).read_text()
        native_before = ((native_workspace / filename).read_text()
                         if (native_workspace / filename).exists() else "ABSENT")
        # Execute only the inspected copyback loop, with paths confined to this temp folder.
        exec(code, {"__builtins__": {}, "src": native_workspace,
                    "agent_ws": tool_workspace, "shutil": shutil})
        actual = (tool_workspace / filename).read_text()
        expected = "NEW_TOOL_FILE" if new_tool_file else native_edit or tool_edit
        return {"case": case, "expected_final_value": expected,
                "tool_workspace_before_copyback": before, "native_copy_before_copyback": native_before,
                "observed_final_value": actual, "update_preserved": actual == expected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=HERE,
                        help="Use a fresh directory to preserve earlier results.")
    parser.add_argument("--source", type=Path, default=SOURCE,
                        help="Pinned public scripts/run_prototype.py, verified by SHA256.")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    filenames = ("workspace_validation.json", "workspace_validation.csv", "copyback_source_excerpt.txt")
    if any((output / name).exists() for name in filenames):
        raise SystemExit("Results already exist; use --output-dir with a fresh directory.")
    results_file = output / "workspace_validation.json"
    code, excerpt, first, last = extract_copyback(args.source)
    rows = [check_case("Task tool edits existing seeded file", tool_edit="TOOL_UPDATED", source=args.source),
            check_case("Native tools edit existing seeded file", native_edit="NATIVE_UPDATED", source=args.source),
            check_case("Task tool creates file absent from native copy", new_tool_file=True, source=args.source)]
    assert [row["update_preserved"] for row in rows] == [False, True, True]
    result = {"kind": "controlled_adapter_file_state_validation", "synthetic_fixtures": True,
              "model_api_calls": 0, "loca_agent_episodes": 0, "prototype_binary_executed": False,
              "source_commit": COMMIT, "source_file": "scripts/run_prototype.py",
              "source_sha256": hashlib.sha256(args.source.read_bytes()).hexdigest(),
              "copyback_lines": [first, last], "python": platform.python_version(), "cases": rows,
              "conclusion": "Under seed-copy semantics, the actual copyback loop can overwrite an existing-file tool update with a stale native copy.",
              "limits": "No real task failure, accuracy change, memory failure, or working prototype fix is established."}
    output.mkdir(parents=True, exist_ok=True)
    results_file.write_text(json.dumps(result, indent=2) + "\n")
    (output / "copyback_source_excerpt.txt").write_text(
        f"Partner commit {COMMIT}, scripts/run_prototype.py:{first}-{last}\n\n{excerpt}\n")
    with (output / "workspace_validation.csv").open("x", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
