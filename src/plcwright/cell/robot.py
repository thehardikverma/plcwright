"""Robot controller for the pick-and-place cell: job execution and the PLC handshake.

This models what an industrial robot controller exposes to a PLC over I/O:

* ``ROBOT_ENABLE`` (PLC -> robot): drives powered. Dropping it halts the arm on the spot (stop category 0).
  When it comes back the robot retracts and homes by itself, then reports READY.
* ``ROBOT_START`` + ``ROBOT_JOB`` (PLC -> robot): a rising edge of START while READY runs job 1
  (pick -> bin A) or job 2 (pick -> bin B). The job number is latched on the edge.
* ``ROBOT_READY`` / ``ROBOT_BUSY`` / ``ROBOT_DONE`` (robot -> PLC): DONE stays TRUE until the PLC drops
  START (classic four-phase handshake).
* ``ROBOT_CLEAR`` (robot -> PLC): the arm is outside the conveyor interference zone.
* ``PART_GRIPPED`` (robot -> PLC): the gripper holds a part (e.g. after an E-STOP mid-cycle). A job
  started while holding a part skips the pick and only places.

The arm itself is behind an :class:`~plcwright.cell.arm.ArmDriver`, so the same controller drives the
ideal kinematic arm in the built-in simulator and the Gazebo / MoveIt arm in the ROS 2 integration.
"""

from __future__ import annotations

import contextlib
import enum
import math
from collections.abc import Callable
from dataclasses import dataclass, field

from .arm import POSES, ArmDriver, Joints, KinematicArmDriver, PoseLibrary, fk, ik, segment_duration

GRIP_S = 0.25  # gripper close/open time
JOBS = {1: "bin_a", 2: "bin_b"}


class RobotState(str, enum.Enum):
    DISABLED = "DISABLED"
    HOMING = "HOMING"
    READY = "READY"
    RUNNING = "RUNNING"
    DONE = "DONE"


@dataclass
class _Step:
    kind: str  # "move", "grip", "release"
    pose: Joints | None = None
    label: str = ""


@dataclass
class RobotStats:
    jobs_started: int = 0
    jobs_done: int = 0
    picks: int = 0
    missed_picks: int = 0
    places: int = 0
    aborted: int = 0
    rejected_starts: list[str] = field(default_factory=list)


class RobotController:
    def __init__(
        self,
        driver: ArmDriver | None = None,
        poses: PoseLibrary = POSES,
        on_grip: Callable[[], bool] | None = None,
        on_release: Callable[[int], None] | None = None,
    ):
        self.driver: ArmDriver = driver or KinematicArmDriver(poses["home"])
        self.poses = poses
        self.on_grip = on_grip or (lambda: True)
        self.on_release = on_release or (lambda job: None)
        self.state = RobotState.DISABLED
        self.holding = False
        self.job = 0
        self.stats = RobotStats()
        self._steps: list[_Step] = []
        self._dwell = 0.0
        self._prev_start = False
        self._prev_enable = False
        self.last_step = ""

    # ------------------------------------------------------------ PLC-facing signals
    @property
    def ready(self) -> bool:
        return self.state is RobotState.READY

    @property
    def busy(self) -> bool:
        return self.state in (RobotState.RUNNING, RobotState.HOMING)

    @property
    def done(self) -> bool:
        return self.state is RobotState.DONE

    @property
    def clear(self) -> bool:
        return not self.poses.in_pick_zone(self.driver.positions())

    def signals(self) -> dict[str, bool]:
        return {
            "ROBOT_READY": self.ready,
            "ROBOT_BUSY": self.busy,
            "ROBOT_DONE": self.done,
            "ROBOT_CLEAR": self.clear,
            "PART_GRIPPED": self.holding,
        }

    def tip(self) -> tuple[float, float, float]:
        return fk(self.driver.positions(), self.poses.geometry)

    # ------------------------------------------------------------ cycle
    def step(self, enable: bool, start: bool, job: int, dt_s: float) -> None:
        start_edge = start and not self._prev_start
        enable_edge = enable and not self._prev_enable
        self._prev_start, self._prev_enable = start, enable

        if not enable:
            if self.state in (RobotState.RUNNING, RobotState.HOMING):
                self.stats.aborted += 1
            if self.state is not RobotState.DISABLED:
                self.driver.halt()
                self._steps, self._dwell = [], 0.0
                self.state = RobotState.DISABLED
            self.driver.update(dt_s)
            return

        if enable_edge or self.state is RobotState.DISABLED:
            self._steps = self._homing_steps()
            self.state = RobotState.HOMING
            self._start_next()

        if self.state is RobotState.READY and start_edge:
            target = JOBS.get(int(job))
            if target is None:
                self.stats.rejected_starts.append(f"invalid job number {job}")
            else:
                self.job = int(job)
                self.stats.jobs_started += 1
                self._steps = self._job_steps(target)
                self.state = RobotState.RUNNING
                self._start_next()
        elif self.state is RobotState.DONE and not start:
            self.state = RobotState.READY

        self.driver.update(dt_s)
        self._advance(dt_s)

    # ------------------------------------------------------------ internals
    def _homing_steps(self) -> list[_Step]:
        x, y, z = self.tip()
        steps: list[_Step] = []
        if z < 0.45:  # retract vertically first so homing never sweeps through the cell
            with contextlib.suppress(ValueError):  # unreachable straight up: home directly
                steps.append(_Step("move", ik(x, y, 0.45, self.poses.geometry), "retract"))
        steps.append(_Step("move", self.poses["home"], "home"))
        return steps

    def _job_steps(self, target: str) -> list[_Step]:
        p = self.poses
        steps: list[_Step] = []
        if not self.holding:
            steps += [
                _Step("move", p["above_pick"], "approach pick"),
                _Step("move", p["pick"], "pick"),
                _Step("grip", label="close gripper"),
                _Step("move", p["above_pick"], "retract from pick"),
            ]
        steps += [
            _Step("move", p[f"above_{target}"], f"approach {target}"),
            _Step("move", p[target], f"place {target}"),
            _Step("release", label="open gripper"),
            _Step("move", p[f"above_{target}"], f"retract from {target}"),
            _Step("move", p["home"], "home"),
        ]
        return steps

    def _start_next(self) -> None:
        while self._steps:
            s = self._steps[0]
            self.last_step = s.label
            if s.kind == "move":
                assert s.pose is not None
                q = self.driver.positions()
                if max(abs(a - b) for a, b in zip(q, s.pose)) < 1e-4:
                    self._steps.pop(0)
                    continue
                self.driver.move_to(s.pose, segment_duration(q, s.pose, self.poses.geometry))
            else:
                self._dwell = GRIP_S
            return

    def _advance(self, dt_s: float) -> None:
        if self.state not in (RobotState.RUNNING, RobotState.HOMING):
            return
        if self._steps:
            s = self._steps[0]
            if s.kind == "move":
                if not self.driver.at_target():
                    return
            else:
                self._dwell -= dt_s
                if self._dwell > 1e-9:
                    return
                if s.kind == "grip":
                    got = self.on_grip()
                    self.holding = got
                    if got:
                        self.stats.picks += 1
                    else:
                        self.stats.missed_picks += 1
                elif s.kind == "release":
                    if self.holding:
                        self.on_release(self.job)
                        self.stats.places += 1
                    self.holding = False
            self._steps.pop(0)
            self._start_next()
        if not self._steps:
            if self.state is RobotState.HOMING:
                self.state = RobotState.READY
            else:
                self.stats.jobs_done += 1
                self.state = RobotState.DONE


def joint_distance(a: Joints, b: Joints) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))
