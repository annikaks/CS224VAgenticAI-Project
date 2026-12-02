"""Plot saved study outcomes. Missing cells remain visible; no model calls."""

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


LABELS = {"react32": "ReAct 32K", "clearing32": "Clearing 32K",
          "checkpoint32": "Checkpoint prompt 32K", "react64": "ReAct 64K\n(resource control)"}
ORDER = ["react32", "clearing32", "checkpoint32", "react64"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Choose a new output folder to preserve earlier figures.")
    data = json.loads(args.summary.read_text())
    conditions = {row["condition"]: row for row in data["conditions"]}
    assert data["planned_cells"] == 12
    assert all(conditions[name]["planned"] == 3 for name in ORDER)
    figure, axis = plt.subplots(figsize=(9, 4.6))
    figure.patch.set_facecolor("white")
    left = [0] * len(ORDER)
    for field, label, color in [("passes", "Passed final-state check", "#43836B"),
                                ("failures", "Failed final-state check", "#BF655D"),
                                ("unknown_or_excluded", "Unknown / excluded", "#CED5DC")]:
        values = [conditions[name][field] for name in ORDER]
        axis.barh(range(4), values, left=left, height=0.55, color=color, label=label)
        for index, value in enumerate(values):
            if value:
                axis.text(left[index] + value / 2, index, str(value), ha="center", va="center",
                          color="white" if field != "unknown_or_excluded" else "#15324A", weight="bold", fontsize=12)
            left[index] += value
    axis.set_yticks(range(4), [LABELS[name] for name in ORDER], fontsize=11)
    axis.invert_yaxis()
    axis.set_xlim(0, 3)
    axis.set_xticks([0, 1, 2, 3])
    axis.set_xlabel("Task instances (3 planned per condition)", fontsize=10)
    axis.tick_params(axis="both", length=0)
    for side in ["top", "right", "left"]:
        axis.spines[side].set_visible(False)
    axis.spines["bottom"].set_color("#CED5DC")
    complete = data["scored_cells"] == 12 and data["unknown_or_excluded_cells"] == 0
    title = "Final budgeted task outcomes" if complete else f"Interim outcomes: {data['scored_cells']}/12 cells scored"
    figure.suptitle(title, x=0.04, ha="left", fontsize=17, weight="bold", color="#15324A")
    axis.legend(loc="upper left", bbox_to_anchor=(-0.32, -0.18), frameon=False, ncol=3, fontsize=9)
    figure.text(0.04, 0.025, "One Canvas task family; new environment seeds 123, 224, 321. Same model, 20-request cap,\n"
                "and 20-second pacing. Scores are official checks of final state; completion is reported separately.",
                fontsize=8.5, color="#50606D", linespacing=1.4)
    figure.subplots_adjust(left=0.28, right=0.96, top=0.84, bottom=0.26)
    args.out.mkdir(parents=True)
    figure.savefig(args.out / "budgeted_outcomes.png", dpi=220)
    figure.savefig(args.out / "budgeted_outcomes.svg")
    plt.close(figure)
    print("Saved figures from", args.summary)


if __name__ == "__main__":
    main()
