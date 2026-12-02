"""Read-only file comparison before prototype copyback. No model calls."""

import argparse
import hashlib
import json
import os
from pathlib import Path


def file_hashes(folder):
    """Hash ordinary files; skip prototype-only folders and symbolic links."""
    folder = Path(folder)
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError(f"Expected an ordinary directory: {folder}")
    hashes, skipped = {}, []
    def stop_on_read_error(error):
        raise error
    for current, directories, files in os.walk(folder, followlinks=False, onerror=stop_on_read_error):
        current = Path(current)
        # The adapter excludes these top-level folders from its copyback.
        if current == folder:
            directories[:] = [name for name in directories if name not in {"data_structures", "trace"}]
        for name in list(directories):
            path = current / name
            if path.is_symlink():
                skipped.append(path.relative_to(folder).as_posix())
                directories.remove(name)
        for name in files:
            path = current / name
            relative = path.relative_to(folder).as_posix()
            if path.is_symlink():
                skipped.append(relative)
                continue
            hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes, sorted(skipped)


def compare_workspaces(native_workspace, tool_workspace):
    native, native_skipped = file_hashes(native_workspace)
    tools, tool_skipped = file_hashes(tool_workspace)
    common = set(native) & set(tools)
    return {
        "kind": "read_only_workspace_snapshot_check",
        "model_calls": 0,
        "divergent_common_files": sorted(name for name in common if native[name] != tools[name]),
        "matching_common_file_count": sum(native[name] == tools[name] for name in common),
        "native_only_files": sorted(set(native) - set(tools)),
        "tool_only_files": sorted(set(tools) - set(native)),
        "skipped_native_symlinks": native_skipped,
        "skipped_tool_symlinks": tool_skipped,
        "interpretation": "Different common files need review; this does not determine which copy is correct.",
        "limit": "One final snapshot cannot establish shared state during execution or benchmark success.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native_workspace", type=Path, help="Prototype ours_run/workspace directory")
    parser.add_argument("tool_workspace", type=Path, help="LOCA agent_workspace used by MCP tools")
    args = parser.parse_args()
    try:
        report = compare_workspaces(args.native_workspace, args.tool_workspace)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Check failed: {error}\n")
    print(json.dumps(report, indent=2))
    # Newly created files can be legitimate; only differing common files trigger 1.
    return 1 if report["divergent_common_files"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
