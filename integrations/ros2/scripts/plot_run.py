#!/usr/bin/env python3
"""Plot a cell run (trajectory.csv from result_dir) into one PNG: top view of the gripper path over the
cell layout, joint angles over time, and the PLC <-> robot handshake as a timing diagram.

    python3 scripts/plot_run.py RESULT_DIR [-o run.png] [--title TEXT]
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

SIGNALS = [
    "START_PB", "E_STOP", "PART_AT_PICK", "PART_RED", "CONVEYOR", "ROBOT_ENABLE",
    "ROBOT_START", "ROBOT_READY", "ROBOT_BUSY", "ROBOT_DONE", "ROBOT_CLEAR", "PART_GRIPPED",
]  # fmt: skip
JOINTS = ["joint_1", "joint_2", "joint_3", "joint_4"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("result_dir")
    ap.add_argument("-o", "--output")
    ap.add_argument("--title")
    a = ap.parse_args()
    d = Path(a.result_dir)
    rows = list(csv.DictReader((d / "trajectory.csv").open()))
    res = json.loads((d / "result.json").read_text()) if (d / "result.json").is_file() else {}
    t = [float(r["t_s"]) for r in rows]

    fig = plt.figure(figsize=(15, 8.5), dpi=110)
    gs = fig.add_gridspec(2, 2, width_ratios=[1, 1.5], height_ratios=[1, 1.25])
    ax = fig.add_subplot(gs[:, 0])
    ax.set_title("Top view: gripper path over the cell")
    ax.add_patch(Rectangle((-0.95, 0.38), 1.0, 0.14, color="0.2", alpha=0.85, label="infeed conveyor"))
    ax.add_patch(Rectangle((0.35, -0.10), 0.2, 0.2, fill=False, ec="tab:green", lw=2, label="bin A (grey)"))
    ax.add_patch(Rectangle((-0.10, -0.55), 0.2, 0.2, fill=False, ec="tab:red", lw=2, label="bin B (red)"))
    ax.add_patch(plt.Circle((0, 0), 0.09, color="tab:orange", alpha=0.6, label="arm base"))
    x = [float(r["tip_x"]) for r in rows]
    y = [float(r["tip_y"]) for r in rows]
    z = [float(r["tip_z"]) for r in rows]
    sc = ax.scatter(x, y, c=z, s=3, cmap="viridis")
    fig.colorbar(sc, ax=ax, fraction=0.035, label="tip height z [m]")
    ax.set_xlim(-1.0, 0.7)
    ax.set_ylim(-0.7, 0.7)
    ax.set_aspect("equal")
    ax.set_xlabel("x [m]")
    ax.set_ylabel("y [m]")
    ax.legend(loc="lower left", fontsize=8)

    aj = fig.add_subplot(gs[0, 1])
    for j in JOINTS:
        aj.plot(t, [float(r[j]) for r in rows], label=j, lw=1.2)
    aj.set_ylabel("joint angle [rad]")
    aj.set_title("Arm joints (as measured by the motion backend)")
    aj.legend(loc="upper right", fontsize=8, ncol=4)
    aj.grid(alpha=0.3)

    ah = fig.add_subplot(gs[1, 1], sharex=aj)
    sigs = [s for s in SIGNALS if s in rows[0]]
    for i, s in enumerate(sigs):
        v = [int(r[s] or 0) for r in rows]
        base = (len(sigs) - 1 - i) * 1.5
        ah.fill_between(t, base, [base + 0.9 * b for b in v], step="post", alpha=0.75)
    ah.set_yticks([(len(sigs) - 1 - i) * 1.5 + 0.45 for i in range(len(sigs))])
    ah.set_yticklabels(sigs, fontsize=8)
    ah.set_xlabel("machine time [s]")
    ah.set_title("PLC I/O over Modbus TCP (inputs from the cell, outputs from the PLC)")
    ah.grid(alpha=0.25, axis="x")

    run = res.get("run", {})
    verdict = ("PASS" if res.get("passed") else "FAIL") if res else ""
    title = a.title or (
        f"PLCwright 3D cell - {res.get('title', '')} - {verdict} - motion: {run.get('motion_backend', '?')}"
        f"{' + Gazebo' if run.get('gazebo_parts') else ''} - RTF {run.get('real_time_factor', '?')}"
    )
    fig.suptitle(title, fontsize=13, fontweight="bold")
    fig.tight_layout()
    out = Path(a.output) if a.output else d / "run.png"
    fig.savefig(out)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
