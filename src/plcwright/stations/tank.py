"""Tank level station: fill pump, outlet valve, level switches and an analog level."""

from __future__ import annotations

from typing import Any

from ..sim.core import PlantEvent, Press, Scenario, Set, stays
from ..st import ast as A
from .base import ESTOP, OUT, RESET, SENSOR, START, STOP, Binding, Plant, Station
from .common import custom, has, interlock_checks, standard_suite

FILL_RATE = 6.0  # % per second when the pump runs
LOW_SW, HIGH_SW, HH_SW = 20.0, 80.0, 95.0


class TankPlant(Plant):
    def reset(self, **kw: Any) -> None:
        self.level = float(kw.get("level", 50.0))
        self.demand = float(kw.get("demand", 2.0))  # % per second drawn by the process
        self.high_switch_failed = False
        self.max_level = self.level
        self.min_level = self.level
        self.overflowed = False
        self.ran_dry = False

    def event(self, name: str, **kw: Any) -> str:
        if name == "demand":
            self.demand = float(kw["rate"])
            return f"process demand changes to {self.demand:g} %/s"
        if name == "fail_high_switch":
            self.high_switch_failed = True
            return "LEVEL_HIGH switch fails (stuck OFF)"
        return super().event(name, **kw)

    def sensors(self) -> dict:
        return {
            "LEVEL_LOW": self.level >= LOW_SW,
            "LEVEL_HIGH": (self.level >= HIGH_SW) and not self.high_switch_failed,
            "LEVEL_HH": self.level >= HH_SW,
            "LEVEL_PCT": round(self.level, 2),
        }

    def step(self, outputs: dict, dt_ms: int) -> None:
        dt = dt_ms / 1000
        inflow = FILL_RATE if outputs.get("PUMP") else 0.0
        outflow = self.demand if (outputs.get("OUTLET_VALVE", True) is not False) else 0.0
        self.level = max(0.0, min(100.0, self.level + (inflow - outflow) * dt))
        self.max_level = max(self.max_level, self.level)
        self.min_level = min(self.min_level, self.level)
        if self.level >= 100.0:
            self.overflowed = True
        if self.level <= 0.0:
            self.ran_dry = True

    def state(self) -> dict:
        return {
            "level": round(self.level, 2),
            "max_level": round(self.max_level, 2),
            "min_level": round(self.min_level, 2),
            "overflowed": self.overflowed,
            "ran_dry": self.ran_dry,
        }


class TankStation(Station):
    id = "tank"
    title = "Tank level control"
    summary = (
        "Storage tank with a fill PUMP and a process draw-off. Level switches: LEVEL_LOW (20 %), "
        "LEVEL_HIGH (80 %), LEVEL_HH high-high safety switch (95 %); LEVEL_PCT is the analog level. "
        "The pump adds 6 %/s; the process draws 2 %/s by default."
    )
    keywords = ("tank", "level", "fill", "pump", "liquid", "water", "overflow", "drain", "valve", "hysteresis")
    inputs = [
        START,
        STOP,
        ESTOP,
        RESET,
        SENSOR("LEVEL_LOW", "TRUE when the level is at or above the LOW switch (20 %)", ("LOW_LEVEL", "LS_LOW", "LSL")),
        SENSOR(
            "LEVEL_HIGH", "TRUE when the level is at or above the HIGH switch (80 %)", ("HIGH_LEVEL", "LS_HIGH", "LSH")
        ),
        SENSOR(
            "LEVEL_HH",
            "TRUE when the level is at or above the HIGH-HIGH safety switch (95 %)",
            ("HIGH_HIGH", "LEVEL_HIGH_HIGH", "LSHH", "OVERFLOW_SW"),
        ),
        SENSOR("LEVEL_PCT", "analog level 0.0-100.0 %", ("LEVEL", "TANK_LEVEL", "LEVEL_PERCENT"), "REAL", 0.0),
    ]
    outputs = [
        OUT("PUMP", "fill pump contactor", ("FILL_PUMP", "PUMP_ON", "INLET_PUMP", "FILL_VALVE", "INLET_VALVE")),
        OUT("OUTLET_VALVE", "process outlet valve (TRUE = open)", ("DRAIN_VALVE", "OUTLET")),
        OUT("RUN_LAMP", "green 'auto running' lamp", ("RUN_LIGHT", "AUTO_LAMP")),
        OUT("ALARM", "high-high level alarm horn/lamp", ("ALARM_LAMP", "FAULT_LAMP", "HH_ALARM", "HORN")),
    ]
    safe_outputs = ("PUMP",)
    run_outputs = ("PUMP",)
    prompt_notes = (
        "LEVEL_HH is an independent safety switch: when it is TRUE the PUMP must be OFF regardless of "
        "any other logic, and ALARM should be ON. Use hysteresis: start filling below LOW (or below "
        "HIGH after START), stop at HIGH. If OUTLET_VALVE is not declared the outlet is always open."
    )

    def make_plant(self) -> Plant:
        return TankPlant()

    def scenarios(self, program: A.Program, binding: Binding, task: str = "") -> list[Scenario]:
        low = {"level": 10.0}  # start empty-ish so the pump wants to run after START
        out = standard_suite(self, binding, "PUMP", extra_init=low)
        if not has(binding, "PUMP", "START_PB"):
            return out
        if has(binding, "LEVEL_HIGH") or has(binding, "LEVEL_PCT"):
            out.append(self._hysteresis(binding))
        if has(binding, "LEVEL_HH"):
            out.append(self._hh_protection(binding))
        return out

    def _hysteresis(self, binding: Binding) -> Scenario:
        def in_band(tr):
            p = tr.last_plant()
            ok = p["max_level"] <= 90.0 and not p["overflowed"] and not p["ran_dry"]
            return ok, f"level stayed between {p['min_level']:.1f} % and {p['max_level']:.1f} %"

        def cycles(tr):
            n = len(tr.edges("PUMP"))
            return n >= 2, f"pump started {n} times"

        return Scenario(
            "level_control",
            "Automatic level control",
            "Tank starts at 30 %. Press START; the process draws 3 %/s. The pump must keep the level "
            "between the switches without overflowing or running dry for 90 s.",
            90_000,
            [Press(500, "START_PB"), PlantEvent(500, "demand", {"rate": 3.0})],
            [
                custom("no overflow / no dry run, level ≤ 90 %", in_band),
                custom("pump cycles on and off (hysteresis works)", cycles),
            ]
            + interlock_checks(self, binding),
            plant_init={"level": 30.0, "demand": 3.0},
        )

    def _hh_protection(self, binding: Binding) -> Scenario:
        def no_overflow(tr):
            p = tr.last_plant()
            return (
                p["max_level"] < 97.0 and not p["overflowed"],
                f"max level {p['max_level']:.1f} % (HIGH-HIGH switch at 95 %)",
            )

        def alarm(tr):
            if "ALARM" not in tr.rows[0]:
                return True, "no ALARM output declared (skipped)"
            t = tr.first_time("ALARM", True)
            return t is not None, "ALARM raised" if t is not None else "ALARM never raised"

        return Scenario(
            "hh_protection",
            "High-high switch prevents overflow",
            "The LEVEL_HIGH switch fails stuck OFF while filling. The independent LEVEL_HH switch must stop "
            "the pump before the tank overflows.",
            30_000,
            [Press(500, "START_PB"), PlantEvent(0, "fail_high_switch", {})],
            [
                custom("tank never overflows (pump stopped by LEVEL_HH)", no_overflow),
                custom("high-high ALARM is raised", alarm),
            ],
            plant_init={"level": 60.0, "demand": 0.5},
        )


_ = (Set, stays)  # re-exported helpers kept for custom scenarios
