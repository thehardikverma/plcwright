"""Pedestrian crossing: car lights and pedestrian lights with a push-button."""

from __future__ import annotations

from typing import Any

from ..sim.core import Press, Scenario, Set, fmt_t
from ..st import ast as A
from .base import BTN, OUT, Binding, Plant, Station
from .common import custom, has, interlock_checks

CAR = ("CAR_RED", "CAR_YELLOW", "CAR_GREEN")


class TrafficPlant(Plant):
    """Lights have no physics; the plant just watches for dark/conflicting lamps."""

    def reset(self, **kw: Any) -> None:
        self.t = 0

    def sensors(self) -> dict:
        return {}

    def step(self, outputs: dict, dt_ms: int) -> None:
        self.t += dt_ms


class TrafficStation(Station):
    id = "traffic"
    title = "Pedestrian crossing (traffic light)"
    summary = (
        "Push-button pedestrian crossing. Cars normally have GREEN. After PED_BUTTON the controller "
        "runs GREEN -> YELLOW (3 s) -> RED, all-red clearance, pedestrian GREEN, then back. "
        "FAULT puts the crossing into flashing yellow."
    )
    keywords = (
        "traffic",
        "light",
        "pedestrian",
        "crossing",
        "junction",
        "intersection",
        "red",
        "green",
        "yellow",
        "amber",
    )
    inputs = [
        BTN("PED_BUTTON", "TRUE while a pedestrian presses the request button", ("PED_REQUEST", "PED_PB", "BUTTON")),
        BTN(
            "FAULT",
            "TRUE while a controller/lamp fault is active (go to flashing yellow)",
            ("E_STOP", "MAINTENANCE", "FLASH_MODE"),
        ),
    ]
    outputs = [
        OUT("CAR_RED", "car red lamp", ("RED", "RED_LIGHT")),
        OUT("CAR_YELLOW", "car yellow lamp", ("YELLOW", "AMBER", "CAR_AMBER", "YELLOW_LIGHT")),
        OUT("CAR_GREEN", "car green lamp", ("GREEN", "GREEN_LIGHT")),
        OUT("PED_RED", "pedestrian red (don't walk) lamp", ("PED_DONT_WALK",)),
        OUT("PED_GREEN", "pedestrian green (walk) lamp", ("PED_WALK", "WALK")),
    ]
    estop = "FAULT"  # FAULT plays the e-stop role: force the safe state
    auto_resume = True  # a crossing returns to its normal cycle by itself when the fault clears
    startup_off = ("PED_GREEN",)  # cars may show GREEN at power-up, pedestrians may not
    start = None
    stop = None
    safe_outputs = ("PED_GREEN", "CAR_GREEN")  # must be OFF in FAULT (flashing yellow) mode
    interlocks = (
        ("CAR_GREEN", "PED_GREEN"),
        ("CAR_YELLOW", "PED_GREEN"),
        ("CAR_RED", "CAR_GREEN"),
        ("CAR_YELLOW", "CAR_GREEN"),
        ("PED_RED", "PED_GREEN"),
    )
    prompt_notes = (
        "Use a CASE state machine with an INT state and TON timers. Exactly one car lamp is ON "
        "except in FAULT mode (flashing yellow: CAR_YELLOW toggles every 500 ms, everything else OFF). "
        "Keep at least 1 s all-red between car green and pedestrian green in both directions. "
        "Car green has a minimum of 5 s before a pedestrian request is served. There is no START/STOP/E_STOP "
        "here: when FAULT clears the normal cycle resumes by itself (this overrides the generic restart rule)."
    )

    def make_plant(self) -> Plant:
        return TrafficPlant()

    def scenarios(self, program: A.Program, binding: Binding, task: str = "") -> list[Scenario]:
        if not has(binding, "CAR_RED", "CAR_YELLOW", "CAR_GREEN"):
            return []
        out = [self._idle(binding)]
        if has(binding, "PED_BUTTON", "PED_GREEN"):
            out.append(self._request(binding))
        if has(binding, "FAULT"):
            out.append(self._fault(binding))
        return out

    def _one_car_lamp(self):
        def chk(tr):
            for t, r in zip(tr.times, tr.rows):
                n = sum(1 for c in CAR if r.get(c))
                if n != 1 and not r.get("FAULT"):
                    return False, f"{n} car lamps ON at {fmt_t(t)}"
            return True, "always exactly one car lamp"

        return custom("exactly one car lamp ON (never dark, never two)", chk)

    def _idle(self, binding: Binding) -> Scenario:
        checks = [
            self._one_car_lamp(),
            custom(
                "cars keep GREEN when nobody presses the button",
                lambda tr: (
                    tr.value("CAR_GREEN", tr.times[-1]) is True and tr.value("CAR_GREEN", 5000) is True,
                    f"CAR_GREEN at end = {tr.value('CAR_GREEN', tr.times[-1])}",
                ),
            ),
        ]
        return Scenario(
            "idle",
            "No pedestrians",
            "Nobody presses the button for 20 s.",
            20_000,
            [],
            checks + interlock_checks(self, binding),
        )

    def _request(self, binding: Binding) -> Scenario:
        t_press = 6000

        def served(tr):
            on = tr.first_time("PED_GREEN", True, after=t_press)
            if on is None:
                return False, "pedestrians never got GREEN"
            off = tr.first_time("PED_GREEN", False, after=on)
            dur = (off or tr.times[-1]) - on
            return (
                on - t_press <= 15_000 and dur >= 4000,
                f"PED_GREEN after {(on - t_press) / 1000:.1f} s for {dur / 1000:.1f} s",
            )

        def clearance(tr):
            on = tr.first_time("PED_GREEN", True, after=t_press)
            if on is None:
                return False, "no pedestrian phase"
            last_car = max(
                [t for t, r in zip(tr.times, tr.rows) if t < on and (r.get("CAR_GREEN") or r.get("CAR_YELLOW"))],
                default=None,
            )
            gap1 = on - last_car - tr.scan_ms if last_car is not None else 0
            off = tr.first_time("PED_GREEN", False, after=on)
            back = tr.first_time("CAR_GREEN", True, after=off or on)
            gap2 = (back - off) if (back is not None and off is not None) else None
            ok = gap1 >= 990 and (gap2 is None or gap2 >= 990)
            return ok, f"all-red before walk {gap1} ms, before car green {gap2} ms (need ≥ 1000 ms)"

        def returns(tr):
            return tr.value("CAR_GREEN", tr.times[-1]) is True, "cars get GREEN back" if tr.value(
                "CAR_GREEN", tr.times[-1]
            ) else "cars never get GREEN back"

        return Scenario(
            "ped_request",
            "Pedestrian presses the button",
            f"PED_BUTTON pressed at {fmt_t(t_press)}; pedestrians must get a safe walk phase.",
            45_000,
            [Press(t_press, "PED_BUTTON", 300)],
            [
                self._one_car_lamp(),
                custom("pedestrian gets GREEN within 15 s, for ≥ 4 s", served),
                custom("≥ 1 s all-red clearance in both directions", clearance),
                custom("cars get GREEN back afterwards", returns),
            ]
            + interlock_checks(self, binding),
        )

    def _fault(self, binding: Binding) -> Scenario:
        t_f = 8000

        def safe(tr):
            for t, r in zip(tr.times, tr.rows):
                if t >= t_f + tr.scan_ms and (r.get("CAR_GREEN") or r.get("PED_GREEN")):
                    return False, f"green lamp ON in FAULT mode at {fmt_t(t)}"
            return True, "no green lamps in FAULT mode"

        def flashing(tr):
            edges = [t for t in tr.edges("CAR_YELLOW") if t > t_f]
            return len(edges) >= 3, f"CAR_YELLOW flashed {len(edges)} times"

        return Scenario(
            "fault_flash",
            "Fault -> flashing yellow",
            f"FAULT becomes active at {fmt_t(t_f)} (pedestrian phase may be running).",
            16_000,
            [Press(2000, "PED_BUTTON", 300), Set(t_f, "FAULT", True)],
            [
                custom("no green lamps while FAULT is active", safe),
                custom("car yellow flashes in FAULT mode", flashing),
            ],
        )
