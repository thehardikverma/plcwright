"""Pick-and-place cell: infeed conveyor + 4-axis robot arm + two bins (the stage-2 3D cell).

The PLC orchestrates the cell the way real cells are wired: it runs the conveyor, and it talks to the
robot controller through a handshake (ENABLE, START + JOB number, READY / BUSY / DONE, CLEAR). The same
cell model backs the 3D digital twin in ``integrations/ros2`` (Gazebo + ros2_control + MoveIt 2).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..cell.arm import LAYOUT, POSES, ArmDriver, Layout
from ..cell.robot import RobotController
from ..sim.core import PlantEvent, Press, Scenario, Set, Trace, all_off_within, fmt_t, stays
from ..st import ast as A
from .base import ESTOP, OUT, RESET, SENSOR, START, STOP, Binding, Plant, Station
from .common import ONE_SCAN, SCAN, custom, has, standard_suite

BELT_SPEED = 0.25  # m/s
STOP_WINDOW_MS = 250  # stopping time allowed after E-STOP before the arm must be still (stop category 0)
STOP_TOLERANCE_RAD = 0.005


@dataclass
class Part:
    id: int
    x: float  # centre position along the belt (world x)
    red: bool = False


class PickPlacePlant(Plant):
    """Conveyor with an accumulating end stop, and the robot controller with an ideal arm."""

    def __init__(self, layout: Layout = LAYOUT, driver_factory: Callable[[], ArmDriver] | None = None):
        """``driver_factory`` builds the arm driver on every reset (default: the ideal kinematic arm).
        The ROS 2 digital twin passes one that drives ros2_control / MoveIt instead."""
        self.layout = layout
        self.driver_factory = driver_factory
        self.reset()

    def reset(self, **kwargs: Any) -> None:
        self.parts: list[Part] = []
        self.next_id = 1
        self.bin_a: list[tuple[int, bool]] = []
        self.bin_b: list[tuple[int, bool]] = []
        self.held: Part | None = None
        self.conveyor = False
        self.belt_m = 0.0
        self.zone_violations = 0  # scans where the belt moved while the arm was in the pick zone
        self.first_violation_ms: int | None = None
        self.t_ms = 0
        driver = self.driver_factory() if self.driver_factory else None
        self.robot = RobotController(driver, on_grip=self._grip, on_release=self._release)

    # -- plant events ----------------------------------------------------------------
    def event(self, name: str, **kw: Any) -> str:
        if name == "part":
            lay = self.layout
            x = lay.belt_start_x
            if self.parts and self.parts[-1].x - x < lay.part_size:
                return "infeed blocked: part not placed (belt is full)"
            p = Part(self.next_id, x, bool(kw.get("red", False)))
            self.next_id += 1
            self.parts.append(p)
            return f"{'red' if p.red else 'grey'} part #{p.id} placed on the conveyor"
        return super().event(name, **kw)

    # -- robot callbacks ---------------------------------------------------------------
    def part_at_pick(self) -> Part | None:
        lay = self.layout
        for p in self.parts:
            if p.x >= lay.belt_stop_x - 0.005:
                return p
        return None

    def _grip(self) -> bool:
        p = self.part_at_pick()
        if p is None:
            return False
        self.parts.remove(p)
        self.held = p
        return True

    def _release(self, job: int) -> None:
        if self.held is None:
            return
        (self.bin_a if job == 1 else self.bin_b).append((self.held.id, self.held.red))
        self.held = None

    # -- Plant API ---------------------------------------------------------------------
    def sensors(self) -> dict:
        p = self.part_at_pick()
        return {"PART_AT_PICK": p is not None, "PART_RED": bool(p and p.red), **self.robot.signals()}

    def step(self, outputs: dict, dt_ms: int) -> None:
        self.t_ms += dt_ms
        self.conveyor = bool(outputs.get("CONVEYOR"))
        if self.conveyor:
            if not self.robot.clear:
                self.zone_violations += 1
                if self.first_violation_ms is None:
                    self.first_violation_ms = self.t_ms - dt_ms
            d = BELT_SPEED * dt_ms / 1000
            self.belt_m += d
            limit = self.layout.belt_stop_x
            for p in self.parts:  # front (oldest) part first; the others accumulate behind it
                p.x = min(p.x + d, limit)
                limit = p.x - self.layout.part_size
        self.robot.step(
            bool(outputs.get("ROBOT_ENABLE")),
            bool(outputs.get("ROBOT_START")),
            int(outputs.get("ROBOT_JOB") or 0),
            dt_ms / 1000,
        )

    def state(self) -> dict:
        r = self.robot
        return {
            "parts": [[p.id, round(p.x, 3), p.red] for p in self.parts],
            "held": self.held.id if self.held else None,
            "bin_a": [i for i, _ in self.bin_a],
            "bin_b": [i for i, _ in self.bin_b],
            "red_ids": sorted([i for i, red in self.bin_a + self.bin_b if red] + self._red_on_belt()),
            "robot": r.state.value,
            "robot_step": r.last_step,
            "joints": [round(q, 4) for q in r.driver.positions()],
            "tip": [round(v, 3) for v in r.tip()],
            "missed_picks": r.stats.missed_picks,
            "jobs_done": r.stats.jobs_done,
            "aborted": r.stats.aborted,
            "rejected_starts": list(r.stats.rejected_starts),
            "zone_violations": self.zone_violations,
            "first_violation_ms": self.first_violation_ms,
            "belt_m": round(self.belt_m, 3),
        }

    def _red_on_belt(self) -> list[int]:
        ids = [p.id for p in self.parts if p.red]
        if self.held and self.held.red:
            ids.append(self.held.id)
        return ids


class PickPlaceStation(Station):
    id = "pick_place"
    title = "Pick-and-place robot cell"
    summary = (
        "Infeed conveyor (0.25 m/s) with an end stop, a photo-eye (PART_AT_PICK) and a colour sensor "
        "(PART_RED) at the pick position, and a 4-axis robot arm with a gripper. The PLC runs the "
        "conveyor and commands the robot controller through a handshake: ROBOT_ENABLE, ROBOT_JOB "
        "(1 = pick and place into bin A, 2 = pick and place into bin B) and a ROBOT_START request; the "
        "robot answers ROBOT_READY / ROBOT_BUSY / ROBOT_DONE and ROBOT_CLEAR (arm outside the conveyor "
        "zone). Grey parts go to bin A, red parts to bin B. This is the 3D Gazebo cell of the ROS 2 "
        "integration."
    )
    keywords = ("robot", "arm", "pick", "place", "gripper", "cell", "bin", "sorting robot", "cobot", "handshake")
    inputs = [
        START,
        STOP,
        ESTOP,
        RESET,
        SENSOR(
            "PART_AT_PICK",
            "TRUE while a part sits at the conveyor end stop (pick position)",
            ("PART_PRESENT", "PART_SENSOR", "PICK_SENSOR", "PART_DETECTED"),
        ),
        SENSOR("PART_RED", "TRUE while the part at the pick position is red", ("RED_PART", "COLOR_RED", "COLOUR_RED")),
        SENSOR("ROBOT_READY", "robot is enabled, homed and idle: a ROBOT_START edge runs a job", ("RB_READY",)),
        SENSOR("ROBOT_BUSY", "robot is running a job or homing", ("RB_BUSY",)),
        SENSOR("ROBOT_DONE", "job finished; stays TRUE until ROBOT_START goes FALSE", ("RB_DONE", "JOB_DONE")),
        SENSOR(
            "ROBOT_CLEAR",
            "arm is outside the conveyor interference zone (safe to move the belt)",
            ("RB_CLEAR", "ZONE_CLEAR", "ROBOT_OUT_OF_ZONE"),
            default=True,
        ),
        SENSOR("PART_GRIPPED", "the gripper holds a part", ("GRIPPER_HOLDING", "PART_IN_GRIPPER")),
    ]
    outputs = [
        OUT(
            "CONVEYOR",
            "infeed conveyor motor",
            ("CONVEYOR_MOTOR", "INFEED_MOTOR", "BELT_MOTOR", "CONVEYOR_RUN", "MOTOR"),
        ),
        OUT("ROBOT_ENABLE", "robot drives enabled; FALSE halts the arm immediately", ("RB_ENABLE", "ROBOT_ON")),
        OUT("ROBOT_START", "job request; the robot starts on the rising edge while READY", ("RB_START", "START_JOB")),
        OUT("ROBOT_JOB", "job number latched on the START edge: 1 = bin A, 2 = bin B", ("RB_JOB", "JOB_NO"), "INT"),
        OUT("RUN_LAMP", "green 'cell running' lamp", ("RUN_LIGHT", "GREEN_LAMP")),
        OUT("FAULT_LAMP", "red fault/e-stop lamp", ("FAULT_LIGHT", "ALARM_LAMP", "RED_LAMP")),
        OUT("PART_COUNT", "number of parts placed", ("COUNT", "PARTS_DONE", "PART_CNT"), "INT"),
    ]
    safe_outputs = ("CONVEYOR", "ROBOT_ENABLE", "ROBOT_START")
    run_outputs = ("CONVEYOR",)
    prompt_notes = (
        "Write a sequencer (CASE on an INT step). Run CONVEYOR only while the cell is running, no part is "
        "at the pick position and ROBOT_CLEAR is TRUE (never move the belt while the arm is in the zone). "
        "When a part is at the pick position and ROBOT_READY: set ROBOT_JOB := 2 for a red part (PART_RED) "
        "or 1 otherwise, then hold ROBOT_START TRUE until ROBOT_DONE, then drop ROBOT_START and wait for "
        "ROBOT_DONE to go FALSE (handshake). ROBOT_ENABLE must be FALSE while E_STOP is active; after an "
        "E-STOP the robot re-homes by itself once enabled again, and if PART_GRIPPED is TRUE start a job "
        "with the last job number to place the held part. STOP stops the conveyor at once but may let the "
        "robot finish its current job."
    )

    def make_plant(self) -> Plant:
        return PickPlacePlant()

    def scenarios(self, program: A.Program, binding: Binding, task: str = "") -> list[Scenario]:
        out = standard_suite(self, binding, "CONVEYOR")
        if has(binding, "CONVEYOR", "START_PB", "PART_AT_PICK", "ROBOT_START", "ROBOT_DONE", "ROBOT_ENABLE"):
            out.append(_pick_cycle(binding))
            if has(binding, "E_STOP"):
                out.append(_estop_mid_cycle(binding))
        return out


# ------------------------------------------------------------------ scenarios
KINDS = (False, True, False, True)  # grey, red, grey, red


def _sorted_ok(tr: Trace, n: int, red: set[int]) -> tuple[bool, str]:
    p = tr.last_plant()
    a, b = set(p.get("bin_a", [])), set(p.get("bin_b", [])) if p else set()
    want_a = {i for i in range(1, n + 1) if i not in red}
    ok = a == want_a and b == red
    return ok, f"bin A {sorted(a)} (expected {sorted(want_a)}), bin B {sorted(b)} (expected {sorted(red)})"


def _no_zone_violation(tr: Trace) -> tuple[bool, str]:
    p = tr.last_plant()
    n = p.get("zone_violations", 0)
    if not n:
        return True, "belt never moved while the arm was in the pick zone"
    return (
        False,
        f"belt moved with the arm in the pick zone for {n * SCAN} ms (first at {fmt_t(p['first_violation_ms'])})",
    )


def _no_missed(tr: Trace) -> tuple[bool, str]:
    p = tr.last_plant()
    m, rej = p.get("missed_picks", 0), p.get("rejected_starts", [])
    if m or rej:
        return False, f"{m} empty pick(s); rejected starts: {rej or 'none'}"
    return True, "every job picked a part"


def _pick_cycle(binding: Binding) -> Scenario:
    events: list = [Press(300, "START_PB")]
    events += [PlantEvent(500 + i * 4000, "part", {"red": red}) for i, red in enumerate(KINDS)]
    red = {i + 1 for i, k in enumerate(KINDS) if k}
    total = 500 + len(KINDS) * 4000 + 20000  # room for slower motion stacks (MoveIt + Gazebo: ~6.5 s per job)
    checks = [
        custom("every grey part in bin A, every red part in bin B", lambda tr: _sorted_ok(tr, len(KINDS), red)),
        custom("conveyor never moves while the arm is in the pick zone", _no_zone_violation),
        custom("no empty picks or rejected robot starts", _no_missed),
        custom(
            "robot ends homed and idle",
            lambda tr: (
                tr.last_plant().get("robot") == "READY" and tr.last_plant().get("held") is None,
                f"robot {tr.last_plant().get('robot')}, holding {tr.last_plant().get('held')}",
            ),
        ),
    ]
    if has(binding, "PART_COUNT"):
        checks.append(
            custom(
                f"PART_COUNT reaches {len(KINDS)}",
                lambda tr: (
                    tr.value("PART_COUNT", tr.times[-1]) == len(KINDS),
                    f"PART_COUNT = {tr.value('PART_COUNT', tr.times[-1])}",
                ),
            )
        )
    return Scenario(
        "pick_cycle",
        "Pick and sort 4 parts",
        "START, then grey, red, grey and red parts arrive every 4 s. The robot must pick each part at the "
        "end stop and drop grey parts in bin A and red parts in bin B, without the belt moving while the "
        "arm is in the conveyor zone.",
        total,
        events,
        checks,
    )


def _estop_mid_cycle(binding: Binding) -> Scenario:
    t_part, t_e, t_rel, t_reset, t_restart = 500, 5600, 6600, 7000, 7600
    total = 17000

    def frozen(tr: Trace) -> tuple[bool, str]:
        # A category-0 stop: after a short stopping window the arm must not move any more. The ideal
        # kinematic arm stops instantly; a simulated or real arm needs a few tens of milliseconds.
        i0 = tr.index_at(t_e + STOP_WINDOW_MS)
        i1 = tr.index_at(t_rel)
        if i0 < 0 or i1 <= i0:
            return False, "no trace"
        j = [tr.plant[i]["joints"] for i in range(i0, i1 + 1)]
        moved = max(max(abs(a - b) for a, b in zip(q, j[0])) for q in j)
        busy_at_e = tr.plant[tr.index_at(t_e)]["robot"]
        return (
            moved < STOP_TOLERANCE_RAD,
            f"robot was {busy_at_e} at the E-STOP; moved {moved:.4f} rad while E-STOP was active",
        )

    def recovers(tr: Trace) -> tuple[bool, str]:
        p = tr.last_plant()
        ok = p.get("bin_a") == [1] and not p.get("bin_b") and p.get("held") is None and not p.get("parts")
        return ok, f"bin A {p.get('bin_a')}, bin B {p.get('bin_b')}, held {p.get('held')}, on belt {p.get('parts')}"

    checks = [
        all_off_within(
            [s for s in ("CONVEYOR", "ROBOT_ENABLE", "ROBOT_START") if s in binding.mapped],
            t_e,
            ONE_SCAN,
            "E-STOP drops CONVEYOR, ROBOT_ENABLE and ROBOT_START within one scan",
        ),
        custom("the arm stops dead while E-STOP is active", frozen),
        stays("ROBOT_ENABLE", False, t_e + ONE_SCAN, t_restart - SCAN, "robot is not re-enabled before START"),
        custom("after restart the interrupted part still ends up in bin A", recovers),
        custom("conveyor never moves while the arm is in the pick zone", _no_zone_violation),
    ]
    return Scenario(
        "estop_mid_cycle",
        "E-STOP during a robot move",
        f"A grey part arrives, the robot starts its job and E-STOP is hit at {fmt_t(t_e)} while the arm is "
        f"moving. E-STOP is released at {fmt_t(t_rel)}"
        + (f", RESET pressed at {fmt_t(t_reset)}" if has(binding, "RESET_PB") else "")
        + f" and START pressed at {fmt_t(t_restart)}. The arm must freeze, then the cell must finish the "
        "interrupted job.",
        total,
        [
            Press(300, "START_PB"),
            PlantEvent(t_part, "part", {"red": False}),
            Set(t_e, "E_STOP", True),
            Set(t_rel, "E_STOP", False),
            *([Press(t_reset, "RESET_PB")] if has(binding, "RESET_PB") else []),
            Press(t_restart, "START_PB"),
        ],
        checks,
    )


__all__ = ["BELT_SPEED", "PickPlacePlant", "PickPlaceStation"]
_ = POSES
