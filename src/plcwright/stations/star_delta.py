"""Star-delta (wye-delta) motor starter with overload relay."""

from __future__ import annotations

from typing import Any

from ..sim.core import Press, Scenario, Set, all_off_within, becomes_within, fmt_t, stays
from ..st import ast as A
from .base import BTN, ESTOP, OUT, RESET, START, STOP, Binding, Plant, Station, durations_in_text, timer_presets
from .common import ONE_SCAN, SCAN, custom, has, interlock_checks, standard_suite


class StarDeltaPlant(Plant):
    def reset(self, **kw: Any) -> None:
        self.speed = 0.0  # % of rated speed
        self.short_circuit = False

    def sensors(self) -> dict:
        return {}

    def step(self, outputs: dict, dt_ms: int) -> None:
        main, star, delta = outputs.get("MAIN_K"), outputs.get("STAR_K"), outputs.get("DELTA_K")
        if star and delta:
            self.short_circuit = True
        target = 0.0
        if main and star and not delta:
            target = 60.0
        elif main and delta and not star:
            target = 100.0
        self.speed += (target - self.speed) * min(1.0, dt_ms / 800)

    def state(self) -> dict:
        return {"speed_pct": round(self.speed, 1), "short_circuit": self.short_circuit}


class StarDeltaStation(Station):
    id = "star_delta"
    title = "Star-delta motor starter"
    summary = (
        "Three contactors: MAIN_K (line), STAR_K and DELTA_K. Start in star, after the star time switch "
        "to delta with a short dead-time; STAR_K and DELTA_K must never be ON together. "
        "OVERLOAD (thermal relay tripped) and E_STOP drop all contactors."
    )
    keywords = (
        "star",
        "delta",
        "wye",
        "wye-delta",
        "star-delta",
        "contactor",
        "induction motor",
        "soft start",
        "overload",
    )
    inputs = [
        START,
        STOP,
        ESTOP,
        RESET,
        BTN(
            "OVERLOAD",
            "TRUE while the thermal overload relay is tripped",
            ("OL", "THERMAL_TRIP", "OVERLOAD_TRIP"),
            ("OVERLOAD_OK", "OL_OK"),
        ),
    ]
    outputs = [
        OUT("MAIN_K", "main (line) contactor", ("K_MAIN", "MAIN_CONTACTOR", "KM1", "LINE_K")),
        OUT("STAR_K", "star contactor", ("K_STAR", "STAR_CONTACTOR", "KM3", "STAR")),
        OUT("DELTA_K", "delta contactor", ("K_DELTA", "DELTA_CONTACTOR", "KM2", "DELTA")),
        OUT("RUN_LAMP", "running lamp", ("RUN_LIGHT",)),
        OUT("FAULT_LAMP", "overload / e-stop lamp", ("FAULT_LIGHT", "ALARM")),
    ]
    safe_outputs = ("MAIN_K", "STAR_K", "DELTA_K")
    run_outputs = ("MAIN_K",)
    interlocks = (("STAR_K", "DELTA_K"),)
    prompt_notes = (
        "Sequence: START -> MAIN_K and STAR_K ON; after the star time (default 5 s) STAR_K OFF, wait a "
        "dead-time of 100 ms (TON), then DELTA_K ON. STAR_K and DELTA_K must be interlocked in software "
        "(each output includes AND NOT the other). OVERLOAD behaves like E_STOP and needs a new START "
        "after it clears."
    )

    def make_plant(self) -> Plant:
        return StarDeltaPlant()

    def scenarios(self, program: A.Program, binding: Binding, task: str = "") -> list[Scenario]:
        out = standard_suite(self, binding, "MAIN_K")
        if has(binding, "MAIN_K", "STAR_K", "DELTA_K", "START_PB"):
            out.append(self._sequence(program, task, binding))
        if has(binding, "OVERLOAD", "MAIN_K", "START_PB"):
            out.append(self._overload(binding))
        return out

    def _star_ms(self, program: A.Program, task: str) -> int:
        ds = [d for d in durations_in_text(task) if d >= 1000]
        if ds:
            return ds[0]
        pts = sorted((pt for _, pt, _ in timer_presets(program)), reverse=True)
        return pts[0] if pts and pts[0] >= 1000 else 5000

    def _sequence(self, program: A.Program, task: str, binding: Binding) -> Scenario:
        star_ms = self._star_ms(program, task)
        t0 = 500

        def changeover(tr):
            star_off = tr.first_time("STAR_K", False, after=t0 + SCAN * 2)
            delta_on = tr.first_time("DELTA_K", True, after=t0)
            if star_off is None or delta_on is None:
                return False, f"STAR_K off at {fmt_t(star_off)}, DELTA_K on at {fmt_t(delta_on)}"
            gap = delta_on - star_off
            run = star_off - t0
            ok = abs(run - star_ms) <= 3 * SCAN and 30 <= gap <= 500
            return ok, f"star for {run} ms (expected {star_ms}), dead-time {gap} ms (expected 30-500 ms)"

        def no_short(tr):
            return (
                not tr.last_plant().get("short_circuit"),
                "no star/delta overlap"
                if not tr.last_plant().get("short_circuit")
                else "phase-to-phase short circuit!",
            )

        return Scenario(
            "star_delta_sequence",
            "Star -> delta changeover",
            f"Press START at {fmt_t(t0)}. Motor must start in star, switch to delta after {star_ms / 1000:g} s "
            "with a short dead-time, and keep running.",
            t0 + star_ms + 3000,
            [Press(t0, "START_PB")],
            [
                becomes_within("STAR_K", True, t0, ONE_SCAN, "STAR_K closes with START"),
                custom("star time and dead-time are correct", changeover),
                stays("MAIN_K", True, t0 + ONE_SCAN, t0 + star_ms + 3000, "MAIN_K stays ON through the changeover"),
                custom("no star/delta short circuit in the plant", no_short),
            ]
            + interlock_checks(self, binding),
        )

    def _overload(self, binding: Binding) -> Scenario:
        t_ol, t_clear, t_restart = 3000, 4000, 5500
        outs = [o for o in self.safe_outputs if has(binding, o)]
        checks = [
            all_off_within(outs, t_ol, ONE_SCAN, "overload drops every contactor within one scan"),
            stays("MAIN_K", False, t_ol + ONE_SCAN, t_restart - SCAN, "no automatic restart after overload clears"),
            becomes_within("MAIN_K", True, t_restart, ONE_SCAN, "START works again after the overload is cleared"),
        ]
        if has(binding, "FAULT_LAMP"):
            checks.append(becomes_within("FAULT_LAMP", True, t_ol, ONE_SCAN, "FAULT_LAMP shows the overload"))
        return Scenario(
            "overload",
            "Thermal overload trip",
            f"Running motor; the overload relay trips at {fmt_t(t_ol)} and clears at {fmt_t(t_clear)}.",
            t_restart + 1500,
            [
                Press(500, "START_PB"),
                Set(t_ol, "OVERLOAD", True),
                Set(t_clear, "OVERLOAD", False),
                Press(t_restart, "START_PB"),
            ],
            checks,
        )
