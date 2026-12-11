"""Where the parts are, in world coordinates, and the static cell geometry for MoveIt."""

from __future__ import annotations

from plcwright.cell.arm import LAYOUT, Layout

BIN_SLOTS = ((-0.045, -0.045), (0.045, -0.045), (-0.045, 0.045), (0.045, 0.045))
BINS = {"bin_a": (0.45, 0.0), "bin_b": (0.0, -0.45)}

# (name, centre xyz, size xyz) - matches worlds/cell.sdf
OBSTACLES = (
    ("conveyor", (-0.45, 0.45, 0.10), (1.0, 0.16, 0.20)),
    ("end_stop", (0.04, 0.45, 0.235), (0.02, 0.16, 0.07)),
    ("bin_a_wall_px", (0.55, 0.0, 0.075), (0.01, 0.2, 0.15)),
    ("bin_a_wall_nx", (0.35, 0.0, 0.075), (0.01, 0.2, 0.15)),
    ("bin_a_wall_py", (0.45, 0.10, 0.075), (0.2, 0.01, 0.15)),
    ("bin_a_wall_ny", (0.45, -0.10, 0.075), (0.2, 0.01, 0.15)),
    ("bin_b_wall_px", (0.10, -0.45, 0.075), (0.01, 0.2, 0.15)),
    ("bin_b_wall_nx", (-0.10, -0.45, 0.075), (0.01, 0.2, 0.15)),
    ("bin_b_wall_py", (0.0, -0.35, 0.075), (0.2, 0.01, 0.15)),
    ("bin_b_wall_ny", (0.0, -0.55, 0.075), (0.2, 0.01, 0.15)),
    ("floor", (0.0, 0.0, -0.011), (3.0, 3.0, 0.02)),
)


def part_poses(state: dict, layout: Layout = LAYOUT) -> dict[int, tuple[float, float, float]]:
    """Centre of every part the plant knows about (on the belt, in the gripper, or in a bin)."""
    half = layout.part_size / 2
    out: dict[int, tuple[float, float, float]] = {}
    for pid, x, _red in state.get("parts", []):
        out[int(pid)] = (float(x), layout.belt_y, layout.belt_z + half)
    if state.get("held") is not None:
        tx, ty, tz = state.get("tip", (0.0, 0.0, 0.5))
        out[int(state["held"])] = (tx, ty, tz - half)
    for bin_name, (bx, by) in BINS.items():
        for k, pid in enumerate(state.get(bin_name, [])):
            sx, sy = BIN_SLOTS[k % len(BIN_SLOTS)]
            layer = k // len(BIN_SLOTS)
            out[int(pid)] = (bx + sx, by + sy, 0.01 + half + layer * layout.part_size)
    return out


def part_colours(state: dict) -> dict[int, bool]:
    """part id -> is red (for every part on the belt; parts never change colour)."""
    return {int(pid): bool(red) for pid, _x, red in state.get("parts", [])}
