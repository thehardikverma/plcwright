"""Kinematics, named poses and motion drivers for the cell's 4-axis arm.

Joint layout (matches ``integrations/ros2/.../urdf/cell.urdf.xacro``)::

    joint_1  base yaw          about +Z
    joint_2  shoulder pitch    about +Y   (0 = upper arm vertical)
    joint_3  elbow pitch       about +Y   (0 = forearm in line with the upper arm)
    joint_4  wrist pitch       about +Y   (keeps the tool pointing straight down)

All lengths are metres, all angles radians. The arm base sits at the world origin.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

Joints = tuple[float, float, float, float]


@dataclass(frozen=True)
class ArmGeometry:
    shoulder_z: float = 0.25  # base plate to shoulder axis
    upper_arm: float = 0.30
    forearm: float = 0.30
    tool: float = 0.10  # wrist axis to the gripper tip
    max_velocity: Joints = (3.0, 2.4, 2.8, 3.5)  # rad/s per joint
    limits: tuple[tuple[float, float], ...] = (
        (-math.pi, math.pi),
        (-1.9, 1.9),
        (-2.6, 2.6),
        (-2.8, 2.8),
    )


ARM = ArmGeometry()


def fk(q: Sequence[float], g: ArmGeometry = ARM) -> tuple[float, float, float]:
    """Gripper-tip position (x, y, z) for joint angles ``q``."""
    a1 = q[1]
    a2 = q[1] + q[2]
    a3 = q[1] + q[2] + q[3]
    r = g.upper_arm * math.sin(a1) + g.forearm * math.sin(a2) + g.tool * math.sin(a3)
    z = g.shoulder_z + g.upper_arm * math.cos(a1) + g.forearm * math.cos(a2) + g.tool * math.cos(a3)
    return (r * math.cos(q[0]), r * math.sin(q[0]), z)


def ik(x: float, y: float, z: float, g: ArmGeometry = ARM) -> Joints:
    """Elbow-up joint solution that puts the gripper tip at (x, y, z) pointing straight down.

    Raises ``ValueError`` when the point is out of reach or outside the joint limits."""
    yaw = math.atan2(y, x)
    r = math.hypot(x, y)
    dr, dz = r, z + g.tool - g.shoulder_z  # wrist target relative to the shoulder
    d = (dr * dr + dz * dz - g.upper_arm**2 - g.forearm**2) / (2 * g.upper_arm * g.forearm)
    if not -1.0 <= d <= 1.0:
        raise ValueError(f"point ({x:.3f}, {y:.3f}, {z:.3f}) is out of reach")
    q2 = math.acos(d)
    q1 = math.atan2(dr, dz) - math.atan2(g.forearm * math.sin(q2), g.upper_arm + g.forearm * math.cos(q2))
    q3 = math.pi - q1 - q2
    q = (yaw, q1, q2, q3)
    for i, (v, (lo, hi)) in enumerate(zip(q, g.limits)):
        if not lo <= v <= hi:
            raise ValueError(f"joint_{i + 1} = {v:.3f} rad is outside its limits [{lo}, {hi}]")
    return q


# ------------------------------------------------------------------ cell layout
@dataclass(frozen=True)
class Layout:
    """Where things are in the cell (world frame = arm base)."""

    pick: tuple[float, float, float] = (0.0, 0.45, 0.26)  # gripper tip at the top of a part at the end stop
    bin_a: tuple[float, float, float] = (0.45, 0.0, 0.30)  # release point above bin A (good parts)
    bin_b: tuple[float, float, float] = (0.0, -0.45, 0.30)  # release point above bin B (red parts)
    approach: float = 0.16  # vertical approach / retract distance
    home: tuple[float, float, float] = (0.30, 0.0, 0.55)
    belt_z: float = 0.20  # belt surface height
    belt_y: float = 0.45  # belt centre line
    belt_start_x: float = -0.90  # infeed end (parts are placed here)
    belt_stop_x: float = 0.0  # end stop: part centre position at the pick point
    part_size: float = 0.06  # cube edge
    zone_radius: float = 0.14  # horizontal radius of the conveyor interference zone around the pick point
    zone_height: float = 0.50  # tip below this height near the pick point = robot is in the zone


LAYOUT = Layout()


def _up(p: tuple[float, float, float], dz: float) -> tuple[float, float, float]:
    return (p[0], p[1], p[2] + dz)


@dataclass(frozen=True)
class PoseLibrary:
    """Named joint-space poses, computed once from the layout with the analytic IK."""

    layout: Layout = LAYOUT
    geometry: ArmGeometry = ARM
    poses: dict[str, Joints] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        lay, g = self.layout, self.geometry
        p = {
            "home": ik(*lay.home, g=g),
            "above_pick": ik(*_up(lay.pick, lay.approach), g=g),
            "pick": ik(*lay.pick, g=g),
            "above_bin_a": ik(*_up(lay.bin_a, lay.approach), g=g),
            "bin_a": ik(*lay.bin_a, g=g),
            "above_bin_b": ik(*_up(lay.bin_b, lay.approach), g=g),
            "bin_b": ik(*lay.bin_b, g=g),
        }
        object.__setattr__(self, "poses", p)

    def __getitem__(self, name: str) -> Joints:
        return self.poses[name]

    def in_pick_zone(self, q: Sequence[float]) -> bool:
        x, y, z = fk(q, self.geometry)
        px, py, _ = self.layout.pick
        return math.hypot(x - px, y - py) <= self.layout.zone_radius and z <= self.layout.zone_height


POSES = PoseLibrary()
HOME: Joints = POSES["home"]


def segment_duration(a: Sequence[float], b: Sequence[float], g: ArmGeometry = ARM, minimum: float = 0.15) -> float:
    """Time for a synchronised joint move from a to b (slowest joint at its max velocity, S-curve)."""
    t = max(abs(bj - aj) / v for aj, bj, v in zip(a, b, g.max_velocity))
    return max(minimum, 1.5 * t)  # 1.5: peak/average velocity ratio of the cosine profile


def interpolate(a: Sequence[float], b: Sequence[float], s: float) -> Joints:
    """Cosine (zero start/end velocity) interpolation, s in [0, 1]."""
    s = min(1.0, max(0.0, s))
    k = (1 - math.cos(math.pi * s)) / 2
    q = tuple(aj + (bj - aj) * k for aj, bj in zip(a, b))
    return (q[0], q[1], q[2], q[3])


# ------------------------------------------------------------------ drivers
class ArmDriver(Protocol):
    """What the robot controller needs from "the arm": the kinematic model here, Gazebo + ros2_control
    or MoveIt in the ROS 2 integration, or a real arm later."""

    def positions(self) -> Joints: ...

    def move_to(self, target: Joints, duration_s: float) -> None: ...

    def halt(self) -> None: ...

    def update(self, dt_s: float) -> None: ...

    def at_target(self) -> bool: ...


class KinematicArmDriver:
    """Ideal joint-space arm: follows a cosine profile and stops dead on ``halt()``."""

    def __init__(self, start: Joints = HOME, tolerance: float = 1e-3):
        self._q: Joints = start
        self._from: Joints = start
        self._to: Joints = start
        self._t = 0.0
        self._dur = 0.0
        self.tolerance = tolerance

    def positions(self) -> Joints:
        return self._q

    def move_to(self, target: Joints, duration_s: float) -> None:
        self._from, self._to, self._t, self._dur = self._q, tuple(target), 0.0, max(1e-6, duration_s)  # type: ignore[assignment]

    def halt(self) -> None:
        self._from = self._to = self._q
        self._t = self._dur = 0.0

    def update(self, dt_s: float) -> None:
        if self._dur <= 0:
            return
        self._t = min(self._dur, self._t + dt_s)
        self._q = interpolate(self._from, self._to, self._t / self._dur)
        if self._t >= self._dur:
            self._q, self._dur = self._to, 0.0

    def at_target(self) -> bool:
        return self._dur <= 0 and max(abs(a - b) for a, b in zip(self._q, self._to)) <= self.tolerance
