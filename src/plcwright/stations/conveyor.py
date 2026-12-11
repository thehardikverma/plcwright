"""Conveyor station: belt motor, photo-eye, height sensor and a reject diverter."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..sim.core import PlantEvent, Press, Scenario, fmt_t
from ..st import ast as A
from .base import (
    ESTOP,
    OUT,
    RESET,
    SENSOR,
    START,
    STOP,
    Binding,
    Plant,
    Station,
    durations_in_text,
    ints_before,
    timer_presets,
    uses_fb,
)
from .common import ONE_SCAN, SCAN, custom, has, standard_suite

BELT_SPEED = 0.5  # m/s
BOX_LEN = 0.2  # m
SENSOR_X = 0.5  # photo-eye position
GATE_X = 1.0  # diverter gate position (box centre must be here while gate open)
END_X = 1.6  # end of the belt


@dataclass
class Box:
    id: int
    x: float  # leading edge position (m)
    tall: bool = False

    def covers(self, p: float) -> bool:
        return self.x - BOX_LEN <= p <= self.x


class ConveyorPlant(Plant):
    def reset(self, **kwargs: Any) -> None:
        self.boxes: list[Box] = []
        self.delivered: list[Box] = []
        self.diverted: list[Box] = []
        self.next_id = 1
        self.motor = False
        self.distance = 0.0

    def event(self, name: str, **kw: Any) -> str:
        if name == "box":
            b = Box(self.next_id, 0.0, bool(kw.get("tall", False)))
            self.next_id += 1
            self.boxes.append(b)
            return f"{'tall' if b.tall else 'short'} box #{b.id} placed on the belt"
        return super().event(name, **kw)

    def sensors(self) -> dict:
        at = [b for b in self.boxes if b.covers(SENSOR_X)]
        return {"BOX_SENSOR": bool(at), "TALL_SENSOR": any(b.tall for b in at)}

    def step(self, outputs: dict, dt_ms: int) -> None:
        self.motor = bool(outputs.get("MOTOR"))
        gate = bool(outputs.get("DIVERTER"))
        if self.motor:
            d = BELT_SPEED * dt_ms / 1000
            self.distance += d
            for b in self.boxes:
                b.x += d
        for b in list(self.boxes):
            centre = b.x - BOX_LEN / 2
            if gate and abs(centre - GATE_X) <= 0.05:
                self.boxes.remove(b)
                self.diverted.append(b)
            elif b.x - BOX_LEN >= END_X:
                self.boxes.remove(b)
                self.delivered.append(b)

    def state(self) -> dict:
        return {
            "boxes": [[b.id, round(b.x, 3), b.tall] for b in self.boxes],
            "delivered": [b.id for b in self.delivered],
            "diverted": [b.id for b in self.diverted],
            "belt_m": round(self.distance, 3),
        }


class ConveyorStation(Station):
    id = "conveyor"
    title = "Conveyor station"
    summary = (
        "Belt conveyor with START/STOP/E-STOP, a photo-eye (BOX_SENSOR), a height sensor "
        "(TALL_SENSOR) and a reject diverter. Belt runs at 0.5 m/s; the photo-eye is 0.5 m "
        "from the infeed, the diverter gate 1.0 m, the belt end 1.6 m."
    )
    keywords = (
        "conveyor",
        "belt",
        "box",
        "boxes",
        "parcel",
        "carton",
        "sort",
        "divert",
        "reject",
        "photo",
        "sensor",
        "count",
        "batch",
        "package",
        "packaging",
    )
    inputs = [
        START,
        STOP,
        ESTOP,
        RESET,
        SENSOR(
            "BOX_SENSOR",
            "TRUE while a box is in front of the photo-eye",
            ("BOX_DETECTED", "PHOTO_EYE", "PE_SENSOR", "BOX_PRESENT", "SENSOR"),
        ),
        SENSOR("TALL_SENSOR", "TRUE while the box at the photo-eye is tall", ("HEIGHT_SENSOR", "TALL_BOX")),
    ]
    outputs = [
        OUT(
            "MOTOR",
            "conveyor motor contactor",
            ("CONVEYOR_MOTOR", "CONVEYOR", "MOTOR_ON", "CONV_MOTOR", "BELT_MOTOR", "MOTOR_RUN"),
        ),
        OUT("DIVERTER", "reject gate, TRUE = push box to the reject lane", ("DIVERTER_GATE", "PUSHER", "REJECT")),
        OUT("RUN_LAMP", "green 'running' lamp", ("RUN_LIGHT", "RUNNING_LAMP", "GREEN_LAMP")),
        OUT("FAULT_LAMP", "red fault/e-stop lamp", ("FAULT_LIGHT", "ALARM_LAMP", "RED_LAMP", "ALARM")),
        OUT("BATCH_DONE", "batch complete lamp", ("DONE_LAMP", "BATCH_COMPLETE")),
        OUT("BOX_COUNT", "number of boxes counted", ("COUNT", "BOXES", "BOX_CNT"), "INT"),
    ]
    safe_outputs = ("MOTOR", "DIVERTER")
    run_outputs = ("MOTOR",)
    prompt_notes = (
        "Boxes stay in front of BOX_SENSOR while the belt is stopped, so react to a NEW box "
        "with an R_TRIG on BOX_SENSOR, not on the level of the signal. The diverter gate is "
        "0.5 m downstream of the photo-eye (about 0.8 s at belt speed after the box clears the sensor)."
    )

    def make_plant(self) -> Plant:
        return ConveyorPlant()

    def scenarios(self, program: A.Program, binding: Binding, task: str = "") -> list[Scenario]:
        out = standard_suite(self, binding, "MOTOR")
        if not has(binding, "MOTOR", "START_PB", "BOX_SENSOR"):
            return out
        counts = uses_fb(program, "CTU") or has(binding, "BOX_COUNT") or has(binding, "BATCH_DONE")
        # A program that counts boxes without being asked is not tested against a batch limit it never promised.
        batch = counts and (not task.strip() or bool(_BATCH_WORDS.search(task)))
        sorting = has(binding, "DIVERTER", "TALL_SENSOR")
        pause_ms = _pause_ms(program, task)
        if pause_ms and not sorting:
            out.append(_box_pause(pause_ms))
        if sorting:
            out.append(_sorting())
        if batch:
            out.append(_batch(program, task, binding))
        elif not sorting:
            out.append(_flow(pause_ms or 0))
        return out


_BATCH_WORDS = re.compile(
    r"batch|count|tally|\bafter\s+\d+|\b\d+\s+(?:boxes|parcels|cartons|packages)|every\s+\d+", re.I
)


def _pause_ms(program: A.Program, task: str) -> int:
    t = (task or "").lower()
    if t and any(w in t for w in ("pause", "wait", "stop the conveyor for", "stop for", "hold")):
        ds = durations_in_text(t)
        if ds:
            return ds[0]
    for _, pt, names in timer_presets(program):
        if names & {"BOX_SENSOR", "BOX_DETECTED", "PHOTO_EYE", "PAUSING", "PAUSE"} or any("PAUS" in n for n in names):
            return pt
    return 0


def _box_pause(pause_ms: int) -> Scenario:
    t_box = 800
    arrive = t_box + int((SENSOR_X) / BELT_SPEED * 1000)  # leading edge reaches the eye

    def stops_on_box(tr):
        edges = tr.edges("BOX_SENSOR")
        if not edges:
            return False, "the box never reached the sensor"
        t0 = edges[0]
        off = tr.first_time("MOTOR", False, after=t0)
        ok = off is not None and off - t0 <= ONE_SCAN
        return ok, f"box seen at {fmt_t(t0)}, motor stopped at {fmt_t(off)}"

    def restarts(tr):
        edges = tr.edges("BOX_SENSOR")
        if not edges:
            return False, "the box never reached the sensor"
        t0 = edges[0]
        off = tr.first_time("MOTOR", False, after=t0)
        on = tr.first_time("MOTOR", True, after=(off or t0) + SCAN)
        if on is None or off is None:
            return False, "motor never restarted"
        dur = on - off
        ok = abs(dur - pause_ms) <= 3 * SCAN
        return ok, f"paused for {dur} ms (expected {pause_ms} ms)"

    def delivered(tr):
        d = tr.last_plant().get("delivered", [])
        return bool(d), f"delivered boxes: {d or 'none'}"

    total = arrive + pause_ms + 4000
    return Scenario(
        "box_pause",
        f"Pause {pause_ms / 1000:g} s for each box",
        "START, then one box is placed on the belt. The belt must stop when the box reaches the photo-eye, "
        "wait, restart and carry the box off the end.",
        total,
        [Press(300, "START_PB"), PlantEvent(t_box, "box", {})],
        [
            custom("belt stops within one scan of the box arriving", stops_on_box),
            custom(f"belt restarts after {pause_ms / 1000:g} s", restarts),
            custom("box leaves the belt (no endless stop)", delivered),
        ],
    )


def _flow(pause_ms: int) -> Scenario:
    spacing = 1500 + pause_ms
    events = [Press(300, "START_PB")] + [PlantEvent(800 + i * spacing, "box", {}) for i in range(3)]
    total = 800 + 3 * spacing + 5000 + 3 * pause_ms

    def all_delivered(tr):
        d = tr.last_plant().get("delivered", [])
        return len(d) == 3, f"{len(d)}/3 boxes delivered"

    return Scenario(
        "box_flow",
        "Three boxes flow through",
        "START, then three boxes are placed on the belt. All three must reach the end.",
        total,
        events,
        [custom("all 3 boxes are delivered", all_delivered)],
    )


def _sorting() -> Scenario:
    kinds = [False, True, False, True]
    events = [Press(300, "START_PB")] + [PlantEvent(800 + i * 2500, "box", {"tall": k}) for i, k in enumerate(kinds)]

    def sorted_ok(tr):
        p = tr.last_plant()
        div, dlv = set(p.get("diverted", [])), set(p.get("delivered", []))
        tall = {i + 1 for i, k in enumerate(kinds) if k}
        short = {i + 1 for i, k in enumerate(kinds) if not k}
        ok = div == tall and dlv == short
        return (
            ok,
            f"diverted {sorted(div)} (expected {sorted(tall)}), delivered {sorted(dlv)} (expected {sorted(short)})",
        )

    return Scenario(
        "sorting",
        "Tall boxes are rejected",
        "Short, tall, short, tall boxes arrive. Tall ones must be pushed off by the diverter, "
        "short ones must reach the end of the belt.",
        800 + 4 * 2500 + 4000,
        events,
        [custom("every tall box diverted, every short box delivered", sorted_ok)],
    )


def _batch(program: A.Program, task: str, binding: Binding) -> Scenario:
    pv = 0
    for s, _, _ in A.walk_stmts(program.body):
        if isinstance(s, A.FBCall) and isinstance(s.inputs.get("PV"), A.Literal):
            pv = int(s.inputs["PV"].value)
    nums = ints_before(task, "box") or ints_before(task, "item") or ints_before(task, "part")
    if nums:
        pv = nums[0]
    pv = pv or 5
    n = pv + 1
    events = [Press(300, "START_PB")] + [PlantEvent(800 + i * 1500, "box", {}) for i in range(n)]
    total = 800 + n * 1500 + 3000

    def stops_after(tr):
        p = tr.last_plant()
        moving = tr.value("MOTOR", tr.times[-1])
        d = len(p.get("delivered", []))
        ok = not moving and d <= pv
        return ok, f"belt {'still running' if moving else 'stopped'}, {d} boxes delivered (batch size {pv})"

    checks = [custom(f"belt stops after a batch of {pv} boxes", stops_after)]
    if has(binding, "BOX_COUNT"):
        checks.append(
            custom(
                f"BOX_COUNT reaches {pv}",
                lambda tr: (
                    tr.value("BOX_COUNT", tr.times[-1]) == pv,
                    f"BOX_COUNT = {tr.value('BOX_COUNT', tr.times[-1])}",
                ),
            )
        )
    return Scenario(
        "batch", f"Batch of {pv}", f"{n} boxes arrive; the belt must stop once {pv} are counted.", total, events, checks
    )
